"""
سرویس ماژول «بیمه تکمیلی».

این سرویس تمام عملیات دیتابیسی ماژول را انجام می‌دهد:
- خواندن/ذخیره تنظیمات ماژول (فعال/غیرفعال، جدول نرخ، نکات) در جدول system_settings
- ساخت نمای اطلاعات پرسنلی و وضعیت ثبت‌نام هر فرد
- آپلود، دانلود و حذف مدارک کفالت (فایل‌ها به‌صورت bytea در دیتابیس پرتال)
- ثبت/ویرایش فرم ثبت‌نام (اعتبارسنجی با core/insurance_rules و جایگزینی کامل اعضا)
- فهرست، جزئیات و خروجی Excel برای مدیران
- پاک‌سازی مدارک آپلودشده‌ای که هرگز به فرم نهایی متصل نشده‌اند
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from app.services import file_store as fs
from app.core.text_normalize import normalize_search_text
from app.core import insurance_rules as rules
from app.services import insurance_periods as periods
from app.core.document_sanitizer import DocumentRejected, sanitize_document, sanitize_file_name
from app.core.document_sanitizer import sniff_content_type as _sniff_content_type
from app.models.employee import Department, Employee
from app.models.insurance import (
    InsuranceDocument,
    InsuranceMember,
    InsuranceRegistration,
    InsuranceRegistrationGrant,
    InsuranceSiteSetting,
)
from app.models.notice import Notice, NoticePriority, NoticeStatus, NoticeTarget, NoticeTargetType, NoticeType
from app.models.site import Site
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.schemas.insurance import (
    InsuranceEmployeeOut,
    InsuranceListItemOut,
    InsuranceListOut,
    InsuranceRegistrationIn,
)

logger = logging.getLogger(__name__)

# کلید رکورد تنظیمات ماژول در جدول system_settings؛ مقدار آن JSON با کلیدهای
# enabled / rate_table / notes است.
SETTINGS_KEY = "insurance_settings"
INVOICE_GUIDE_MAX = 20000  # راهنمای پیگیری فاکتورها

# مدرکی که قبل از ثبت نهایی فرم آپلود می‌شود به یک عضو موقت با
# member_type="pending" وصل می‌شود. اگر این عضو موقت بیش از این تعداد ساعت
# بماند (یعنی فرم هرگز ثبت نشده)، زمان‌بند آن را همراه مدرکش پاک می‌کند.
PENDING_MAX_AGE_HOURS = 24
# حداکثر تعداد مدرک آپلودشده‌ای که هنوز در فرم ثبت نشده (جلوگیری از پر کردن دیتابیس با آپلود پشت‌سرهم)
MAX_PENDING_DOCUMENTS = 10

# اطلاعیه‌ی رد مدرک: متن پیش‌فرض (قابل ویرایش در تنظیمات)؛ «{نام عضو}» با نام و نام خانوادگی عضو جایگزین می‌شود
MEMBER_NAME_PLACEHOLDER = "{نام عضو}"
DEFAULT_REJECT_NOTICE_TITLE = "مدرک بیمه تکمیلی تأیید نشد"
DEFAULT_REJECT_NOTICE_BODY = (
    "مدرک ارائه‌شده برای {نام عضو} مورد تأیید نیست. "
    "لطفاً جهت پیگیری علت رد مدارک به واحد منابع انسانی مراجعه نمائید."
)
REJECT_TITLE_MAX = 255
REJECT_BODY_MAX = 2000


class InsuranceError(Exception):
    """خطای قابل نمایش به کاربر (پیام فارسی در متن استثنا)."""


class InsuranceDisabledError(InsuranceError):
    """وقتی ماژول از پنل غیرفعال شده و عملیات ثبت/آپلود مجاز نیست."""


class InsuranceService:
    """عملیات ماژول بیمه تکمیلی روی یک نشست دیتابیس (AsyncSession)."""

    def __init__(self, db: AsyncSession, contract_id=None):
        self.cid = contract_id
        self.db = db

    # ---------- تنظیمات ----------

    async def get_settings(self) -> dict:
        """
        تنظیمات ماژول را از system_settings می‌خواند.
        خروجی: rate_table / notes / متن‌های اطلاعیه‌ی رد (سراسری)؛ اگر رکوردی نباشد یا JSON آن خراب/ناقص باشد،
        مقدارهای پیش‌فرض insurance_rules برمی‌گردد. فعال/غیرفعال بودن سایتی است (insurance_site_settings).
        """
        row = await self.db.get(SystemSetting, SETTINGS_KEY)
        stored: dict = {}
        if row is not None:
            try:
                stored = json.loads(row.value) or {}
            except (ValueError, TypeError):
                stored = {}  # مقدار خراب در دیتابیس → مثل نبودن رکورد رفتار می‌شود
        return {
            "rate_table": self._sanitize_rate_table(stored.get("rate_table")) or rules.DEFAULT_RATE_TABLE,
            "notes": self._sanitize_notes(stored.get("notes")) or list(rules.DEFAULT_NOTES),
            **{key: str(stored.get(key) or "").strip() or default
               for key, default in periods.CHANGE_DEFAULTS.items()},
            "reject_notice_title": (
                str(stored.get("reject_notice_title") or "").strip() or DEFAULT_REJECT_NOTICE_TITLE
            )[:REJECT_TITLE_MAX],
            "reject_notice_body": (
                str(stored.get("reject_notice_body") or "").strip() or DEFAULT_REJECT_NOTICE_BODY
            )[:REJECT_BODY_MAX],
            "invoice_guide": str(stored.get("invoice_guide") or "").strip()[:INVOICE_GUIDE_MAX],
        }

    async def update_settings(self, patch: dict) -> dict:
        """
        بخشی از تنظیمات را تغییر می‌دهد و کل تنظیمات جدید را برمی‌گرداند.
        فقط کلیدهایی که در patch مقدار غیر None دارند اعمال می‌شوند؛ جدول نرخ
        نامعتبر باعث خطای InsuranceError می‌شود.
        """
        current = await self.get_settings()
        if patch.get("rate_table") is not None or patch.get("notes") is not None:
            if any(
                not periods.undated(c) and periods.parse(c.config["opens"]) <= periods.today()
                for c in await periods.contracts(self.db)
            ):
                raise InsuranceError("نرخ و توضیحات دوره اولیه پس از آغاز دوره جدید برای حفظ سوابق قفل شده‌اند.")
        if patch.get("rate_table") is not None:
            table = self._sanitize_rate_table(patch["rate_table"])
            if table is None:
                raise InsuranceError("جدول نرخ نامعتبر است.")
            current["rate_table"] = table
        if patch.get("notes") is not None:
            current["notes"] = self._sanitize_notes(patch["notes"]) or []
        for key, default in periods.CHANGE_DEFAULTS.items():
            if patch.get(key) is not None:
                value = patch[key].strip()
                if key.startswith("change_rejected_") and "{مهلت ویرایش}" in value:
                    raise InsuranceError("مهلت ویرایش فقط برای اطلاعیه تأیید قابل استفاده است.")
                current[key] = value or default
        # متن خالی = برگشت به متن پیش‌فرض
        if patch.get("reject_notice_title") is not None:
            current["reject_notice_title"] = (
                str(patch["reject_notice_title"]).strip()[:REJECT_TITLE_MAX] or DEFAULT_REJECT_NOTICE_TITLE
            )
        if patch.get("reject_notice_body") is not None:
            current["reject_notice_body"] = (
                str(patch["reject_notice_body"]).strip()[:REJECT_BODY_MAX] or DEFAULT_REJECT_NOTICE_BODY
            )
        # راهنمای پیگیری فاکتورها؛ متن خالی = بدون راهنما (صفحه‌ی پرسنل پیام «هنوز نوشته نشده» نشان می‌دهد)
        if patch.get("invoice_guide") is not None:
            current["invoice_guide"] = str(patch["invoice_guide"]).strip()[:INVOICE_GUIDE_MAX]
        # ذخیره: رکورد موجود به‌روز می‌شود، وگرنه رکورد جدید ساخته می‌شود
        row = await self.db.get(SystemSetting, SETTINGS_KEY)
        if row is None:
            self.db.add(SystemSetting(key=SETTINGS_KEY, value=json.dumps(current, ensure_ascii=False)))
        else:
            row.value = json.dumps(current, ensure_ascii=False)
        await self.db.commit()
        return current

    @staticmethod
    def _sanitize_rate_table(value) -> dict | None:
        """
        ساختار جدول نرخ ورودی را پاک‌سازی می‌کند و نسخه‌ی امن آن را برمی‌گرداند.
        سطرهای بدون برچسب سن یا با مبلغ غیرعددی حذف می‌شوند، متن‌ها کوتاه می‌شوند
        و حداکثر ۵۰ سطر نگه داشته می‌شود. اگر ساختار یا همه‌ی سطرها نامعتبر باشند
        None برمی‌گردد.
        """
        if not isinstance(value, dict):
            return None
        rows_in = value.get("rows")
        if not isinstance(rows_in, list):
            return None
        rows = []
        for r in rows_in[:50]:
            if not isinstance(r, dict):
                continue
            label = str(r.get("age_label") or "").strip()[:60]
            try:
                non_dep = int(r.get("non_dependent") or 0)
                dep = int(r.get("dependent") or 0)
            except (TypeError, ValueError):
                continue  # مبلغ غیرعددی → این سطر نادیده گرفته می‌شود
            if label:
                row = {"age_label": label, "non_dependent": max(0, non_dep), "dependent": max(0, dep)}
                # بازه‌ی سنی عددی (اختیاری؛ برای مبلغ حق بیمه در خروجی Excel). خالی = حدس از متن برچسب
                for key in ("age_from", "age_to"):
                    raw = r.get(key)
                    if raw is None or str(raw).strip() == "":
                        continue
                    try:
                        row[key] = max(0, min(150, int(rules.to_english_digits(str(raw)).strip())))
                    except (TypeError, ValueError):
                        continue
                rows.append(row)
        if not rows:
            return None
        # عنوان ستون‌ها و واحد پول با مقدار پیش‌فرض در صورت خالی بودن
        return {
            "unit": str(value.get("unit") or "تومان").strip()[:20],
            "age_header": str(value.get("age_header") or "سن").strip()[:40],
            "non_dependent_header": str(value.get("non_dependent_header") or "غیر تحت تکفل").strip()[:40],
            "dependent_header": str(value.get("dependent_header") or "تحت تکفل").strip()[:40],
            "rows": rows,
        }

    @staticmethod
    def _sanitize_notes(value) -> list[str] | None:
        """
        فهرست نکات (کادر آبی) را پاک‌سازی می‌کند: هر مورد به رشته‌ی حداکثر ۵۰۰
        کاراکتری تبدیل می‌شود، موارد خالی حذف می‌شوند و حداکثر ۳۰ مورد می‌ماند.
        متن ساده است؛ نشانه‌های **پررنگ** و __زیرخط__ در فرانت رندر می‌شوند.
        """
        if not isinstance(value, list):
            return None
        return [str(n).strip()[:500] for n in value[:30] if str(n).strip()]

    # ---------- وضعیت شخصی ----------

    @staticmethod
    def employee_view(employee: Employee) -> InsuranceEmployeeOut:
        """
        از رکورد پرسنل، اطلاعات لازم برای فرم بیمه را می‌سازد.
        کد ملی و موبایل نرمال می‌شوند (ارقام فارسی → انگلیسی) و فهرست missing
        نام فیلدهایی را دارد که در پرتال خالی‌اند و بدون آن‌ها ثبت‌نام ممکن نیست.
        """
        missing = []
        if not employee.national_code:
            missing.append("کد ملی")
        if not employee.birth_date_jalali:
            missing.append("تاریخ تولد")
        if not employee.hire_date_jalali:
            missing.append("تاریخ استخدام")
        if employee.gender not in (rules.GENDER_MALE, rules.GENDER_FEMALE):
            missing.append("جنسیت")
        return InsuranceEmployeeOut(
            personnel_code=employee.personnel_code,
            first_name=employee.first_name,
            last_name=employee.last_name,
            national_id=rules.normalize_national_id(employee.national_code) if employee.national_code else None,
            mobile=rules.normalize_mobile(employee.mobile) if employee.mobile else None,
            birth_date=employee.birth_date_jalali,
            employment_date=employee.hire_date_jalali,
            gender=employee.gender,
            missing=missing,
        )

    async def get_registration(self, employee_id: int) -> InsuranceRegistration | None:
        """ثبت‌نام یک پرسنل را همراه اعضا و مدرک هر عضو می‌خواند؛ اگر نباشد None."""
        result = await self.db.execute(
            select(InsuranceRegistration)
            .options(selectinload(InsuranceRegistration.members).selectinload(InsuranceMember.document))
            .where(
                InsuranceRegistration.employee_id == employee_id,
                InsuranceRegistration.contract_id == (self.cid or 1),
            )
            # جلسه expire_on_commit=False دارد؛ بدون populate_existing، بعد از ذخیره
            # فهرست اعضای قبلی (حذف‌شده) از identity map برمی‌گشت و تغییرات تا رفرش دیده نمی‌شد
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def my_status(self, employee: Employee | None) -> dict:
        """
        داده‌ی کامل صفحه‌ی بیمه برای کاربر جاری را می‌سازد: وضعیت فعال بودن،
        اطلاعات پرسنلی، ثبت‌نام قبلی (اگر باشد)، جدول نرخ، نکات و فهرست‌های ثابت
        (بانک‌ها، انواع حساب، انواع عضو). اگر کاربر به پرسنلی وصل نباشد
        employee و registration خالی برمی‌گردند.
        """
        settings = None
        info = registration = previous = None
        if employee:
            c, info, registration, previous = await periods.personal(self, employee)
            if c is not None and not periods.undated(c):
                settings = c.config
        settings = settings or await self.get_settings()
        if previous is not None:
            from app.schemas.insurance import InsuranceRegistrationOut
            previous = InsuranceRegistrationOut.model_validate(previous, from_attributes=True)
            for member in previous.members:
                member.document = None
                member.document_rejected_at = None
        return {
            "period": info,
            "previous": previous,
            "enabled": bool(info and info["enabled"]),
            "grant_ends_at": info["deadline"] if info else None,
            "employee": self.employee_view(employee) if employee else None,
            "registration": registration,
            "rate_table": settings["rate_table"],
            "notes": settings["notes"],
            "bank_codes": rules.BANK_CODES,
            "account_types": rules.ACCOUNT_TYPES,
            # کلید gender هر نوع عضو فقط برای اعتبارسنجی سرور است و به کلاینت نمی‌رود
            "member_types": {
                k: {kk: vv for kk, vv in v.items() if kk != "gender"} for k, v in rules.MEMBER_TYPES.items()
            },
        }

    # ---------- مدارک ----------

    async def upload_document(
        self, employee: Employee, file_name: str, content_type: str, content: bytes
    ) -> InsuranceDocument:
        """
        یک فایل مدرک را برای پرسنل ذخیره می‌کند و رکورد مدرک را برمی‌گرداند.
        ورودی: پرسنل، نام فایل، نوع اعلام‌شده توسط کلاینت (استفاده نمی‌شود) و بایت‌ها.
        فایل به یک عضو موقت (pending) در ثبت‌نام همین پرسنل وصل می‌شود تا هنگام
        ثبت نهایی فرم به عضو واقعی منتقل شود.
        """
        await periods.lock_employee(self.db, employee.id)
        self.cid = self.cid or 1
        if not await self.can_register(employee):
            raise InsuranceDisabledError(
                "ثبت‌نام بیمه تکمیلی در حال حاضر غیرفعال است. برای تغییرات به واحد منابع انسانی مراجعه نمائید."
            )
        if len(content) > rules.DOCUMENT_MAX_BYTES:
            raise InsuranceError("حجم فایل نباید بیشتر از ۱۰ مگابایت باشد.")
        # نوع فایل از امضای بایت‌های ابتدایی تشخیص داده می‌شود، نه از پسوند یا Content-Type
        detected = _sniff_content_type(content)
        if detected not in rules.DOCUMENT_ALLOWED_TYPES:
            raise InsuranceError("فقط فایل تصویری (JPG/PNG/GIF/WEBP/BMP/TIFF) یا PDF پذیرفته می‌شود.")
        # بررسی کامل و پاک‌سازی: تصویر دوباره ذخیره می‌شود (محتوای جاسازی‌شده و GPS/متادیتا حذف)،
        # PDF رمزدار یا دارای اسکریپت/فایل پیوست رد می‌شود. پردازش CPU در thread جدا
        try:
            content, detected = await asyncio.to_thread(sanitize_document, content, detected)
        except DocumentRejected as e:
            raise InsuranceError(str(e)) from e
        if len(content) > rules.DOCUMENT_MAX_BYTES:
            raise InsuranceError("حجم فایل نباید بیشتر از ۱۰ مگابایت باشد.")
        registration = await self._get_or_create_shell(employee)
        pending_count = await self.db.scalar(
            select(func.count(InsuranceMember.id)).where(
                InsuranceMember.registration_id == registration.id, InsuranceMember.member_type == "pending"
            )
        )
        if (pending_count or 0) >= MAX_PENDING_DOCUMENTS:
            raise InsuranceError(
                f"حداکثر {MAX_PENDING_DOCUMENTS} مدرک ثبت‌نشده مجاز است؛ لطفاً فرم را ثبت کنید یا مدارک اضافه را حذف کنید."
            )
        # عضو موقت نگهدارنده‌ی مدرک؛ همه فیلدها خالی و sort_order بزرگ تا آخر لیست بماند
        holder = InsuranceMember(
            registration_id=registration.id,
            member_type="pending",
            relation_code=0,
            dependency_code=0,
            first_name="",
            last_name="",
            father_name="",
            birth_date="",
            gender=0,
            marital_status=0,
            national_id="",
            birth_certificate_no="",
            mobile_number="",
            kafala_status=None,
            sort_order=9999,
        )
        self.db.add(holder)
        await self.db.flush()  # برای گرفتن holder.id
        # نام فایل بدون کاراکتر کنترلی/خطرناک و با پسوند مطابق نوع واقعی (بعد از پاک‌سازی ممکن است عوض شده باشد)
        safe_name = sanitize_file_name(file_name, detected)
        doc = InsuranceDocument(
            member_id=holder.id, file_name=safe_name, content_type=detected, size_bytes=len(content),
            file_ref=await fs.save("insurance", f"contract-{registration.contract_id}", content, detected, fs.owner(employee.personnel_code, employee.site_id)),
        )
        self.db.add(doc)
        await self.db.commit()
        await self.db.refresh(doc)
        return doc

    async def get_document_for_download(
        self,
        document_id: int,
        employee_id: int | None,
        allowed_site_ids: set[int] | None = frozenset(),
        with_data: bool = True,
    ):
        """
        مدرک را برای دانلود برمی‌گرداند اگر درخواست‌کننده مجاز باشد.
        مجاز = صاحب مدرک (employee_id همان پرسنل ثبت‌نام)، یا مدیری که برای سایتِ پرسنل صاحب مدرک
        مجوز دارد (allowed_site_ids؛ None = همه‌ی سایت‌ها، مجموعه‌ی خالی = فقط مدارک خودش).
        در غیر این صورت یا اگر مدرک نباشد None (مثل «پیدا نشد» تا وجود مدرک هم لو نرود).
        with_data=True (پیش‌فرض): ستون deferred «data» هم بارگذاری می‌شود؛ برای حذف/فراداده False بدهید.
        """
        stmt = select(InsuranceDocument, InsuranceRegistration.employee_id, Employee.site_id)
        if with_data:
            stmt = stmt.options(undefer(InsuranceDocument.data))
        result = await self.db.execute(
            stmt.join(InsuranceMember, InsuranceMember.id == InsuranceDocument.member_id)
            .join(InsuranceRegistration, InsuranceRegistration.id == InsuranceMember.registration_id)
            .join(Employee, Employee.id == InsuranceRegistration.employee_id)
            .where(InsuranceDocument.id == document_id)
        )
        row = result.first()
        if row is None:
            return None
        doc, owner_employee_id, owner_site_id = row
        if employee_id is not None and owner_employee_id == employee_id:
            return doc
        if allowed_site_ids is None or owner_site_id in allowed_site_ids:
            return doc
        return None

    async def delete_own_document(self, document_id: int, employee_id: int) -> bool:
        """
        مدرک متعلق به پرسنل را حذف می‌کند. اگر مدرک به عضو موقت وصل بود، آن عضو
        هم پاک می‌شود. خروجی True یعنی حذف شد، False یعنی مدرک پیدا نشد یا مال
        این پرسنل نبود.
        """
        doc = await self.get_document_for_download(document_id, employee_id, with_data=False)
        if doc is None:
            return False
        member = await self.db.get(InsuranceMember, doc.member_id)
        if not member or member.member_type != "pending":
            return False
        await self.db.delete(member)
        await self.db.commit()
        return True

    # ---------- ثبت / ویرایش ----------

    async def save(self, employee: Employee, payload: InsuranceRegistrationIn) -> InsuranceRegistration:
        """
        فرم ثبت‌نام را اعتبارسنجی و ذخیره می‌کند و ثبت‌نام نهایی را برمی‌گرداند.
        ثبت مجدد یعنی ویرایش: اطلاعات شخص اصلی به‌روز می‌شود و همه‌ی اعضای
        قبلی با اعضای فرم جدید جایگزین می‌شوند. مدارکی که در فرم جدید ارجاع
        داده شده‌اند به عضو جدید منتقل می‌شوند؛ فقط مدارک صریحاً انتخاب‌شده برای حذف پاک می‌شوند و بقیه بایگانی می‌شوند.
        """
        await periods.lock_employee(self.db, employee.id)
        self.cid = self.cid or 1
        if not await self.can_register(employee):
            raise InsuranceDisabledError(
                "ثبت‌نام بیمه تکمیلی در حال حاضر غیرفعال است. برای تغییرات به واحد منابع انسانی مراجعه نمائید."
            )
        view = self.employee_view(employee)
        if view.missing:
            raise InsuranceError(
                "اطلاعات پرسنلی شما کامل نیست ("
                + "، ".join(view.missing)
                + "). لطفاً به واحد منابع انسانی اطلاع دهید."
            )

        # اعتبارسنجی فیلدهای شخص اصلی و اعضا با قواعد ماژول؛ خروجی داده‌ی نرمال‌شده است
        main = rules.validate_main(payload.model_dump(exclude={"members", "remove_document_ids"}), view.national_id or "")
        employee_info = {"gender": view.gender, "first_name": employee.first_name, "last_name": employee.last_name}
        members = rules.validate_members(
            [m.model_dump() for m in payload.members], employee_info, main["marital_status"], main["mobile_number"]
        )

        registration = await self._get_or_create_shell(employee)
        if registration.withdrawn_at:
            raise InsuranceError("ثبت‌نام از فهرست فعال خارج شده است. با منابع انسانی تماس بگیرید.")
        # A private grant alone must never open the legacy period to everyone.
        if self.cid == 1 and not registration.insurance_no and not await self.db.scalar(
            select(periods.legacy_registration())
        ):
            legacy = await self.db.get(periods.Contract, 1)
            if periods.undated(legacy):
                legacy.config = {**legacy.config, "private_only": True}
        before = periods.snapshot(registration)
        if len({m["national_id"] for m in members}) != len(members):
            raise InsuranceError("کد ملی اعضای خانواده نباید تکراری باشد.")
        existing_members = {m.id: m for m in registration.members}
        referenced_doc_ids = {m.document_id for m in payload.members if m.document_id}

        # هر مدرک ارجاع‌شده باید متعلق به همین ثبت‌نام باشد (عضو موقت یا عضو قبلی)
        own_docs = {m.document.id: m.document for m in existing_members.values() if m.document}
        # Only remove a confirmed, explicitly listed file of this active registration.
        # A stale form, another contract, or omission by an older client cannot erase it.
        remove_ids = set(payload.remove_document_ids)
        removable_docs = {m.document.id for m in existing_members.values()
                          if m.member_type != "pending" and not m.retired and m.document}
        if remove_ids & referenced_doc_ids or not remove_ids <= removable_docs:
            raise InsuranceError("مدارک انتخاب‌شده برای حذف با ثبت‌نام فعلی مطابقت ندارند. فرم را دوباره باز کنید.")
        for doc_id in referenced_doc_ids:
            if doc_id not in own_docs:
                raise InsuranceError("برای این قرارداد مدرک جدید بارگذاری کنید. مدرک دوره قبلی قابل استفاده نیست.")

            ref = own_docs[doc_id].file_ref
            if ref and not await fs.load(ref,None,"insurance"):
                raise InsuranceError("فایل مدرک در دسترس نیست. ابتدا آن را بازیابی یا دوباره بارگذاری کنید.")

        # عضوی که کفالتش «بله» است باید مدرک معتبر خودش را داشته باشد؛ یک مدرک برای دو عضو پذیرفته نمی‌شود
        used_doc_ids: set[int] = set()
        for spec, m_in in zip(members, payload.members):
            if spec["kafala_status"] == "yes":
                cfg = rules.MEMBER_TYPES[spec["member_type"]]
                if not m_in.document_id:
                    raise InsuranceError(f"آپلود مدرک کفالت یا حضانت برای {cfg['title']} اجباری است.")
                if m_in.document_id in used_doc_ids:
                    raise InsuranceError(
                        f"برای {cfg['title']} مدرک جداگانه آپلود کنید؛ یک مدرک برای دو نفر پذیرفته نمی‌شود."
                    )
                used_doc_ids.add(m_in.document_id)

        # فیلدهای هویتی شخص اصلی همیشه از رکورد پرسنل (نه از فرم) نوشته می‌شوند
        registration.personnel_code = employee.personnel_code
        registration.first_name = employee.first_name
        registration.last_name = employee.last_name
        registration.birth_date = self._fit(view.birth_date, 10)
        registration.gender = view.gender or 0
        registration.national_id = self._fit(view.national_id, 10)
        registration.employment_date = self._fit(view.employment_date, 10)
        # بقیه‌ی فیلدهای فرم (تأهل، شماره حساب، ...) از خروجی اعتبارسنجی
        for key, value in main.items():
            setattr(registration, key, value)

        # ساخت اعضای جدید و انتقال مدرک ارجاع‌شده به عضو جدید
        new_members: list[InsuranceMember] = []
        for spec, m_in in zip(members, payload.members):
            spec.pop("client_key", None)  # شناسه‌ی سمت کلاینت؛ ستون دیتابیس نیست
            member = InsuranceMember(registration_id=registration.id, **spec)
            # پدر/مادری که مدرکش رد شده و هنوز «غیر تحت کفالت» مانده: علامت رد حفظ می‌شود تا هشدار بماند؛
            # با «تحت کفالت» + مدرک جدید، عضو بدون علامت رد ساخته می‌شود (علامت پاک می‌شود)
            previous = existing_members.get(m_in.id) if m_in.id else None
            member.document_rejected_at = rules.carried_rejection_mark(
                previous, spec["member_type"], spec["kafala_status"]
            )
            self.db.add(member)
            await self.db.flush()  # برای گرفتن member.id
            if m_in.document_id and spec["kafala_status"] == "yes":
                doc = own_docs[m_in.document_id]
                doc.member_id = member.id
                self.db.add(doc)
            new_members.append(member)
        await self.db.flush()

        if remove_ids:
            await self.db.execute(delete(InsuranceDocument).where(InsuranceDocument.id.in_(remove_ids)))
        # Omitted files without explicit deletion stay archived.
        for old in existing_members.values():
            if old.member_type != "pending" and old.document and old.document.id not in (used_doc_ids | remove_ids):
                old.retired = True
        removable = [
            m.id
            for m in existing_members.values()
            if not m.retired and (m.member_type != "pending" or (m.document and m.document.id in used_doc_ids))
        ]
        if removable:
            await self.db.execute(delete(InsuranceMember).where(InsuranceMember.id.in_(removable)))
        now = datetime.now(timezone.utc)
        if not before:
            registration.submitted_at = now
        else:
            registration.edited_at = now
        registration.updated_at = now
        await self.db.flush()
        reg = await self.get_registration(employee.id)
        event = await periods.record(
            self.db,
            self.cid,
            employee.id,
            "edited" if before else "registered",
            "ویرایش ثبت‌نام" if before else "ثبت‌نام جدید",
            registration_id=reg.id,
            changes=periods.differences(before, periods.snapshot(reg)) if before else [],
        )
        await periods.inform_hr(self, employee, await self.db.get(periods.Contract, self.cid), event)
        await self.db.commit()
        return reg

    async def delete_registration(self, employee_id: int) -> bool:
        await periods.lock_employee(self.db, employee_id)
        reg = await self.get_registration(employee_id)
        if not reg or reg.withdrawn_at or not reg.insurance_no:
            return False
        emp = await self.db.get(Employee, employee_id)
        await periods.get_policy(self.db, reg.contract_id, emp.site_id, writable=True)
        reg.withdrawn_at = datetime.now(timezone.utc)
        await periods.record(
            self.db, reg.contract_id, employee_id, "withdrawn", "خروج از فهرست فعال", registration_id=reg.id
        )
        await self.db.commit()
        return True

    # ---------- مدیریت ----------

    async def _registration_filters(self, search, member_filter, policy=None):
        """One predicate for the list, total and full workbook."""
        conditions = []
        search = normalize_search_text(search)
        if search:
            term = f"%{search}%"
            conditions.append(
                Employee.personnel_code.ilike(term)
                | Employee.first_name.ilike(term)
                | Employee.last_name.ilike(term)
                | InsuranceRegistration.national_id.ilike(term)
            )
        if member_filter == "latest_changes":
            policy = policy or await self.db.get(periods.Contract, self.cid or 1)
            closes = policy.config.get("closes") if policy else None
            if not closes:
                return [False]
            start = periods.midnight_after(periods.parse(closes)).astimezone(timezone.utc)
            # updated_at includes HR review and sync. Only a form submission/edit counts.
            conditions.append(or_(
                func.coalesce(InsuranceRegistration.submitted_at, InsuranceRegistration.created_at) >= start,
                InsuranceRegistration.edited_at >= start,
            ))
        else:
            member_cond = self._member_filter_condition(member_filter)
            if member_cond is not None:
                conditions.append(member_cond)
        return conditions

    @staticmethod
    def _read_departures(adapter, mapping, columns, codes):
        """Only request the current page's inactive employees, in a single bound query."""
        from app.sync_engine.adapters import mssql_adapter, mysql_adapter, postgresql_adapter

        quote = {
            mssql_adapter.MSSQLAdapter: mssql_adapter._q,
            mysql_adapter.MySQLAdapter: mysql_adapter._q,
            postgresql_adapter.PostgreSQLAdapter: postgresql_adapter._q,
        }[type(adapter)]
        fields = ", ".join(quote(c) for c in columns)
        params = ", ".join(["%s"] * len(codes))
        query = (f"SELECT {fields} FROM {quote(mapping.table_name)} "
                 f"WHERE {quote(mapping.personnel_code_column)} IN ({params})")
        conn = adapter._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(query, tuple(codes))
                return [row if isinstance(row, dict) else dict(zip(columns, row)) for row in cur.fetchall()]
        finally:
            conn.close()

    async def _departure_dates(self, rows):
        wanted = {}
        for _, emp, site_id, _, _ in rows:
            if not emp.is_active and not emp.is_manually_created:
                wanted.setdefault(site_id, set()).add(emp.personnel_code)
        if not wanted:
            return {}
        from app.core.org_tree import normalize_code
        from app.services.turnover_metrics import parse_jalali_int
        from app.sync_engine.sync_service import SyncService

        sync = SyncService(self.db)
        result = {}
        deadline = asyncio.get_running_loop().time() + 5
        for site_id, codes in wanted.items():
            if asyncio.get_running_loop().time() >= deadline:
                break
            try:
                mapping = await sync._get_mapping(site_id)
                term = (mapping.termination_date_column or "").strip()
                if not term:
                    continue
                conn = await sync._get_site_connection(site_id)
                adapter = sync._build_adapter(conn)
                scope = await sync._resolve_org_scope(site_id, conn, mapping, adapter)
                emp_col = mapping.personnel_code_column
                active = mapping.is_active_column
                branch = mapping.branch_code_column
                value = (mapping.branch_code_value or "").strip()
                dept = mapping.department_column if scope else None
                columns = list(dict.fromkeys(c for c in (emp_col, term, active, branch, dept) if c))
                source = await asyncio.wait_for(
                    asyncio.to_thread(self._read_departures, adapter, mapping, columns, sorted(codes)),
                    timeout=max(0, deadline - asyncio.get_running_loop().time()),
                )
                for row in source:
                    code = str(row.get(emp_col)).strip()
                    if code not in codes or (branch and value and str(row.get(branch)).strip() != value):
                        continue
                    if scope and scope[0].get(normalize_code(row.get(dept))) != site_id:
                        continue
                    if active:
                        raw = row.get(active)
                        current = sync._coerce_is_active(raw)
                        if mapping.is_active_inverted and raw is not None:
                            current = not current
                        if current:
                            continue
                    date = parse_jalali_int(row.get(term))
                    if date:
                        formatted = rules.format_jalali_compact(str(date))
                        try:
                            periods.parse(formatted)
                        except periods.HTTPException:
                            continue
                        result[site_id, code] = formatted
            except Exception as exc:
                # The sync timestamp is for alerts only, never a fallback departure date.
                logger.warning("Insurance departure dates unavailable for site %s (%s)", site_id, type(exc).__name__)
        return result

    async def list_registrations(
        self,
        site_ids: set[int] | None,
        search: str | None,
        page: int,
        page_size: int,
        member_filter: str | None = None,
    ) -> InsuranceListOut:
        """
        فهرست صفحه‌بندی‌شده‌ی ثبت‌نام‌ها برای صفحه‌ی مدیریت.
        ورودی: مجموعه سایت‌های مجاز (None = همه)، عبارت جستجو، شماره و اندازه صفحه و فیلتر اعضا
        (non_dependent = دارای عضو غیر تحت کفالت، with_documents = دارای مدرک، rejected = دارای مدرک ردشده).
        خروجی: آیتم‌ها + total (با جستجو) + registered (کل ثبت‌نام‌ها) +
        eligible (پرسنل فعال) برای نمایش آمار.
        """
        # کوئری اصلی: ثبت‌نام + پرسنل + سایت + واحد
        base = (
            select(InsuranceRegistration, Employee, Site.id, Site.name, Department.name)
            .join(Employee, Employee.id == InsuranceRegistration.employee_id)
            .join(Site, Site.id == Employee.site_id)
            .outerjoin(Department, Department.id == Employee.department_id)
        )
        count_q = (
            select(func.count())
            .select_from(InsuranceRegistration)
            .join(Employee, Employee.id == InsuranceRegistration.employee_id)
        )
        eligible_q = select(func.count()).select_from(Employee).where(Employee.is_active.is_(True))
        current = (
            InsuranceRegistration.contract_id == (self.cid or 1),
            InsuranceRegistration.insurance_no != "",
            InsuranceRegistration.withdrawn_at.is_(None),
        )
        base = base.where(*current)
        count_q = count_q.where(*current)
        # محدودیت سایت روی هر سه کوئری اعمال می‌شود
        if site_ids is not None:
            base = base.where(Employee.site_id.in_(site_ids))
            count_q = count_q.where(Employee.site_id.in_(site_ids))
            eligible_q = eligible_q.where(Employee.site_id.in_(site_ids))
        registered, active_registered = (
            await self.db.execute(count_q.add_columns(func.count().filter(Employee.is_active.is_(True))))
        ).one()
        eligible = (await self.db.execute(eligible_q)).scalar_one()
        filters = await self._registration_filters(search, member_filter)
        base = base.where(*filters)
        total = (await self.db.execute(count_q.where(*filters))).scalar_one() if filters else registered
        # جدیدترین ویرایش اول؛ صفحه‌بندی با limit/offset
        base = (
            base.order_by(InsuranceRegistration.updated_at.desc(), InsuranceRegistration.id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        rows = (await self.db.execute(base)).all()
        # تعداد اعضا و مدارک هر ثبت‌نامِ همین صفحه با دو کوئری گروهی (عضو موقت شمرده نمی‌شود)
        reg_ids = [r[0].id for r in rows]
        members_count: dict[int, int] = {}
        docs_count: dict[int, int] = {}
        non_dependent_count: dict[int, int] = {}
        rejected_count: dict[int, int] = {}
        if reg_ids:
            # اعضای غیر تحت کفالت و اعضای دارای مدرک ردشده در هر ثبت‌نام
            totals = await self.db.execute(
                select(
                    InsuranceMember.registration_id,
                    func.count(),
                    func.count(InsuranceDocument.id),
                    func.count().filter(InsuranceMember.kafala_status == "no"),
                    func.count(InsuranceMember.document_rejected_at),
                )
                .outerjoin(InsuranceDocument, InsuranceDocument.member_id == InsuranceMember.id)
                .where(
                    InsuranceMember.registration_id.in_(reg_ids),
                    InsuranceMember.retired.is_(False),
                    InsuranceMember.member_type != "pending",
                )
                .group_by(InsuranceMember.registration_id)
            )
            for rid, count, docs, nd, rejected in totals:
                members_count[rid], docs_count[rid] = count, docs
                non_dependent_count[rid], rejected_count[rid] = nd, rejected
        departures = await self._departure_dates(rows)
        items = [
            InsuranceListItemOut(
                id=reg.id,
                employee_id=emp.id,
                personnel_code=reg.personnel_code,
                first_name=reg.first_name,
                last_name=reg.last_name,
                national_id=reg.national_id,
                mobile_number=reg.mobile_number,
                site_id=site_id,
                site_name=site_name,
                department_name=department_name,
                members_count=members_count.get(reg.id, 0),
                documents_count=docs_count.get(reg.id, 0),
                non_dependent_count=non_dependent_count.get(reg.id, 0),
                rejected_documents_count=rejected_count.get(reg.id, 0),
                employee_active=bool(emp.is_active),
                employee_left_at=reg.employee_left_at,
                termination_date=departures.get((site_id, emp.personnel_code)),
                left_reviewed_at=reg.left_reviewed_at,
                edited_at=reg.edited_at,
                created_at=reg.submitted_at or reg.created_at,
                updated_at=reg.updated_at,
            )
            for reg, emp, site_id, site_name, department_name in rows
        ]
        return InsuranceListOut(
            items=items,
            total=total,
            registered=registered,
            active_registered=active_registered,
            eligible=eligible,
            left_alert_count=await self.left_alert_count(site_ids),
        )

    @staticmethod
    def _member_filter_condition(member_filter: str | None):
        """
        شرط SQL فیلتر فهرست ثبت‌نام‌ها بر اساس اعضا؛ مقدار ناشناخته یا خالی → None (بدون فیلتر).
        non_dependent: حداقل یک عضو «غیر تحت کفالت»؛ with_documents: حداقل یک عضو دارای مدرک؛
        rejected: حداقل یک عضو که مدرکش رد شده است. left: پرسنل ترک کار کرده (غیرفعال)؛
        left_unreviewed: ترک‌کرده‌هایی که هشدارشان هنوز «بررسی شد» نخورده (همان شمارنده‌ی منو).
        """
        if member_filter == "left":
            return Employee.is_active.is_(False)
        if member_filter == "left_unreviewed":
            return (
                Employee.is_active.is_(False)
                & InsuranceRegistration.left_reviewed_at.is_(None)
                & InsuranceRegistration.employee_left_at.is_not(None)
                & InsuranceRegistration.withdrawn_at.is_(None)
                & (InsuranceRegistration.insurance_no != "")
            )
        member_exists = select(InsuranceMember.id).where(
            InsuranceMember.registration_id == InsuranceRegistration.id,
            InsuranceMember.retired.is_(False),
            InsuranceMember.member_type != "pending",
        )
        if member_filter == "non_dependent":
            return member_exists.where(InsuranceMember.kafala_status == "no").exists()
        if member_filter == "with_documents":
            return member_exists.where(
                select(InsuranceDocument.id).where(InsuranceDocument.member_id == InsuranceMember.id).exists()
            ).exists()
        if member_filter == "rejected":
            return member_exists.where(InsuranceMember.document_rejected_at.is_not(None)).exists()
        return None

    async def reject_document(
        self,
        registration_id: int,
        member_id: int,
        site_ids: set[int] | None,
        sender: User,
        title: str | None = None,
        body: str | None = None,
    ) -> tuple[str, int] | None:
        """
        مدرک یک عضو را رد می‌کند: فایل بایگانی، زمان رد روی عضو ثبت و یک اطلاعیه‌ی منتشرشده برای پرسنل
        ثبت‌نام‌کننده ساخته می‌شود. ورودی: شناسه ثبت‌نام و عضو، سایت‌های مجاز مدیر (None = همه) و فرستنده.
        خروجی: (نام عضو، شناسه اطلاعیه) برای ارسال Push؛ ثبت‌نام/عضو ناموجود یا خارج از سایت‌ها → None؛
        عضو بدون مدرک → InsuranceError. title/body: متن ویرایش‌شده در پنجره‌ی رد (خالی = متن تنظیمات)؛
        «{نام عضو}» در هر دو با نام عضو جایگزین می‌شود.
        """
        owner = await self.db.scalar(
            select(InsuranceRegistration.employee_id).where(InsuranceRegistration.id == registration_id)
        )
        if not owner:
            return None
        await periods.lock_employee(self.db, owner)
        registration = await self.get_registration_by_id(registration_id, site_ids)
        if registration is None or registration.withdrawn_at:
            return None
        member = next((m for m in registration.members if m.id == member_id and m.member_type != "pending"), None)
        if member is None:
            return None
        if member.document is None:
            raise InsuranceError("این عضو مدرکی برای رد کردن ندارد.")

        member_name = f"{member.first_name} {member.last_name}".strip()
        settings = await self.get_settings()
        notice_title = ((title or "").strip() or settings["reject_notice_title"]).replace(
            MEMBER_NAME_PLACEHOLDER, member_name
        )
        notice_body = ((body or "").strip() or settings["reject_notice_body"]).replace(
            MEMBER_NAME_PLACEHOLDER, member_name
        )
        if len(notice_title) > REJECT_TITLE_MAX or len(notice_body) > REJECT_BODY_MAX:
            raise InsuranceError("عنوان یا متن اطلاعیه بیش از حد طولانی است.")
        emp = await self.db.get(Employee, registration.employee_id)
        await periods.get_policy(self.db, registration.contract_id, emp.site_id, writable=True)
        archive = InsuranceMember(
            **{
                col.name: getattr(member, col.name)
                for col in InsuranceMember.__table__.columns
                if col.name not in ("id", "retired")
            },
            retired=True,
        )
        self.db.add(archive)
        await self.db.flush()
        member.document.member_id = archive.id
        await periods.record(
            self.db,
            registration.contract_id,
            emp.id,
            "rejected_doc",
            "رد مدرک",
            note=member_name,
            registration_id=registration.id,
            by=sender.id,
        )
        # زمان رد + (برای پدر/مادر) kafala_status="no" و dependency_code=2؛ همه با بایگانی مدرک و اطلاعیه در یک commit
        rules.apply_document_rejection(member, datetime.now(timezone.utc))

        # اطلاعیه‌ی شخصی برای ثبت‌نام‌کننده (مثل پیام تبریک تولد: هدف فقط همان پرسنل)
        notice = Notice(
            sender_id=sender.id,
            title=notice_title,
            body=notice_body,
            priority=NoticePriority.high,
            status=NoticeStatus.published,
            notice_type=NoticeType.normal,
            publish_at=datetime.now(timezone.utc),
        )
        self.db.add(notice)
        await self.db.flush()  # برای گرفتن notice.id
        self.db.add(
            NoticeTarget(
                notice_id=notice.id, target_type=NoticeTargetType.employee, target_id=registration.employee_id
            )
        )
        from app.services.push_dispatch import enqueue_notice_push

        await enqueue_notice_push(self.db, notice)
        await self.db.commit()
        return member_name, notice.id

    async def get_registration_by_id(self, registration_id: int, site_ids: set[int] | None):
        """
        یک ثبت‌نام را با شناسه برای مدیر می‌خواند (همراه اعضا و مدارک).
        اگر site_ids داده شده و پرسنل در آن سایت‌ها نباشد None برمی‌گردد.
        """
        result = await self.db.execute(
            select(InsuranceRegistration, Employee.site_id)
            .options(selectinload(InsuranceRegistration.members).selectinload(InsuranceMember.document))
            .join(Employee, Employee.id == InsuranceRegistration.employee_id)
            .where(InsuranceRegistration.id == registration_id)
        )
        row = result.first()
        if row is None:
            return None
        registration, site_id = row
        if site_ids is not None and site_id not in site_ids:
            return None
        return registration

    async def export_xlsx(self, site_ids: set[int] | None, member_filter: str | None = None, search: str | None = None) -> bytes:
        """
        خروجی Excel ثبت‌نام‌ها را می‌سازد و بایت‌های فایل xlsx را برمی‌گرداند.
        هر شخص (بیمه‌شده‌ی اصلی و هر عضو خانواده) یک سطر ۳۱ ستونی است:
        ۷ ستون کد ثابت + ۱۲ ستون مشخصات فرد + ۱۰ ستون حساب/ارجاع به شخص اصلی
        + «مبلغ حق بیمه» (از جدول نرخ تنظیمات، سن امروز و تحت تکفل بودن) + «جمع حق بیمه خانواده» (فقط در سطر شخص اصلی).
        """
        from openpyxl import Workbook

        from app.core.persian_date import get_current_jalali_date

        policy = await self.db.get(periods.Contract, self.cid or 1)
        cfg = policy.config
        rate_table = cfg.get("rate_table") or (await self.get_settings())["rate_table"]
        today = get_current_jalali_date()
        if not periods.undated(policy) and periods.today() > periods.parse(cfg["end"]):
            today = tuple(map(int, cfg["end"].split("/")))

        q = (
            select(InsuranceRegistration)
            .options(selectinload(InsuranceRegistration.members))
            .join(Employee, Employee.id == InsuranceRegistration.employee_id)
            .where(
                InsuranceRegistration.contract_id == policy.id,
                InsuranceRegistration.insurance_no != "",
                InsuranceRegistration.withdrawn_at.is_(None),
            )
            .order_by(InsuranceRegistration.personnel_code)
        )
        if site_ids is not None:
            q = q.where(Employee.site_id.in_(site_ids))
        q = q.where(*await self._registration_filters(search, member_filter, policy))
        registrations = (await self.db.execute(q)).scalars().all()

        def shared(reg: InsuranceRegistration) -> list[str]:
            """۷ ستون اول: کدهای ثابت بیمه‌گر که برای همه یکسان است."""
            return [
                str(rules.GROUP_CODE), str(rules.BASE_INSURANCE_CODE), str(rules.REQUEST_REASON),
                str(rules.EMPLOYMENT_TYPE), str(rules.PREVIOUS_INSURANCE_CODE), str(rules.COVERAGE_MONTHS),
                str(rules.ORGANIZATION_CODE),
            ]  # fmt: skip

        def tail(reg: InsuranceRegistration) -> list[str]:
            """۱۰ ستون آخر: اطلاعات حساب و ارجاع به شخص اصلی (برای همه اعضای یک ثبت‌نام یکسان)."""
            return [
                reg.employment_date, reg.insurance_no, str(reg.bank_code), reg.account_number, reg.sheba,
                str(reg.account_type), reg.account_owner, reg.account_owner_national_id,
                reg.personnel_code, reg.national_id,
            ]  # fmt: skip

        def _build() -> bytes:
            """ساخت Workbook — کاملاً همگام (openpyxl)؛ داده‌ها قبلاً با await واکشی شده‌اند (members با selectinload)."""
            wb = Workbook()
            ws = wb.active
            ws.title = "Insurance"
            ws.sheet_view.rightToLeft = True
            headers = [
                "کد گروه", "شماره بیمه پایه", "کد درخواست", "نوع استخدام", "کد بیمه قبلی",
                "ماه‌های پوشش", "کد سازمان", "کد پرسنلی", "نام", "نام خانوادگی", "نام پدر",
                "تاریخ تولد", "جنسیت", "وضعیت تاهل", "کد ملی", "شماره شناسنامه", "شماره تماس",
                "کد نسبت", "کد تکفل", "تاریخ استخدام", "شماره بیمه", "کد بانک", "شماره حساب",
                "شماره شبا", "نوع حساب", "نام صاحب حساب", "کد ملی صاحب حساب",
                "کد پرسنلی اصلی", "کد ملی اصلی",
                f"مبلغ حق بیمه ({rate_table.get('unit') or 'تومان'})",
                f"جمع حق بیمه پرسنل و اعضا ({rate_table.get('unit') or 'تومان'})",
            ]  # fmt: skip
            general = cfg.get("template") == "general"
            if general:
                headers = [
                    "کد پرسنلی",
                    "نام",
                    "نام خانوادگی",
                    "نام پدر",
                    "تاریخ تولد",
                    "جنسیت",
                    "تأهل",
                    "کد ملی",
                    "شماره شناسنامه",
                    "موبایل",
                    "نسبت",
                    "وضعیت تکفل",
                    "تاریخ استخدام",
                    "شماره بیمه",
                    "بانک",
                    "شماره حساب",
                    "شبا",
                    "نوع حساب",
                    "صاحب حساب",
                    "کد ملی صاحب حساب",
                    "کد پرسنلی اصلی",
                    "کد ملی اصلی",
                    "شروع پوشش",
                    *headers[-2:],
                ]
            ws.append(headers)

            for reg in registrations:
                # فهرست اشخاص هر ثبت‌نام: اول شخص اصلی، سپس اعضای واقعی (عضو موقت حذف می‌شود)
                people = [
                    (reg.personnel_code, reg.first_name, reg.last_name, reg.father_name, reg.birth_date, reg.gender,
                     reg.marital_status, reg.national_id, reg.birth_certificate_no, reg.mobile_number,
                     rules.RELATION_SELF, rules.DEPENDENCY_SELF)
                ]  # fmt: skip
                # ورودی محاسبه‌ی حق بیمه به همان ترتیب سطرها (شخص اصلی اول)
                premium_input = [{"member_type": "self", "birth_date": reg.birth_date}]
                for m in reg.members:
                    if m.member_type == "pending":
                        continue
                    premium_input.append(
                        {"member_type": m.member_type, "kafala_status": m.kafala_status,
                         "dependency_code": m.dependency_code, "birth_date": m.birth_date}
                    )  # fmt: skip
                    people.append(
                        (reg.personnel_code, m.first_name, m.last_name, m.father_name, m.birth_date, m.gender,
                         m.marital_status, m.national_id, m.birth_certificate_no, m.mobile_number,
                         m.relation_code, m.dependency_code)
                    )  # fmt: skip
                amounts, family_total = rules.family_premiums(premium_input, rate_table, today)
                for index, p in enumerate(people):
                    code, fn, ln, father, bdate, gender, marital, nid, cert, mobile, rel, dep = p
                    row = shared(reg) + [
                        code, fn, ln, father, bdate,
                        "مرد" if gender == rules.GENDER_MALE else "زن",
                        "مجرد" if marital == rules.MARITAL_SINGLE else "متاهل",
                        nid, cert, mobile, str(rel), str(dep),
                    ] + tail(reg)  # fmt: skip
                    if general:
                        who = premium_input[index]
                        rel_name = (
                            "بیمه‌شده اصلی" if not index else rules.MEMBER_TYPES[who["member_type"]]["title"]
                        )
                        dependent = not index or rules.member_is_dependent(
                            who["member_type"], who["kafala_status"], dep
                        )
                        row = [
                            *row[7:17],
                            rel_name,
                            "اصلی" if not index else ("تحت تکفل" if dependent else "غیر تحت تکفل"),
                            reg.employment_date,
                            reg.insurance_no,
                            rules.BANK_CODES[reg.bank_code],
                            reg.account_number,
                            reg.sheba,
                            rules.ACCOUNT_TYPES[reg.account_type],
                            reg.account_owner,
                            reg.account_owner_national_id,
                            reg.personnel_code,
                            reg.national_id,
                            reg.coverage_start or "",
                        ]
                    # همه‌ی مقادیر رشته تا صفر ابتدایی کدها حفظ شود؛ مبالغ عدد تا در Excel قابل جمع باشند
                    # (مبلغ نامعلوم به‌خاطر تاریخ تولد نامعتبر = خالی). جمع خانواده فقط در سطر شخص اصلی
                    ws.append(
                        [str(v) for v in row]
                        + [
                            amounts[index] if amounts[index] is not None else "",
                            family_total if index == 0 else "",
                        ]
                    )
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = 16
            out = io.BytesIO()
            wb.save(out)
            return out.getvalue()

        # ساخت Excel در Thread جدا تا حلقه‌ی async معطل نشود
        return await asyncio.to_thread(_build)

    # ---------- ثبت‌نام اختصاصی افراد خاص (Migration 116) ----------

    async def can_register(self, employee: Employee | None) -> bool:
        if not employee:
            return False
        return any(
            info["enabled"]
            for c, info in await periods.windows(self, employee)
            if self.cid is None or c.id == self.cid
        )

    async def list_grants(
        self, site_ids: set[int] | None, include_past: bool = False, page=None, grant_id=None
    ) -> list[dict]:
        """بازه‌های ثبت‌نام اختصاصی (جاری و آینده؛ include_past → همه) در سایت‌های مجاز، جدیدترین اول."""
        now = datetime.now(timezone.utc)
        q = (
            select(InsuranceRegistrationGrant, Employee, Site.name)
            .join(Employee, Employee.id == InsuranceRegistrationGrant.employee_id)
            .outerjoin(Site, Site.id == Employee.site_id)
            .where(
                InsuranceRegistrationGrant.contract_id == (self.cid or 1),
                InsuranceRegistrationGrant.revoked_at.is_(None),
            )
            .order_by(InsuranceRegistrationGrant.starts_at.desc(), InsuranceRegistrationGrant.id.desc())
        )
        if site_ids is not None:
            q = q.where(Employee.site_id.in_(site_ids))
        if page is not None:
            q = q.offset(25 * (max(1, min(page, 100000)) - 1)).limit(26)
        if grant_id:
            q = q.where(InsuranceRegistrationGrant.id == grant_id)
        if not include_past:
            q = q.where(InsuranceRegistrationGrant.ends_at > now)
        rows = (await self.db.execute(q)).all()
        return [
            {
                "id": g.id,
                "employee_id": emp.id,
                "personnel_code": emp.personnel_code,
                "first_name": emp.first_name,
                "last_name": emp.last_name,
                "site_name": site_name,
                "starts_at": g.starts_at,
                "ends_at": g.ends_at,
                "note": g.note,
                "is_current": g.starts_at.replace(tzinfo=g.starts_at.tzinfo or timezone.utc)
                <= now
                < g.ends_at.replace(tzinfo=g.ends_at.tzinfo or timezone.utc),
            }
            for g, emp, site_name in rows
        ]

    async def add_grant(
        self, employee: Employee, starts_at: datetime, ends_at: datetime, note: str | None, user: User
    ) -> InsuranceRegistrationGrant:
        """بازه‌ی ثبت‌نام اختصاصی برای یک پرسنل؛ پایان باید بعد از شروع و در آینده باشد (حداکثر یک سال)."""
        if starts_at.tzinfo is None:
            starts_at = starts_at.replace(tzinfo=timezone.utc)
        if ends_at.tzinfo is None:
            ends_at = ends_at.replace(tzinfo=timezone.utc)
        if ends_at <= starts_at:
            raise InsuranceError("زمان پایان باید بعد از زمان شروع باشد.")
        if ends_at <= datetime.now(timezone.utc):
            raise InsuranceError("زمان پایان گذشته است.")
        if ends_at - starts_at > timedelta(days=366):
            raise InsuranceError("بازه‌ی ثبت‌نام اختصاصی حداکثر یک سال است.")
        c = await periods.get_policy(self.db, self.cid or 1, employee.site_id, writable=True)
        if not periods.undated(c) and (
            ends_at > periods.midnight_after(periods.parse(c.config["end"]))
            or starts_at < periods.midnight_after(periods.parse(c.config["opens"]) - timedelta(days=1))
        ):
            raise InsuranceError("مهلت باید از آغاز ثبت‌نام تا پایان قرارداد باشد.")
        grant = InsuranceRegistrationGrant(
            contract_id=c.id,
            employee_id=employee.id,
            starts_at=starts_at,
            ends_at=ends_at,
            note=(note or "").strip()[:300] or None,
            created_by_user_id=user.id,
        )
        self.db.add(grant)
        await self.db.flush()
        if starts_at <= datetime.now(timezone.utc):
            await periods.grant_notice(self.db, grant, c, employee.id, user.id)
        await self.db.commit()
        await self.db.refresh(grant)
        return grant

    async def delete_grant(self, grant_id: int, site_ids: set[int] | None) -> bool:
        """حذف (یا پایان زودهنگام) یک بازه؛ خارج از سایت‌های مجاز یا ناموجود → False."""
        row = (
            await self.db.execute(
                select(InsuranceRegistrationGrant, Employee.site_id)
                .join(Employee, Employee.id == InsuranceRegistrationGrant.employee_id)
                .where(InsuranceRegistrationGrant.id == grant_id)
            )
        ).first()
        if row is None or (site_ids is not None and row[1] not in site_ids):
            return False
        row[0].revoked_at = datetime.now(timezone.utc)
        await self.db.commit()
        return True

    # ---------- ترک کار پرسنل دارای ثبت‌نام (Migration 116) ----------
    # ثبت‌نام با ترک کار حذف نمی‌شود. Sync پرسنل (غیرفعال شدن) mark_employees_left را صدا می‌زند: زمان ترک ثبت و
    # بررسی قبلی پاک می‌شود و برای دارندگان insurance.view / insurance.manage همان سایت اطلاعیه و Push ساخته می‌شود.
    # هشدار منو = پرسنل غیرفعالِ دارای ثبت‌نام که مسئول بیمه هنوز «بررسی شد» را نزده است.

    LEFT_URL = "/insurance/admin?filter=left"

    def _left_alert_condition(self):
        return (
            Employee.is_active.is_(False)
            & InsuranceRegistration.left_reviewed_at.is_(None)
            & InsuranceRegistration.employee_left_at.is_not(None)
            & InsuranceRegistration.withdrawn_at.is_(None)
            & (InsuranceRegistration.insurance_no != "")
        )

    async def left_alert_count(self, site_ids: set[int] | None) -> int:
        """تعداد ثبت‌نام‌های پرسنل ترک‌کار بررسی‌نشده (شمارنده‌ی منوی «بیمه تکمیلی»)."""
        q = (
            select(func.count())
            .select_from(InsuranceRegistration)
            .join(Employee, Employee.id == InsuranceRegistration.employee_id)
            .where(self._left_alert_condition())
        )
        if site_ids is not None:
            q = q.where(Employee.site_id.in_(site_ids))
        if self.cid:
            q = q.where(InsuranceRegistration.contract_id == self.cid)
        return int((await self.db.execute(q)).scalar_one() or 0)

    async def mark_employees_left(self, employee_ids: list[int]) -> list[dict]:
        """
        Sync این پرسنل را غیرفعال کرد: روی ثبت‌نامشان (اگر دارند) زمان ترک ثبت و بررسی قبلی پاک می‌شود (بدون commit؛
        در تراکنش Sync). خروجی: [{site_id, label}] برای اطلاعیه.
        """
        if not employee_ids:
            return []
        rows = (
            await self.db.execute(
                select(InsuranceRegistration, Employee)
                .join(Employee, Employee.id == InsuranceRegistration.employee_id)
                .where(InsuranceRegistration.employee_id.in_(employee_ids))
            )
        ).all()
        now = datetime.now(timezone.utc)
        out = []
        policies = await periods.contracts(self.db)
        for reg, emp in rows:
            c = next(o for o in policies if o.id == reg.contract_id)
            if (
                not reg.insurance_no
                or reg.withdrawn_at
                or periods.closed(c, policies, emp.site_id, periods.today())
            ):
                continue
            reg.employee_left_at = now
            reg.left_reviewed_at = None
            reg.left_reviewed_by_user_id = None
            out.append(
                {"site_id": emp.site_id, "label": f"{emp.first_name} {emp.last_name} ({emp.personnel_code})"}
            )
        await self.db.flush()
        return out

    async def mark_employees_returned(self, employee_ids: list[int]) -> None:
        """بازگشت به کار (دوباره فعال در Sync): نشانه‌ی ترک کار پاک می‌شود تا ترک بعدی از نو هشدار بدهد. بدون commit."""
        if not employee_ids:
            return
        regs = (
            (
                await self.db.execute(
                    select(InsuranceRegistration).where(
                        InsuranceRegistration.employee_id.in_(employee_ids),
                        or_(
                            InsuranceRegistration.employee_left_at.is_not(None),
                            InsuranceRegistration.left_reviewed_at.is_not(None),
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        for reg in regs:
            reg.employee_left_at = None
            reg.left_reviewed_at = None
            reg.left_reviewed_by_user_id = None
        await self.db.flush()

    async def _left_recipients(self, site_id: int | None) -> set[int]:
        """کاربران فعالی که insurance.view یا insurance.manage را برای این سایت (یا سراسری) دارند."""
        from app.core.permission_grants import grants_subquery

        g = grants_subquery()
        site_cond = (
            g.c.site_id.is_(None) if site_id is None else or_(g.c.site_id.is_(None), g.c.site_id == site_id)
        )
        result = await self.db.execute(
            select(g.c.user_id)
            .join(User, User.id == g.c.user_id)
            .where(g.c.code.in_(("insurance.view", "insurance.manage")), site_cond, User.is_active.is_(True))
            .distinct()
        )
        return {row[0] for row in result.all()} | set(
            await self.db.scalars(select(User.id).where(User.is_active.is_(True), User.is_superuser.is_(True)))
        )

    async def create_left_notices(self, items: list[dict]) -> list[tuple[set[int], str]]:
        """
        برای هر سایت یک اطلاعیه‌ی شخصی (منتشرشده) به دارندگان مجوز بیمه‌ی همان سایت می‌سازد (بدون commit). خروجی:
        [(user_ids, متن Push)] برای ارسال بعد از commit. کاربر بدون پرسنل (مثل admin) فقط Push و شمارنده‌ی منو را دارد.
        """
        by_site: dict[int | None, list[str]] = {}
        for item in items:
            by_site.setdefault(item["site_id"], []).append(item["label"])
        pushes: list[tuple[set[int], str]] = []
        for site_id, labels in by_site.items():
            user_ids = await self._left_recipients(site_id)
            if not user_ids:
                continue
            title = "ترک کار پرسنل دارای بیمه تکمیلی"
            body = "ترک کار پرسنل زیر ثبت شد. ثبت‌نام بیمه تکمیلی آن‌ها حذف نشده و همچنان در فهرست و خروجی Excel است؛ " "لطفاً در «پرسنل و سازمان ← بیمه تکمیلی» (فیلتر «ترک کار») بررسی کنید:\n" + "\n".join(
                f"• {label}" for label in labels[:100]
            ) + (
                f"\n… و {len(labels) - 100} نفر دیگر" if len(labels) > 100 else ""
            )
            employee_ids = set(
                (
                    await self.db.execute(
                        select(User.employee_id).where(User.id.in_(user_ids), User.employee_id.is_not(None))
                    )
                )
                .scalars()
                .all()
            )
            # فرستنده‌ی اطلاعیه‌ی سیستمی: ادمین اصلی (مثل پیام تبریک تولد)؛ نبود ادمین → یکی از گیرندگان
            sender_id = (
                await self.db.execute(
                    select(User.id).where(User.is_superuser.is_(True)).order_by(User.id).limit(1)
                )
            ).scalar_one_or_none() or min(user_ids)
            if employee_ids:
                notice = Notice(
                    sender_id=sender_id,
                    title=title,
                    body=body,
                    priority=NoticePriority.high,
                    status=NoticeStatus.published,
                    notice_type=NoticeType.normal,
                    publish_at=datetime.now(timezone.utc),
                )
                self.db.add(notice)
                await self.db.flush()
                for emp_id in employee_ids:
                    self.db.add(
                        NoticeTarget(notice_id=notice.id, target_type=NoticeTargetType.employee, target_id=emp_id)
                    )
            count = len(labels)
            push_body = (
                f"ترک کار {labels[0]} ثبت شد؛ ثبت‌نام بیمه تکمیلی او را بررسی کنید."
                if count == 1
                else f"ترک کار {count} نفر از پرسنل دارای بیمه تکمیلی ثبت شد؛ بررسی کنید."
            )
            from app.services.push_dispatch import business_event_key, enqueue_event_push
            from uuid import uuid4

            event_id = notice.id if employee_ids else uuid4().hex
            await enqueue_event_push(
                self.db,
                user_ids,
                self.LEFT_URL,
                push_body,
                "high",
                event_key=business_event_key("insurance", site_id, event_id, "left"),
            )
            pushes.append((user_ids, push_body))
        await self.db.flush()
        return pushes

    async def review_left(self, registration_id: int, site_ids: set[int] | None, user: User) -> bool:
        """«بررسی شد» برای هشدار ترک کار یک ثبت‌نام (شمارنده‌ی منو کم می‌شود). خارج از سایت‌ها/ناموجود → False."""
        registration = await self.get_registration_by_id(registration_id, site_ids)
        if registration is None:
            return False
        registration.left_reviewed_at = datetime.now(timezone.utc)
        registration.left_reviewed_by_user_id = user.id
        await self.db.commit()
        return True

    # ---------- کمکی ----------

    async def is_site_enabled(self, site_id: int | None) -> bool:
        """True اگر ثبت‌نام برای این سایت غیرفعال نشده باشد (نبودِ ردیف = فعال)؛ بدون سایت → False."""
        if site_id is None:
            return False
        row = await self.db.get(InsuranceSiteSetting, site_id)
        return row is None or not row.is_disabled

    async def list_site_statuses(self, site_ids: set[int] | None) -> list[dict]:
        """
        وضعیت فعال/غیرفعال سایت‌ها برای صفحه‌ی مدیریت. site_ids=None → همه‌ی سایت‌های فعال؛
        وگرنه فقط همان سایت‌ها (سایت‌هایی که کاربر برایشان insurance.manage دارد).
        """
        query = (
            select(Site.id, Site.name, InsuranceSiteSetting.is_disabled)
            .outerjoin(InsuranceSiteSetting, InsuranceSiteSetting.site_id == Site.id)
            .where(Site.is_active.is_(True))
            .order_by(Site.name)
        )
        if site_ids is not None:
            query = query.where(Site.id.in_(site_ids))
        result = await self.db.execute(query)
        return [{"site_id": sid, "site_name": name, "enabled": not bool(dis)} for sid, name, dis in result.all()]

    async def set_site_enabled(self, site_id: int, enabled: bool) -> None:
        """فعال/غیرفعال کردن ثبت‌نام برای یک سایت (ردیف ساخته یا به‌روز می‌شود)."""
        row = await self.db.get(InsuranceSiteSetting, site_id)
        if row is None:
            self.db.add(InsuranceSiteSetting(site_id=site_id, is_disabled=not enabled))
        else:
            row.is_disabled = not enabled
        await self.db.commit()

    @staticmethod
    def _fit(value: str | None, max_len: int) -> str:
        """
        مقدار پرسنل (از کاراوب) فقط اگر در ستون جا شود؛ وگرنه خالی. داده‌ی بدقالب کاراوب (مثلاً دو شماره موبایل در یک
        فیلد) قبلاً کل ثبت‌نام را با خطای ۵۰۰ «value too long» متوقف می‌کرد.
        """
        text = (value or "").strip()
        return text if len(text) <= max_len else ""

    async def _get_or_create_shell(self, employee: Employee) -> InsuranceRegistration:
        """
        ثبت‌نام پرسنل را برمی‌گرداند؛ اگر وجود نداشت یک رکورد خالی (پوسته) با
        اطلاعات هویتی پرسنل می‌سازد. این پوسته قبل از ثبت نهایی فقط برای
        نگه‌داشتن مدارک آپلودشده استفاده می‌شود.
        """
        registration = await self.get_registration(employee.id)
        if registration is not None:
            return registration
        view = self.employee_view(employee)
        registration = InsuranceRegistration(
            contract_id=self.cid or 1,
            employee_id=employee.id,
            personnel_code=employee.personnel_code,
            first_name=employee.first_name,
            last_name=employee.last_name,
            father_name="",
            birth_date=self._fit(view.birth_date, 10),
            gender=view.gender or 0,
            marital_status=0,
            national_id=self._fit(view.national_id, 10),
            birth_certificate_no="",
            # پوسته فقط نگه‌دارنده‌ی مدارک است؛ موبایل واقعی از فرم (اعتبارسنجی‌شده) در save نوشته می‌شود
            mobile_number=view.mobile if view.mobile and rules.is_valid_mobile(view.mobile) else "",
            employment_date=self._fit(view.employment_date, 10),
            insurance_no="",
            bank_code=0,
            account_number="",
            sheba="",
            account_type=0,
            account_owner="",
            account_owner_national_id="",
        )
        self.db.add(registration)
        await self.db.flush()
        await self.db.refresh(registration, attribute_names=["members"])  # بارگذاری رابطه‌ی members (خالی)
        return registration

    async def cleanup_pending_documents(self) -> int:
        """
        عضوهای موقت (pending) را که مدرک ندارند یا مدرکشان قدیمی‌تر از
        PENDING_MAX_AGE_HOURS است حذف می‌کند (مدرک با cascade پاک می‌شود).
        توسط زمان‌بند صدا زده می‌شود؛ تعداد حذف‌شده‌ها را برمی‌گرداند.
        """
        cutoff = datetime.now(timezone.utc).timestamp() - PENDING_MAX_AGE_HOURS * 3600
        result = await self.db.execute(
            select(InsuranceMember)
            .options(selectinload(InsuranceMember.document))
            .where(InsuranceMember.member_type == "pending")
        )
        removed = 0
        for member in result.scalars().all():
            doc = member.document
            if doc is None or doc.uploaded_at.timestamp() < cutoff:
                await self.db.delete(member)
                removed += 1
        if removed:
            await self.db.commit()
        return removed
