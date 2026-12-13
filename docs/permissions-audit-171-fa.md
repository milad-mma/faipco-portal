# فایپکو | ممیزی مجوزها و تغییرات ۱۷۱

۱۳ دسامبر ۲۰۲۶

## نتیجه برای مدیر سامانه

از ۶۸ کد در نصب آزمایشی نسخهٔ ۱۷۰ با دادهٔ اولیه، برای ۶۵ مورد شواهد استفاده پیدا شد. برای سه کد کنترل مستقیم یک قابلیت پیدا نشد. تعداد دیتابیس مقصد ممکن است به‌ویژه با انواع مرخصی تعریف‌شده در شرکت متفاوت باشد. روی سرور اصلی پرس‌وجو یا تغییری انجام نشده است.

| کد | دلیل | تصمیم |
|---|---|---|
| `performance.evaluate` | ارزیاب از ساختار، انتساب و کنترل دسترسی به همان ارزیابی مشخص می‌شود. | در مهاجرت ۱۷۱ حذف می‌شود. |
| `notices.create` | در notice_service.py فرستنده برای مقصد انتخابی سنجیده می‌شود. این کد مجوز پایهٔ لازم برای ارسال نیست. | حفظ شد. در صورت تصویب حذف باید از seed هم برداشته شود. |
| `notices.target.role` | در _can_target مجوز ارسال جدید به نقش بررسی نمی‌شود و این مقصد رد می‌شود. نوع role هنوز برای مخاطبان تاریخی خوانده می‌شود. | مهاجرت ۰۳۶ کد را حذف کرده ولی scripts/seed_permissions.py آن را می‌سازد. فعلاً تغییر نکرده است. در پاک‌سازی آینده سوابق مخاطبان قبلی حفظ شوند. |

مهاجرت ۱۷۱ توضیح `performance.assignments.manage` را به «تخصیص فرم به سمت‌ها و مدیریت انتساب‌ها» تغییر می‌دهد. کد، شناسه و انتساب‌های این مجوز ثابت‌اند. مجوزهای دیگر ماژول‌ها تغییر نکرده‌اند. در نصب آزمایشی پس از ارتقا و اجرای مجدد seed تعداد مجوزها ۶۷ بود.

## اثر غیرمستقیم و بازگشت

در `backend/app/core/site_access.py` تابع `_data_grants` از اعطاهای مستقیم و نقش‌ها برای محاسبهٔ محدودهٔ عمومی سایت‌ها استفاده می‌کند. سه کد بالا در فهرست استثناها نیستند. اگر تنها مبنای دسترسی عمومی کاربر به سایتی چنین کدی باشد، با حذف آن ممکن است دامنهٔ مشاهدهٔ کاربر محدودتر شود. اعطای مجوز قدرتمندتر به‌عنوان جایگزین خودکار توصیه نمی‌شود.

قبل از ارتقا از پایگاه نسخهٔ پشتیبان بگیرید. دستور فقط‌خواندنی زیر روی دیتابیس مقصد، اعطاهای مستقیم و نقش‌های درگیر را با شناسه نشان می‌دهد. فهرست نقش به معنای تعداد کاربران مؤثر نیست. برای نقش‌ها سایت را از محل انتساب نقش به کاربر بررسی کنید.

```sql
SELECT p.code, 'direct' AS source, u.user_id AS subject_id, u.site_id
FROM permissions p JOIN user_permissions u ON u.permission_id = p.id
WHERE p.code IN ('performance.evaluate', 'notices.create', 'notices.target.role')
UNION ALL
SELECT p.code, 'role', r.role_id, NULL
FROM permissions p JOIN role_permissions r ON r.permission_id = p.id
WHERE p.code IN ('performance.evaluate', 'notices.create', 'notices.target.role')
ORDER BY 1, 2, 3, 4;
```

اجرای `.venv/bin/alembic upgrade head` از backend روی پایهٔ ۱۷۰ یا ارتقا از طریق نصب‌کننده کافی است. حذف رکورد از permissions به‌کمک کلیدهای خارجی فقط اعطاهای همان کد را از role_permissions و user_permissions حذف می‌کند. فرم‌ها، ارزیابی‌ها و سوابق دست‌نخورده می‌مانند. برگشت به ۱۷۰ تعریف مجوز و توضیح قبلی را برمی‌گرداند. برای بازیابی اعطاهای حذف‌شده، نسخهٔ پشتیبان یا خروجی قبل از ارتقا لازم است.

## روش و حدود بررسی

مبدأ، سورس career-number و دیتابیس موقت PostgreSQL ساخته‌شده با مهاجرت‌ها تا ۱۷۰ و اسکریپت دادهٔ اولیه است. جدول زیر فهرست قبل از تغییر را نشان می‌دهد. ارجاع‌های متنی کد در منطق برنامه با منو، کنترل مسیر، سرویس‌ها، تنظیمات اولیه و کدهای پویا تطبیق داده شدند. ستون آخر نمونهٔ محل پیگیری است و فهرست کامل نقاط کنترل نیست. این بررسی کاربرد مجوز را نشان می‌دهد و به‌تنهایی کامل بودن کنترل همهٔ مسیرها را اثبات نمی‌کند.

- مجوزهای نوع مرخصی با پیشوند `leave_requests.view.type.` خوانده می‌شوند. نوع‌های سفارشی سایت ممکن است در دیتابیس آزمایشی وجود نداشته باشند.
- `birthdays.view` در تعیین سایت‌های دیگر برای کارت تولد اثر دارد. `sites.view` در احراز هویت به can_view_sites تبدیل و در منو و مسیر رابط وب مصرف می‌شود.
- کدهای قدیمی مثل `automation.compose` و گروه قدیمی `backup.*` که در فهرست نهایی نصب آزمایشی نبودند، جزو سه مورد بالا محسوب نشده‌اند.
- این بررسی نشان نمی‌دهد کدام مجوز در شرکت به کسی داده نشده یا در بازه‌ای استفاده نشده است. چنین گزارشی نیازمند دادهٔ واقعی نقش‌ها و فعالیت کاربران است.

## فهرست ۶۸ مجوز قبل از ارتقا

| ردیف | کد | توضیح نسخهٔ ۱۷۰ | محل پیگیری |
|---|---|---|---|
| 1 | `advances.finance` | مساعده: تأیید نهایی و ثبت پرداخت توسط واحد مالی | `advances.py`، `mcp_access.py` |
| 2 | `advances.policy` | مساعده: تنظیمات سایت (فعال‌سازی، مدیر سایت، بازه‌ی ثبت، پله‌های سابقه، متن اعلان‌ها) | `advances.py`، `auth_service.py` |
| 3 | `advances.view` | مساعده: مشاهده‌ی همه‌ی درخواست‌های سایت | `advances.py`، `mcp_access.py` |
| 4 | `attendance.manage_clock_records` | گزارش ورود/خروج و «آنلاین در محیط کار» پرسنل، و افزودن/ویرایش/حذف دستی رکورد ورود/خروج | `attendance.py`، `auth_service.py` |
| 5 | `automation.access` | اتوماسیون اداری: کارتابل، نوشتن، ارسال و ارجاع نامه (ارسال به سایت دیگر فقط با همین مجوز برای آن سایت) | `automation_cartable.py`، `automation_letters.py` |
| 6 | `automation.cancel` | اتوماسیون اداری: ابطال نامه‌ی ثبت‌شده (با دلیل؛ شماره باطل می‌شود و نامه و سابقه می‌ماند) | `automation_cartable.py`، `oa_cartable_service.py` |
| 7 | `automation.reassign` | اتوماسیون اداری: انتقال کارهای باز افراد ترک‌کار یا جابه‌جاشده به جایگزین (بدون خواندن محرمانه) | `automation_cartable.py`، `auth_service.py` |
| 8 | `automation.settings` | اتوماسیون اداری: تنظیمات سایت (تعداد/حجم/فرمت پیوست، اعلان‌ها، پیشوند شماره‌ی دبیرخانه) | `automation.py`، `automation_cartable.py` |
| 9 | `automation.templates` | اتوماسیون اداری: مدیریت قالب و سربرگ نامه | `automation_letters.py`، `auth_service.py` |
| 10 | `bank_accounts.manage` | تعریف بانک‌ها و اصلاح اطلاعات بانکی پرسنل | `bank_accounts.py`، `auth_service.py` |
| 11 | `bank_accounts.view` | مشاهده اطلاعات بانکی پرسنل و خروجی Excel | `bank_accounts.py`، `auth_service.py` |
| 12 | `birthdays.messages` | مدیریت پیام‌های تبریک تولد (متن‌ها + ساعت ارسال) — به superadmin و نقش hr-manager داده می‌شود | `hr.py`، `notification_templates.py` |
| 13 | `birthdays.view` | مشاهده متولدین امروزِ سایت‌های دیگر در داشبورد (سراسری = همه‌ی سایت‌ها) | `site_access.py` |
| 14 | `careers.manage` | استخدام: مدیریت درخواست‌ها، مشاهده اطلاعات حساس، چاپ و ویرایش صفحه عمومی | `career_access.py`، `careers.py` |
| 15 | `employees.create` | افزودن دستی یک پرسنل (خارج از Sync Engine) | `employees.py`، `auth_service.py` |
| 16 | `employees.update` | ویرایش اطلاعات پرسنل | `employees.py`، `auth_service.py` |
| 17 | `employees.view` | مشاهده لیست کامل پرسنل (صفحه «پرسنل») | `employees.py`، `auth_service.py` |
| 18 | `family.manage` | تأیید/رد مشخصات خانوادگی، ثبت سابقه بیمه و تنظیم قواعد حق تاهل/اولاد | `family.py`، `menu_counts.py` |
| 19 | `family.view` | مشاهده مشخصات خانوادگی پرسنل، گزارش شمول حق تاهل/اولاد و خروجی Excel | `family.py`، `auth_service.py` |
| 20 | `feedback.reply` | پاسخ به انتقادات و پیشنهادات و تغییر وضعیت پیام (گفتگو با فرستنده بدون دیدن هویت او) | `feedback_service.py`، `menu_counts.py` |
| 21 | `feedback.view` | مشاهده انتقادات و پیشنهادات پرسنل سایت(های) تحت مدیریت | `feedback_service.py`، `push_audience.py` |
| 22 | `feedback.view_all` | مشاهده انتقادات و پیشنهادات همه پرسنل سازمان (سراسری) | `feedback_service.py`، `push_audience.py` |
| 23 | `insurance.manage` | تنظیمات بیمه تکمیلی (فعال/غیرفعال، نرخ‌ها، توضیحات) و حذف ثبت‌نام | `insurance.py`، `insurance_service.py` |
| 24 | `insurance.view` | مشاهده فهرست ثبت‌نام‌های بیمه تکمیلی و خروجی Excel | `insurance.py`، `insurance_service.py` |
| 25 | `leave_requests.manage` | مشاهده و ویرایش همه درخواست‌های مرخصی/ماموریت یک سایت (مثلاً منابع انسانی) | `leave_requests_admin.py`، `auth_service.py` |
| 26 | `leave_requests.settings` | تنظیمات مرخصی/ماموریت سایت: نگاشت کاراوب، نوع‌ها، تأییدکننده‌ی واحدها، مسئول منابع انسانی، وضعیت ماژول و متن اعلان‌ها | `leave_requests_admin.py`، `auth_service.py` |
| 27 | `leave_requests.view` | مشاهده همه درخواست‌های مرخصی/ماموریت یک سایت (مثلاً حراست) | `leave_requests_admin.py`، `auth_service.py` |
| 28 | `leave_requests.view.type.مجوز_خروج` | مشاهده درخواست‌های «مجوز خروج» | `leave_requests_admin.py` با پیشوند |
| 29 | `loans.finance` | وام: واحد مالی — صف نوبت، پرداخت و تعیین اقساط، تسویه، ثبت دستی و اصلاح سابقه | `loans.py`، `mcp_access.py` |
| 30 | `loans.policy` | وام: چیدن مقررات وام، مسیر تأیید و تنظیمات سایت (فعال‌سازی، مدیر سایت) | `loans.py`، `auth_service.py` |
| 31 | `loans.view` | وام: مشاهده‌ی همه‌ی درخواست‌های وام سایت | `loans.py`، `mcp_access.py` |
| 32 | `mobile.devices` | مشاهده‌ی گوشی‌های متصل، ابطال دستگاه، معافیت از اپ اندروید و رویدادهای ورود/خروج خودکار (سایت‌محور) | `mobile.py`، `auth_service.py` |
| 33 | `notices.attachments` | افزودن تصویر و فایل PDF به اطلاعیه‌ی متنی (برای همه‌ی سایت‌های مخاطب لازم است) | `notice_service.py`، `auth_service.py` |
| 34 | `notices.attendance_card` | آپلود و ارسال اطلاعیه فیش کارکرد (Attendance Card Notice) | `notice_service.py`، `notices.py` |
| 35 | `notices.create` | ایجاد اطلاعیه (مجوز پایه — مقصد دقیق در سطح Target بررسی می‌شود) | بدون کنترل مستقیم |
| 36 | `notices.payroll` | آپلود و ارسال اطلاعیه فیش حقوقی (Payroll Notice) | `notice_service.py`، `notices.py` |
| 37 | `notices.site_report` | گزارش اطلاعیه‌های رسیده به سایت(های) تحت مدیریت (فقط‌خواندنی) | `notice_service.py`، `notices.py` |
| 38 | `notices.target.all` | ارسال اطلاعیه به کل سازمان (Broadcast) — فقط superadmin | `notice_service.py` |
| 39 | `notices.target.department` | ارسال اطلاعیه به یک یا چند واحد سازمانی | `notice_service.py` |
| 40 | `notices.target.employee` | ارسال اطلاعیه به یک یا چند پرسنل خاص | `notice_service.py` |
| 41 | `notices.target.role` | ارسال اطلاعیه به یک نقش خاص | بدون کنترل مستقیم |
| 42 | `notices.target.site` | ارسال اطلاعیه به یک سایت کامل | `notice_service.py` |
| 43 | `notices.view` | مشاهده لیست کامل اطلاعیه‌ها (پنل Admin) | `dashboard.py`، `notice_service.py` |
| 44 | `performance.assignments.manage` | تولید و مدیریت انتساب‌های ارزیابی برای یک دوره | `evaluation_periods.py`، `evaluation_process.py` |
| 45 | `performance.evaluate` | ارزیابی عملکرد پرسنل تحت مدیریت/سرپرستی | بدون کنترل مستقیم |
| 46 | `performance.forms.manage` | مدیریت فرم‌های ارزیابی عملکرد | `evaluation_forms.py`، `auth_service.py` |
| 47 | `performance.periods.manage` | مدیریت دوره‌های ارزیابی عملکرد | `evaluation_periods.py`، `notification_templates.py` |
| 48 | `performance.reports.view` | مشاهده گزارش‌های مدیریتی ارزیابی عملکرد (میانگین واحد/سایت، مقایسه دوره‌ها) | `evaluation_reports.py`، `auth_service.py` |
| 49 | `performance.structure.manage` | مدیریت ساختار ارزیابی عملکرد (سرپرست/مدیر سایت/سرشیفت) | `evaluation_structure.py`، `auth_service.py` |
| 50 | `photo.approve` | تأیید/رد درخواست بارگذاری و حذف عکس پرسنلی (و ثبت در دیتابیس کاراوب) | `notification_templates.py`، `profile_photo_service.py` |
| 51 | `reports.turnover` | مشاهده و خروجی گزارش جذب و ترک کار (سایت‌محور) | `turnover_report.py`، `auth_service.py` |
| 52 | `reports.turnover_categories` | ویرایش دسته‌بندی علت‌های ترک کار (اثر روی گزارش همه‌ی سایت‌ها) | `turnover_report.py`، `auth_service.py` |
| 53 | `roles.manage` | مدیریت نقش‌ها و مجوزها | `users.py`، `auth_service.py` |
| 54 | `sites.manage` | مدیریت سایت‌ها و اتصال دیتابیس | `departments.py`، `leave_requests_admin.py` |
| 55 | `sites.view` | مشاهده سایت‌ها | `auth_service.py` و `navItems.jsx` |
| 56 | `sync.manage` | تغییر تنظیمات Sync (فاصله زمانی اجرای خودکار) | `sites.py`، `sync.py` |
| 57 | `sync.run` | اجرای دستی Sync | `sync.py`، `auth_service.py` |
| 58 | `sync.view` | مشاهده وضعیت Sync | `dashboard.py`، `sync.py` |
| 59 | `system.backup` | پشتیبان‌گیری: دانلود، بازیابی، زمان‌بندی و مقصدهای بکاپ | `backup.py`، `mcp_access.py` |
| 60 | `system.cache_bust` | پاک‌کردن کش اپ برای همه کاربران — فقط superadmin (به هیچ نقش دیگری داده نمی‌شود) | `system.py`، `auth_service.py` |
| 61 | `system.ip_allowlist` | مدیریت رنج‌های IP مجاز برای ورود — فقط superadmin (به هیچ نقش دیگری داده نمی‌شود) | `system.py`، `auth_service.py` |
| 62 | `system.login_security` | تنظیمات امنیت ورود، گزارش تلاش‌های ناموفق، رفع قفل و دریافت هشدار (کل سیستم) | `login_security_service.py`، `notification_templates.py` |
| 63 | `system.logs` | گزارش خطاها: خطاهای سرور، درخواست‌های کند، خطاهای مرورگر و اپ اندروید، و ایمیل هشدار | `error_logs.py`، `mcp_access.py` |
| 64 | `system.mobile_app` | تنظیمات اپ اندروید و بارگذاری نسخه‌ی APK (کل سیستم) | `mobile.py`، `auth_service.py` |
| 65 | `system.settings` | تنظیمات سراسری سامانه (مثل عکس پس‌زمینه صفحه ورود) | `notification_templates.py`، `system.py` |
| 66 | `users.manage` | مدیریت کاربران Portal و انتصاب نقش | `departments.py`، `employees.py` |
| 67 | `vehicles.manage` | ویرایش/حذف خودروهای هر پرسنلی (فقط Admin) | `vehicles.py`، `auth_service.py` |
| 68 | `vehicles.view_all` | مشاهده و گزارش‌گیری از خودروهای همه پرسنل (فقط خواندن) | `vehicles.py`، `auth_service.py` |
