"""
سرویس تنظیمات سراسری قابل‌تغییر از پنل (بدون نیاز به ویرایش .env یا Restart سرور).

همه مقادیر به‌صورت متن در جدول system_settings (کلید/مقدار) ذخیره می‌شوند و این
سرویس تبدیل نوع و پیش‌فرض‌ها را انجام می‌دهد. شامل: فاصله Sync خودکار، محدودیت IP
و پیام آن، اعلان تغییرات، پیش‌نیازهای دسترسی، تنظیمات تبریک تولد، عکس پس‌زمینه
ورود، و برندینگ (متن‌ها، لوگوها به‌صورت Base64، تنظیمات جای‌های نمایش و آیکون PWA).
"""
import json
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import file_store as fs
from app.core.config import get_settings
from app.models.system_setting import SystemSetting
from app.services import branding_surfaces
from app.services.index_html_branding import write_index_html_branding

# ---------- نام کلیدها در جدول system_settings ----------
SYNC_INTERVAL_KEY = "sync_interval_minutes"
LAST_AUTO_SYNC_AT_KEY = "last_auto_sync_at"  # ISO-format UTC — برای تشخیص «الان وقتشه یا نه» مستقل از هر Worker
IP_BLOCKED_MESSAGE_KEY = "ip_blocked_message"
IP_ALLOWLIST_ENABLED_KEY = "ip_allowlist_enabled"
ANNOUNCEMENT_ENABLED_KEY = "announcement_enabled"
ANNOUNCEMENT_TITLE_KEY = "announcement_title"
ANNOUNCEMENT_BODY_KEY = "announcement_body"
ANNOUNCEMENT_VERSION_KEY = "announcement_version"
BIRTHDAY_SEND_TIME_KEY = "birthday_send_time"  # فرمت "HH:MM"
BIRTHDAY_GREETINGS_ENABLED_KEY = "birthday_greetings_enabled"
LAST_BIRTHDAY_GREETINGS_DATE_KEY = "last_birthday_greetings_date"  # فرمت شمسی "YYYY-MM-DD"
LOGIN_BACKGROUND_DATA_KEY = "login_background_data"  # اشاره‌گر فایل یا Base64 قدیمی
LOGIN_BACKGROUND_CONTENT_TYPE_KEY = "login_background_content_type"
APP_LOGO_DATA_KEY = "app_logo_data"  # اشاره‌گر فایل یا Base64 قدیمی — لوگوی درون‌برنامه‌ای عمومی (اسپلش، صفحه ورود، نوار بالا، پنل کاربری)
APP_LOGO_CONTENT_TYPE_KEY = "app_logo_content_type"
APP_LOGO_SMALL_DATA_KEY = "app_logo_small_data"  # اشاره‌گر فایل یا Base64 قدیمی — نسخه اختصاصی برای اندازه‌های کوچک (نوار بالا، صفحه ورود)
APP_LOGO_SMALL_CONTENT_TYPE_KEY = "app_logo_small_content_type"
PWA_ICON_DATA_KEY = "pwa_icon_data"  # اشاره‌گر فایل یا Base64 قدیمی — آیکون اختصاصی Manifest/صفحه اصلی گوشی
PWA_ICON_CONTENT_TYPE_KEY = "pwa_icon_content_type"
FAVICON_DATA_KEY = "favicon_data"  # اشاره‌گر فایل یا Base64 قدیمی — آیکون اختصاصی تب مرورگر
FAVICON_CONTENT_TYPE_KEY = "favicon_content_type"

BROWSER_TITLE_KEY = "browser_title"  # عنوان تب مرورگر (document.title) — سراسر پروژه
MANIFEST_NAME_KEY = "manifest_name"  # نام کامل اپ نصب‌شده (ویندوز: منوی استارت/عنوان پنجره؛ اندروید: دیالوگ نصب)
MANIFEST_SHORT_NAME_KEY = "manifest_short_name"  # زیر آیکون، روی صفحه اصلی گوشی بعد از نصب PWA
MANIFEST_DESCRIPTION_KEY = "manifest_description"  # توضیح داخل خودِ Manifest (فروشگاه/دیالوگ نصب)
SPLASH_TITLE_KEY = "splash_title"
SPLASH_SUBTITLE_KEY = "splash_subtitle"
LOGIN_TITLE_KEY = "login_title"
LOGIN_SUBTITLE_KEY = "login_subtitle"
SIDEBAR_TITLE_KEY = "sidebar_title"  # نوار بالای پنل، کنار لوگو
PROFILE_TITLE_KEY = "profile_title"  # پنل کاربری، زیر لوگو
PROFILE_SUBTITLE_KEY = "profile_subtitle"
AUTH_TITLE_KEY = "auth_title"  # فراموشی/بازیابی رمز - خالی = همان متن‌های صفحه ورود
AUTH_SUBTITLE_KEY = "auth_subtitle"
BRANDING_SURFACES_KEY = "branding_surfaces"  # JSON - تنظیمات به تفکیک جای نمایش (branding_surfaces.py)
PWA_ICON_SETTINGS_KEY = "pwa_icon_settings"  # JSON - مقیاس/پس‌زمینه آیکون‌های تولیدشده PWA

# مقادیر پیش‌فرض متن‌های برندینگ، وقتی از پنل مقداری ذخیره نشده باشد
DEFAULT_BROWSER_TITLE = "پرتال سازمانی پرسنل فایپکو"
DEFAULT_MANIFEST_NAME = "پرتال فایپکو"
DEFAULT_MANIFEST_SHORT_NAME = "فایپکو"
DEFAULT_MANIFEST_DESCRIPTION = "پرتال سازمانی مدیریت پرسنل و اطلاع‌رسانی"
DEFAULT_SPLASH_TITLE = "شرکت تولیدی صنعتی فواد الیاف"
DEFAULT_SPLASH_SUBTITLE = "سامانه مدیریت پرسنل"
DEFAULT_LOGIN_TITLE = "سامانه مدیریت پرسنل فایپکو"
DEFAULT_LOGIN_SUBTITLE = "شرکت تولیدی صنعتی فواد الیاف"
DEFAULT_SIDEBAR_TITLE = "فایپکو"
DEFAULT_PROFILE_TITLE = "شرکت تولیدی صنعتی فواد الیاف"
DEFAULT_PROFILE_SUBTITLE = "سامانه مدیریت پرسنل فایپکو"

DEFAULT_IP_BLOCKED_MESSAGE = (
    "دسترسی به پرتال فقط از شبکه مجاز (دفتر شرکت) امکان‌پذیر است. "
    "لطفاً اتصال VPN خود را قطع کنید و دوباره تلاش کنید."
)
DEFAULT_BIRTHDAY_SEND_TIME = "09:00"


class SystemSettingsService:
    """خواندن/نوشتن تنظیمات سراسری روی جدول system_settings با یک AsyncSession."""

    def __init__(self, db: AsyncSession):
        """ورودی: Session دیتابیس."""
        self.db = db

    async def _get_raw(self, key: str) -> str | None:
        """مقدار متنی خام یک کلید، یا None اگر ذخیره نشده باشد."""
        result = await self.db.execute(select(SystemSetting).where(SystemSetting.key == key))
        row = result.scalar_one_or_none()
        return row.value if row else None

    async def _set_raw(self, key: str, value: str) -> None:
        """مقدار یک کلید را درج یا به‌روز و بلافاصله commit می‌کند."""
        result = await self.db.execute(select(SystemSetting).where(SystemSetting.key == key))
        row = result.scalar_one_or_none()
        if fs.is_brand(key):
            await self.db.execute(delete(SystemSetting).where(SystemSetting.key == "storage.copy."+key))
        if row is None:
            self.db.add(SystemSetting(key=key, value=value))
        else:
            row.value = value
        await self.db.commit()

    async def _delete_raw(self, key: str) -> None:
        """ردیف یک کلید را (در صورت وجود) حذف و commit می‌کند."""
        result = await self.db.execute(select(SystemSetting).where(SystemSetting.key == key))
        row = result.scalar_one_or_none()
        if row is not None:
            if fs.is_brand(key):
                await self.db.execute(delete(SystemSetting).where(SystemSetting.key == "storage.copy."+key))
            await self.db.delete(row)
            await self.db.commit()

    # ---------- فاصله زمانی Sync خودکار ----------

    async def get_sync_interval_minutes(self) -> int:
        """
        اگر هنوز از پنل تغییر داده نشده، مقدار پیش‌فرض همان SYNC_INTERVAL_MINUTES
        در .env است. خروجی: فاصله Sync خودکار به دقیقه.
        """
        raw = await self._get_raw(SYNC_INTERVAL_KEY)
        if raw is None:
            return get_settings().SYNC_INTERVAL_MINUTES
        return int(raw)

    async def set_sync_interval_minutes(self, minutes: int) -> int:
        """فاصله Sync را ذخیره و برمی‌گرداند. خطا: ValueError برای کمتر از ۱ دقیقه."""
        if minutes < 1:
            raise ValueError("فاصله زمانی Sync باید حداقل ۱ دقیقه باشد")
        await self._set_raw(SYNC_INTERVAL_KEY, str(minutes))
        return minutes

    async def get_last_auto_sync_at(self) -> datetime | None:
        """زمان آخرین Sync خودکار (از رشته ISO)، یا None."""
        raw = await self._get_raw(LAST_AUTO_SYNC_AT_KEY)
        if raw is None:
            return None
        return datetime.fromisoformat(raw)

    async def set_last_auto_sync_at(self, when: datetime) -> None:
        """زمان آخرین Sync خودکار را به‌صورت ISO ذخیره می‌کند."""
        await self._set_raw(LAST_AUTO_SYNC_AT_KEY, when.isoformat())

    # ---------- پیام نمایش‌داده‌شده وقتی IP کاربر مجاز نیست ----------

    async def get_ip_blocked_message(self) -> str:
        """متن ذخیره‌شده پیام مسدودی IP، یا متن پیش‌فرض."""
        raw = await self._get_raw(IP_BLOCKED_MESSAGE_KEY)
        return raw if raw else DEFAULT_IP_BLOCKED_MESSAGE

    async def set_ip_blocked_message(self, message: str) -> str:
        """متن پیام (trim‌شده) را ذخیره و برمی‌گرداند. خطا: ValueError برای متن خالی."""
        message = message.strip()
        if not message:
            raise ValueError("متن پیام نمی‌تواند خالی باشد")
        await self._set_raw(IP_BLOCKED_MESSAGE_KEY, message)
        return message

    # ---------- اعلان تغییرات پرتال (دیالوگ خوش‌آمد) ----------

    async def get_announcement(self) -> dict:
        """
        اعلان تغییرات اخیر پرتال که هنگام ورود به کاربر نمایش داده می‌شود.
        خروجی: dict با enabled، title، body، version.

        `version` کلید اصلی طراحی است: وقتی ادمین متن را ویرایش می‌کند،
        نسخه یک واحد بالا می‌رود. کاربری که «دیگر نمایش نده» را زده،
        اعلان **جدید** را دوباره می‌بیند - وگرنه یک‌بار رد کردن یعنی
        هرگز ندیدن هیچ اعلان بعدی.
        """
        raw_version = await self._get_raw(ANNOUNCEMENT_VERSION_KEY)
        return {
            "enabled": (await self._get_raw(ANNOUNCEMENT_ENABLED_KEY)) == "true",
            "title": await self._get_raw(ANNOUNCEMENT_TITLE_KEY) or "",
            "body": await self._get_raw(ANNOUNCEMENT_BODY_KEY) or "",
            "version": int(raw_version) if raw_version and raw_version.isdigit() else 0,
        }

    async def set_announcement(self, enabled: bool, title: str, body: str) -> dict:
        """
        اعلان را ذخیره می‌کند؛ هر ذخیره‌ای که **محتوا** (عنوان/متن) را عوض کند، نسخه را
        بالا می‌برد تا همه دوباره ببینند. خروجی: اعلان ذخیره‌شده.
        """
        current = await self.get_announcement()
        version = current["version"]
        if title != current["title"] or body != current["body"]:
            version += 1
        await self._set_raw(ANNOUNCEMENT_ENABLED_KEY, "true" if enabled else "false")
        await self._set_raw(ANNOUNCEMENT_TITLE_KEY, title)
        await self._set_raw(ANNOUNCEMENT_BODY_KEY, body)
        await self._set_raw(ANNOUNCEMENT_VERSION_KEY, str(version))
        return {"enabled": enabled, "title": title, "body": body, "version": version}

    # ---------- پیش‌نیازهای دسترسی (اطلاعیه خوانده‌نشده / ارزیابی انجام‌نشده) ----------

    async def get_access_gate(self, key: str) -> bool:
        """
        وضعیت یک پیش‌نیاز دسترسی (کلید داده‌شده). پیش‌فرض خاموش است چون یک محدودیت
        است و فعال‌بودن پیش‌فرض همه کاربران را قفل می‌کرد.
        """
        raw = await self._get_raw(key)
        return raw == "true"

    async def set_access_gate(self, key: str, enabled: bool) -> bool:
        """وضعیت یک پیش‌نیاز دسترسی را ذخیره و برمی‌گرداند."""
        await self._set_raw(key, "true" if enabled else "false")
        return enabled

    # ---------- کلید فعال/غیرفعال محدودیت IP — مستقل از این‌که رنجی ثبت شده یا نه ----------

    async def get_ip_allowlist_enabled(self) -> bool:
        """آیا محدودیت IP فعال است (پیش‌فرض خاموش)."""
        raw = await self._get_raw(IP_ALLOWLIST_ENABLED_KEY)
        return raw == "true"

    async def set_ip_allowlist_enabled(self, enabled: bool) -> bool:
        """وضعیت محدودیت IP را ذخیره و برمی‌گرداند."""
        await self._set_raw(IP_ALLOWLIST_ENABLED_KEY, "true" if enabled else "false")
        return enabled

    # ---------- ساعت ارسال روزانه پیام تبریک تولد ----------

    async def get_birthday_send_time(self) -> tuple[int, int]:
        """(ساعت, دقیقه) — پیش‌فرض ۰۹:۰۰."""
        raw = await self._get_raw(BIRTHDAY_SEND_TIME_KEY) or DEFAULT_BIRTHDAY_SEND_TIME
        hour_str, minute_str = raw.split(":")
        return int(hour_str), int(minute_str)

    async def set_birthday_send_time(self, hour: int, minute: int) -> tuple[int, int]:
        """ساعت ارسال را به فرمت HH:MM ذخیره می‌کند. خطا: ValueError برای ساعت/دقیقه نامعتبر."""
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("ساعت/دقیقه نامعتبر است")
        await self._set_raw(BIRTHDAY_SEND_TIME_KEY, f"{hour:02d}:{minute:02d}")
        return hour, minute

    # ---------- کلید فعال/غیرفعال پیام تبریک تولد — مستقل از خالی/پر بودن پول ----------

    async def get_birthday_greetings_enabled(self) -> bool:
        """آیا ارسال خودکار تبریک تولد فعال است؛ پیش‌فرض فعال، مگر صراحتاً "false" ذخیره شده باشد."""
        raw = await self._get_raw(BIRTHDAY_GREETINGS_ENABLED_KEY)
        # پیش‌فرض True است (برخلاف IP Allowlist) چون خودِ «پول خالی = ارسال نشدن»
        # از قبل یک محافظت کافی است؛ این کلید فقط برای خاموش‌کردن موقت است.
        return raw != "false"

    async def set_birthday_greetings_enabled(self, enabled: bool) -> bool:
        """وضعیت تبریک تولد را ذخیره و برمی‌گرداند."""
        await self._set_raw(BIRTHDAY_GREETINGS_ENABLED_KEY, "true" if enabled else "false")
        return enabled

    async def get_last_birthday_greetings_date(self) -> str | None:
        """آخرین تاریخ شمسی (YYYY-MM-DD) که پیام تبریک تولد واقعاً ارسال شد — برای جلوگیری از ارسال تکراری."""
        return await self._get_raw(LAST_BIRTHDAY_GREETINGS_DATE_KEY)

    async def set_last_birthday_greetings_date(self, jalali_date: str) -> None:
        """تاریخ شمسی آخرین ارسال تبریک تولد را ذخیره می‌کند."""
        await self._set_raw(LAST_BIRTHDAY_GREETINGS_DATE_KEY, jalali_date)

    # ---------- عکس پس‌زمینه صفحه ورود (قابلیت «تنظیمات سامانه») ----------
    # صفحه ورود قبل از احراز هویت نمایش داده می‌شود، پس Endpoint دریافت این عکس
    # بدون نیاز به ورود در دسترس است. دادهٔ جدید روی دیسک خصوصی و مسیر آن در تنظیمات ذخیره می‌شود.

    async def get_login_background(self) -> tuple[bytes, str] | None:
        """(محتوای باینری، content_type) یا None اگر هنوز چیزی آپلود نشده."""
        raw = await self._get_raw(LOGIN_BACKGROUND_DATA_KEY)
        if raw is None:
            return None
        content_type = await self._get_raw(LOGIN_BACKGROUND_CONTENT_TYPE_KEY) or "image/jpeg"
        data = await fs.branding(raw)
        return (data, content_type) if data else None

    async def set_login_background(self, content: bytes, content_type: str) -> None:
        """عکس پس‌زمینه ورود و نوع آن را ذخیره می‌کند."""
        await self._set_raw(LOGIN_BACKGROUND_DATA_KEY, await fs.save("branding", "login-background", content, content_type))
        await self._set_raw(LOGIN_BACKGROUND_CONTENT_TYPE_KEY, content_type)

    async def delete_login_background(self) -> None:
        """هر دو کلید داده و نوع عکس پس‌زمینه ورود را حذف می‌کند."""
        result = await self.db.execute(
            select(SystemSetting).where(
                SystemSetting.key.in_([LOGIN_BACKGROUND_DATA_KEY, LOGIN_BACKGROUND_CONTENT_TYPE_KEY, "storage.copy."+LOGIN_BACKGROUND_DATA_KEY])
            )
        )
        for row in result.scalars().all():
            await self.db.delete(row)
        await self.db.commit()

    # ---------- برندینگ (لوگوها + متن‌های مجزای هر بخش) — «تنظیمات سامانه» ----------
    # همه این‌ها بدون احراز هویت هم در دسترس‌اند — لوگو/متن‌ها
    # باید در اسپلش‌اسکرین/صفحه ورود (قبل از Login) و در خودِ Manifest PWA
    # (که مرورگر بدون هیچ Header ای می‌گیرد) هم درست نمایش داده شوند.

    # نام فیلد متنی ← (کلید در جدول، مقدار پیش‌فرض)؛ یک ساختار Generic به‌جای یک متد برای هر فیلد
    _TEXT_FIELDS = {
        "browser_title": (BROWSER_TITLE_KEY, DEFAULT_BROWSER_TITLE),
        "manifest_name": (MANIFEST_NAME_KEY, DEFAULT_MANIFEST_NAME),
        "manifest_short_name": (MANIFEST_SHORT_NAME_KEY, DEFAULT_MANIFEST_SHORT_NAME),
        "manifest_description": (MANIFEST_DESCRIPTION_KEY, DEFAULT_MANIFEST_DESCRIPTION),
        "splash_title": (SPLASH_TITLE_KEY, DEFAULT_SPLASH_TITLE),
        "splash_subtitle": (SPLASH_SUBTITLE_KEY, DEFAULT_SPLASH_SUBTITLE),
        "login_title": (LOGIN_TITLE_KEY, DEFAULT_LOGIN_TITLE),
        "login_subtitle": (LOGIN_SUBTITLE_KEY, DEFAULT_LOGIN_SUBTITLE),
        "sidebar_title": (SIDEBAR_TITLE_KEY, DEFAULT_SIDEBAR_TITLE),
        "profile_title": (PROFILE_TITLE_KEY, DEFAULT_PROFILE_TITLE),
        "profile_subtitle": (PROFILE_SUBTITLE_KEY, DEFAULT_PROFILE_SUBTITLE),
        "auth_title": (AUTH_TITLE_KEY, ""),
        "auth_subtitle": (AUTH_SUBTITLE_KEY, ""),
    }

    # نام لوگو ← (کلید داده Base64، کلید content_type)؛ هر لوگو برای یک مصرف متفاوت
    _LOGO_FIELDS = {
        "app_logo": (APP_LOGO_DATA_KEY, APP_LOGO_CONTENT_TYPE_KEY),
        "app_logo_small": (APP_LOGO_SMALL_DATA_KEY, APP_LOGO_SMALL_CONTENT_TYPE_KEY),
        "pwa_icon": (PWA_ICON_DATA_KEY, PWA_ICON_CONTENT_TYPE_KEY),
        "favicon": (FAVICON_DATA_KEY, FAVICON_CONTENT_TYPE_KEY),
        # لوگوی اختصاصی هر جای نمایش (logo_source=custom)
        **{
            f"surface_{name}": (f"surface_logo_{name}_data", f"surface_logo_{name}_content_type")
            for name in branding_surfaces.SURFACES
        },
    }

    async def get_branding(self) -> dict:
        """
        خروجی: dict کامل برندینگ = متن‌ها (یا پیش‌فرض)، has_custom_<لوگو> برای هر لوگو،
        تنظیمات ادغام‌شده جای‌های نمایش (surfaces) و آیکون PWA (pwa_icon).
        """
        texts = {}
        for field_name, (key, default) in self._TEXT_FIELDS.items():
            texts[field_name] = await self._get_raw(key) or default
        logos = {}
        for field_name, (data_key, _content_type_key) in self._LOGO_FIELDS.items():
            logos[f"has_custom_{field_name}"] = await fs.available(await self._get_raw(data_key))
        surfaces = branding_surfaces.merged_surfaces(await self._get_raw(BRANDING_SURFACES_KEY))
        pwa_icon = branding_surfaces.merged_pwa_icon(await self._get_raw(PWA_ICON_SETTINGS_KEY))
        return {**texts, **logos, "surfaces": surfaces, "pwa_icon": pwa_icon}

    async def set_surface(self, surface: str, patch: dict) -> dict:
        """
        ذخیره فقط مقادیر تغییرکرده‌ی یک جای نمایش (روی JSON موجود ادغام می‌شود).
        خروجی: برندینگ کامل به‌روزشده. خطا: ValueError برای Surface نامعتبر.
        """
        clean = branding_surfaces.sanitize_surface_patch(surface, patch)
        raw = await self._get_raw(BRANDING_SURFACES_KEY)
        # JSON خراب/نامعتبر با یک dict خالی جایگزین می‌شود
        try:
            stored = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        stored.setdefault(surface, {}).update(clean)
        await self._set_raw(BRANDING_SURFACES_KEY, json.dumps(stored, ensure_ascii=False))
        return await self.get_branding()

    async def reset_surface(self, surface: str) -> dict:
        """
        همه تنظیمات ذخیره‌شده یک جای نمایش را حذف می‌کند (بازگشت به پیش‌فرض).
        خروجی: برندینگ کامل. خطا: ValueError برای Surface نامعتبر.
        """
        if surface not in branding_surfaces.SURFACES:
            raise ValueError("جای نمایش نامعتبر است")
        raw = await self._get_raw(BRANDING_SURFACES_KEY)
        try:
            stored = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            stored = {}
        if isinstance(stored, dict) and surface in stored:
            del stored[surface]
            await self._set_raw(BRANDING_SURFACES_KEY, json.dumps(stored, ensure_ascii=False))
        return await self.get_branding()

    async def set_pwa_icon_settings(self, patch: dict) -> dict:
        """مقادیر معتبر patch را روی تنظیمات فعلی آیکون PWA ادغام و ذخیره می‌کند. خروجی: برندینگ کامل."""
        current = branding_surfaces.merged_pwa_icon(await self._get_raw(PWA_ICON_SETTINGS_KEY))
        current.update(branding_surfaces.sanitize_pwa_patch(patch))
        await self._set_raw(PWA_ICON_SETTINGS_KEY, json.dumps(current, ensure_ascii=False))
        return await self.get_branding()

    async def set_branding(self, **fields: str | None) -> dict:
        """
        هر کلید باید یکی از _TEXT_FIELDS باشد؛ مقدار خالی/None یعنی «به
        پیش‌فرض برگرد» (ردیفش پاک می‌شود، نه این‌که رشته خالی ذخیره شود).
        کلیدهای ناشناخته نادیده گرفته می‌شوند. خروجی: برندینگ کامل.
        """
        for field_name, value in fields.items():
            if field_name not in self._TEXT_FIELDS:
                continue
            key, _default = self._TEXT_FIELDS[field_name]
            if value:
                await self._set_raw(key, value)
            else:
                await self._delete_raw(key)
        branding = await self.get_branding()
        # عنوان داخل خودِ فایل dist/index.html هم نوشته می‌شود، چون Service Worker
        # نسخه استاتیک آن را پیش‌کش می‌کند و بدون این کار عنوان زمان Build نمایش داده می‌شد.
        if "browser_title" in fields or "manifest_short_name" in fields:
            write_index_html_branding(branding["browser_title"], branding["manifest_short_name"])
        return branding

    async def get_logo(self, which: str) -> tuple[bytes, str] | None:
        """ورودی: نام لوگو از _LOGO_FIELDS. خروجی: (بایت‌ها، content_type) یا None اگر آپلود نشده."""
        data_key, content_type_key = self._LOGO_FIELDS[which]
        raw = await self._get_raw(data_key)
        if raw is None:
            return None
        content_type = await self._get_raw(content_type_key) or "image/png"
        data = await fs.branding(raw)
        return (data, content_type) if data else None

    async def set_logo(self, which: str, content: bytes, content_type: str) -> None:
        """لوگوی داده‌شده را در فضای فایل همراه content_type ذخیره می‌کند."""
        data_key, content_type_key = self._LOGO_FIELDS[which]
        await self._set_raw(data_key, await fs.save("branding", which, content, content_type))
        await self._set_raw(content_type_key, content_type)

    async def delete_logo(self, which: str) -> None:
        """داده و نوع یک لوگو را حذف می‌کند (بازگشت به لوگوی پیش‌فرض)."""
        data_key, content_type_key = self._LOGO_FIELDS[which]
        await self._delete_raw(data_key)
        await self._delete_raw(content_type_key)
