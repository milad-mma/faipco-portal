"""
Schemaهای Pydantic مربوط به User.
UserOut: اطلاعات کاربر جاری به‌همراه اطلاعات پرسنلی و فلگ‌های مجوز که فرانت‌اند بر اساس آن منوها را نمایش می‌دهد.
"""
from pydantic import BaseModel, ConfigDict


class UserOut(BaseModel):
    """پاسخ GET /auth/me (ساخته‌شده در AuthService.get_me)."""
    id: int
    username: str
    email: str | None
    mobile: str | None = None
    is_active: bool
    is_superuser: bool
    has_custom_password: bool
    must_change_password: bool

    # اطلاعات پرسنلی/سازمانی — فقط اگر این حساب به یک رکورد Employee سینک‌شده
    # وصل باشد (User.employee_id). کاربران مدیریتی محض (مثل admin) همه این
    # فیلدها را None دریافت می‌کنند؛ فرانت‌اند باید با این حالت کنار بیاید.
    employee_id: int | None = None
    first_name: str | None = None
    last_name: str | None = None
    personnel_code: str | None = None
    site_id: int | None = None
    site_name: str | None = None
    department_id: int | None = None
    department_name: str | None = None
    position_title: str | None = None
    # مشخصات فقط‌خواندنی (Sync از منبع) برای «مشخصات کاربری»
    hire_date_jalali: str | None = None
    education_title: str | None = None
    birth_date_jalali: str | None = None
    national_code: str | None = None
    gender: int | None = None  # ۱ = مرد، ۲ = زن (همان _normalize_gender سینک)
    address: str | None = None
    has_photo: bool = False
    hide_birthday_in_dashboard: bool = False
    leave_requests_disabled: bool = False  # ماژول مرخصی/ماموریت برای سایت این پرسنل از پنل غیرفعال شده
    has_monthly_attendance: bool = False  # آیا سایت خودِ این پرسنل نگاشت تردد دستگاهی تنظیم‌شده دارد
    # گزارش ورود/خروج، «پرسنل آنلاین / آنلاین در محیط کار» و افزودن/ویرایش/حذف دستی رکورد (attendance.manage_clock_records)
    can_manage_clock_records: bool = False
    can_view_error_logs: bool = False  # system.logs — «گزارش خطاها»
    can_view_site_notice_report: bool = False  # آیا site_manager سایتی است (برای «گزارش اطلاعیه‌های سایت من»)
    can_view_vehicles_report: bool = False  # آیا Admin یا نقش «حراست» است (برای «گزارش خودروهای پرسنل»)
    # فلگ‌های منوهای مدیریتی: اگر کاربر (Admin یا هر نقشی) مجوز متناظر را داشته باشد، منوی مربوط نمایش داده می‌شود
    can_manage_sites: bool = False  # sites.manage — «سایت‌ها» و «واحدهای سازمانی»
    can_view_sites: bool = False  # sites.view (یا sites.manage) — مشاهده فقط‌خواندنی «سایت‌ها»
    can_manage_sync: bool = False  # sync.manage — «همگام‌سازی دیتابیس»
    can_manage_users: bool = False  # users.manage — «مدیریت دسترسی» و «انتصاب دسته‌جمعی نقش»
    can_manage_roles: bool = False  # roles.manage — «مدیریت نقش/مجوز»
    can_manage_ip_allowlist: bool = False  # system.ip_allowlist — «رنج‌های IP مجاز»
    can_manage_login_security: bool = False  # system.login_security — «امنیت ورود»
    can_manage_mobile_devices: bool = False  # mobile.devices — «گوشی‌های متصل» (سایت‌محور)
    can_manage_mobile_app: bool = False  # system.mobile_app — تنظیمات اپ اندروید و APK
    mobile_app_enabled: bool = False  # کلید اصلی قابلیت اپ اندروید؛ خاموش = منوها، یادآورها و پیش‌نیاز آن پنهان
    can_view_feedback: bool = False  # feedback.view یا feedback.view_all — مشاهده انتقادات و پیشنهادات
    can_attach_notice_files: bool = False  # notices.attachments — پیوست تصویر/PDF به اطلاعیه‌ی متنی (در هر سایتی)
    can_reply_feedback: bool = False  # feedback.reply — پاسخ به انتقادات و پیشنهادات و تغییر وضعیت (سایت‌محور)
    can_manage_backup: bool = False  # system.backup — «پشتیبان‌گیری»
    # فلگ‌های مجوزهایی که در بک‌اند با require_permission/get_sites_with_permission چک می‌شوند؛
    # هر فلگ True، منو/مسیر متناظر را در فرانت‌اند باز می‌کند
    can_view_employees: bool = False  # employees.view — «پرسنل»
    can_update_employees: bool = False  # employees.update — ویرایش اطلاعات پرسنل
    can_create_employees: bool = False  # employees.create — افزودن دستی پرسنل
    can_manage_vehicles: bool = False  # vehicles.manage — ویرایش/حذف خودروی هر پرسنلی
    can_view_insurance: bool = False  # insurance.view یا insurance.manage — فهرست/خروجی بیمه تکمیلی
    can_manage_insurance: bool = False  # insurance.manage — تنظیمات بیمه تکمیلی
    can_view_family: bool = False  # family.view یا family.manage — مشخصات خانوادگی پرسنل (حق تاهل/اولاد)
    can_manage_family: bool = False  # family.manage — تأیید/رد، سابقه بیمه و تنظیم قواعد
    can_approve_photos: bool = False  # photo.approve — بررسی درخواست بارگذاری/حذف عکس پرسنلی
    photo_requests_pending: int = 0  # درخواست‌های عکس در انتظار (شمارنده‌ی منوی «عکس پرسنل»)
    can_view_bank_accounts: bool = False  # bank_accounts.view یا manage — اطلاعات بانکی پرسنل
    can_manage_bank_accounts: bool = False  # bank_accounts.manage — تعریف بانک‌ها و اصلاح اطلاعات پرسنل
    can_manage_automation_settings: bool = False  # automation.settings — «تنظیمات اتوماسیون اداری» (سایت‌محور)
    can_oa_templates: bool = False  # automation.templates — قالب و سربرگ نامه (سایت‌محور)
    can_oa_access: bool = False  # automation.access — کارتابل اتوماسیون
    can_oa_reassign: bool = False  # automation.reassign — انتقال کارهای باز افراد ترک‌کار/جابه‌جا
    can_manage_leave_settings: bool = False  # leave_requests.settings — تنظیمات مرخصی/ماموریت (سایت‌محور)
    oa_unread: int = 0  # نامه‌های خوانده‌نشده‌ی کارتابل
    oa_pending: int = 0  # مسئولیت‌های باز (در انتظار اقدام)
    oa_overdue: int = 0  # مسئولیت‌های باز با مهلت گذشته
    bank_info_missing: bool = False  # اطلاعات یکی از بانک‌های اجباری سایت کامل نیست (یادآوری)
    bank_info_missing_count: int = 0  # تعداد بانک‌های اجباری تکمیل‌نشده (شمارنده‌ی قرمز «پنل کاربری»)
    family_disabled: bool = False  # فرم «مشخصات خانوادگی» از پنل منابع انسانی غیرفعال شده
    can_view_turnover_report: bool = False  # reports.turnover — گزارش جذب و ترک کار
    can_manage_turnover_categories: bool = False  # reports.turnover_categories — دسته‌بندی علت ترک کار
    notification_template_modules: list[str] = []  # ماژول‌های سراسری با «متن اعلان‌ها»ی قابل‌ویرایش برای این کاربر
    can_admin_loans: bool = False  # loans.policy / loans.finance / loans.view — پنل مدیریت وام
    loans_disabled: bool = True  # ماژول وام برای سایت پرسنل فعال نیست (کارت «درخواست وام» غیرفعال)
    can_manage_careers: bool = False  # careers.manage in at least one site
    can_admin_certificates: bool = False
    can_admin_advances: bool = False  # advances.policy / advances.finance / advances.view — پنل مدیریت مساعده
    advances_disabled: bool = True  # ماژول مساعده برای سایت پرسنل فعال نیست
    insurance_disabled: bool = False  # ماژول بیمه تکمیلی از پنل غیرفعال شده (کاشی «غیرفعال»)
    insurance_left_alerts: int = 0  # ثبت‌نام‌های پرسنل ترک‌کارِ بررسی‌نشده (شمارنده‌ی منوی «بیمه تکمیلی»)
    can_view_sync: bool = False  # sync.view — مشاهده وضعیت همگام‌سازی (فقط‌خواندنی)
    can_run_sync: bool = False  # sync.run — اجرای همگام‌سازی یک سایت
    can_bust_cache: bool = False  # system.cache_bust — پاک‌سازی Cache سرور
    can_manage_system_settings: bool = False  # system.settings — «تنظیمات سامانه» (مثل عکس پس‌زمینه ورود)
    can_manage_birthday_messages: bool = False  # آیا مجوز مدیریت پیام‌های تبریک تولد را دارد
    can_manage_performance_structure: bool = False  # performance.structure.manage — مدیریت ساختار ارزیابی عملکرد
    can_manage_performance_periods: bool = False  # performance.periods.manage — مدیریت دوره‌های ارزیابی عملکرد
    can_manage_performance_forms: bool = False  # performance.forms.manage — مدیریت فرم‌های ارزیابی عملکرد
    can_manage_performance_assignments: bool = False  # performance.assignments.manage — تولید انتساب ارزیابی
    can_view_performance_reports: bool = False  # performance.reports.view — مشاهده گزارش‌های مدیریتی ارزیابی
    can_view_leave_requests: bool = False  # leave_requests.view — مشاهده همه درخواست‌های مرخصی/ماموریت یک سایت
    # True: کاربر فقط مجوز به‌تفکیک نوع مرخصی/ماموریت دارد (مثل نقش «حراست»)، نه مجوز سراسری view/manage؛
    # صفحه‌ی گزارش برایش محدودتر است (بدون درخواست‌های در حال بررسی، بدون خروجی Excel، بدون فیلتر بازه‌ی تاریخ)
    # و همین محدودیت‌ها سمت سرور هم اعمال می‌شوند.
    leave_requests_type_restricted: bool = False
    can_manage_leave_requests: bool = False  # leave_requests.manage — مشاهده و ویرایش همه درخواست‌های مرخصی/ماموریت

    model_config = ConfigDict(from_attributes=True)
