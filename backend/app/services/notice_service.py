"""
منطق تجاری سیستم اطلاعیه‌ها + سلسله‌مراتب مجوز ارسال.

شامل: ایجاد/انتشار/حذف نرم اطلاعیه، محاسبه مخاطبان، فهرست اطلاعیه‌های کاربر
(با فیلتر نوع و آرشیو)، ثبت مشاهده/آرشیو، گزارش‌های فرستنده/Admin/سایت،
فهرست بازدیدکنندگان و ارسال (مجدد) Push.

منطق تصمیم‌گیری «آیا این کاربر اجازه دارد این Target را هدف بگیرد؟»:

- all (همه سازمان):
    فقط کسی که مجوز سراسری notices.target.all دارد (مثلاً نقش «مدیرعامل»).

- site (یک سایت کامل):
    کسی که مجوز notices.target.site دارد — یا سراسری (HR/مدیرعامل) یا
    Site-scoped دقیقاً برای همان Site (مدیر همان سایت).

- department (یک واحد سازمانی):
    سرپرست مستقیم همان واحد (Department.supervisor_user_id) — بدون نیاز به
    هیچ Role ای؛ یا هرکسی که مجوز notices.target.department برای همان Site
    (سراسری یا Site-scoped) داشته باشد.

- employee (یک پرسنل خاص):
    سرپرست واحدی که آن پرسنل در آن است؛ یا هرکسی که مجوز
    notices.target.employee برای همان Site را داشته باشد.

- role: هدف‌گیری جدید بر اساس نقش مجاز نیست؛ این نوع فقط در داده‌های
  تاریخی ممکن است وجود داشته باشد.

superuser همیشه به همه چیز دسترسی دارد.
"""
from datetime import datetime, timezone
import asyncio
import logging

from sqlalchemy import and_, delete, func, or_, select, literal
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from app.services import file_store as fs
from app.core.document_sanitizer import DocumentRejected, sanitize_document, sanitize_file_name, sniff_content_type
from app.core.site_access import get_sites_with_permission
from app.db.session import AsyncSessionLocal
from app.models.employee import Department, Employee
from app.models.notice import Notice, NoticeAttachment, NoticeStatus, NoticeTarget, NoticeTargetType, NoticeType
from app.models.notice_read import NoticeRead
from app.models.notice_archive import NoticeArchive
from app.models.payroll_receipt import PayrollReceipt
from app.models.user import Role, User, UserRole
from app.repositories.user_repository import UserRepository
from app.schemas.notice import (
    NoticeAttachmentOut,
    NoticeCreate,
    NoticeDetailOut,
    NoticeOut,
    NoticeReaderOut,
    NoticeTargetDescription,
    NoticeTargetOut,
)
from app.services.push_dispatch import enqueue_notice_push

logger = logging.getLogger("faipco.notices")

# پیوست اطلاعیه
ATTACHMENT_PERMISSION = "notices.attachments"
ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024
ATTACHMENT_MAX_COUNT = 5
# BMP/TIFF (خروجی اسکنر) هم پذیرفته و هنگام پاک‌سازی به JPEG/PNG تبدیل می‌شوند
ATTACHMENT_ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp", "image/tiff", "application/pdf"}


class NoticeAttachmentError(ValueError):
    """فایل پیوست پذیرفته نشد؛ متن خطا پیام فارسی برای کاربر است."""


class NoticePermissionError(Exception):
    """کاربر اجازه هدف قرار دادن یکی از Target های درخواستی را ندارد (یا اجازه حذف این اطلاعیه را ندارد)."""


# فیش حقوقی و فیش کارکرد در «اطلاعیه‌ها» نمی‌آیند؛ هرکدام صفحه‌ی کارت خودش را در داشبورد پرسنل دارد
RECEIPT_NOTICE_TYPES = (NoticeType.payroll, NoticeType.attendance_card)


async def send_publish_notifications(notice_id: int) -> None:
    """Compatibility entry point; enqueue idempotently, never send in HTTP background."""
    async with AsyncSessionLocal() as db:
        notice = await db.get(Notice, notice_id)
        if notice is not None and not notice.is_deleted and notice.status == NoticeStatus.published:
            await enqueue_notice_push(db, notice)
            await db.commit()


class NoticeService:
    """منطق اصلی اطلاعیه‌ها: مجوز Target، ایجاد/انتشار، فهرست‌ها، گزارش‌ها و Push."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.user_repo = UserRepository(db)

    # ---------- بررسی مجوز هر Target ----------

    async def _has_permission(self, user: User, code: str, site_id: int | None = None) -> bool:
        """
        بررسی می‌کند کاربر مجوز code را دارد یا نه (superuser همیشه True).
        با site_id: فقط انتصاب‌های سراسری یا مربوط به همان سایت حساب می‌شوند.
        بدون site_id: هر انتصابی (سراسری یا سایت‌محور) کافی است.
        """
        if user.is_superuser:
            return True
        # بدون site_id (مثل notices.payroll، notices.attendance_card، notices.target.all)
        # سؤال این است که «آیا این قابلیت را اصلاً دارم»، پس مجوزهای همه انتصاب‌ها
        # (از جمله سایت‌محور) بررسی می‌شوند. با site_id (برای notices.target.site/
        # department/employee) فقط مجوز برای همان سایت مشخص معتبر است.
        if site_id is not None:
            codes = await self.user_repo.get_permission_codes(user.id, site_id=site_id)
        else:
            codes = await self.user_repo.get_all_permission_codes(user.id)
        return code in codes

    async def _has_org_wide_permission(self, user: User, code: str) -> bool:
        """
        آیا کاربر مجوز code را از یک انتصاب سراسری (بدون سایت) دارد؟ superuser همیشه True.
        برای قابلیت‌هایی که روی همه‌ی سایت‌ها اثر دارند (مثل ارسال به کل سازمان).
        """
        if user.is_superuser:
            return True
        return code in await self.user_repo.get_permission_codes(user.id, site_id=None)

    async def _can_target(self, user: User, target_type: NoticeTargetType, target_id: int | None) -> bool:
        """طبق قواعد ماژول، تعیین می‌کند کاربر اجازه ارسال اطلاعیه به این Target را دارد یا نه."""
        if user.is_superuser:
            return True

        if target_type == NoticeTargetType.all:
            # ارسال به کل سازمان همه‌ی سایت‌ها را می‌گیرد؛ فقط با انتصاب سراسری
            return await self._has_org_wide_permission(user, "notices.target.all")

        if target_type == NoticeTargetType.site:
            return await self._has_permission(user, "notices.target.site", site_id=target_id)

        if target_type == NoticeTargetType.department:
            department = await self.db.get(Department, target_id)
            if department is None:
                return False
            if department.supervisor_user_id == user.id:
                return True  # سرپرست مستقیم همان واحد
            return await self._has_permission(user, "notices.target.department", site_id=department.site_id)

        if target_type == NoticeTargetType.employee:
            employee = await self.db.get(Employee, target_id)
            if employee is None:
                return False
            # سرپرست واحدِ این پرسنل بدون نیاز به مجوز اجازه دارد
            if employee.department_id is not None:
                department = await self.db.get(Department, employee.department_id)
                if department is not None and department.supervisor_user_id == user.id:
                    return True
            return await self._has_permission(user, "notices.target.employee", site_id=employee.site_id)

        # target_type=role (و هر نوع دیگر) همیشه False است: مجوز notices.target.role
        # وجود ندارد و NoticeTargetType.role فقط برای داده‌های تاریخی در Enum
        # دیتابیس باقی مانده است.

        return False

    # ---------- عملیات اصلی ----------

    async def create_notice(self, sender: User, payload: NoticeCreate) -> Notice:
        """
        پس از بررسی مجوز همه Target ها، اطلاعیه را با وضعیت draft ذخیره و برمی‌گرداند.
        خطا: NoticePermissionError اگر حتی یکی از Target ها مجاز نباشد.
        """
        # بررسی مجوز هر Target پیش از ساخت اطلاعیه
        for target in payload.targets:
            if not await self._can_target(sender, target.target_type, target.target_id):
                raise NoticePermissionError(
                    f"شما اجازه ارسال اطلاعیه به این مقصد را ندارید: {target.target_type.value}"
                )

        # ساخت اطلاعیه پیش‌نویس به همراه Target ها
        notice = Notice(
            sender_id=sender.id,
            title=payload.title,
            body=payload.body,
            priority=payload.priority,
            status=NoticeStatus.draft,
            publish_at=payload.publish_at,
            expire_at=payload.expire_at,
        )
        for target in payload.targets:
            notice.targets.append(
                NoticeTarget(target_type=target.target_type, target_id=target.target_id)
            )
        self.db.add(notice)
        await self.db.commit()
        # چون expire_on_commit=False است، لیست targets که پیش از commit پر شده
        # همچنان معتبر است — نیازی به refresh رابطه نیست (خطر MissingGreenlet).
        return notice

    async def publish_notice(self, notice_id: int, current_user: User) -> Notice | None:
        """
        وضعیت اطلاعیه‌ی پیش‌نویس را published می‌کند و آن را برمی‌گرداند (None اگر یافت نشود).
        فقط فرستنده یا superuser، و فقط برای پیش‌نویسِ حذف‌نشده؛ در غیر این صورت NoticePermissionError.
        صف پایدار Push در همان تراکنش انتشار ثبت می‌شود؛ ارسال شبکه توسط Scheduler.
        """
        result = await self.db.execute(
            select(Notice).options(selectinload(Notice.targets)).where(Notice.id == notice_id).with_for_update()
        )
        notice = result.scalar_one_or_none()
        if notice is None:
            return None
        if notice.sender_id != current_user.id and not current_user.is_superuser:
            raise NoticePermissionError("شما اجازه انتشار این اطلاعیه را ندارید")
        if notice.is_deleted or notice.status != NoticeStatus.draft:
            raise NoticePermissionError("فقط اطلاعیه‌ی پیش‌نویس قابل انتشار است")
        notice.status = NoticeStatus.published
        # اگر زمان انتشار از قبل تعیین نشده، همین لحظه ثبت می‌شود
        if notice.publish_at is None:
            notice.publish_at = datetime.now(timezone.utc)
        await enqueue_notice_push(self.db, notice)
        await self.db.commit()
        return notice

    async def _resolve_audience_user_ids(self, notice: Notice) -> set[int]:
        """برای هر Target اطلاعیه، شناسه کاربرانی که باید Push دریافت کنند را برمی‌گرداند."""
        user_ids: set[int] = set()

        # Target ها بر اساس نوع گروه‌بندی می‌شوند تا برای هر نوع فقط یک کوئری IN (...) اجرا شود
        ids_by_type: dict[NoticeTargetType, set[int]] = {}
        has_all = False
        for target in notice.targets:
            if target.target_type == NoticeTargetType.all:
                has_all = True
            else:
                ids_by_type.setdefault(target.target_type, set()).add(target.target_id)

        # همه کاربران فعال
        if has_all:
            result = await self.db.execute(select(User.id).where(User.is_active.is_(True)))
            user_ids.update(row[0] for row in result.all())

        # کاربرانِ پرسنل فعال و فعال‌شده‌ی آن سایت‌ها
        site_ids = ids_by_type.get(NoticeTargetType.site)
        if site_ids:
            result = await self.db.execute(
                select(User.id)
                .join(Employee, Employee.id == User.employee_id)
                .where(
                    Employee.site_id.in_(site_ids),
                    Employee.is_active.is_(True),
                    Employee.is_enabled.is_(True),
                )
            )
            user_ids.update(row[0] for row in result.all())

        # کاربرانِ پرسنل فعال و فعال‌شده‌ی آن واحدها
        department_ids = ids_by_type.get(NoticeTargetType.department)
        if department_ids:
            result = await self.db.execute(
                select(User.id)
                .join(Employee, Employee.id == User.employee_id)
                .where(
                    Employee.department_id.in_(department_ids),
                    Employee.is_active.is_(True),
                    Employee.is_enabled.is_(True),
                )
            )
            user_ids.update(row[0] for row in result.all())

        employee_ids = ids_by_type.get(NoticeTargetType.employee)
        if employee_ids:
            result = await self.db.execute(select(User.id).where(User.employee_id.in_(employee_ids)))
            user_ids.update(row[0] for row in result.all())

        # Target های تاریخی نوع role: دارندگان آن نقش‌ها
        role_ids = ids_by_type.get(NoticeTargetType.role)
        if role_ids:
            result = await self.db.execute(select(UserRole.user_id).where(UserRole.role_id.in_(role_ids)))
            user_ids.update(row[0] for row in result.all())

        return user_ids

    async def list_all(self, site_ids: set[int] | None = None) -> list[Notice]:
        """
        همه اطلاعیه‌ها (با Target ها) به ترتیب جدیدترین.
        site_ids: اگر داده شود فقط اطلاعیه‌هایی که به یکی از این سایت‌ها می‌رسند (None = همه؛ مجموعه خالی = هیچ).
        """
        stmt = select(Notice).options(selectinload(Notice.targets)).order_by(Notice.created_at.desc())
        if site_ids is not None:
            reach = await self._notice_ids_reaching_sites(list(site_ids))
            if reach is None:
                return []
            stmt = stmt.where(Notice.id.in_(reach))
        result = await self.db.execute(stmt)
        return list(result.scalars().unique().all())

    async def list_for_user(
        self,
        user: User,
        page: int = 1,
        page_size: int = 10,
        notice_type: NoticeType | None = None,
        archived: str = "exclude",
        unread_only: bool = False,
    ) -> tuple[list[NoticeOut], int, int]:
        """خروجی: (اطلاعیه‌های این صفحه، تعداد کل، تعداد کل خوانده‌نشده‌ها).

        اطلاعیه‌های منتشرشده، حذف‌نشده و در بازه اعتبار که به کاربر می‌رسند (سایت، واحد،
        خودِ پرسنل، نقش یا همه). تعداد خوانده‌نشده‌ها روی همه اطلاعیه‌های مطابق فیلترها
        حساب می‌شود، نه فقط همین صفحه.
        """
        now = datetime.now(timezone.utc)

        # نقش‌های کاربر (برای Target های تاریخی نوع role)
        result = await self.db.execute(select(UserRole.role_id).where(UserRole.user_id == user.id))
        role_ids = {row[0] for row in result.all()}

        # شرط‌های تطبیق Target با کاربر؛ «همه» همیشه شامل می‌شود
        target_conditions = [NoticeTarget.target_type == NoticeTargetType.all]

        # پرسنل اطلاعیه‌های منتشرشده پیش از ورودش به پرتال را نمی‌بیند. مبنا
        # Employee.created_at است که فقط هنگام INSERT توسط Sync مقدار می‌گیرد
        # و در به‌روزرسانی‌های بعدی تغییر نمی‌کند (یعنی «تاریخ ورود»).
        joined_at = None

        # شرط‌های سایت، واحد و خودِ پرسنل (فقط برای کاربران دارای employee_id)
        if user.employee_id is not None:
            employee = await self.db.get(Employee, user.employee_id)
            if employee is not None:
                joined_at = employee.created_at
                target_conditions.append(
                    and_(
                        NoticeTarget.target_type == NoticeTargetType.site,
                        NoticeTarget.target_id == employee.site_id,
                    )
                )
                if employee.department_id is not None:
                    target_conditions.append(
                        and_(
                            NoticeTarget.target_type == NoticeTargetType.department,
                            NoticeTarget.target_id == employee.department_id,
                        )
                    )
            target_conditions.append(
                and_(
                    NoticeTarget.target_type == NoticeTargetType.employee,
                    NoticeTarget.target_id == user.employee_id,
                )
            )

        if role_ids:
            target_conditions.append(
                and_(
                    NoticeTarget.target_type == NoticeTargetType.role,
                    NoticeTarget.target_id.in_(role_ids),
                )
            )

        # به‌جای JOIN مستقیم با NoticeTarget (که وقتی یک اطلاعیه چند Target
        # مطابق برای همین کاربر دارد، همان Notice را چندبار برمی‌گرداند و
        # Pagination را خراب می‌کند)، از یک Subquery استفاده می‌شود —
        # هر Notice دقیقاً یک‌بار در نتیجه می‌آید، پس LIMIT/OFFSET بدون نیاز
        # به .unique() یا هیچ منطق تکراری‌زدایی در پایتون درست کار می‌کند.
        matching_notice_ids = select(NoticeTarget.notice_id).where(or_(*target_conditions))

        # فیلترهای پایه: منتشرشده، حذف‌نشده، در بازه publish_at/expire_at و مطابق Target
        base_filters = (
            Notice.status == NoticeStatus.published,
            Notice.is_deleted.is_(False),
            or_(Notice.publish_at.is_(None), Notice.publish_at <= now),
            or_(Notice.expire_at.is_(None), Notice.expire_at >= now),
            Notice.id.in_(matching_notice_ids),
        )

        # فقط اطلاعیه‌هایی که بعد از پیوستن این پرسنل منتشر شده‌اند.
        # مبنای مقایسه publish_at است (زمان واقعی انتشار)، و اگر تعیین
        # نشده باشد به created_at خودِ اطلاعیه برمی‌گردیم - چون اطلاعیه‌ی
        # بدون publish_at بلافاصله منتشر شده است.
        #
        # کاربران مدیریتی محض (بدون employee_id، مثل admin) این محدودیت را
        # نمی‌گیرند - آن‌ها تاریخ پیوستنی ندارند و باید همه را ببینند.
        if joined_at is not None:
            base_filters = (
                *base_filters,
                func.coalesce(Notice.publish_at, Notice.created_at) >= joined_at,
            )
        # فیلتر نوع (فقط فیش حقوقی / فقط فیش کارکرد) — برای صفحه اختصاصی هرکدام
        if notice_type is not None:
            base_filters = (*base_filters, Notice.notice_type == notice_type)
        else:
            # فهرست عمومی اطلاعیه‌ها (و شمارنده‌ی خوانده‌نشده‌اش) بدون فیش حقوقی/کارکرد؛ آن‌ها فقط در کارت خودشان
            base_filters = (*base_filters, Notice.notice_type.not_in(RECEIPT_NOTICE_TYPES))

        # فیلتر آرشیو — سه حالت، به‌جای bool ساده (چون bool|None توی Query
        # String واقعی HTTP مبهم/دردسرساز است — "null" به‌عنوان رشته باید
        # جدا Parse شود، در حالی که این‌طور رشته صریح ابهامی ندارد):
        #   "exclude" (پیش‌فرض): مثل صندوق ورودی ایمیل — آرشیوشده‌ها کنار
        #     گذاشته می‌شوند (تب «دریافتی»).
        #   "only": فقط آرشیوشده‌ها (تب «آرشیو»).
        #   "all": هیچ فیلتری — همه، چه آرشیوشده چه نه (ویجت «اطلاعیه‌های
        #     اخیر» در داشبورد؛ آرشیوکردن نباید از آنجا محوش کند).
        # هر سه حالت EXISTS/NOT EXISTS روی NoticeArchive محدود به user.id —
        # آرشیو کاملاً شخصی است، آرشیو یک نفر روی بقیه اثر ندارد.
        #
        # استثنا: وقتی notice_type مشخص شده (نمای «فقط فیش‌های حقوقی/کارکرد
        # من» از داشبورد)، اصلاً فیلتر آرشیو اعمال نمی‌شود — چون آنجا هدف
        # «همه اسناد رسمی من» است، نه صندوق ورودی؛ کاربر نباید با آرشیوکردن
        # یک اطلاعیه فیش حقوقی (برای تمیزکردن صندوق ورودی‌اش)، دسترسی به خودِ
        # فیش‌اش را هم از دست بدهد.
        if notice_type is None and archived != "all":
            archived_subquery = select(NoticeArchive.notice_id).where(NoticeArchive.user_id == user.id)  # اطلاعیه‌های آرشیوشده همین کاربر
            if archived == "only":
                base_filters = (*base_filters, Notice.id.in_(archived_subquery))
            else:
                base_filters = (*base_filters, Notice.id.not_in(archived_subquery))

        # تعداد کل و تعداد خوانده‌نشده با همان فیلترها
        if not unread_only:
            count_stmt = select(func.count()).select_from(Notice).where(*base_filters)
            total = (await self.db.execute(count_stmt)).scalar_one()

        read_subquery = select(NoticeRead.notice_id).where(NoticeRead.user_id == user.id)
        unread_stmt = (
            select(func.count()).select_from(Notice).where(*base_filters, Notice.id.not_in(read_subquery))
        )
        unread_total = (await self.db.execute(unread_stmt)).scalar_one()

        if unread_only:
            base_filters = (*base_filters, Notice.id.not_in(read_subquery))
            total = unread_total

        # اطلاعیه‌های صفحه جاری
        stmt = (
            select(Notice)
            .options(selectinload(Notice.targets))
            .where(*base_filters)
            .order_by(Notice.created_at.desc(), Notice.id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        result = await self.db.execute(stmt)
        notices = list(result.scalars().all())
        if not notices:
            return [], total, unread_total

        # اطلاعیه‌هایی از این صفحه که کاربر جاری باز/مشاهده کرده — برای رنگ‌بندی متفاوت
        # پیام‌های خوانده‌شده در UI
        notice_ids = [n.id for n in notices]
        read_result = await self.db.execute(
            select(NoticeRead.notice_id).where(
                NoticeRead.notice_id.in_(notice_ids), NoticeRead.user_id == user.id
            )
        )
        read_ids = {row[0] for row in read_result.all()}

        # اطلاعیه‌هایی که همین کاربر آرشیو کرده — در تب «آرشیو» همه True
        # هستند (چون فیلتر شد)، ولی در لیست عادی برای دکمه «آرشیو کردن» لازم است
        archive_result = await self.db.execute(
            select(NoticeArchive.notice_id).where(
                NoticeArchive.notice_id.in_(notice_ids), NoticeArchive.user_id == user.id
            )
        )
        archived_ids = {row[0] for row in archive_result.all()}

        # برای اطلاعیه‌های نوع payroll، آیا فیش خودِ همین کاربر واقعاً موجود
        # است؟ (ممکن است این کاربر Target شده باشد ولی به هر دلیلی رکورد
        # PayrollReceipt نداشته باشد — نباید فرض کنیم هر Target از نوع
        # payroll لزوماً فیش هم دارد)
        payroll_receipt_notice_ids: set[int] = set()
        if user.employee_id is not None:
            payroll_notice_ids = [n.id for n in notices if n.notice_type == NoticeType.payroll]
            if payroll_notice_ids:
                receipt_result = await self.db.execute(
                    select(PayrollReceipt.notice_id).where(
                        PayrollReceipt.notice_id.in_(payroll_notice_ids),
                        PayrollReceipt.employee_id == user.employee_id,
                    )
                )
                payroll_receipt_notice_ids = {row[0] for row in receipt_result.all()}

        # همین منطق، برای اطلاعیه‌های نوع attendance_card
        attendance_card_notice_ids: set[int] = set()
        if user.employee_id is not None:
            attendance_notice_ids = [n.id for n in notices if n.notice_type == NoticeType.attendance_card]
            if attendance_notice_ids:
                from app.models.attendance_card_receipt import AttendanceCardReceipt

                receipt_result = await self.db.execute(
                    select(AttendanceCardReceipt.notice_id).where(
                        AttendanceCardReceipt.notice_id.in_(attendance_notice_ids),
                        AttendanceCardReceipt.employee_id == user.employee_id,
                    )
                )
                attendance_card_notice_ids = {row[0] for row in receipt_result.all()}

        # نام و واحد فرستنده‌ها با یک Query
        sender_details = await self._resolve_sender_details({n.sender_id for n in notices})
        attachments_by_notice = await self.attachments_meta(notice_ids)

        # ساخت خروجی به همراه وضعیت‌های شخصی کاربر
        items = [
            NoticeOut(
                id=n.id,
                sender_id=n.sender_id,
                sender_name=sender_details.get(n.sender_id, {}).get("name", "—"),
                sender_department_name=sender_details.get(n.sender_id, {}).get("department_name"),
                title=n.title,
                body=n.body,
                priority=n.priority,
                status=n.status,
                notice_type=n.notice_type,
                publish_at=n.publish_at,
                expire_at=n.expire_at,
                created_at=n.created_at,
                targets=[
                    NoticeTargetOut(target_type=t.target_type, target_id=t.target_id) for t in n.targets
                ],
                is_read=n.id in read_ids,
                is_archived=n.id in archived_ids,
                has_my_payroll_receipt=n.id in payroll_receipt_notice_ids,
                has_my_attendance_card=n.id in attendance_card_notice_ids,
                attachment_items=attachments_by_notice.get(n.id, []),
            )
            for n in notices
        ]
        return items, total, unread_total

    # ---------- کمکی برای UI: کدام Target ها برای کاربر جاری مجازند؟ ----------

    async def get_available_targets(self, user: User) -> dict:
        """
        برای پر کردن هوشمند فرم «اطلاعیه جدید» در پنل — فقط سایت‌ها/واحدهایی
        که کاربر واقعاً اجازه دارد به آن‌ها پیام بدهد را برمی‌گرداند.
        خروجی: dict شامل پرچم‌های مجوز، site_ids، department_ids، محدوده هدف‌گیری پرسنل
        و فهرست سرپرستان واحدهای مجاز.
        """
        # قابلیت‌های سراسری (بدون وابستگی به سایت)
        can_all = await self._has_org_wide_permission(user, "notices.target.all")
        can_upload_payroll = await self._has_permission(user, "notices.payroll")
        can_upload_attendance_card = await self._has_permission(user, "notices.attendance_card")

        from app.models.site import Site  # import محلی برای پرهیز از Circular Import

        sites_result = await self.db.execute(select(Site).where(Site.is_active.is_(True)))
        all_sites = list(sites_result.scalars().all())

        # به‌جای یک کوئری مجوز برای هر سایت/واحد، مجموعه‌ی سایت‌های مجاز هر Permission
        # یک‌بار گرفته می‌شود (None = همه‌ی سایت‌ها) و بقیه با عضویت در مجموعه تعیین می‌شود
        site_perm_sites = await get_sites_with_permission(self.db, user, "notices.target.site")
        dept_perm_sites = await get_sites_with_permission(self.db, user, "notices.target.department")
        employee_perm_sites = await get_sites_with_permission(self.db, user, "notices.target.employee")

        # سایت‌های فعالی که کاربر مجوز notices.target.site برایشان دارد
        allowed_site_ids = {
            site.id for site in all_sites if site_perm_sites is None or site.id in site_perm_sites
        }

        dept_result = await self.db.execute(select(Department))
        all_departments = list(dept_result.scalars().all())

        # واحدهایی که کاربر سرپرستشان است یا برای سایتشان مجوز notices.target.department دارد
        allowed_department_ids = {
            dept.id
            for dept in all_departments
            if dept.supervisor_user_id == user.id
            or dept_perm_sites is None
            or dept.site_id in dept_perm_sites
        }

        # ---------- دامنه هدف‌گیری «پرسنل خاص» ----------
        # اگر کاربر مجوز سراسری/Site-scoped notices.target.employee داشته باشد،
        # می‌تواند در بین همه پرسنل (سایت‌های مجاز) جستجو کند. اگر این مجوز را
        # نداشته باشد ولی سرپرست حداقل یک واحد باشد، هنوز اجازه هدف‌گیری پرسنل
        # را دارد ولی *فقط* محدود به پرسنل همان واحد(های) خودش — نه کل سازمان
        # (طبق سیاست: سرپرست واحد فقط به واحد خودش دسترسی دارد).
        has_broad_employee_permission = user.is_superuser or await self._has_permission(
            user, "notices.target.employee"
        )
        # اگر مجوز کلی نبود، بررسی مجوز سایت‌محور برای هرکدام از سایت‌ها
        if not has_broad_employee_permission:
            has_broad_employee_permission = employee_perm_sites is None or any(
                site.id in employee_perm_sites for site in all_sites
            )

        supervised_department_ids = sorted(
            {dept.id for dept in all_departments if dept.supervisor_user_id == user.id}
        )

        # تعیین دامنه هدف‌گیری پرسنل: نامحدود، محدود به واحدهای تحت سرپرستی، یا هیچ
        if has_broad_employee_permission:
            can_employee = True
            employee_target_department_ids: list[int] | None = None  # None یعنی بدون محدودیت
        elif supervised_department_ids:
            can_employee = True
            employee_target_department_ids = supervised_department_ids
        else:
            can_employee = False
            employee_target_department_ids = None

        # میان‌بر «ارسال به سرپرست واحد(ها)» — فقط برای کاربرانی که مجوز
        # گسترده‌تری از «فقط سرپرست بودن واحد خودشان» دارند (مثل HR/مدیر سایت/
        # مدیر میانی) نمایش داده می‌شود. برای سرپرستی که *فقط* سرپرست واحد
        # خودش است، این میان‌بر بی‌فایده و گمراه‌کننده است (چون تنها می‌تواند
        # همان واحد خودش را هدف بگیرد که با فیلدهای عادی هم در دسترس است)، پس
        # برای او خالی برمی‌گردد و در UI اصلاً نمایش داده نمی‌شود.
        supervisor_employees: list[dict] = []
        if has_broad_employee_permission:
            supervisor_user_ids = {
                dept.supervisor_user_id
                for dept in all_departments
                if dept.id in allowed_department_ids and dept.supervisor_user_id is not None
            }
            if supervisor_user_ids:
                result = await self.db.execute(
                    select(
                        Employee.id, Employee.first_name, Employee.last_name, Employee.personnel_code, Employee.site_id
                    )
                    .join(User, User.employee_id == Employee.id)
                    .where(User.id.in_(supervisor_user_ids))
                )
                # site_id: گروه‌بندی «مدیران واحد» به تفکیک سایت در فرم اطلاعیه
                supervisor_employees = [
                    {"id": r[0], "first_name": r[1], "last_name": r[2], "personnel_code": r[3], "site_id": r[4]}
                    for r in result.all()
                ]

        return {
            "can_target_all": can_all,
            "can_target_employee": can_employee,
            "employee_target_department_ids": employee_target_department_ids,
            "can_upload_payroll": can_upload_payroll,
            "can_upload_attendance_card": can_upload_attendance_card,
            "site_ids": sorted(allowed_site_ids),
            "department_ids": sorted(allowed_department_ids),
            "supervisor_employees": supervisor_employees,
        }

    async def resolve_employee_codes(self, user: User, codes: list[str]) -> dict:
        """
        «پیست چند کد پرسنلی» در فرم اطلاعیه: کدها ← پرسنل فعال که این کاربر اجازه‌ی ارسال اطلاعیه به آن‌ها را دارد
        (همان قاعده‌ی _can_target: notices.target.employee سایت پرسنل، یا سرپرست واحد او). کد خارج از محدوده مثل
        «پیدا نشد» برمی‌گردد تا مالک کد لو نرود. خروجی: {employees: [...], not_found: [...]}.
        """
        from app.core.family_rules import to_english_digits

        wanted: list[str] = []
        for raw in codes[:1000]:
            code = to_english_digits(str(raw)).strip()
            if code and code not in wanted:
                wanted.append(code)
        if not wanted:
            return {"employees": [], "not_found": []}
        rows = (
            await self.db.execute(
                select(Employee).where(
                    Employee.personnel_code.in_(wanted),
                    Employee.is_active.is_(True),
                    Employee.is_enabled.is_(True),
                )
            )
        ).scalars().all()
        allowed_sites = None if user.is_superuser else await get_sites_with_permission(
            self.db, user, "notices.target.employee"
        )
        supervised = set(
            (await self.db.execute(select(Department.id).where(Department.supervisor_user_id == user.id))).scalars().all()
        )
        found_codes: set[str] = set()
        employees = []
        for emp in sorted(rows, key=lambda e: wanted.index(e.personnel_code)):
            if not (
                allowed_sites is None or emp.site_id in allowed_sites or (emp.department_id in supervised)
            ):
                continue
            found_codes.add(emp.personnel_code)
            employees.append(
                {
                    "id": emp.id,
                    "first_name": emp.first_name,
                    "last_name": emp.last_name,
                    "personnel_code": emp.personnel_code,
                }
            )
        return {"employees": employees, "not_found": [c for c in wanted if c not in found_codes]}

    # ---------- حذف اطلاعیه ----------

    async def _check_report_site(self, notice_id: int, user: User, site_id: int | None) -> None:
        # Optional context from the filtered report. This never grants authority
        # and never changes the recipient set of a delete or resend.
        if site_id is None:
            return
        from app.models.site import Site
        if not user.is_superuser:
            allowed = await get_sites_with_permission(self.db, user, "notices.site_report")
            if allowed is not None and site_id not in allowed:
                raise NoticePermissionError("اجازه مشاهده گزارش این سایت را ندارید")
        reach = await self._notice_ids_reaching_sites([site_id])
        matches = select(Site.id).where(Site.id == site_id, reach.where(
            NoticeTarget.notice_id == notice_id).exists())
        if await self.db.scalar(matches) is None:
            raise NoticePermissionError("اطلاعیه در گزارش این سایت نیست. گزارش را دوباره دریافت کنید.")

    async def delete_notice(self, notice_id: int, current_user: User, *, report_site_id: int | None = None) -> Notice:
        """
        حذف Soft-Delete اطلاعیه و برگرداندن آن: فقط خودِ فرستنده یا superuser اجازه دارد. رکورد فیزیکی
        پاک نمی‌شود (تا آمار بازدید و گزارش دست‌نخورده بماند) — فقط is_deleted
        ثبت می‌شود که بلافاصله آن را از لیست دریافتی مخاطبان (list_for_user)
        کنار می‌گذارد، ولی در گزارش فرستنده/Admin با برچسب «حذف شده» باقی می‌ماند.
        خطا: ValueError اگر یافت نشود، NoticePermissionError اگر کاربر مجاز نباشد.
        """
        notice = await self.db.get(Notice, notice_id, with_for_update=True, populate_existing=True)
        if notice is None:
            raise ValueError("اطلاعیه یافت نشد")
        if notice.sender_id != current_user.id and not current_user.is_superuser:
            raise NoticePermissionError("شما اجازه حذف این اطلاعیه را ندارید")
        await self._check_report_site(notice_id, current_user, report_site_id)
        if notice.is_deleted:
            return notice  # از قبل حذف شده — اجرای دوباره بی‌اثر است
        if getattr(notice, "notice_type", None) == NoticeType.payroll:
            from app.services.payroll_matching import reverse
            await reverse(self.db,notice,current_user)
        notice.is_deleted = True
        notice.deleted_at = datetime.now(timezone.utc)
        # Retain the report and read receipts. All attachments, including published
        # ones, are removed in this transaction and released only after commit.
        await self.db.execute(delete(NoticeAttachment).where(NoticeAttachment.notice_id == notice_id))
        await self.db.commit()
        return notice

    # ---------- ثبت مشاهده ----------

    @staticmethod
    def _recipient_filters(notice_id: int, user: User):
        """
        آیا این اطلاعیه (منتشرشده، حذف‌نشده، در بازه‌ی اعتبار) به این کاربر می‌رسد؟ — همان قواعد مخاطب list_for_user
        (همه / سایت / واحد / خودِ پرسنل / نقش + «بعد از پیوستن پرسنل»)، ولی در یک کوئری با Subquery به‌جای خواندن
        جداگانه‌ی Employee و نقش‌ها. اطلاعیه‌ی ناموجود هم False.
        """
        now = datetime.now(timezone.utc)
        role_ids = select(UserRole.role_id).where(UserRole.user_id == user.id)
        target_conditions = [
            NoticeTarget.target_type == NoticeTargetType.all,
            and_(NoticeTarget.target_type == NoticeTargetType.role, NoticeTarget.target_id.in_(role_ids)),
        ]
        filters = [
            Notice.id == notice_id,
            Notice.status == NoticeStatus.published,
            Notice.is_deleted.is_(False),
            or_(Notice.publish_at.is_(None), Notice.publish_at <= now),
            or_(Notice.expire_at.is_(None), Notice.expire_at >= now),
        ]
        if user.employee_id is not None:
            employee_rows = select(Employee).where(Employee.id == user.employee_id)
            site_id = employee_rows.with_only_columns(Employee.site_id).scalar_subquery()
            department_id = employee_rows.with_only_columns(Employee.department_id).scalar_subquery()
            joined_at = employee_rows.with_only_columns(Employee.created_at).scalar_subquery()
            target_conditions += [
                and_(NoticeTarget.target_type == NoticeTargetType.site, NoticeTarget.target_id == site_id),
                and_(NoticeTarget.target_type == NoticeTargetType.department, NoticeTarget.target_id == department_id),
                and_(NoticeTarget.target_type == NoticeTargetType.employee, NoticeTarget.target_id == user.employee_id),
            ]
            # پرسنل اطلاعیه‌های پیش از ورودش را نمی‌بیند (بدون رکورد Employee: بدون این محدودیت، مثل list_for_user)
            filters.append(or_(joined_at.is_(None), func.coalesce(Notice.publish_at, Notice.created_at) >= joined_at))
        filters.append(Notice.id.in_(select(NoticeTarget.notice_id).where(or_(*target_conditions))))
        return filters

    async def _reaches_user(self, notice_id: int, user: User) -> bool:
        filters = self._recipient_filters(notice_id, user)
        result = await self.db.execute(select(Notice.id).where(*filters).limit(1))
        return result.scalar_one_or_none() is not None

    # ---------- پیوست تصویر/PDF اطلاعیه‌ی متنی (Migration 103) ----------

    async def attachments_meta(self, notice_ids: list[int]) -> dict[int, list[NoticeAttachmentOut]]:
        """فراداده‌ی پیوست‌های چند اطلاعیه با یک کوئری (بدون بایت‌ها): {notice_id: [پیوست‌ها به ترتیب آپلود]}."""
        if not notice_ids:
            return {}
        result = await self.db.execute(
            select(
                NoticeAttachment.id,
                NoticeAttachment.notice_id,
                NoticeAttachment.file_name,
                NoticeAttachment.content_type,
                NoticeAttachment.size_bytes,
            )
            .where(NoticeAttachment.notice_id.in_(notice_ids))
            .order_by(NoticeAttachment.id)
        )
        out: dict[int, list[NoticeAttachmentOut]] = {}
        for att_id, notice_id, name, ctype, size in result.all():
            out.setdefault(notice_id, []).append(
                NoticeAttachmentOut(id=att_id, file_name=name, content_type=ctype, size_bytes=size)
            )
        return out

    async def _notice_target_site_ids(self, notice_id: int) -> tuple[set[int], bool]:
        """
        سایت‌هایی که اطلاعیه به آن‌ها می‌رسد و اینکه آیا مقصد «سراسری» دارد (همه / نقش — که به سایت خاصی محدود نیست).
        سایت ← خودش، واحد ← سایت واحد، پرسنل ← سایت پرسنل.
        """
        rows = (
            await self.db.execute(
                select(NoticeTarget.target_type, NoticeTarget.target_id).where(NoticeTarget.notice_id == notice_id)
            )
        ).all()
        site_ids: set[int] = set()
        dept_ids: set[int] = set()
        emp_ids: set[int] = set()
        org_wide = False
        for ttype, tid in rows:
            if ttype in (NoticeTargetType.all, NoticeTargetType.role) or tid is None:
                org_wide = True
            elif ttype == NoticeTargetType.site:
                site_ids.add(tid)
            elif ttype == NoticeTargetType.department:
                dept_ids.add(tid)
            elif ttype == NoticeTargetType.employee:
                emp_ids.add(tid)
        if dept_ids:
            site_ids |= {
                sid for (sid,) in (await self.db.execute(select(Department.site_id).where(Department.id.in_(dept_ids)))).all()
            }
        if emp_ids:
            site_ids |= {
                sid for (sid,) in (await self.db.execute(select(Employee.site_id).where(Employee.id.in_(emp_ids)))).all()
            }
        return site_ids, org_wide

    async def _ensure_can_attach(self, notice: Notice, user: User) -> None:
        """
        افزودن/حذف پیوست: فقط فرستنده (یا superuser)، فقط روی پیش‌نویسِ حذف‌نشده‌ی متنی، و فقط با مجوز
        notices.attachments برای همه‌ی سایت‌های مخاطب (مقصد «همه» یا «نقش» → مجوز برای همه‌ی سایت‌ها).
        """
        if notice.sender_id != user.id and not user.is_superuser:
            raise NoticePermissionError("فقط فرستنده‌ی اطلاعیه می‌تواند پیوست آن را تغییر دهد")
        if notice.is_deleted or notice.status != NoticeStatus.draft or notice.notice_type != NoticeType.normal:
            raise NoticePermissionError("پیوست فقط پیش از انتشار اطلاعیه‌ی متنی قابل تغییر است")
        if user.is_superuser:
            return
        allowed = await get_sites_with_permission(self.db, user, ATTACHMENT_PERMISSION)
        if allowed is None:
            return
        site_ids, org_wide = await self._notice_target_site_ids(notice.id)
        if org_wide or not site_ids or not site_ids <= allowed:
            raise NoticePermissionError("اجازه‌ی افزودن پیوست به اطلاعیه برای همه‌ی مخاطبان این اطلاعیه را ندارید")

    async def add_attachment(self, notice_id: int, user: User, file_name: str | None, content: bytes) -> NoticeAttachmentOut:
        """
        یک تصویر/PDF به پیش‌نویس اطلاعیه اضافه می‌کند. نوع از بایت‌ها تشخیص داده می‌شود، تصویر دوباره ذخیره (متادیتا و
        محتوای جاسازی‌شده حذف، GIF/WEBP → JPEG/PNG) و PDF دارای اسکریپت/فایل جاسازی‌شده/رمز رد می‌شود.
        خطا: NoticePermissionError (403)، NoticeAttachmentError (400)، None اگر اطلاعیه نباشد → LookupError.
        """
        notice = await self.db.get(Notice, notice_id, with_for_update=True, populate_existing=True)
        if notice is None:
            raise LookupError("اطلاعیه یافت نشد")
        await self._ensure_can_attach(notice, user)
        if len(content) > ATTACHMENT_MAX_BYTES:
            raise NoticeAttachmentError("حجم هر فایل نباید بیشتر از ۱۰ مگابایت باشد.")
        count = await self.db.scalar(select(func.count(NoticeAttachment.id)).where(NoticeAttachment.notice_id == notice_id))
        if (count or 0) >= ATTACHMENT_MAX_COUNT:
            raise NoticeAttachmentError(f"حداکثر {ATTACHMENT_MAX_COUNT} فایل برای هر اطلاعیه مجاز است.")
        detected = sniff_content_type(content)
        if detected == "image/heic":
            raise NoticeAttachmentError(
                "عکس با فرمت HEIC (پیش‌فرض دوربین آیفون) پشتیبانی نمی‌شود؛ آن را به JPG تبدیل کنید یا از گوشی با فرمت JPG بفرستید."
            )
        if detected not in ATTACHMENT_ALLOWED_TYPES:
            raise NoticeAttachmentError(
                "محتوای این فایل تصویر یا PDF نیست (ممکن است فقط پسوندش تغییر کرده باشد)؛ فقط JPG، PNG، WEBP، GIF، BMP، TIFF یا PDF پذیرفته می‌شود."
            )
        try:
            content, detected = await asyncio.to_thread(sanitize_document, content, detected)
        except DocumentRejected as e:
            raise NoticeAttachmentError(str(e)) from e
        if len(content) > ATTACHMENT_MAX_BYTES:
            raise NoticeAttachmentError("حجم هر فایل نباید بیشتر از ۱۰ مگابایت باشد.")
        attachment = NoticeAttachment(
            notice_id=notice_id,
            file_name=sanitize_file_name(file_name, detected)[:160],
            content_type=detected,
            size_bytes=len(content),
            file_ref=await fs.save("notices", f"notice-{notice_id}", content, detected),
            uploaded_by_user_id=user.id,
        )
        self.db.add(attachment)
        await self.db.commit()
        return NoticeAttachmentOut(
            id=attachment.id, file_name=attachment.file_name, content_type=detected, size_bytes=attachment.size_bytes
        )

    async def delete_attachment(self, attachment_id: int, user: User) -> bool:
        """حذف پیوست از پیش‌نویس (فرستنده/superuser). خروجی False اگر پیوست نباشد."""
        row = (
            await self.db.execute(
                select(NoticeAttachment.id, NoticeAttachment.notice_id).where(NoticeAttachment.id == attachment_id)
            )
        ).first()
        if row is None:
            return False
        notice = await self.db.get(Notice, row.notice_id)
        if notice is None:
            return False
        if notice.sender_id != user.id and not user.is_superuser:
            raise NoticePermissionError("فقط فرستنده‌ی اطلاعیه می‌تواند پیوست آن را تغییر دهد")
        if notice.is_deleted or notice.status != NoticeStatus.draft:
            raise NoticePermissionError("پیوست فقط پیش از انتشار اطلاعیه قابل تغییر است")
        await self.db.execute(delete(NoticeAttachment).where(NoticeAttachment.id == attachment_id))
        await self.db.commit()
        return True

    async def can_view_notice_content(self, notice: Notice, user: User) -> bool:
        """
        چه کسی محتوای اطلاعیه (و پیوست‌هایش) را می‌بیند: فرستنده، superuser، مخاطب (اطلاعیه‌ی منتشرشده و حذف‌نشده
        که به او می‌رسد)، یا دارنده‌ی notices.view / notices.site_report سراسری یا برای یکی از سایت‌های مخاطب.
        """
        if notice.sender_id == user.id or user.is_superuser:
            return True
        if await self._reaches_user(notice.id, user):
            return True
        for code in ("notices.view", "notices.site_report"):
            sites = await get_sites_with_permission(self.db, user, code)
            if sites is None:
                return True
            if sites and await self.notice_reaches_any_site(notice.id, sites):
                return True
        return False

    async def get_attachment_for_download(self, attachment_id: int, user: User) -> NoticeAttachment | None:
        """پیوست با بایت‌ها، فقط اگر کاربر اجازه‌ی دیدن اطلاعیه‌اش را دارد؛ وگرنه None (Endpoint → 404 تا وجودش لو نرود)."""
        attachment = (
            await self.db.execute(
                select(NoticeAttachment).options(undefer(NoticeAttachment.data)).where(NoticeAttachment.id == attachment_id)
            )
        ).scalar_one_or_none()
        if attachment is None:
            return None
        notice = await self.db.get(Notice, attachment.notice_id)
        if notice is None:
            return None
        if notice.is_deleted:
            return None
        if not await self.can_view_notice_content(notice, user):
            return None
        return attachment

    async def received_notice(self, notice_id: int, user: User) -> NoticeOut | None:
        """One recipient-scoped query, without recipient lists, counts or file payloads."""
        from app.models.attendance_card_receipt import AttendanceCardReceipt
        sender = aliased(Employee)
        def mine(model):
            return select(model.id).where(model.notice_id == Notice.id, model.user_id == user.id).exists()

        def receipt(model, kind):
            if user.employee_id is None:
                return literal(False)
            return and_(Notice.notice_type == kind, select(model.id).where(
                model.notice_id == Notice.id, model.employee_id == user.employee_id).exists())

        att = NoticeAttachment
        stmt = (select(Notice, User.username, sender.first_name, sender.last_name, Department.name,
                       mine(NoticeRead), mine(NoticeArchive),
                       receipt(PayrollReceipt, NoticeType.payroll),
                       receipt(AttendanceCardReceipt, NoticeType.attendance_card),
                       att.id, att.file_name, att.content_type, att.size_bytes)
                .select_from(Notice)
                .outerjoin(User, User.id == Notice.sender_id)
                .outerjoin(sender, sender.id == User.employee_id)
                .outerjoin(Department, Department.id == sender.department_id)
                .outerjoin(att, att.notice_id == Notice.id)
                .where(*self._recipient_filters(notice_id, user))
                .order_by(att.id))
        rows = (await self.db.execute(stmt)).all()
        if not rows:
            return None
        n, username, first, last, dept, read, archived, payroll, attendance = rows[0][:9]
        files = [NoticeAttachmentOut(id=r[9], file_name=r[10], content_type=r[11], size_bytes=r[12])
                 for r in rows if r[9] is not None]
        return NoticeOut(id=n.id, sender_id=n.sender_id,
                         sender_name=" ".join(filter(None, (first, last))) or username or "—",
                         sender_department_name=dept, title=n.title, body=n.body, priority=n.priority,
                         status=n.status, notice_type=n.notice_type, publish_at=n.publish_at,
                         expire_at=n.expire_at, created_at=n.created_at, targets=[],
                         is_read=read, is_archived=archived, has_my_payroll_receipt=payroll,
                         has_my_attendance_card=attendance, attachment_items=files)

    async def mark_as_read(self, notice_id: int, user: User) -> bool:
        """Recheck visibility at write time. Keep the first read even with concurrent tabs."""
        visible = select(Notice.id, literal(user.id)).where(*self._recipient_filters(notice_id, user))
        stmt = (pg_insert(NoticeRead.__table__).from_select(["notice_id", "user_id"], visible)
                .on_conflict_do_nothing(index_elements=["notice_id", "user_id"])
                .returning(NoticeRead.id))
        created = await self.db.scalar(stmt)
        if created is None:
            return await self._reaches_user(notice_id, user)
        await self.db.commit()
        return True

    async def archive_notice(self, notice_id: int, user_id: int) -> None:
        """آرشیو کردن یک اطلاعیه توسط همین کاربر (اجرای دوباره بی‌اثر است) — کاملاً
        شخصی، روی نمایش این اطلاعیه برای بقیه گیرندگان هیچ اثری ندارد."""
        result = await self.db.execute(
            select(NoticeArchive).where(NoticeArchive.notice_id == notice_id, NoticeArchive.user_id == user_id)
        )
        if result.scalar_one_or_none() is not None:
            return  # از قبل آرشیو شده
        self.db.add(NoticeArchive(notice_id=notice_id, user_id=user_id))
        await self.db.commit()

    async def unarchive_notice(self, notice_id: int, user_id: int) -> None:
        """بازگرداندن یک اطلاعیه از آرشیو به صندوق عادی — فقط رکورد NoticeArchive
        خودِ همین کاربر حذف می‌شود."""
        result = await self.db.execute(
            select(NoticeArchive).where(NoticeArchive.notice_id == notice_id, NoticeArchive.user_id == user_id)
        )
        archive_row = result.scalar_one_or_none()
        if archive_row is None:
            return  # آرشیو نشده بود
        await self.db.delete(archive_row)
        await self.db.commit()

    # ---------- گزارش‌ها ----------

    async def _resolve_sender_details(self, sender_ids: set[int]) -> dict[int, dict]:
        """
        نام و نام واحد سازمانی فرستنده — برای نمایش «فرستنده: ... / واحد: ...»
        در انتهای هر اطلاعیه دریافتی. اگر فرستنده به یک Employee متصل نباشد
        (کاربر مدیریتی محض مثل admin) یا آن Employee واحدی نداشته باشد،
        department_name مقدار None می‌گیرد.
        """
        if not sender_ids:
            return {}
        result = await self.db.execute(
            select(User.id, User.username, Employee.first_name, Employee.last_name, Department.name)
            .outerjoin(Employee, Employee.id == User.employee_id)
            .outerjoin(Department, Department.id == Employee.department_id)
            .where(User.id.in_(sender_ids))
        )
        details: dict[int, dict] = {}
        for user_id, username, first_name, last_name, dept_name in result.all():
            details[user_id] = {
                "name": f"{first_name} {last_name}" if first_name else username,
                "department_name": dept_name,
            }
        return details

    async def _resolve_sender_names(self, sender_ids: set[int]) -> dict[int, str]:
        """نگاشت user_id به نام نمایشی فرستنده (نام پرسنل، یا username برای کاربران بدون پرسنل)."""
        if not sender_ids:
            return {}
        result = await self.db.execute(
            select(User.id, User.username, Employee.first_name, Employee.last_name)
            .outerjoin(Employee, Employee.id == User.employee_id)
            .where(User.id.in_(sender_ids))
        )
        names: dict[int, str] = {}
        for user_id, username, first_name, last_name in result.all():
            names[user_id] = f"{first_name} {last_name}" if first_name else username
        return names

    async def _describe_targets_batch(
        self, targets: list[NoticeTarget]
    ) -> dict[tuple[NoticeTargetType, int | None], NoticeTargetDescription]:
        """
        توصیف («کارخانه ۱» به‌جای site_id=۱) همه Target های داده‌شده را در چند
        Query دسته‌ای (یک Query به‌ازای هر نوع Target، نه به‌ازای هر Target) برمی‌گرداند.
        خروجی: نگاشت (target_type, target_id) به NoticeTargetDescription.
        """
        from app.models.site import Site  # پرهیز از Circular Import

        # جداسازی شناسه‌ها بر اساس نوع Target
        site_ids = {t.target_id for t in targets if t.target_type == NoticeTargetType.site}
        dept_ids = {t.target_id for t in targets if t.target_type == NoticeTargetType.department}
        emp_ids = {t.target_id for t in targets if t.target_type == NoticeTargetType.employee}
        role_ids = {t.target_id for t in targets if t.target_type == NoticeTargetType.role}

        # یک Query برای نام‌های هر نوع
        site_names: dict[int, str] = {}
        if site_ids:
            result = await self.db.execute(select(Site.id, Site.name).where(Site.id.in_(site_ids)))
            site_names = dict(result.all())

        dept_names: dict[int, str] = {}
        if dept_ids:
            result = await self.db.execute(select(Department.id, Department.name).where(Department.id.in_(dept_ids)))
            dept_names = dict(result.all())

        emp_labels: dict[int, str] = {}
        if emp_ids:
            result = await self.db.execute(
                select(Employee.id, Employee.first_name, Employee.last_name, Employee.personnel_code).where(
                    Employee.id.in_(emp_ids)
                )
            )
            emp_labels = {r[0]: f"{r[1]} {r[2]} ({r[3]})" for r in result.all()}  # «نام نام‌خانوادگی (کد پرسنلی)»

        role_names: dict[int, str] = {}
        if role_ids:
            result = await self.db.execute(select(Role.id, Role.name).where(Role.id.in_(role_ids)))
            role_names = dict(result.all())

        # ساخت برچسب هر Target یکتا؛ در نبود رکورد مقصد، برچسب جایگزین با شناسه
        descriptions: dict[tuple[NoticeTargetType, int | None], NoticeTargetDescription] = {}
        for t in targets:
            key = (t.target_type, t.target_id)
            if key in descriptions:
                continue
            if t.target_type == NoticeTargetType.all:
                label = "کل سازمان"
            elif t.target_type == NoticeTargetType.site:
                label = site_names.get(t.target_id, f"سایت #{t.target_id}")
            elif t.target_type == NoticeTargetType.department:
                label = dept_names.get(t.target_id, f"واحد #{t.target_id}")
            elif t.target_type == NoticeTargetType.employee:
                label = emp_labels.get(t.target_id, f"پرسنل #{t.target_id}")
            elif t.target_type == NoticeTargetType.role:
                label = role_names.get(t.target_id, f"نقش #{t.target_id}")
            else:
                label = "نامشخص"
            descriptions[key] = NoticeTargetDescription(target_type=t.target_type, target_id=t.target_id, label=label)
        return descriptions

    async def _resolve_audience_counts_batch(self, notices: list[Notice]) -> dict[int, int]:
        """
        تعداد مخاطبان هر اطلاعیه را برمی‌گرداند — با یک Query دسته‌ای به‌ازای هر
        نوع Target (نه به‌ازای هر Target/هر اطلاعیه جداگانه). مجموعه کاربران هر
        Target یکتا (مثلاً همان site_id) فقط یک‌بار محاسبه و در بین اطلاعیه‌هایی
        که آن Target را مشترک دارند بازاستفاده می‌شود.
        """
        unique_keys = {(t.target_type, t.target_id) for n in notices for t in n.targets}
        # مجموعه کاربران هر Target یکتا
        user_ids_by_key: dict[tuple[NoticeTargetType, int | None], set[int]] = {}

        if (NoticeTargetType.all, None) in unique_keys:
            result = await self.db.execute(select(User.id).where(User.is_active.is_(True)))
            user_ids_by_key[(NoticeTargetType.all, None)] = {row[0] for row in result.all()}

        # کاربران هر سایت (پرسنل فعال و فعال‌شده)، گروه‌بندی بر اساس site_id
        site_ids = {tid for (ttype, tid) in unique_keys if ttype == NoticeTargetType.site}
        if site_ids:
            result = await self.db.execute(
                select(Employee.site_id, User.id)
                .join(Employee, Employee.id == User.employee_id)
                .where(
                    Employee.site_id.in_(site_ids),
                    Employee.is_active.is_(True),
                    Employee.is_enabled.is_(True),
                )
            )
            grouped: dict[int, set[int]] = {}
            for site_id, user_id in result.all():
                grouped.setdefault(site_id, set()).add(user_id)
            for site_id in site_ids:
                user_ids_by_key[(NoticeTargetType.site, site_id)] = grouped.get(site_id, set())

        # کاربران هر واحد، گروه‌بندی بر اساس department_id
        dept_ids = {tid for (ttype, tid) in unique_keys if ttype == NoticeTargetType.department}
        if dept_ids:
            result = await self.db.execute(
                select(Employee.department_id, User.id)
                .join(Employee, Employee.id == User.employee_id)
                .where(
                    Employee.department_id.in_(dept_ids),
                    Employee.is_active.is_(True),
                    Employee.is_enabled.is_(True),
                )
            )
            grouped = {}
            for dept_id, user_id in result.all():
                grouped.setdefault(dept_id, set()).add(user_id)
            for dept_id in dept_ids:
                user_ids_by_key[(NoticeTargetType.department, dept_id)] = grouped.get(dept_id, set())

        # کاربر متصل به هر پرسنل (پرسنل بدون کاربر → مجموعه خالی)
        emp_ids = {tid for (ttype, tid) in unique_keys if ttype == NoticeTargetType.employee}
        if emp_ids:
            result = await self.db.execute(
                select(Employee.id, User.id).join(User, User.employee_id == Employee.id).where(Employee.id.in_(emp_ids))
            )
            for emp_id, user_id in result.all():
                user_ids_by_key[(NoticeTargetType.employee, emp_id)] = {user_id}
            for emp_id in emp_ids:
                user_ids_by_key.setdefault((NoticeTargetType.employee, emp_id), set())

        # دارندگان هر نقش (Target های تاریخی نوع role)
        role_ids = {tid for (ttype, tid) in unique_keys if ttype == NoticeTargetType.role}
        if role_ids:
            result = await self.db.execute(
                select(UserRole.role_id, UserRole.user_id).where(UserRole.role_id.in_(role_ids))
            )
            grouped = {}
            for role_id, user_id in result.all():
                grouped.setdefault(role_id, set()).add(user_id)
            for role_id in role_ids:
                user_ids_by_key[(NoticeTargetType.role, role_id)] = grouped.get(role_id, set())

        # تعداد مخاطب هر اطلاعیه = اندازه اجتماع کاربران Target هایش (بدون شمارش تکراری)
        counts: dict[int, int] = {}
        for notice in notices:
            union_ids: set[int] = set()
            for t in notice.targets:
                union_ids |= user_ids_by_key.get((t.target_type, t.target_id), set())
            counts[notice.id] = len(union_ids)
        return counts

    async def count_published_this_week(self, site_ids: set[int] | None = None) -> int:
        """
        تعداد اطلاعیه‌های منتشرشده در ۷ روز اخیر (نه فقط اطلاعیه‌های کاربر جاری) — برای کارت آمار داشبورد Admin.
        site_ids: اگر داده شود فقط اطلاعیه‌هایی که به این سایت‌ها می‌رسند (None = کل سیستم).
        """
        from datetime import timedelta

        week_ago = datetime.now(timezone.utc) - timedelta(days=7)
        stmt = select(func.count()).select_from(Notice).where(
            Notice.status == NoticeStatus.published,
            Notice.is_deleted.is_(False),
            Notice.publish_at >= week_ago,
        )
        if site_ids is not None:
            reach = await self._notice_ids_reaching_sites(list(site_ids))
            if reach is None:
                return 0
            stmt = stmt.where(Notice.id.in_(reach))
        result = await self.db.execute(stmt)
        return result.scalar_one()

    async def get_detailed_notices(
        self, sender_id: int | None = None, limit: int = 10, offset: int = 0
    ) -> tuple[list[NoticeDetailOut], int]:
        """
        یک صفحه از گزارش اطلاعیه‌ها (نام فرستنده، توصیف مقصدها، آمار بازدید).
        اگر sender_id داده شود فقط اطلاعیه‌های همان فرستنده («ارسالی من»)،
        وگرنه همه اطلاعیه‌های سیستم (گزارش کامل Admin). Pagination در سطح SQL
        انجام می‌شود و فقط همین صفحه، با Query های دسته‌ای (نه N+1)، پردازش می‌شود.
        خروجی: (لیست اطلاعیه‌های همین صفحه, تعداد کل اطلاعیه‌ها).
        """
        base_stmt = select(Notice)
        if sender_id is not None:
            base_stmt = base_stmt.where(Notice.sender_id == sender_id)
        return await self._build_detailed_notices_page(base_stmt, limit, offset)

    async def get_detailed_notices_for_sites(
        self, site_ids: list[int], limit: int = 10, offset: int = 0
    ) -> tuple[list[NoticeDetailOut], int]:
        """
        مثل get_detailed_notices، ولی به‌جای فیلتر بر اساس فرستنده، بر اساس
        این‌که آیا اطلاعیه به یکی از این Site ها می‌رسد فیلتر می‌کند — برای
        «گزارش اطلاعیه‌های سایت من» (مجوز notices.site_report) که هر
        فرستنده‌ای، نه فقط خودِ بیننده گزارش، به همان سایت فرستاده. شامل ۴ حالت هدف‌گیری:
        Broadcast کامل (all)، مستقیم همان Site، یک واحد داخل همان Site، یا
        یک پرسنل داخل همان Site. هدف‌گیری بر اساس نقش (role) عمداً پوشش داده
        نمی‌شود — چون تشخیص «آیا دارندگان این نقش شامل پرسنل این Site هم
        می‌شوند» نیازمند Join پیچیده‌تری است، و این گزارش خودش اصلاً مجوز
        هدف‌گیری بر اساس نقش را ندارد.
        """
        reach = await self._notice_ids_reaching_sites(site_ids)
        if reach is None:
            return [], 0
        base_stmt = select(Notice).where(Notice.id.in_(reach))
        return await self._build_detailed_notices_page(base_stmt, limit, offset)

    async def _notice_ids_reaching_sites(self, site_ids: list[int]):
        """
        زیرکوئری شناسه‌ی اطلاعیه‌هایی که به یکی از این سایت‌ها می‌رسند (همه، خود سایت، واحدِ سایت یا پرسنلِ سایت)؛
        هدف‌گیری بر اساس نقش حساب نمی‌شود. فهرست سایت خالی → None (هیچ اطلاعیه‌ای).
        """
        if not site_ids:
            return None

        # Keep membership in SQL. Avoid materializing every employee and department
        # in Python and sending their IDs back for both count and page queries.
        return select(NoticeTarget.notice_id).where(or_(
            NoticeTarget.target_type == NoticeTargetType.all,
            and_(NoticeTarget.target_type == NoticeTargetType.site,
                 NoticeTarget.target_id.in_(site_ids)),
            and_(NoticeTarget.target_type == NoticeTargetType.department,
                 NoticeTarget.target_id.in_(select(Department.id).where(Department.site_id.in_(site_ids)))),
            and_(NoticeTarget.target_type == NoticeTargetType.employee,
                 NoticeTarget.target_id.in_(select(Employee.id).where(Employee.site_id.in_(site_ids)))),
        ))

    async def _build_detailed_notices_page(self, base_stmt, limit: int, offset: int) -> tuple[list[NoticeDetailOut], int]:
        """بخش مشترک get_detailed_notices و get_detailed_notices_for_sites —
        صفحه‌بندی، پردازش دسته‌ای (نه N+1)، و ساخت خروجی نهایی.
        ورودی: کوئری پایه select(Notice). خروجی: (NoticeDetailOut های صفحه، تعداد کل)."""

        # تعداد کل نتایج کوئری پایه
        total = (
            await self.db.execute(select(func.count()).select_from(base_stmt.subquery()))
        ).scalar_one()

        # اطلاعیه‌های صفحه جاری با Target ها
        stmt = (
            base_stmt.options(selectinload(Notice.targets))
            .order_by(Notice.created_at.desc(), Notice.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.db.execute(stmt)
        notices = list(result.scalars().unique().all())
        if not notices:
            return [], total

        sender_names = await self._resolve_sender_names({n.sender_id for n in notices})

        # شمارش بازدیدها برای همین صفحه در یک Query
        notice_ids = [n.id for n in notices]
        read_result = await self.db.execute(
            select(NoticeRead.notice_id, func.count(NoticeRead.id))
            .where(NoticeRead.notice_id.in_(notice_ids))
            .group_by(NoticeRead.notice_id)
        )
        read_counts = dict(read_result.all())

        # توصیف Target ها و تعداد مخاطبان به‌صورت دسته‌ای
        all_targets = [t for n in notices for t in n.targets]
        target_descriptions_by_key = await self._describe_targets_batch(all_targets)
        audience_counts = await self._resolve_audience_counts_batch(notices)
        attachments_by_notice = await self.attachments_meta(notice_ids)

        # ساخت خروجی نهایی هر اطلاعیه
        detailed: list[NoticeDetailOut] = []
        for notice in notices:
            target_descriptions = [
                target_descriptions_by_key[(t.target_type, t.target_id)] for t in notice.targets
            ]
            detailed.append(
                NoticeDetailOut(
                    id=notice.id,
                    title=notice.title,
                    body=notice.body,
                    priority=notice.priority,
                    status=notice.status,
                    notice_type=notice.notice_type,
                    sender_id=notice.sender_id,
                    sender_name=sender_names.get(notice.sender_id, "—"),
                    created_at=notice.created_at,
                    publish_at=notice.publish_at,
                    targets=target_descriptions,
                    audience_count=audience_counts.get(notice.id, 0),
                    read_count=read_counts.get(notice.id, 0),
                    is_deleted=notice.is_deleted,
                    deleted_at=notice.deleted_at,
                    # پیوست اطلاعیه‌ی حذف‌شده برای گزارش‌گیرنده قابل دانلود نیست؛ در گزارش هم نمایش داده نمی‌شود
                    attachment_items=[] if notice.is_deleted else attachments_by_notice.get(notice.id, []),
                )
            )
        return detailed, total

    async def notice_reaches_any_site(self, notice_id: int, site_ids: set[int]) -> bool:
        """
        آیا این اطلاعیه مشخص به حداقل یکی از این سایت‌ها می‌رسد — برای اجازه
        «چه کسانی دیده‌اند» به کسی که notices.site_report دارد (نه فقط
        فرستنده/Admin واقعی)، همان منطق get_detailed_notices_for_sites ولی
        محدود به یک اطلاعیه مشخص. خروجی: True/False.
        """
        targets_result = await self.db.execute(
            select(NoticeTarget.target_type, NoticeTarget.target_id).where(NoticeTarget.notice_id == notice_id)
        )
        targets = targets_result.all()

        # کافی است یکی از Target ها به یکی از سایت‌ها برسد
        department_ids: set[int] = set()
        employee_ids: set[int] = set()
        for target_type, target_id in targets:
            if target_type == NoticeTargetType.all:
                return True
            if target_type == NoticeTargetType.site and target_id in site_ids:
                return True
            if target_type == NoticeTargetType.department:
                department_ids.add(target_id)
            elif target_type == NoticeTargetType.employee:
                employee_ids.add(target_id)

        # واحدها/پرسنل هدف با یک کوئری IN برای هر نوع (به‌جای db.get برای هر Target)
        if department_ids:
            dept_result = await self.db.execute(
                select(Department.site_id).where(Department.id.in_(department_ids))
            )
            if any(row[0] in site_ids for row in dept_result.all()):
                return True
        if employee_ids:
            employee_result = await self.db.execute(select(Employee.site_id).where(Employee.id.in_(employee_ids)))
            if any(row[0] in site_ids for row in employee_result.all()):
                return True
        return False

    async def get_notice_readers(self, notice_id: int, *, unread=False, sites=None) -> list[NoticeReaderOut]:
        """مخاطبان ندیده یا خوانندگان ثبت‌شده، محدود به سایت‌های مجاز گزارش."""
        query = (select(User.id.label("user_id"), User.username, Employee.id.label("employee_id"),
                        Employee.first_name, Employee.last_name, Employee.personnel_code, NoticeRead.read_at)
                 .select_from(User).outerjoin(Employee, Employee.id == User.employee_id))
        read_match = and_(NoticeRead.user_id == User.id, NoticeRead.notice_id == notice_id)
        if unread:
            notice = await self.db.scalar(select(Notice).options(selectinload(Notice.targets))
                                          .where(Notice.id == notice_id))
            audience = await self._resolve_audience_user_ids(notice)
            query = (query.outerjoin(NoticeRead, read_match)
                     .where(User.id.in_(audience), NoticeRead.user_id.is_(None),
                            or_(Employee.id.is_(None), Employee.created_at <= (notice.publish_at or notice.created_at)))
                     .order_by(Employee.last_name, Employee.first_name, User.id))
        else:
            query = query.join(NoticeRead, read_match).order_by(NoticeRead.read_at, User.id)
        if sites is not None:
            query = query.where(Employee.site_id.in_(sites))
        rows = await self.db.execute(query)
        return [NoticeReaderOut(**row) for row in rows.mappings()]

    async def resend_push(self, notice_id: int, current_user: User, *, report_site_id: int | None = None) -> int:
        """
        ارسال دوباره Push — فقط خودِ Push (نه خودِ اطلاعیه، که هیچ تغییری
        نمی‌کند)، و فقط به کسانی که هنوز این اطلاعیه را باز نکرده‌اند (نه
        کل مخاطبان اولیه — تا کسانی که دیده‌اند دوباره اعلان نگیرند).

        فقط خودِ فرستنده یا superuser اجازه دارد — دقیقاً همان مجوز حذف.

        عدد برگشتی، تعداد نفراتی است که Push برایشان ارسال شد (نه لزوماً
        تعداد کسانی که واقعاً دریافت کردند — Web Push هیچ تأییدیه تحویل
        واقعی به سرور برنمی‌گرداند).
        خطا: ValueError اگر یافت نشود، NoticePermissionError اگر مجاز نباشد یا اطلاعیه حذف شده باشد.
        """
        result = await self.db.execute(
            select(Notice).options(selectinload(Notice.targets)).where(Notice.id == notice_id)
        )
        notice = result.scalar_one_or_none()
        if notice is None:
            raise ValueError("اطلاعیه یافت نشد")
        if notice.sender_id != current_user.id and not current_user.is_superuser:
            raise NoticePermissionError("شما اجازه ارسال مجدد اعلان این اطلاعیه را ندارید")
        await self._check_report_site(notice_id, current_user, report_site_id)
        if notice.is_deleted:
            raise NoticePermissionError("این اطلاعیه حذف شده — امکان ارسال مجدد اعلان نیست")

        now = datetime.now(timezone.utc)
        if (notice.status != NoticeStatus.published or
                (notice.publish_at and notice.publish_at > now) or
                (notice.expire_at and notice.expire_at < now)):
            raise NoticePermissionError("فقط اطلاعیه منتشرشده و معتبر قابل ارسال مجدد است")

        # مخاطبان فعلی منهای کسانی که اطلاعیه را دیده‌اند
        full_audience = await self._resolve_audience_user_ids(notice)

        read_result = await self.db.execute(
            select(NoticeRead.user_id).where(NoticeRead.notice_id == notice_id)
        )
        already_read_ids = {row[0] for row in read_result.all()}

        unread_user_ids = full_audience - already_read_ids
        if not unread_user_ids:
            return 0

        # The resend is durable before the API returns; it is not a delivery receipt.
        await enqueue_notice_push(self.db, notice, user_ids=unread_user_ids, resend=True)
        await self.db.commit()
        return len(unread_user_ids)
