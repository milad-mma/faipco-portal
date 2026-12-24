"""مدل‌های ورودی/خروجی API بیمه تکمیلی."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class InsuranceMemberIn(BaseModel):
    """یک عضو خانواده در فرم ثبت‌نام (مقادیر خام؛ نرمال‌سازی در insurance_rules)."""

    member_type: str
    first_name: str = ""
    last_name: str = ""
    father_name: str = ""
    birth_date: str = ""
    marital_status: int | None = None
    national_id: str = ""
    birth_certificate_no: str = ""
    kafala_status: str | None = None  # yes / no / None
    client_key: str | None = Field(
        default=None, max_length=64
    )  # شناسه موقت سمت فرم (استفاده نمی‌شود، برای سازگاری)
    document_id: int | None = None  # شناسه مدرک آپلودشده؛ برای «تکفل: بله» الزامی
    id: int | None = None  # شناسه عضو قبلی هنگام ویرایش


class InsuranceRegistrationIn(BaseModel):
    """بدنه ثبت/ویرایش ثبت‌نام: فیلدهای قابل ویرایش شخص اصلی + فهرست کامل اعضا."""

    father_name: str = ""
    birth_certificate_no: str = ""
    mobile_number: str = ""
    marital_status: int | None = None
    insurance_no: str = ""
    bank_code: int | None = None
    account_number: str = ""
    sheba: str = ""
    account_type: int | None = None
    account_owner: str = ""
    account_owner_national_id: str = ""
    members: list[InsuranceMemberIn] = []
    remove_document_ids: list[int] = Field(default_factory=list, max_length=100)


class InsuranceDocumentOut(BaseModel):
    """مشخصات یک مدرک (بدون محتوای فایل)."""

    id: int
    file_name: str
    content_type: str
    size_bytes: int
    uploaded_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InsuranceMemberOut(BaseModel):
    """یک عضو خانواده همراه مدرکش، برای نمایش/ویرایش."""

    id: int
    member_type: str
    relation_code: int
    dependency_code: int
    first_name: str
    last_name: str
    father_name: str
    birth_date: str
    gender: int
    marital_status: int
    national_id: str
    birth_certificate_no: str
    mobile_number: str
    kafala_status: str | None
    document: InsuranceDocumentOut | None = None
    document_rejected_at: datetime | None = None  # مدرک این عضو توسط مدیر رد شده و باید دوباره آپلود شود

    model_config = ConfigDict(from_attributes=True)


class InsuranceRegistrationOut(BaseModel):
    contract_id: int
    coverage_start: str | None = None
    submitted_at: datetime | None = None
    edited_at: datetime | None = None
    """ثبت‌نام کامل یک پرسنل با اعضا."""

    id: int
    employee_id: int
    personnel_code: str
    first_name: str
    last_name: str
    father_name: str
    birth_date: str
    gender: int
    marital_status: int
    national_id: str
    birth_certificate_no: str
    mobile_number: str
    employment_date: str
    insurance_no: str
    bank_code: int
    account_number: str
    sheba: str
    account_type: int
    account_owner: str
    account_owner_national_id: str
    created_at: datetime
    updated_at: datetime
    employee_left_at: datetime | None = None  # زمان ثبت ترک کار توسط Sync (Migration 116)
    left_reviewed_at: datetime | None = None  # «بررسی شد» هشدار ترک کار توسط مسئول بیمه
    members: list[InsuranceMemberOut] = []

    model_config = ConfigDict(from_attributes=True)


class InsuranceEmployeeOut(BaseModel):
    """اطلاعات فقط‌نمایشی شخص اصلی (از جدول پرسنل) و فهرست فیلدهایی که هنوز از کاراوب نیامده‌اند."""

    personnel_code: str
    first_name: str
    last_name: str
    national_id: str | None
    mobile: str | None
    birth_date: str | None
    employment_date: str | None
    gender: int | None
    missing: list[str]  # نام فیلدهای خالی (مثلاً «تاریخ استخدام»)؛ خالی = آماده ثبت‌نام


class InsuranceMyStatusOut(BaseModel):
    period: dict | None = None
    previous: InsuranceRegistrationOut | None = None
    """همه چیزی که صفحه ثبت‌نام پرسنل لازم دارد: وضعیت ماژول، پرسنل، ثبت‌نام قبلی، نرخ‌ها، فهرست‌ها."""

    enabled: bool
    grant_ends_at: datetime | None = (
        None  # ثبت‌نام سایت بسته، ولی برای این پرسنل تا این زمان باز است (Migration 116)
    )
    employee: InsuranceEmployeeOut | None
    registration: InsuranceRegistrationOut | None
    rate_table: dict
    notes: list[str]
    bank_codes: dict[int, str]
    account_types: dict[int, str]
    member_types: dict[str, dict]


class InsuranceSettingsOut(BaseModel):
    """تنظیمات سراسری ماژول: جدول نرخ، توضیحات، متن اطلاعیه‌ی رد (فعال/غیرفعال بودن سایتی است: /insurance/sites)."""

    rate_table: dict
    notes: list[str]
    change_approved_title: str = ""
    change_approved_body: str = ""
    change_rejected_title: str = ""
    change_rejected_body: str = ""
    reject_notice_title: str = ""  # عنوان اطلاعیه‌ی رد مدرک؛ «{نام عضو}» جایگزین می‌شود
    reject_notice_body: str = ""  # متن اطلاعیه‌ی رد مدرک
    # راهنمای «پیگیری فاکتورهای ارسالی» برای پرسنل؛ متن ساده با لینک ([متن](آدرس) یا آدرس خام)
    invoice_guide: str = ""
    # کاربر می‌تواند این تنظیمات مشترک را تغییر دهد؟ (فقط insurance.manage برای همه‌ی سایت‌ها؛ مدیر یک سایت فقط
    # می‌بیند و کلید فعال/غیرفعال سایت خودش را دارد)
    editable: bool = True


class InsuranceSettingsIn(BaseModel):
    """به‌روزرسانی جزئی تنظیمات؛ فقط فیلدهای ارسالی تغییر می‌کنند."""

    rate_table: dict | None = None
    notes: list[str] | None = None
    change_approved_title: str | None = Field(default=None, max_length=255)
    change_approved_body: str | None = Field(default=None, max_length=2000)
    change_rejected_title: str | None = Field(default=None, max_length=255)
    change_rejected_body: str | None = Field(default=None, max_length=2000)
    reject_notice_title: str | None = Field(default=None, max_length=255)
    reject_notice_body: str | None = Field(default=None, max_length=2000)
    invoice_guide: str | None = Field(default=None, max_length=20000)


class InsuranceInvoiceGuideOut(BaseModel):
    """متن راهنمای پیگیری فاکتورها برای پرسنل (GET /insurance/invoice-guide). خالی = هنوز نوشته نشده."""

    text: str


class InsuranceListItemOut(BaseModel):
    edited_at: datetime | None = None
    """یک ردیف فهرست مدیریتی ثبت‌نام‌ها."""

    id: int
    employee_id: int
    personnel_code: str
    first_name: str
    last_name: str
    national_id: str
    mobile_number: str
    site_id: int | None
    site_name: str | None
    department_name: str | None
    members_count: int
    documents_count: int
    non_dependent_count: int = 0  # اعضایی که «تحت کفالت اینجانب نمی‌باشد» زده شده‌اند
    rejected_documents_count: int = 0  # اعضایی که مدرکشان رد شده و هنوز دوباره ثبت نشده‌اند
    employee_active: bool = True  # False = پرسنل ترک کار کرده (غیرفعال در Sync)؛ ثبت‌نام حذف نمی‌شود
    employee_left_at: datetime | None = None
    termination_date: str | None = None
    left_reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class InsuranceRejectDocumentIn(BaseModel):
    """متن اطلاعیه‌ی رد مدرک که مدیر در پنجره‌ی تأیید ویرایش کرده (اختیاری؛ خالی = متن تنظیمات)."""

    title: str | None = Field(default=None, max_length=255)
    body: str | None = Field(default=None, max_length=2000)


class InsuranceRejectDocumentOut(BaseModel):
    """پاسخ رد مدرک یک عضو: نام عضو و شناسه اطلاعیه‌ای که برای ثبت‌نام‌کننده فرستاده شد."""

    member_name: str
    notice_id: int


class InsuranceListOut(BaseModel):
    active_registered: int = 0
    """فهرست صفحه‌بندی‌شده + آمار: تعداد ثبت‌نام‌شده و تعداد پرسنل فعال."""

    items: list[InsuranceListItemOut]
    total: int
    registered: int
    eligible: int
    left_alert_count: int = 0  # ثبت‌نام‌های پرسنل ترک‌کارِ بررسی‌نشده (در سایت‌های مجاز)


class InsuranceSiteStatusOut(BaseModel):
    """وضعیت فعال/غیرفعال ثبت‌نام بیمه تکمیلی در یک سایت (GET /insurance/sites)."""

    site_id: int
    site_name: str
    enabled: bool


class InsuranceSiteStatusIn(BaseModel):
    """بدنه‌ی PUT /insurance/sites/{site_id}."""

    enabled: bool


class InsuranceGrantIn(BaseModel):
    contract_id: int = 1
    """بازه‌ی ثبت‌نام اختصاصی برای یک پرسنل (حتی وقتی ثبت‌نام سایتش بسته است)."""

    employee_id: int
    starts_at: datetime
    ends_at: datetime
    note: str | None = Field(default=None, max_length=300)


class InsuranceGrantOut(BaseModel):
    id: int
    employee_id: int
    personnel_code: str
    first_name: str
    last_name: str
    site_name: str | None = None
    starts_at: datetime
    ends_at: datetime
    note: str | None = None
    is_current: bool = False


class LegacyContractIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=150)
    number: str = Field(default="", max_length=80)
    unit: str = Field(pattern="^(days|months)$")
    wait: int = Field(ge=0, le=3650)
    days: int = Field(ge=1, le=365)
    hire_enabled: bool


class ContractIn(BaseModel):
    hire_enabled: bool = True
    title: str = Field(min_length=1, max_length=150)
    insurer: str = Field(min_length=1, max_length=100)
    number: str = Field(default="", max_length=80)
    sites: list[int] = Field(min_length=1, max_length=500)
    start: str
    end: str
    opens: str
    closes: str
    unit: str = Field(pattern="^(days|months)$")
    wait: int = Field(ge=0, le=3650)
    days: int = Field(ge=1, le=365)
    template: str = Field(pattern="^(iran|general)$")
    notes: list[str] = Field(max_length=50)
    rate_table: dict


class InsuranceAction(BaseModel):
    action: str = Field(max_length=40)
    reason: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=1000)
    days: int = Field(default=7, ge=1, le=365)
    date: str | None = None
