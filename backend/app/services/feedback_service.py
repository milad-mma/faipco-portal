"""
سرویس «انتقادات و پیشنهادات» - منطق محرمانگی/ناشناس‌بودن اینجا پیاده‌سازی
می‌شود (نه در Endpoint یا Frontend):

    Anonymous sender identity is independent of the viewer's role.
    Only an enabled disclosure policy and a flagged conversation allow it.

تشخیص الفاظ نامناسب کاملاً در Backend انجام می‌شود (app.core.profanity_filter)
- غیرقابل‌دورزدن با تغییر Frontend، چون Frontend فقط متن خام را می‌فرستد
و این سرویس، مستقل از هرچه Frontend فرستاده، خودش تشخیص می‌دهد.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, case, desc, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import notification_templates
from app.core.profanity_filter import PhraseHighlights, contains_prohibited_phrase
from app.core.site_access import get_sites_with_permission
from app.models.employee import Employee
from app.models.feedback import FeedbackCategory, FeedbackMessage, FeedbackReply, FeedbackStatus, ProhibitedPhrase
from app.models.system_setting import SystemSetting
from app.models.site import Site
from app.core.permission_grants import grants_subquery
from app.models.user import User
from app.services.push_dispatch import business_event_key, enqueue_event_push
from app.schemas.feedback import FeedbackMessageOut, FeedbackReplyOut, FeedbackThreadOut, MyFeedbackItemOut, MyFeedbackReplyOut

FEEDBACK_RATE_LIMIT_SECONDS = 60  # حداقل فاصله بین دو پیام از یک فرستنده (ثانیه)


logger = logging.getLogger(__name__)



PROFANITY_REVEAL_KEY = "feedback_profanity_reveal_enabled"  # system_settings؛ نبودِ ردیف = روشن

class FeedbackAccessDenied(Exception):
    """کاربر مجوز مشاهده انتقادات و پیشنهادات را ندارد."""
    pass


class FeedbackRateLimitExceeded(Exception):
    """فرستنده در بازه محدودیت نرخ، پیام دیگری فرستاده است."""
    pass


class FeedbackNotFound(Exception):
    """پیام وجود ندارد، حذف شده یا در محدوده‌ی دید کاربر نیست."""
    pass


class FeedbackClosed(Exception):
    """گفتگوی پیام بسته شده و فرستنده نمی‌تواند پاسخ بدهد."""
    pass


class FeedbackService:
    """ثبت، فهرست (با اعمال محرمانگی)، حذف نرم بازخوردها و مدیریت عبارات نامناسب."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self._highlights = None

    async def _matcher(self):
        if self._highlights is None:
            self._highlights = PhraseHighlights(await self._get_prohibited_phrases())
        return self._highlights

    async def mark_items(self, messages, items):
        for msg, item in zip(messages, items, strict=True):
            if msg.contains_profanity:
                (await self._matcher()).mark_message(item)
        return items

    async def is_profanity_reveal_enabled(self) -> bool:
        """
        آشکار شدن هویت فرستنده‌ی پیام ناشناس در صورت الفاظ نامناسب (پیش‌فرض روشن = رفتار قبلی).
        خاموش: هیچ پیام ناشناسی (قدیم یا جدید) به‌خاطر الفاظ نامناسب آشکار نمی‌شود، برچسب «حاوی الفاظ نامناسب»
        نمایش داده نمی‌شود و متن شرایط ارسال ناشناس کوتاه می‌شود. ستون contains_profanity همچنان ثبت می‌شود.
        """
        row = await self.db.get(SystemSetting, PROFANITY_REVEAL_KEY)
        return row is None or row.value != "false"

    async def set_profanity_reveal_enabled(self, enabled: bool) -> bool:
        row = await self.db.get(SystemSetting, PROFANITY_REVEAL_KEY)
        value = "true" if enabled else "false"
        if row is None:
            self.db.add(SystemSetting(key=PROFANITY_REVEAL_KEY, value=value))
        else:
            row.value = value
        await self.db.commit()
        return enabled

    async def _get_prohibited_phrases(self) -> list[str]:
        """متن همه عبارات نامناسب ثبت‌شده را برمی‌گرداند."""
        result = await self.db.execute(select(ProhibitedPhrase.phrase))
        return [p for (p,) in result.all()]

    async def _check_rate_limit(self, sender_id: int) -> None:
        """اگر فرستنده در FEEDBACK_RATE_LIMIT_SECONDS اخیر پیامی داده باشد، FeedbackRateLimitExceeded می‌دهد."""
        window_start = datetime.now(timezone.utc) - timedelta(seconds=FEEDBACK_RATE_LIMIT_SECONDS)
        result = await self.db.execute(
            select(FeedbackMessage.id)
            .where(FeedbackMessage.sender_id == sender_id, FeedbackMessage.created_at >= window_start)
            .limit(1)
        )
        if result.first() is not None:
            raise FeedbackRateLimitExceeded(
                "برای جلوگیری از ارسال مکرر، حداکثر هر یک دقیقه یک پیام می‌توانید بفرستید — لطفاً کمی صبر کنید."
            )

    async def submit_feedback(
        self, sender: User, category: FeedbackCategory, title: str, message: str, is_anonymous: bool
    ) -> FeedbackMessage:
        """
        پیام جدید را پس از بررسی محدودیت نرخ و تشخیص الفاظ نامناسب ذخیره می‌کند،
        به بازبین‌ها اعلان می‌دهد و رکورد ذخیره‌شده را برمی‌گرداند.
        """
        await self._check_rate_limit(sender.id)

        prohibited_phrases = await self._get_prohibited_phrases()
        # هم عنوان هم متن پیام بررسی می‌شوند - چون عنوان هم بخشی از محتوای
        # قابل‌مشاهده پیام است، نه فقط یک برچسب داخلی.
        contains_profanity = contains_prohibited_phrase(f"{title} {message}", prohibited_phrases)

        # Keep the Employee in this session for the notification site lookup as well.
        employee = await self.db.get(Employee, sender.employee_id) if sender.employee_id is not None else None
        feedback = FeedbackMessage(
            sender_id=sender.id,
            sender_personnel_code=(
                employee.personnel_code if employee and not employee.is_manually_created else None
            ),
            category=category,
            title=title.strip(),
            message=message.strip(),
            is_anonymous_requested=is_anonymous,
            contains_profanity=contains_profanity,
        )
        self.db.add(feedback)
        await self.db.flush()
        await self._notify_reviewers_of_new_feedback(sender, feedback.id, feedback.id)
        await self.db.commit()
        await self.db.refresh(feedback)

        return feedback

    async def _notify_reviewers_of_new_feedback(self, sender: User, feedback_id: int, event_id: int, *, follow_up: bool = False, exclude=None) -> None:
        """
        به دارندگان مجوز feedback.view / feedback.view_all / feedback.reply (به‌جز خودِ فرستنده) اعلان Push می‌فرستد؛
        فقط کسانی که این مجوز را سراسری یا برای سایت فرستنده دارند.
        follow_up=True: پاسخ تازه‌ی فرستنده در یک گفتگو (متن متفاوت).
        متن اعلان هیچ اشاره‌ای به فرستنده، عنوان یا محتوا ندارد (حفظ محرمانگی روی صفحه قفل گوشی).
        خطاها فقط لاگ می‌شوند.
        """
        # کاربرانی که (از نقش یا مجوز مستقیم) مجوز مشاهده/پاسخ بازخورد دارند
        g = grants_subquery()
        stmt = (
            select(User.id)
            .join(g, g.c.user_id == User.id)
            .where(g.c.code.in_(["feedback.view", "feedback.view_all", "feedback.reply"]))
            .distinct()
        )
        # سایت فرستنده: بازبین‌های سایتیِ سایت‌های دیگر اعلان نمی‌گیرند
        sender_site_id = await self._sender_site_id(sender)
        site_condition = g.c.site_id.is_(None)
        if sender_site_id is not None:
            site_condition = site_condition | (g.c.site_id == sender_site_id)
        stmt = stmt.where(site_condition)
        result = await self.db.execute(stmt)
        user_ids = {row[0] for row in result.all()} - {sender.id, exclude}  # حذف خودِ فرستنده
        key = "feedback.follow_up" if follow_up else "feedback.new_message"
        url = f"/feedback-report?id={feedback_id}"
        if follow_up:
            url += f"&reply={event_id}"
        await enqueue_event_push(self.db, user_ids, url,
            await notification_templates.render(self.db, None, key),
            event_key=business_event_key("feedback", feedback_id, event_id, key.split(".")[1]))

    async def _sender_site_id(self, sender: User) -> int | None:
        """سایت پرسنلِ متصل به کاربر فرستنده (None اگر پرسنل ندارد)."""
        if sender.employee_id is None:
            return None
        employee = await self.db.get(Employee, sender.employee_id)
        return employee.site_id if employee else None

    async def _notify_sender_of_reply(self, feedback: FeedbackMessage, reply_id: int) -> None:
        """
        اعلان Push به فرستنده‌ی پیام وقتی بازبین پاسخ می‌دهد. متن عمومی است (بدون عنوان/متن) تا روی صفحه‌ی قفل
        چیزی از محتوا دیده نشود؛ لینک به تب «پیام‌های من». خطاها فقط لاگ می‌شوند.
        """
        url = f"/feedback?tab=mine&id={feedback.id}&reply={reply_id}"
        await enqueue_event_push(self.db, {feedback.sender_id}, url,
            await notification_templates.render(self.db, None, "feedback.reply"),
            event_key=business_event_key("feedback", feedback.id, reply_id, "reply"))

    async def _get_accessible_scope(self, current_user: User) -> tuple[set[int] | None, bool]:
        """
        برمی‌گرداند: (site_ids قابل‌دسترسی یا None برای سراسری/نامحدود، آیا اصلاً دسترسی دارد).
        هر دو مجوز feedback.view و feedback.view_all چک می‌شوند و ترکیب می‌شوند -
        اگر هرکدام به‌صورت سراسری اختصاص یافته باشد، دسترسی نامحدود است.
        """
        # superuser دسترسی سراسری دارد
        if current_user.is_superuser:
            return None, True

        # None از get_sites_with_permission یعنی مجوز به‌صورت سراسری اختصاص یافته
        view_all_sites = await get_sites_with_permission(self.db, current_user, "feedback.view_all")
        if view_all_sites is None:
            return None, True

        view_sites = await get_sites_with_permission(self.db, current_user, "feedback.view")
        if view_sites is None:
            return None, True

        # دارنده‌ی feedback.reply باید پیام‌های همان سایت‌ها را هم ببیند تا بتواند پاسخ دهد
        reply_sites = await get_sites_with_permission(self.db, current_user, "feedback.reply")
        if reply_sites is None:
            return None, True

        combined = view_all_sites | view_sites | reply_sites
        return combined, bool(combined)

    async def get_feedback_list(
        self, current_user: User, *, sender_id=None, site_id=None, category=None,
        is_anonymous=None, status=None, date_from=None, date_to=None, page=1,
        page_size=25, personal=False, queue=None, q="", until=None, options=False,
    ) -> dict:
        """Shared paging and search. Ownership and reviewer visibility are separate."""
        from app.models.feedback import feedback_queue

        msg = FeedbackMessage
        conditions = [msg.is_deleted.is_(False)]
        choices = None
        if personal:
            conditions.append(msg.sender_id == current_user.id)
            source = select(msg)
        else:
            sites, allowed = await self._get_accessible_scope(current_user)
            if not allowed:
                raise FeedbackAccessDenied("اجازه مشاهده انتقادات و پیشنهادات را ندارید")
            if sites is not None:
                conditions.append(Employee.site_id.in_(sites))
            source = (
                select(msg, User, Employee, Site.id, Site.name)
                .join(User, User.id == msg.sender_id)
                .outerjoin(Employee, Employee.id == User.employee_id)
                .outerjoin(Site, Site.id == Employee.site_id)
            )
            profanity_reveal = await self.is_profanity_reveal_enabled()
            visible = or_(
                msg.is_anonymous_requested.is_(False),
                msg.contains_profanity.is_(True) if profanity_reveal else false(),
            )
            if options:
                # Match the existing UI: masked identities never appear in the sender selector.
                names = source.with_only_columns(
                    User.id, User.username, Employee.first_name, Employee.last_name,
                    Site.id, Site.name, maintain_column_froms=True,
                ).where(*conditions, visible).distinct()
                senders, locations = {}, {}
                for uid, username, first, last, sid, name in (await self.db.execute(names)).all():
                    senders[uid] = f"{first} {last}" if first and last else username
                    if sid is not None:
                        locations[sid] = name
                choices = dict(senders=senders, sites=locations)
            if sender_id is not None or site_id is not None:
                conditions.append(visible)
            if sender_id is not None:
                conditions.append(msg.sender_id == sender_id)
            if site_id is not None:
                conditions.append(Employee.site_id == site_id)

        if q and q.strip():
            term = q.strip().translate(str.maketrans("يك", "یک"))
            def matches(field):
                return func.replace(func.replace(field, "ي", "ی"), "ك", "ک").icontains(term, autoescape=True)
            conditions.append(or_(matches(msg.title), matches(msg.message)))
        if category is not None:
            conditions.append(msg.category == category)
        if is_anonymous is not None:
            conditions.append(msg.is_anonymous_requested == is_anonymous)
        if status is not None:
            conditions.append(msg.status == status.value)
        if date_from is not None:
            conditions.append(msg.created_at >= date_from)
        if date_to is not None:
            conditions.append(msg.created_at <= date_to)
        if until is not None:
            conditions.append(msg.created_at < until)

        bucket = feedback_queue()
        if not personal:
            bucket = case((and_(msg.referral_user_id.is_not(None), msg.status.in_(("new", "in_review"))),
                           "referred"), else_=bucket)
        grouped = source.with_only_columns(bucket.label("bucket"), maintain_column_froms=True).where(*conditions).subquery()
        counts = dict((await self.db.execute(
            select(grouped.c.bucket, func.count()).group_by(grouped.c.bucket)
        )).all())
        total = counts.get(queue, 0) if queue else sum(counts.values())
        if queue:
            conditions.append(bucket == queue)
        latest = select(func.max(FeedbackReply.created_at)).where(
            FeedbackReply.feedback_id == msg.id
        ).correlate(msg).scalar_subquery()
        activity = func.coalesce(latest, msg.created_at)
        ordering = [activity.desc(), msg.id.desc()]
        if not personal and not queue:
            ordering.insert(0, case((bucket == "waiting", 0), else_=1))
        size = min(max(1, page_size), 200)
        page = max(1, page)
        rows = (await self.db.execute(source.where(*conditions).order_by(*ordering)
                                      .offset((page-1)*size).limit(size))).all()
        ids = [row[0].id for row in rows]
        stats = await self._reply_stats(ids)
        if personal:
            last = await self._last_reviewer_reply_at(ids)
            items = [self._my_item_out(r, stats.get(r.id), last.get(r.id)) for r, in rows]
        else:
            reply_sites = await self._reply_scope(current_user)
            items = [self._message_out(
                feedback, sender, employee, sid, name, viewer=current_user,
                profanity_reveal=profanity_reveal, reply_sites=reply_sites, stats=stats.get(feedback.id),
            ) for feedback, sender, employee, sid, name in rows]
            await self.mark_items((r[0] for r in rows), items)
        return dict(items=items, total=total, page=page, page_size=size, counts=counts, options=choices)

    # ---------- گفتگو (پاسخ بازبین / پیگیری فرستنده) ----------

    @staticmethod
    def _reveal_sender(feedback: FeedbackMessage, viewer: User, profanity_reveal: bool) -> bool:
        """Disclosure applies equally to reviewers and superusers."""
        flagged = profanity_reveal and feedback.contains_profanity
        return feedback.is_anonymous_requested is False or flagged

    @staticmethod
    def _display_name(user: User | None, employee: Employee | None) -> str:
        if employee is not None:
            return f"{employee.first_name} {employee.last_name}"
        return (user.username if user else None) or "—"

    async def _reply_scope(self, user: User) -> set[int] | None:
        """سایت‌هایی که کاربر برایشان feedback.reply دارد (None = همه؛ مجموعه‌ی خالی = هیچ)."""
        return await get_sites_with_permission(self.db, user, "feedback.reply")

    @staticmethod
    def _can_reply_to(reply_sites: set[int] | None, sender_site_id: int | None) -> bool:
        """بازبین با مجوز سراسری همه را، و با مجوز سایتی فقط پیام پرسنل همان سایت‌ها را می‌تواند پاسخ دهد."""
        if reply_sites is None:
            return True
        return sender_site_id is not None and sender_site_id in reply_sites

    async def _reply_stats(self, feedback_ids: list[int]) -> dict[int, tuple[int, datetime | None, bool]]:
        """برای هر پیام: (تعداد پاسخ، زمان آخرین پاسخ، آیا آخرین پاسخ از فرستنده است)."""
        if not feedback_ids:
            return {}
        result = await self.db.execute(
            select(FeedbackReply.feedback_id, FeedbackReply.created_at, FeedbackReply.is_from_sender)
            .where(FeedbackReply.feedback_id.in_(feedback_ids))
            .order_by(FeedbackReply.feedback_id, FeedbackReply.created_at, FeedbackReply.id)
        )
        stats: dict[int, tuple[int, datetime | None, bool]] = {}
        for fid, created_at, from_sender in result.all():
            count, _, _ = stats.get(fid, (0, None, False))
            stats[fid] = (count + 1, created_at, from_sender)
        return stats

    def _message_out(
        self,
        feedback: FeedbackMessage,
        sender: User,
        employee: Employee | None,
        site_id_val: int | None,
        site_name: str | None,
        *,
        viewer: User,
        profanity_reveal: bool,
        reply_sites: set[int] | None,
        stats: tuple[int, datetime | None, bool] | None,
    ) -> FeedbackMessageOut:
        """ساخت خروجی یک پیام برای بازبین با اعمال قواعد محرمانگی و اطلاعات گفتگو."""
        reveal = self._reveal_sender(feedback, viewer, profanity_reveal)
        count, last_at, last_from_sender = stats or (0, None, False)
        status = FeedbackStatus(feedback.status)
        return FeedbackMessageOut(
            id=feedback.id,
            category=feedback.category,
            title=feedback.title,
            message=feedback.message,
            is_anonymous_requested=feedback.is_anonymous_requested,
            contains_profanity=profanity_reveal and feedback.contains_profanity,
            created_at=feedback.created_at,
            sender_id=sender.id if reveal else None,
            sender_name=self._display_name(sender, employee) if reveal else None,
            site_id=site_id_val if reveal else None,
            site_name=site_name if reveal else None,
            status=status,
            reply_count=count,
            last_reply_at=last_at,
            awaiting_reviewer=status == FeedbackStatus.new or (status == FeedbackStatus.answered and last_from_sender),
            referral_name=feedback.referral_log[-1]["recipient"] if feedback.referral_user_id else None,
            referred_at=feedback.referral_log[-1]["at"] if feedback.referral_user_id else None,
            can_reply=self._can_reply_to(reply_sites, employee.site_id if employee else None),
        )

    async def _load_for_reviewer(self, current_user: User, feedback_id: int, *, lock=False):
        if lock:
            await self.db.scalar(select(FeedbackMessage.id).where(
                FeedbackMessage.id == feedback_id).with_for_update())
        """پیام + فرستنده + پرسنل + سایت، فقط اگر در محدوده‌ی دید بازبین باشد؛ وگرنه FeedbackNotFound/FeedbackAccessDenied."""
        accessible_site_ids, has_access = await self._get_accessible_scope(current_user)
        if not has_access:
            raise FeedbackAccessDenied("اجازه مشاهده انتقادات و پیشنهادات را ندارید")
        result = await self.db.execute(
            select(FeedbackMessage, User, Employee, Site.id, Site.name)
            .join(User, User.id == FeedbackMessage.sender_id)
            .outerjoin(Employee, Employee.id == User.employee_id)
            .outerjoin(Site, Site.id == Employee.site_id)
            .where(FeedbackMessage.id == feedback_id, FeedbackMessage.is_deleted.is_(False))
        )
        row = result.first()
        if row is None:
            raise FeedbackNotFound("پیام یافت نشد")
        feedback, sender, employee, site_id_val, site_name = row
        if accessible_site_ids is not None and (employee is None or employee.site_id not in accessible_site_ids):
            raise FeedbackNotFound("پیام یافت نشد")
        return feedback, sender, employee, site_id_val, site_name

    async def _replies_out(self, feedback: FeedbackMessage, viewer: User, reveal_sender: bool, *, review: bool = False) -> list[MyFeedbackReplyOut]:
        """پاسخ‌های یک پیام به ترتیب زمان؛ نام نویسنده‌ی پاسخ فرستنده فقط با reveal_sender."""
        result = await self.db.execute(
            select(FeedbackReply, User, Employee)
            .outerjoin(User, User.id == FeedbackReply.author_user_id)
            .outerjoin(Employee, Employee.id == User.employee_id)
            .where(FeedbackReply.feedback_id == feedback.id)
            .order_by(FeedbackReply.created_at, FeedbackReply.id)
        )
        out: list[MyFeedbackReplyOut] = []
        schema = FeedbackReplyOut if review else MyFeedbackReplyOut
        for reply, author, employee in result.all():
            show_name = reveal_sender or not (reply.is_from_sender or reply.author_user_id == feedback.sender_id)
            out.append(
                schema(
                    id=reply.id,
                    is_from_sender=reply.is_from_sender,
                    is_mine=reply.author_user_id == viewer.id,
                    author_name=self._display_name(author, employee) if show_name else None,
                    body=reply.body,
                    **({"body_marks": (await self._matcher()).ranges(reply.body)}
                       if review and reply.is_from_sender and reply.contains_profanity else {}),
                    created_at=reply.created_at,
                )
            )
        return out

    async def get_thread(self, current_user: User, feedback_id: int) -> FeedbackThreadOut:
        """گفتگوی یک پیام برای بازبین (view scope). هویت فرستنده در پیام و پاسخ‌هایش طبق همان قواعد محرمانگی."""
        feedback, sender, employee, site_id_val, site_name = await self._load_for_reviewer(current_user, feedback_id)
        profanity_reveal = await self.is_profanity_reveal_enabled()
        reply_sites = await self._reply_scope(current_user)
        stats = await self._reply_stats([feedback.id])
        message = self._message_out(
            feedback, sender, employee, site_id_val, site_name,
            viewer=current_user, profanity_reveal=profanity_reveal, reply_sites=reply_sites, stats=stats.get(feedback.id),
        )
        await self.mark_items([feedback], [message])
        replies = await self._replies_out(feedback, current_user, message.sender_id is not None, review=True)
        from app.services.feedback_referrals import management
        fields = await management(self.db, current_user, feedback, site_id_val)
        return FeedbackThreadOut(message=message, replies=replies, **fields)

    async def add_reviewer_reply(self, current_user: User, feedback_id: int, body: str) -> FeedbackThreadOut:
        """
        پاسخ بازبین (feedback.reply برای سایت فرستنده یا سراسری). وضعیت پیام «پاسخ داده شد» می‌شود (حتی اگر بسته بود)
        و به فرستنده اعلان عمومی می‌رود. خطا: FeedbackAccessDenied بدون مجوز پاسخ.
        """
        feedback, _sender, employee, *_ = await self._load_for_reviewer(current_user, feedback_id, lock=True)
        reply_sites = await self._reply_scope(current_user)
        if not self._can_reply_to(reply_sites, employee.site_id if employee else None):
            raise FeedbackAccessDenied("اجازه پاسخ به این پیام را ندارید")
        reply = FeedbackReply(feedback_id=feedback.id, author_user_id=current_user.id, is_from_sender=False, body=body.strip())
        self.db.add(reply)
        feedback.status = FeedbackStatus.answered.value
        await self.db.flush()
        await self._notify_sender_of_reply(feedback, reply.id)
        await self.db.commit()
        return await self.get_thread(current_user, feedback_id)

    async def set_status(self, current_user: User, feedback_id: int, status: FeedbackStatus) -> FeedbackThreadOut:
        """تغییر وضعیت پیگیری (در دست بررسی / بسته / بازگشایی) توسط بازبین با feedback.reply."""
        feedback, _sender, employee, *_ = await self._load_for_reviewer(current_user, feedback_id, lock=True)
        reply_sites = await self._reply_scope(current_user)
        if not self._can_reply_to(reply_sites, employee.site_id if employee else None):
            raise FeedbackAccessDenied("اجازه تغییر وضعیت این پیام را ندارید")
        feedback.status = status.value
        await self.db.commit()
        return await self.get_thread(current_user, feedback_id)

    # ---------- پیام‌های خودِ کاربر ----------

    async def list_my_feedback(self, current_user: User) -> list[MyFeedbackItemOut]:
        """پیام‌های (حذف‌نشده‌ی) خودِ کاربر، جدیدترین اول، با تعداد پاسخ و نشانگر «پاسخ جدید»."""
        result = await self.db.execute(
            select(FeedbackMessage)
            .where(FeedbackMessage.sender_id == current_user.id, FeedbackMessage.is_deleted.is_(False))
            .order_by(desc(FeedbackMessage.created_at))
        )
        messages = list(result.scalars().all())
        stats = await self._reply_stats([m.id for m in messages])
        last_reviewer = await self._last_reviewer_reply_at([m.id for m in messages])
        items = [self._my_item_out(m, stats.get(m.id), last_reviewer.get(m.id)) for m in messages]
        return items

    async def _last_reviewer_reply_at(self, feedback_ids: list[int]) -> dict[int, datetime]:
        """زمان آخرین پاسخ بازبین برای هر پیام (برای نشانگر «پاسخ جدید» فرستنده)."""
        if not feedback_ids:
            return {}
        result = await self.db.execute(
            select(FeedbackReply.feedback_id, func.max(FeedbackReply.created_at))
            .where(FeedbackReply.feedback_id.in_(feedback_ids), FeedbackReply.is_from_sender.is_(False))
            .group_by(FeedbackReply.feedback_id)
        )
        return dict(result.all())

    @staticmethod
    def _my_item_out(
        feedback: FeedbackMessage, stats: tuple[int, datetime | None, bool] | None, last_reviewer_at: datetime | None
    ) -> MyFeedbackItemOut:
        count, last_at, from_sender = stats or (0, None, False)
        has_new = last_reviewer_at is not None and (feedback.sender_seen_at is None or last_reviewer_at > feedback.sender_seen_at)
        return MyFeedbackItemOut(
            id=feedback.id,
            category=feedback.category,
            title=feedback.title,
            message=feedback.message,
            is_anonymous_requested=feedback.is_anonymous_requested,
            status=FeedbackStatus(feedback.status),
            created_at=feedback.created_at,
            reply_count=count,
            last_reply_at=last_at,
            has_new_reply=has_new,
            awaiting_reviewer=feedback.status == "new" or (feedback.status == "answered" and from_sender),
        )

    async def my_unread_count(self, current_user: User) -> int:
        """تعداد پیام‌های کاربر که پاسخ بازبینِ دیده‌نشده دارند (برای نشانگر داشبورد)."""
        # یک COUNT با زیرکوئری EXISTS: پیام‌های (حذف‌نشده‌ی) خودِ کاربر که حداقل یک پاسخ بازبین
        # (is_from_sender=False) جدیدتر از sender_seen_at دارند (sender_seen_at خالی = هر پاسخی جدید است)
        unseen_reviewer_reply = (
            select(FeedbackReply.id)
            .where(
                FeedbackReply.feedback_id == FeedbackMessage.id,
                FeedbackReply.is_from_sender.is_(False),
                or_(
                    FeedbackMessage.sender_seen_at.is_(None),
                    FeedbackReply.created_at > FeedbackMessage.sender_seen_at,
                ),
            )
            .exists()
        )
        result = await self.db.execute(
            select(func.count())
            .select_from(FeedbackMessage)
            .where(
                FeedbackMessage.sender_id == current_user.id,
                FeedbackMessage.is_deleted.is_(False),
                unseen_reviewer_reply,
            )
        )
        return int(result.scalar_one() or 0)

    async def _load_mine(self, current_user: User, feedback_id: int) -> FeedbackMessage:
        feedback = await self.db.get(FeedbackMessage, feedback_id)
        if feedback is None or feedback.is_deleted or feedback.sender_id != current_user.id:
            raise FeedbackNotFound("پیام یافت نشد")
        return feedback

    async def get_my_thread(self, current_user: User, feedback_id: int) -> dict:
        """گفتگوی یکی از پیام‌های خودِ کاربر؛ مشاهده، زمان «دیده شد» را ثبت می‌کند (فقط برای نشانگر خودش)."""
        feedback = await self._load_mine(current_user, feedback_id)
        feedback.sender_seen_at = datetime.now(timezone.utc)
        await self.db.commit()
        stats = await self._reply_stats([feedback.id])
        last_reviewer = await self._last_reviewer_reply_at([feedback.id])
        item = self._my_item_out(feedback, stats.get(feedback.id), last_reviewer.get(feedback.id))
        enabled = feedback.contains_profanity and await self.is_profanity_reveal_enabled()
        reveal = self._reveal_sender(feedback, current_user, enabled)
        replies = await self._replies_out(feedback, current_user, reveal)
        return {"message": item, "replies": replies}

    async def add_my_reply(self, current_user: User, feedback_id: int, body: str) -> dict:
        """
        پاسخ فرستنده در گفتگوی پیام خودش. پیام بسته → FeedbackClosed. محدودیت نرخ مثل ارسال پیام.
        الفاظ نامناسب مثل پیام اصلی تشخیص داده می‌شود و (اگر قابلیت روشن باشد) هویت کل گفتگو را آشکار می‌کند.
        به بازبین‌ها اعلان عمومی می‌رود.
        """
        await self.db.scalar(select(FeedbackMessage.id).where(
            FeedbackMessage.id == feedback_id, FeedbackMessage.sender_id == current_user.id).with_for_update())
        feedback = await self._load_mine(current_user, feedback_id)
        if feedback.status == FeedbackStatus.closed.value:
            raise FeedbackClosed("این گفتگو بسته شده است و امکان ارسال پاسخ ندارد.")
        await self._check_reply_rate_limit(current_user.id)
        contains_profanity = contains_prohibited_phrase(body, await self._get_prohibited_phrases())
        reply = FeedbackReply(
            feedback_id=feedback.id,
            author_user_id=current_user.id,
            is_from_sender=True,
            body=body.strip(),
            contains_profanity=contains_profanity,
        )
        self.db.add(reply)
        feedback.status = FeedbackStatus.new.value
        if contains_profanity:
            feedback.contains_profanity = True
        await self.db.flush()
        assigned = None
        if feedback.referral_user_id:
            from app.services.feedback_referrals import alert
            assigned = await alert(self.db, feedback, reply.id)
        await self._notify_reviewers_of_new_feedback(current_user, feedback.id, reply.id, follow_up=True, exclude=assigned)
        await self.db.commit()
        return await self.get_my_thread(current_user, feedback_id)

    async def _check_reply_rate_limit(self, user_id: int) -> None:
        """حداکثر یک پاسخ در هر FEEDBACK_RATE_LIMIT_SECONDS از یک کاربر."""
        window_start = datetime.now(timezone.utc) - timedelta(seconds=FEEDBACK_RATE_LIMIT_SECONDS)
        result = await self.db.execute(
            select(FeedbackReply.id)
            .where(FeedbackReply.author_user_id == user_id, FeedbackReply.created_at >= window_start)
            .limit(1)
        )
        if result.first() is not None:
            raise FeedbackRateLimitExceeded("حداکثر هر یک دقیقه یک پاسخ می‌توانید بفرستید — لطفاً کمی صبر کنید.")

    async def delete_feedback(self, feedback_id: int, deleted_by_user_id: int | None = None) -> bool:
        """
        حذف نرم یک پیام: رکورد باقی می‌ماند و فقط is_deleted، زمان و کاربر حذف‌کننده ثبت می‌شود.
        خروجی: True در صورت موفقیت، False اگر پیام یافت نشود یا از قبل حذف شده باشد.
        """
        feedback = await self.db.scalar(select(FeedbackMessage).where(
            FeedbackMessage.id == feedback_id).with_for_update())
        if feedback is None or feedback.is_deleted:
            return False
        feedback.is_deleted = True
        feedback.deleted_at = datetime.now(timezone.utc)
        feedback.deleted_by_user_id = deleted_by_user_id
        await self.db.commit()
        return True

    # ---------- مدیریت فهرست کلمات/عبارات نامناسب (فقط Admin واقعی) ----------

    async def list_prohibited_phrases(self) -> list[ProhibitedPhrase]:
        """همه عبارات نامناسب را به ترتیب الفبایی برمی‌گرداند."""
        result = await self.db.execute(select(ProhibitedPhrase).order_by(ProhibitedPhrase.phrase))
        return list(result.scalars().all())

    async def add_prohibited_phrase(self, phrase: str) -> ProhibitedPhrase:
        """عبارت جدید را ذخیره می‌کند؛ در خطای commit (مثلاً تکراری) rollback کرده و خطا را بالا می‌دهد."""
        entry = ProhibitedPhrase(phrase=phrase.strip())
        self.db.add(entry)
        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        await self.db.refresh(entry)
        return entry

    async def delete_prohibited_phrase(self, phrase_id: int) -> bool:
        """عبارت را حذف می‌کند؛ اگر یافت نشود False برمی‌گرداند."""
        entry = await self.db.get(ProhibitedPhrase, phrase_id)
        if entry is None:
            return False
        await self.db.delete(entry)
        await self.db.commit()
        return True
