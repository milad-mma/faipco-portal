"""
سرویس «جریان انجام ارزیابی»: شروع ارزیابی (با Snapshot)، ذخیره پیش‌نویس پاسخ‌ها، ثبت نهایی و
محاسبه امتیاز، بازگشایی یک‌باره برای ویرایش، یادآوری و اعلان Push، فهرست‌ها و نتایج پرسنل،
میانگین سالانه و خلاصه کارت داشبورد.

هر عملیات روی یک Evaluation ابتدا بررسی می‌کند کاربر جاری ارزیابِ همان Assignment (یا سرپرستِ
سرشیفتِ ارزیاب) باشد؛ داشتن یک evaluation_id معتبر به‌تنهایی کافی نیست.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.services import notification_templates
from app.core.evaluation_rules import calculate_option_based_question_score, calculate_weighted_average
from app.core.persian_date import get_current_jalali_date, jalali_year_range_utc
from app.models.employee import Department, Employee
from app.models.evaluation import EvaluationDepartmentSupervisor, EvaluationShiftLead
from app.models.user import User
from app.models.evaluation_content import (
    EvaluationCategory,
    EvaluationForm,
    EvaluationPeriod,
    EvaluationPeriodStatus,
    EvaluationQuestion,
    EvaluationQuestionOption,
)
from app.models.evaluation_process import (
    Evaluation,
    EvaluationAnswer,
    EvaluationAssignment,
    EvaluationAssignmentStatus,
    EvaluationStatus,
)
from app.models.site import Site
from app.services.evaluation_alerts import remember
from app.services.push_dispatch import business_event_key, enqueue_event_push

logger = logging.getLogger(__name__)

# انواع سوالی که پاسخشان انتخاب گزینه است و امتیاز از گزینه‌ها محاسبه می‌شود
_OPTION_BASED_TYPES = {"single_choice", "multiple_choice", "rating", "yes_no"}

# Task های پس‌زمینه‌ی هم‌گام‌سازی وضعیت دوره‌ها (نگه‌داشتن مرجع تا GC آن‌ها را وسط کار جمع نکند)
_background_sync_tasks: set[asyncio.Task] = set()


def _schedule_period_status_sync() -> None:
    """هم‌گام‌سازی خودکار وضعیت دوره‌ها را به‌صورت Task پس‌زمینه با Session جدا زمان‌بندی می‌کند و فوراً برمی‌گردد."""
    task = asyncio.create_task(_run_period_status_sync())
    _background_sync_tasks.add(task)
    task.add_done_callback(_background_sync_tasks.discard)


async def _run_period_status_sync() -> None:
    """اجرای واقعی sync_automatic_statuses با Session جدا؛ هرگز استثنا پرتاب نمی‌کند."""
    from app.db.session import AsyncSessionLocal  # import محلی برای جلوگیری از import حلقه‌ای
    from app.services.evaluation_period_service import EvaluationPeriodService

    try:
        async with AsyncSessionLocal() as db:
            await asyncio.wait_for(EvaluationPeriodService(db).sync_automatic_statuses(), timeout=120)
    except Exception:  # noqa: BLE001 - خطای این مرحله هرگز نباید خطای کاربر شود
        logger.exception("هم‌گام‌سازی خودکار وضعیت دوره پس از ثبت ارزیابی با خطا مواجه شد")


NOT_EVALUATED_MESSAGE = (
    "ارزیابی عملکرد شما در دوره‌ی «{period}» توسط {evaluator} در مهلت تعیین‌شده انجام نشد؛ "
    "به همین دلیل نتیجه‌ای برای شما در این دوره ثبت نشده است."
)


class EvaluationProcessError(Exception):
    """خطای قابل نمایش به کاربر در جریان انجام ارزیابی (دسترسی، اعتبارسنجی، وضعیت)."""
    pass


def _released_period():
    # Earlier periods retain their existing visibility rules.
    return or_(EvaluationPeriod.fixed_roster.is_(False),
               EvaluationPeriod.start_date <= func.now(),
               EvaluationAssignment.status == EvaluationAssignmentStatus.completed)


def _edit_until(period: EvaluationPeriod | None, now: datetime) -> datetime | None:
    if (period is None or period.status != EvaluationPeriodStatus.active
            or period.is_disabled or period.incomplete_closed):
        return None
    start = period.start_date.replace(tzinfo=period.start_date.tzinfo or timezone.utc)
    end = period.end_date.replace(tzinfo=period.end_date.tzinfo or timezone.utc)
    return end if start <= now < end else None


class EvaluationProcessService:
    """سرویس انجام ارزیابی و نمایش نتایج برای پرسنل."""

    def __init__(self, db: AsyncSession):
        """ورودی: نشست async دیتابیس."""
        self.db = db

    async def _ensure_period_enabled(self, period_id: int) -> None:
        """اگر دوره وجود نداشته باشد یا ادمین آن را غیرفعال کرده باشد EvaluationProcessError می‌دهد."""
        period = await self.db.get(EvaluationPeriod, period_id)
        if period is None or period.is_disabled:
            raise EvaluationProcessError("این دوره ارزیابی غیرفعال شده و دیگر در دسترس نیست")
        if period.fixed_roster and period.start_date.replace(
            tzinfo=period.start_date.tzinfo or timezone.utc
        ) > datetime.now(timezone.utc):
            raise EvaluationProcessError("زمان شروع این دوره هنوز نرسیده است.")
        if period.incomplete_closed:
            raise EvaluationProcessError("ارزیابی‌های انجام‌نشده‌ی این دوره بسته شده و دیگر قابل انجام یا ویرایش نیست")

    async def _get_owned_assignment(self, assignment_id: int, evaluator_employee_id: int) -> EvaluationAssignment:
        """انتساب را برمی‌گرداند به شرط وجود، فعال بودن دوره و این‌که ارزیابِ آن همین پرسنل باشد؛ وگرنه EvaluationProcessError."""
        assignment = await self.db.get(EvaluationAssignment, assignment_id)
        if assignment is None:
            raise EvaluationProcessError("این ارزیابی یافت نشد")
        await self._ensure_period_enabled(assignment.period_id)
        if assignment.evaluator_employee_id != evaluator_employee_id:
            raise EvaluationProcessError("شما مجاز به انجام این ارزیابی نیستید")
        return assignment

    async def _is_supervisor_of_evaluator(self, original_evaluator_employee_id: int, requesting_employee_id: int, target_id: int) -> bool:
        """
        True اگر ارزیاب اصلی سرشیفت واحدی باشد که requesting_employee_id سرپرست ارزیابی آن است؛
        سرپرست به ارزیابی‌های سرشیفت‌های واحدش دسترسی مشاهده/ویرایش دارد.
        """
        shift_lead_result = await self.db.execute(
            select(EvaluationShiftLead.department_id).where(
                EvaluationShiftLead.employee_id == original_evaluator_employee_id,
                EvaluationShiftLead.department_id == select(Employee.department_id).where(
                    Employee.id == target_id).scalar_subquery(),
            )
        )
        shift_lead_department_ids = [row[0] for row in shift_lead_result.all()]
        if not shift_lead_department_ids:  # ارزیاب اصلی سرشیفت هیچ واحدی نیست
            return False
        # آیا درخواست‌کننده سرپرست یکی از همان واحدهاست
        supervisor_result = await self.db.execute(
            select(EvaluationDepartmentSupervisor.id).where(
                EvaluationDepartmentSupervisor.employee_id == requesting_employee_id,
                EvaluationDepartmentSupervisor.department_id.in_(shift_lead_department_ids),
            )
        )
        return supervisor_result.scalar_one_or_none() is not None

    async def _get_owned_evaluation(self, evaluation_id: int, evaluator_employee_id: int) -> Evaluation:
        """
        ارزیابی را همراه assignment و answers برمی‌گرداند، به شرط فعال بودن دوره و این‌که کاربر ارزیاب
        اصلی یا سرپرستِ سرشیفتِ ارزیاب باشد؛ در غیر این صورت EvaluationProcessError.
        """
        result = await self.db.execute(
            select(Evaluation)
            .options(selectinload(Evaluation.assignment), selectinload(Evaluation.answers))
            .where(Evaluation.id == evaluation_id)
        )
        evaluation = result.scalar_one_or_none()
        if evaluation is None:
            raise EvaluationProcessError("این ارزیابی یافت نشد")
        await self._ensure_period_enabled(evaluation.assignment.period_id)
        if evaluation.assignment.evaluator_employee_id != evaluator_employee_id and not (
            await self._is_supervisor_of_evaluator(evaluation.assignment.evaluator_employee_id, evaluator_employee_id,
                                                    evaluation.assignment.target_employee_id)
        ):
            raise EvaluationProcessError("شما مجاز به انجام این ارزیابی نیستید")
        return evaluation

    async def get_evaluation(self, evaluation_id: int, requesting_employee_id: int) -> Evaluation:
        """
        ارزیابی را با evaluation_id برمی‌گرداند. برخلاف start_evaluation (با assignment_id و فقط برای
        ارزیاب اصلی)، از بررسی دسترسی _get_owned_evaluation استفاده می‌کند؛ پس سرپرستِ سرشیفتِ ارزیاب هم
        می‌تواند ارزیابی بازشده را ادامه/ویرایش کند.
        """
        return await self._get_owned_evaluation(evaluation_id, requesting_employee_id)

    async def start_evaluation(self, assignment_id: int, evaluator_employee_id: int) -> Evaluation:
        """
        ورودی: انتساب و ارزیاب. اگر Evaluation این انتساب از قبل وجود داشته باشد همان را برمی‌گرداند؛
        وگرنه Evaluation جدید draft با Snapshot اطلاعات همین لحظه (نام‌ها، کدها، سایت، واحد، فرم، دوره) می‌سازد.
        """
        assignment = await self._get_owned_assignment(assignment_id, evaluator_employee_id)

        # ادامه پیش‌نویس موجود
        existing_result = await self.db.execute(
            select(Evaluation)
            .options(selectinload(Evaluation.answers), selectinload(Evaluation.assignment))
            .where(Evaluation.assignment_id == assignment_id)
        )
        existing = existing_result.scalar_one_or_none()
        if existing is not None:
            return existing

        # جمع‌آوری اطلاعات لازم برای Snapshot
        evaluator = await self.db.get(Employee, assignment.evaluator_employee_id)
        target = await self.db.get(Employee, assignment.target_employee_id)
        form = await self.db.get(EvaluationForm, assignment.form_id)
        period = await self.db.get(EvaluationPeriod, assignment.period_id)
        if evaluator is None or target is None or form is None or period is None:
            raise EvaluationProcessError("اطلاعات ارزیاب/ارزیابی‌شونده/فرم/دوره یافت نشد")

        site = await self.db.get(Site, target.site_id)
        department_name = None
        if target.department_id is not None:
            department = await self.db.get(Department, target.department_id)
            department_name = department.name if department else None

        evaluation = Evaluation(
            assignment_id=assignment_id,
            status=EvaluationStatus.draft,
            evaluator_name_snapshot=f"{evaluator.first_name} {evaluator.last_name}",
            evaluator_personnel_code_snapshot=evaluator.personnel_code,
            target_name_snapshot=f"{target.first_name} {target.last_name}",
            target_personnel_code_snapshot=target.personnel_code,
            site_name_snapshot=site.name if site else "",
            department_name_snapshot=department_name,
            form_title_snapshot=form.title,
            period_title_snapshot=period.title,
        )
        self.db.add(evaluation)
        await self.db.flush()  # برای پرشدن evaluation.id بدون Expire شدن (برخلاف commit)
        evaluation_id = evaluation.id
        await self.db.commit()

        # پس از commit همه اشیای Session منقضی می‌شوند و دسترسی به روابطشان MissingGreenlet
        # می‌دهد؛ برای همین ارزیابی با selectinload صریح دوباره خوانده می‌شود
        result = await self.db.execute(
            select(Evaluation)
            .options(selectinload(Evaluation.answers), selectinload(Evaluation.assignment))
            .where(Evaluation.id == evaluation_id)
        )
        return result.scalar_one()

    async def save_answers(self, evaluation_id: int, evaluator_employee_id: int, answers: list[dict]) -> Evaluation:
        """
        ورودی: ارزیابی، ارزیاب و فهرست پاسخ‌ها (dict). پاسخ هر سوال را درج یا به‌روز می‌کند (با Snapshot متن/نوع سوال).
        فقط برای ارزیابی draft؛ عدد خارج از بازه [۰, weight] خطا دارد. خروجی: ارزیابی به‌روزشده.
        """
        evaluation = await self._get_owned_evaluation(evaluation_id, evaluator_employee_id)
        if evaluation.status != EvaluationStatus.draft:
            raise EvaluationProcessError("این ارزیابی قبلاً ثبت نهایی شده و دیگر قابل‌ویرایش نیست")

        # سوالات ارجاع‌شده و پاسخ‌های قبلی این ارزیابی یک‌جا (دو کوئری IN) خوانده می‌شوند
        # تا در حلقه برای هر پاسخ کوئری جداگانه زده نشود
        question_ids = {answer_data["question_id"] for answer_data in answers}
        questions_by_id: dict[int, EvaluationQuestion] = {}
        existing_by_question_id: dict[int, EvaluationAnswer] = {}
        if question_ids:
            questions_result = await self.db.execute(
                select(EvaluationQuestion).where(EvaluationQuestion.id.in_(question_ids))
            )
            questions_by_id = {q.id: q for q in questions_result.scalars().all()}
            existing_result = await self.db.execute(
                select(EvaluationAnswer).where(
                    EvaluationAnswer.evaluation_id == evaluation_id,
                    EvaluationAnswer.question_id.in_(question_ids),
                )
            )
            existing_by_question_id = {a.question_id: a for a in existing_result.scalars().all()}

        # درج/به‌روزرسانی پاسخ هر سوال
        for answer_data in answers:
            question = questions_by_id.get(answer_data["question_id"])
            if question is None:
                continue  # سوال حذف شده - نادیده گرفته می‌شود

            # در سوال «عدد»، عدد واردشده مستقیماً امتیاز سوال (از حداکثر weight) است،
            # پس باید در بازه [۰, weight] باشد
            if question.question_type.value == "number" and answer_data.get("number_value") is not None:
                number_value = answer_data["number_value"]
                weight = float(question.weight)
                if number_value < 0 or number_value > weight:
                    raise EvaluationProcessError(
                        f"پاسخ سوال «{question.text}» باید بین ۰ تا {weight:g} باشد (وزن این سوال {weight:g} است)"
                    )

            # پاسخ قبلی همین سوال (در صورت وجود) به‌روز می‌شود
            existing_answer = existing_by_question_id.get(question.id)

            fields = {
                "question_text_snapshot": question.text,
                "question_type_snapshot": question.question_type.value,
                "selected_option_ids": answer_data.get("selected_option_ids"),
                "text_value": answer_data.get("text_value"),
                "number_value": answer_data.get("number_value"),
                "date_value": answer_data.get("date_value"),
                "comment": answer_data.get("comment"),
            }
            if existing_answer is not None:
                for key, value in fields.items():
                    setattr(existing_answer, key, value)
            else:
                new_answer = EvaluationAnswer(evaluation_id=evaluation_id, question_id=question.id, **fields)
                self.db.add(new_answer)
                # اگر همان سوال در ورودی تکرار شده باشد، تکرار بعدی همین ردیف را به‌روز می‌کند (نه درج دوباره)
                existing_by_question_id[question.id] = new_answer

        await self.db.commit()
        # مجموعه‌ی answers از قبل روی همین نمونه بارگذاری شده بود؛ منقضی می‌شود تا پاسخ‌های تازه‌درج‌شده هم در خروجی بیایند
        self.db.expire(evaluation, ["answers"])
        return await self._get_owned_evaluation(evaluation_id, evaluator_employee_id)

    async def submit_evaluation(self, evaluation_id: int, evaluator_employee_id: int) -> Evaluation:
        """
        ثبت نهایی ارزیابی draft: سوالات الزامی را بررسی، امتیاز هر پاسخ و امتیاز کل وزن‌دار را محاسبه،
        انتساب را completed و وضعیت دوره‌ها را هم‌گام می‌کند و به پرسنل ارزیابی‌شده Push می‌فرستد.
        خروجی: ارزیابی ثبت‌شده؛ سوال الزامی بی‌پاسخ یا وضعیت نادرست: EvaluationProcessError.
        """
        evaluation = await self._get_owned_evaluation(evaluation_id, evaluator_employee_id)
        if evaluation.status != EvaluationStatus.draft:
            raise EvaluationProcessError("این ارزیابی قبلاً ثبت نهایی شده است")

        # فرم کامل (دسته‌بندی/سوال/گزینه) برای اعتبارسنجی و امتیازدهی
        form_result = await self.db.execute(
            select(EvaluationForm)
            .options(
                selectinload(EvaluationForm.categories)
                .selectinload(EvaluationCategory.questions)
                .selectinload(EvaluationQuestion.options)
            )
            .where(EvaluationForm.id == evaluation.assignment.form_id)
        )
        form = form_result.scalar_one()

        answers_by_question = {a.question_id: a for a in evaluation.answers}

        # بررسی سوالات الزامیِ فعال بدون پاسخ معنادار
        missing_required = []
        for category in form.categories:
            if not category.is_active:
                continue
            for question in category.questions:
                if (
                    question.is_active
                    and question.required
                    and not self._answer_has_content(question, answers_by_question.get(question.id))
                ):
                    missing_required.append(question.text)
        if missing_required:
            raise EvaluationProcessError(
                "پاسخ به سوالات اجباری زیر الزامی است: "
                + "، ".join(missing_required[:5])
                + ("..." if len(missing_required) > 5 else "")  # حداکثر ۵ سوال در پیام
            )

        # امتیاز هر سوال → میانگین وزن‌دار هر دسته‌بندی → میانگین وزن‌دار کل (فقط موارد فعال)
        category_scores = []
        for category in form.categories:
            if not category.is_active:
                continue
            question_scores = []
            for question in category.questions:
                if not question.is_active:
                    continue
                answer = answers_by_question.get(question.id)
                score = self._score_single_answer(question, answer)
                if answer is not None:
                    answer.scoring_basis = {"category_id": category.id, "category": category.title, "category_weight": float(category.weight),
                                            "question_weight": float(question.weight)}
                    answer.score = score  # ذخیره امتیاز سوال روی پاسخ
                question_scores.append({"weight": float(question.weight), "score": score})
            if question_scores:
                category_scores.append(
                    {"weight": float(category.weight), "score": calculate_weighted_average(question_scores)}
                )

        total_score = calculate_weighted_average(category_scores) if category_scores else 0.0

        # نهایی‌کردن ارزیابی و تکمیل انتساب
        evaluation.status = EvaluationStatus.submitted
        evaluation.total_score = total_score
        evaluation.submitted_at = datetime.now(timezone.utc)
        evaluation.assignment.status = EvaluationAssignmentStatus.completed

        await self._notify_target_of_submitted_evaluation(evaluation)
        await self.db.commit()

        # اگر این آخرین ارزیابی باقی‌مانده دوره بود، دوره خودکار بسته می‌شود؛ اجبار «تکمیل ارزیابی‌ها»
        # به وضعیت دوره وابسته است. نتیجه‌ی آن در پاسخ این درخواست لازم نیست، پس در پس‌زمینه با Session
        # جدا اجرا می‌شود تا پاسخ HTTP منتظر پیمایش همه‌ی دوره‌ها نماند. خطای آن فقط لاگ می‌شود.
        _schedule_period_status_sync()

        return await self._get_owned_evaluation(evaluation_id, evaluator_employee_id)

    async def send_pending_evaluation_reminders(self, days_before_deadline: int = 3) -> dict:
        """
        به ارزیاب‌هایی که ارزیابی انجام‌نشده دارند Push یادآوری می‌فرستد؛ فقط برای دوره‌های active و
        غیرفعال‌نشده (is_disabled=False) که تا days_before_deadline روز دیگر (و هنوز نگذشته) مهلتشان تمام می‌شود.
        هر ارزیاب یک اعلان (با تعداد موارد) می‌گیرد. خروجی: {"notified_evaluators", "pending_total"}.
        """
        now = datetime.now(timezone.utc)
        deadline_limit = now + timedelta(days=days_before_deadline)

        # تعداد انتساب‌های pending هر ارزیاب در دوره‌های واجد شرایط
        result = await self.db.execute(
            select(EvaluationAssignment.evaluator_employee_id, EvaluationAssignment.period_id, func.count(EvaluationAssignment.id))
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(
                EvaluationAssignment.status == EvaluationAssignmentStatus.pending,
                EvaluationPeriod.status == EvaluationPeriodStatus.active,
                EvaluationPeriod.is_disabled.is_(False),
                EvaluationPeriod.incomplete_closed.is_(False),
                EvaluationPeriod.end_date > now,
                EvaluationPeriod.end_date <= deadline_limit,
            )
            .group_by(EvaluationAssignment.evaluator_employee_id, EvaluationAssignment.period_id)
        )
        pending_by_evaluator, periods = {}, {}
        for eid, pid, count in result:
            pending_by_evaluator[eid] = pending_by_evaluator.get(eid, 0) + count
            periods.setdefault(eid, []).append(pid)
        if not pending_by_evaluator:
            return {"notified_evaluators": 0, "pending_total": 0}

        # حساب‌های کاربری ارزیاب‌ها و ارسال یک اعلان برای هر کدام (خطای هر ارسال فقط لاگ می‌شود)
        users_result = await self.db.execute(
            select(User.id, User.employee_id, User.last_login_at).where(User.employee_id.in_(pending_by_evaluator.keys()))
        )
        notified = 0
        reminder_text = await notification_templates.get_text(None, "evaluation.reminder")  # یک بار، نه برای هر نفر
        from zoneinfo import ZoneInfo
        day = now.astimezone(ZoneInfo("Asia/Tehran")).date().isoformat()
        accounts = users_result.all()
        # The portal creates accounts on first login. Preserve those reminders too.
        without_account = pending_by_evaluator.keys() - {eid for _, eid, _ in accounts}
        if without_account:
            await remember(self.db, business_event_key("evaluation", "first-login", day, "reminder"),
                           "reminder", [(None, eid) for eid in without_account],
                           periods_by_employee=periods)
            await self.db.commit()
        for user_id, employee_id, last_login in accounts:
            count = pending_by_evaluator.get(employee_id, 0)
            if count <= 0:
                continue
            try:
                key = business_event_key("evaluation", user_id, day, "reminder")
                if last_login is None:
                    await remember(self.db, key, "reminder", [(user_id, employee_id)], period_ids=periods[employee_id])
                await enqueue_event_push(self.db, {user_id}, "/my-performance?tab=personnel",
                    notification_templates.fill(reminder_text, count=count),
                    event_key=key,
                    lifetime=timedelta(hours=12))
                await self.db.commit()
                notified += 1
            except Exception:
                await self.db.rollback()
                logger.exception("ارسال یادآوری ارزیابی عملکرد برای کاربر %s با خطا مواجه شد", user_id)

        return {"notified_evaluators": notified, "pending_total": sum(pending_by_evaluator.values())}

    async def _notify_target_of_submitted_evaluation(self, evaluation) -> None:
        """Queue the result in the same transaction as this submission."""
        target = evaluation.assignment.target_employee_id
        accounts = (await self.db.execute(select(User.id, User.last_login_at).where(User.employee_id == target))).all()
        ids = {uid for uid, _ in accounts}
        key = business_event_key("evaluation", evaluation.id, int(evaluation.submitted_at.timestamp()*1000000), "result")
        await remember(self.db, key, "result", [(uid, target) for uid, login in (accounts or [(None, None)]) if login is None],
                       evaluation_id=evaluation.id, period_id=evaluation.assignment.period_id)
        await enqueue_event_push(self.db, ids, "/my-performance",
            await notification_templates.render(self.db, None, "evaluation.result"),
            event_key=key)

    def _answer_has_content(self, question: EvaluationQuestion, answer: EvaluationAnswer | None) -> bool:
        """
        True اگر پاسخ، بسته به نوع سوال، محتوای واقعی داشته باشد (گزینه انتخاب‌شده، عدد، تاریخ یا متن
        غیرخالی). وجود ردیف خالی کافی نیست، چون save_answers برای هر سوال حتی با مقدار خالی ردیف می‌سازد.
        هم در بررسی سوالات الزامی و هم در _score_single_answer استفاده می‌شود.
        """
        if answer is None:
            return False
        question_type = question.question_type.value
        if question_type in _OPTION_BASED_TYPES:
            return bool(answer.selected_option_ids)
        if question_type == "number":
            return answer.number_value is not None
        if question_type == "date":
            return answer.date_value is not None
        return bool(answer.text_value and answer.text_value.strip())  # متن: فقط غیرخالی پس از strip

    def _score_single_answer(self, question: EvaluationQuestion, answer: EvaluationAnswer | None) -> float:
        """
        امتیاز یک پاسخ را در مقیاس ۰ تا ۱۰۰ برمی‌گرداند:
        - گزینه‌ای: با calculate_option_based_question_score نسبت به بیشترین امتیاز گزینه‌ها
        - عدد: عدد واردشده امتیاز از weight است؛ مثلاً ۱۲ از weight=20 یعنی (۱۲/۲۰)×۱۰۰=۶۰
        - متن/تاریخ: ۱۰۰ اگر پاسخ محتوا داشته باشد (_answer_has_content)، وگرنه ۰
        """
        if question.question_type.value in _OPTION_BASED_TYPES:
            if answer is None or not answer.selected_option_ids:
                return 0.0
            option_scores = [float(o.score) for o in question.options if o.id in answer.selected_option_ids]
            max_option_score = max((float(o.score) for o in question.options), default=0.0)
            return calculate_option_based_question_score(option_scores, max_option_score)

        if question.question_type.value == "number":
            weight = float(question.weight)
            if answer is None or answer.number_value is None or weight <= 0:
                return 0.0
            # محدودسازی دفاعی به [۰, weight]؛ اعتبارسنجی اصلی در save_answers انجام می‌شود
            clamped_value = min(weight, max(0.0, float(answer.number_value)))
            return (clamped_value / weight) * 100

        return 100.0 if self._answer_has_content(question, answer) else 0.0

    # ---------- ویرایش یک‌بارمصرفِ ارزیابیِ ثبت‌نهایی‌شده ----------

    async def reopen_for_edit(self, evaluation_id: int, evaluator_employee_id: int) -> Evaluation:
        """
        ارزیابی ثبت‌شده را یک‌بار (تا وقتی دوره بسته/بایگانی نشده) به draft برمی‌گرداند و was_edited=True
        می‌کند؛ پاسخ‌های قبلی باقی می‌مانند و submit مجدد امتیاز را از نو محاسبه می‌کند.
        بار دوم، وضعیت غیر submitted یا دوره بسته: EvaluationProcessError.
        """
        evaluation = await self._get_owned_evaluation(evaluation_id, evaluator_employee_id)
        if evaluation.status != EvaluationStatus.submitted:
            raise EvaluationProcessError("فقط ارزیابی‌های ثبت‌نهایی‌شده قابل بازکردن مجدد هستند")
        if evaluation.was_edited:
            raise EvaluationProcessError("این ارزیابی قبلاً یک‌بار ویرایش شده - امکان ویرایش دوباره وجود ندارد")

        # بازگشایی فقط تا وقتی دوره بسته/بایگانی نشده
        period = await self.db.get(EvaluationPeriod, evaluation.assignment.period_id)
        if _edit_until(period, datetime.now(timezone.utc)) is None:
            raise EvaluationProcessError("مهلت این دوره ارزیابی به پایان رسیده - دیگر امکان ویرایش وجود ندارد")

        evaluation.status = EvaluationStatus.draft
        evaluation.was_edited = True
        await self.db.commit()
        return await self._get_owned_evaluation(evaluation_id, evaluator_employee_id)

    # ---------- میانگین یک‌سال اخیر (شمسی) ----------

    async def get_yearly_average(self, employee_id: int, jalali_year: int | None = None) -> dict:
        """
        میانگین و تعداد ارزیابی‌های ثبت‌شده پرسنل (به‌عنوان هدف) در یک سال شمسی (پیش‌فرض سال جاری)،
        بر اساس submitted_at و بدون دوره‌های غیرفعال. خروجی: {"jalali_year", "average_score", "count"}.
        """
        if jalali_year is None:
            jalali_year, _, _ = get_current_jalali_date()
        start_utc, end_utc = jalali_year_range_utc(jalali_year)  # بازه UTC ابتدا تا انتهای سال شمسی

        result = await self.db.execute(
            select(func.avg(Evaluation.total_score), func.count(Evaluation.id))
            .join(EvaluationAssignment, EvaluationAssignment.id == Evaluation.assignment_id)
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(
                EvaluationPeriod.is_disabled.is_(False),
                EvaluationAssignment.target_employee_id == employee_id,
                Evaluation.status == EvaluationStatus.submitted,
                Evaluation.submitted_at >= start_utc,
                Evaluation.submitted_at < end_utc,
            )
        )
        average, count = result.one()
        return {"jalali_year": jalali_year, "average_score": float(average) if average is not None else None, "count": count}

    # ---------- فهرست‌ها ----------

    async def get_shift_lead_evaluations(self, supervisor_employee_id: int) -> list[dict]:
        """
        فهرست ارزیابی‌های ثبت‌شده توسط سرشیفت‌های واحدهایی که این پرسنل سرپرست آن‌هاست (جدیدترین اول)،
        تا سرپرست بتواند آن‌ها را باز و ویرایش کند. اگر سرپرست نباشد یا سرشیفتی نباشد، لیست خالی.
        """
        supervised_department_result = await self.db.execute(
            select(EvaluationDepartmentSupervisor.department_id).where(
                EvaluationDepartmentSupervisor.employee_id == supervisor_employee_id
            )
        )
        supervised_department_ids = [row[0] for row in supervised_department_result.all()]
        if not supervised_department_ids:
            return []

        # سرشیفت‌های آن واحدها
        shift_lead_result = await self.db.execute(
            select(EvaluationShiftLead.id, EvaluationShiftLead.employee_id).where(
                EvaluationShiftLead.department_id.in_(supervised_department_ids)
            )
        )
        shift_lead_rows = shift_lead_result.all()
        shift_lead_employee_ids = [row[1] for row in shift_lead_rows]
        if not shift_lead_employee_ids:
            return []

        # ارزیابی‌های submitted این سرشیفت‌ها در دوره‌های غیرفعال‌نشده
        evaluations_result = await self.db.execute(
            select(Evaluation, EvaluationPeriod)
            .join(EvaluationAssignment, EvaluationAssignment.id == Evaluation.assignment_id)
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(
                EvaluationPeriod.is_disabled.is_(False),
                EvaluationAssignment.evaluator_employee_id.in_(shift_lead_employee_ids),
                select(EvaluationShiftLead.id).join(Employee,
                    Employee.department_id == EvaluationShiftLead.department_id).where(
                    Employee.id == EvaluationAssignment.target_employee_id,
                    EvaluationShiftLead.employee_id == EvaluationAssignment.evaluator_employee_id,
                    EvaluationShiftLead.department_id.in_(supervised_department_ids)
                ).correlate(EvaluationAssignment).exists(),
                Evaluation.status == EvaluationStatus.submitted,
            )
            .order_by(Evaluation.submitted_at.desc())
        )
        evaluations = evaluations_result.all()
        now = datetime.now(timezone.utc)

        return [
            {
                "evaluation_id": evaluation.id,
                "assignment_id": evaluation.assignment_id,
                "shift_lead_name": evaluation.evaluator_name_snapshot,
                "target_name": evaluation.target_name_snapshot,
                "period_title": evaluation.period_title_snapshot,
                "form_title": evaluation.form_title_snapshot,
                "total_score": evaluation.total_score,
                "was_edited": evaluation.was_edited,
                "edit_until": None if evaluation.was_edited else _edit_until(period, now),
                "submitted_at": evaluation.submitted_at,
            }
            for evaluation, period in evaluations
        ]

    async def get_evaluation_tabs(self, employee_id: int) -> dict:
        """فقط تعداد انتساب‌ها و وجود ارزیابی سرشیفت را برای برچسب تب‌ها بخوان."""
        shift_leads = (
            select(EvaluationShiftLead.employee_id)
            .join(EvaluationDepartmentSupervisor,
                  EvaluationDepartmentSupervisor.department_id == EvaluationShiftLead.department_id)
            .where(EvaluationDepartmentSupervisor.employee_id == employee_id)
        )
        has_shift_leads = (
            select(Evaluation.id)
            .join(EvaluationAssignment, EvaluationAssignment.id == Evaluation.assignment_id)
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(EvaluationAssignment.evaluator_employee_id.in_(shift_leads),
                   EvaluationPeriod.is_disabled.is_(False), Evaluation.status == EvaluationStatus.submitted)
            .correlate(None).exists()
        )
        row = (await self.db.execute(
            select(func.count(EvaluationAssignment.id),
                   func.count(EvaluationAssignment.id).filter(
                       Evaluation.status.is_distinct_from(EvaluationStatus.submitted)),
                   has_shift_leads)
            .select_from(EvaluationAssignment)
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .outerjoin(Evaluation, Evaluation.assignment_id == EvaluationAssignment.id)
            .where(EvaluationAssignment.evaluator_employee_id == employee_id,
                   EvaluationPeriod.is_disabled.is_(False),
                   _released_period(),
                   or_(EvaluationPeriod.incomplete_closed.is_(False),
                       EvaluationAssignment.status == EvaluationAssignmentStatus.completed))
        )).one()
        return {"personnel_count": row[0], "pending_count": row[1], "has_shift_leads": row[2]}

    async def get_my_evaluations(self, evaluator_employee_id: int) -> list[dict]:
        """ارزیابی‌هایی که این پرسنل باید انجام دهد (انتساب‌های او، بدون دوره‌های غیرفعال‌شده) با وضعیت هرکدام؛ لیست dict."""
        assignments_result = await self.db.execute(
            select(EvaluationAssignment)
            .options(
                selectinload(EvaluationAssignment.target_employee),
                selectinload(EvaluationAssignment.period),
                selectinload(EvaluationAssignment.form),
            )
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(
                EvaluationAssignment.evaluator_employee_id == evaluator_employee_id,
                EvaluationPeriod.is_disabled.is_(False),
                _released_period(),
                # انجام‌نشده‌های دوره‌ی «بسته‌شده» دیده نمی‌شوند؛ ثبت‌شده‌ها (فقط مشاهده) می‌مانند
                or_(
                    EvaluationPeriod.incomplete_closed.is_(False),
                    EvaluationAssignment.status == EvaluationAssignmentStatus.completed,
                ),
            )
        )
        assignments = assignments_result.scalars().all()

        # وضعیت Evaluationهای شروع‌شده، به تفکیک انتساب
        evaluations_result = await self.db.execute(
            select(
                Evaluation.assignment_id, Evaluation.id, Evaluation.status, Evaluation.was_edited, Evaluation.total_score
            ).where(Evaluation.assignment_id.in_([a.id for a in assignments]))
        )
        evaluation_by_assignment = {
            row[0]: {"evaluation_id": row[1], "status": row[2].value, "was_edited": row[3], "total_score": row[4]}
            for row in evaluations_result.all()
        }

        now = datetime.now(timezone.utc)
        # بدون Evaluation یعنی not_started
        items = []
        for assignment in assignments:
            evaluation_info = evaluation_by_assignment.get(assignment.id)
            items.append(
                {
                    "assignment_id": assignment.id,
                    "target": assignment.target_employee,
                    "period_id": assignment.period_id,
                    "form_id": assignment.form_id,
                    "period_title": assignment.period.title,
                    "form_title": assignment.form.title,
                    "evaluation_id": evaluation_info["evaluation_id"] if evaluation_info else None,
                    "status": evaluation_info["status"] if evaluation_info else "not_started",
                    "edit_until": (
                        _edit_until(assignment.period, now)
                        if evaluation_info and evaluation_info["status"] == EvaluationStatus.submitted.value
                        and not evaluation_info["was_edited"] else None
                    ),
                    "was_edited": evaluation_info["was_edited"] if evaluation_info else False,
                    "total_score": evaluation_info["total_score"] if evaluation_info else None,
                }
            )
        return items

    async def get_my_results(self, target_employee_id: int) -> list[Evaluation]:
        """نتایج خود پرسنل: ارزیابی‌های ثبت‌شده‌ای که هدفشان بوده (بدون دوره‌های غیرفعال)، جدیدترین اول."""
        result = await self.db.execute(
            select(Evaluation)
            .join(EvaluationAssignment, EvaluationAssignment.id == Evaluation.assignment_id)
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(
                EvaluationAssignment.target_employee_id == target_employee_id,
                Evaluation.status == EvaluationStatus.submitted,
                EvaluationPeriod.is_disabled.is_(False),
            )
            .order_by(Evaluation.submitted_at.desc())
        )
        return list(result.scalars().all())

    async def get_my_not_evaluated(self, target_employee_id: int) -> list[dict]:
        """
        دوره‌های «بسته‌شده» (incomplete_closed) که این پرسنل در آن انتساب داشته ولی هیچ ارزیابی ثبت‌شده‌ای ندارد
        (پیش‌نویس = انجام‌نشده). خروجی: [{"period_id", "period_title", "evaluator_names", "message"}].
        """
        rows = (await self.db.execute(
            select(EvaluationPeriod.id, EvaluationPeriod.title, EvaluationAssignment.status,
                   Employee.first_name, Employee.last_name)
            .join(EvaluationAssignment, EvaluationAssignment.period_id == EvaluationPeriod.id)
            .join(Employee, Employee.id == EvaluationAssignment.evaluator_employee_id)
            .where(
                EvaluationAssignment.target_employee_id == target_employee_id,
                EvaluationPeriod.incomplete_closed.is_(True),
                EvaluationPeriod.is_disabled.is_(False),
            )
            .order_by(EvaluationPeriod.id.desc())
        )).all()
        periods: dict[int, dict] = {}
        for pid, title, status, first, last in rows:
            p = periods.setdefault(pid, {"period_id": pid, "period_title": title, "done": False, "names": []})
            if status == EvaluationAssignmentStatus.completed:
                p["done"] = True
            else:
                name = f"{first} {last}".strip()
                if name and name not in p["names"]:
                    p["names"].append(name)
        out = []
        for p in periods.values():
            if p["done"]:
                continue
            names = " و ".join(p["names"]) or "مدیر/سرپرست شما"
            out.append({
                "period_id": p["period_id"],
                "period_title": p["period_title"],
                "evaluator_names": p["names"],
                "message": NOT_EVALUATED_MESSAGE.format(period=p["period_title"], evaluator=names),
            })
        return out

    async def get_my_result_answers(self, evaluation_id: int, target_employee_id: int) -> list[EvaluationAnswer]:
        """
        پاسخ‌ها و امتیاز سوال‌به‌سوال یک ارزیابی برای خود پرسنل (غنی‌شده با گزینه‌ها)؛ فقط اگر ارزیابی
        ثبت‌شده باشد و او هدفش بوده، وگرنه EvaluationProcessError. comment در schema خروجی (MyAnswerOut) حذف می‌شود.
        """
        result = await self.db.execute(
            select(Evaluation)
            .join(EvaluationAssignment, EvaluationAssignment.id == Evaluation.assignment_id)
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(
                Evaluation.id == evaluation_id,
                EvaluationAssignment.target_employee_id == target_employee_id,
                Evaluation.status == EvaluationStatus.submitted,
                EvaluationPeriod.is_disabled.is_(False),
            )
        )
        if result.scalar_one_or_none() is None:
            raise EvaluationProcessError("نتیجه ارزیابی موردنظر یافت نشد")

        # پاسخ‌های ارزیابی به ترتیب ثبت
        answers = await self.db.execute(
            select(EvaluationAnswer)
            .where(EvaluationAnswer.evaluation_id == evaluation_id)
            .order_by(EvaluationAnswer.id)
        )
        return await self._enrich_answers_with_options(list(answers.scalars().all()))

    async def _enrich_answers_with_options(self, answers: list) -> list[dict]:
        """
        ورودی: فهرست EvaluationAnswer. هر پاسخ را به dict تبدیل و برچسب گزینه‌های انتخاب‌شده و فهرست کامل
        گزینه‌های ممکن (با امتیاز و is_selected) را اضافه می‌کند. برچسب گزینه‌ها Snapshot نمی‌شود و با حذف
        سوال (question_id=NULL) این دو فهرست خالی برمی‌گردند.
        """
        # گزینه‌های همه سوالات مرتبط در یک کوئری، گروه‌بندی‌شده بر اساس question_id
        question_ids = {a.question_id for a in answers if a.question_id is not None}
        options_by_question: dict[int, list] = {}
        if question_ids:
            options_result = await self.db.execute(
                select(EvaluationQuestionOption)
                .where(EvaluationQuestionOption.question_id.in_(question_ids))
                .order_by(EvaluationQuestionOption.sort_order)
            )
            for option in options_result.scalars().all():
                options_by_question.setdefault(option.question_id, []).append(option)

        legacy_ids = {a.question_id for a in answers if not (a.scoring_basis or {}).get("category_id") and a.score is not None and a.question_id}
        form_basis = {}
        if legacy_ids:
            rows = await self.db.execute(
                select(EvaluationQuestion.id, EvaluationCategory.id, EvaluationCategory.title, EvaluationCategory.weight, EvaluationQuestion.weight)
                .join(EvaluationCategory, EvaluationCategory.id == EvaluationQuestion.category_id)
                .where(EvaluationQuestion.id.in_(legacy_ids))
            )
            for qid, category_id, title, category_weight, question_weight in rows:
                form_basis[qid] = {"category_id": category_id, "category": title, "category_weight": float(category_weight),
                                   "question_weight": float(question_weight)}

        # ساخت dict خروجی هر پاسخ
        enriched = []
        for answer in answers:
            options = options_by_question.get(answer.question_id, [])
            selected_ids = set(answer.selected_option_ids or [])
            basis = answer.scoring_basis or form_basis.get(answer.question_id)
            if basis and "category_id" not in basis:
                linked = form_basis.get(answer.question_id)
                if linked and linked["category"] == basis["category"] and linked["category_weight"] == basis["category_weight"]:
                    basis = {**basis, "category_id": linked["category_id"]}
            calculation = None
            if basis and answer.score is not None:
                points = calculate_weighted_average([{"weight": basis["question_weight"], "score": answer.score}])
                calculation = {
                    **basis, "category_points": points, "from_form": answer.scoring_basis is None,
                    "total_points": calculate_weighted_average([{"weight": basis["category_weight"], "score": points}]),
                }
            enriched.append(
                {
                    "id": answer.id,
                    "calculation": calculation,
                    "question_id": answer.question_id,
                    "question_text_snapshot": answer.question_text_snapshot,
                    "question_type_snapshot": answer.question_type_snapshot,
                    "selected_option_ids": answer.selected_option_ids,
                    "selected_option_labels": [o.label for o in options if o.id in selected_ids],
                    "available_options": [
                        {
                            "id": o.id,
                            "label": o.label,
                            "score": float(o.score),
                            "is_selected": o.id in selected_ids,
                        }
                        for o in options
                    ],
                    "text_value": answer.text_value,
                    "number_value": answer.number_value,
                    "date_value": answer.date_value,
                    "score": answer.score,
                    "comment": answer.comment,
                }
            )
        return enriched

    async def get_evaluation_answers_for_report(self, evaluation_id: int) -> list[EvaluationAnswer]:
        """پاسخ‌های غنی‌شده یک ارزیابی برای گزارش مدیریتی، بدون بررسی مالکیت (کنترل دسترسی بر عهده فراخواننده است)."""
        answers = await self.db.execute(
            select(EvaluationAnswer)
            .where(EvaluationAnswer.evaluation_id == evaluation_id)
            .order_by(EvaluationAnswer.id)
        )
        return await self._enrich_answers_with_options(list(answers.scalars().all()))

    async def get_dashboard_summary(self, employee_id: int) -> dict:
        """
        خلاصه کارت داشبورد در یک درخواست: میانگین و آخرین امتیاز نتایج خود پرسنل، تعداد نتایج، و
        تعداد ارزیابی‌های pending که خودش باید انجام دهد. خروجی: dict مطابق DashboardSummaryOut.
        """
        results = await self.get_my_results(employee_id)
        average_score = sum(r.total_score for r in results) / len(results) if results else None
        latest_score = results[0].total_score if results else None  # نتایج به ترتیب نزولی زمان‌اند

        # انتساب‌های pending که این پرسنل ارزیابِ آن‌هاست (در دوره‌های غیرفعال‌نشده)
        pending_result = await self.db.execute(
            select(EvaluationAssignment.id)
            .join(EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id)
            .where(
                EvaluationAssignment.evaluator_employee_id == employee_id,
                EvaluationAssignment.status == EvaluationAssignmentStatus.pending,
                EvaluationPeriod.is_disabled.is_(False),
                EvaluationPeriod.incomplete_closed.is_(False),
                _released_period(),
            )
        )
        pending_count = len(pending_result.all())

        return {
            "average_score": average_score,
            "latest_score": latest_score,
            "results_count": len(results),
            "pending_to_evaluate_count": pending_count,
        }
