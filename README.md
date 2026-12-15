> آدرس‌ها و مشخصات حساب در این راهنما نمونه هستند. پیش از اجرای دستورها، مقادیر محیط خود را جایگزین کنید.

# FAIPCO Portal

پرتال سازمانی برای مدیریت پرسنل، اطلاعیه‌ها (متنی، فیش حقوقی، فیش کارکرد)،
دسترسی‌ها (RBAC)، حضور مبتنی بر GPS، پیام تبریک تولد خودکار، و اتصال به
دیتابیس‌های چندگانه‌ی سایت‌های مختلف یک سازمان (چند کارخانه/شعبه، هرکدام با
ساختار دیتابیس پرسنلی متفاوت).

**پشته فناوری**: FastAPI (Async) + PostgreSQL در بک‌اند، React + MUI (RTL) در
فرانت‌اند، PWA با Web Push. جزئیات کامل در [`docs/architecture.md`](docs/architecture.md).

## نصب روی سرور (Production)

روی یک Ubuntu Server (22.04 یا 24.04)، با دسترسی root:

```bash
curl -fsSL https://raw.githubusercontent.com/YOUR_GITHUB_OWNER/faipco-portal/main/install.sh | sudo bash
```

برای HTTPS مستقیم روی VPS با صدور و تمدید خودکار گواهی:

```bash
sudo bash install.sh --ssl --domain portal.example.com
```

یا با آرگومان‌های دلخواه — **اگر یک Reverse Proxy خارجی برای SSL دارید،
حتماً `--reverse-proxy-ip` را هم بدهید** (یک یافته امنیتی واقعی، نه یک
احتیاط نظری — جزئیات در [`docs/deployment.md`](docs/deployment.md)):

```bash
curl -fsSL https://raw.githubusercontent.com/YOUR_GITHUB_OWNER/faipco-portal/main/install.sh -o install.sh
sudo bash install.sh --domain portal.example.org --admin-username admin --reverse-proxy-ip <IP-پروکسی>
```

همین دستور برای **آپدیت** نصب موجود هم استفاده می‌شود (خودکار تشخیص داده
می‌شود). علاوه بر خط‌فرمان، از داخل پنل هم (منوی «بررسی و اعمال آپدیت»، فقط
Admin) می‌توانید نسخه فعلی را با GitHub مقایسه و آپدیت را مستقیم اجرا کنید —
جزئیات کامل، همه آرگومان‌ها، و نکات SSL در [`docs/deployment.md`](docs/deployment.md).

## اجرای محلی (Development)

```bash
# Backend
cd backend && python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # کلیدها را طبق docs/development.md تنظیم کنید
alembic upgrade head
uvicorn app.main:app --reload

# Frontend (در یک ترمینال دیگر)
cd frontend && npm ci && npm run dev
```

راهنمای کامل (متغیرهای `.env`، Migration ها، Seed اولیه، تست سریع API) در
[`docs/development.md`](docs/development.md).

**تغییرات نسخه v9 در اعلان‌های PWA:** [`docs/pwa-update-feedback-v9.md`](docs/pwa-update-feedback-v9.md)

**اصلاح امنیت و ارسال اعلان نسخه 9.3.3:** [`docs/push-notifications-v9.3.3.md`](docs/push-notifications-v9.3.3.md)

## مستندات کامل

| سند | موضوع |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | معماری، دلایل انتخاب تکنولوژی، پشته فناوری |
| [`docs/project-structure.md`](docs/project-structure.md) | ساختار پوشه‌ها و فایل‌های پروژه |
| [`docs/features.md`](docs/features.md) | فهرست کامل ویژگی‌ها |
| [`docs/design-system.md`](docs/design-system.md) | ⚠️ طراحی جدید پرتال + راه برگشت (`NEW_DESIGN_ENABLED`) |
| [`docs/vehicles.md`](docs/vehicles.md) | قابلیت «خودروهای من» + نقش «حراست» |
| [`docs/role-management.md`](docs/role-management.md) | پنل مدیریت نقش/مجوز |
| [`docs/removed-code-archive.md`](docs/removed-code-archive.md) | بایگانی کد حذف‌شده (کد کامل + دلیل حذف، برای بازسازی احتمالی) |
| [`docs/branding.md`](docs/branding.md) | برندینگ قابل‌تغییر (نام + لوگوی سامانه، از پنل «تنظیمات سامانه») |
| [`docs/monthly-attendance.md`](docs/monthly-attendance.md) | گزارش تردد ماهانه (از دستگاه‌های حضور و غیاب، با نگاشت قابل‌تنظیم) + برچسب مرخصی/ماموریت/تعطیل/غیبت |
| [`docs/leave-requests.md`](docs/leave-requests.md) | درخواست مرخصی/ماموریت و تردد فراموش‌شده (کارتابل، تأیید دو مرحله‌ای، گزارش مدیریتی) |
| [`docs/loans.md`](docs/loans.md) | درخواست وام (مقررات نسخه‌دار هر سایت، ضامن‌ها، مسیر تأیید، صف پرداخت و اقساط) |
| [`docs/advances.md`](docs/advances.md) | درخواست مساعده (بازه‌ی ثبت، مبلغ پلکانی طبق سابقه، تأیید گروهی مدیر واحد/مدیر سایت/مالی، ثبت پرداخت) |
| [`docs/kara-integration.md`](docs/kara-integration.md) | ⚠️ مرجع فنی نوشتن/خواندن در دیتابیس کاراوب: نگاشت‌ها، رفتار دقیق، مجوزهای SQL، Migration ها |
| [`docs/feedback.md`](docs/feedback.md) | انتقادات و پیشنهادات (با امکان ناشناس‌بودن) |
| [`docs/backup-scheduling.md`](docs/backup-scheduling.md) | زمان‌بندی بکاپ + ارسال خودکار به سرور SMB/FTP |
| [`docs/smtp-and-password-reset.md`](docs/smtp-and-password-reset.md) | تنظیمات SMTP، فراموشی رمز عبور، ارسال بکاپ به ایمیل |
| [`docs/self-service-contact-info.md`](docs/self-service-contact-info.md) | ویرایش ایمیل/موبایل شخصی با Write-back به دیتابیس اصلی سایت |
| [`docs/profile-otp.md`](docs/profile-otp.md) | کد تأیید پیامکی/ایمیلی برای تغییر رمز و موبایل |
| [`docs/sms-password-reset.md`](docs/sms-password-reset.md) | فراموشی رمز عبور از طریق پیامک (ippanel) |
| [`docs/schema-discovery.md`](docs/schema-discovery.md) | کشف خودکار ساختار دیتابیس سایت‌ها |
| [`docs/performance-evaluation-structure.md`](docs/performance-evaluation-structure.md) | ساختار سازمانی ارزیابی عملکرد (سرپرست/مدیر سایت/سرشیفت) |
| [`docs/evaluation.md`](docs/evaluation.md) | فرآیند ارزیابی عملکرد: فرم، دوره، تکمیل، نتایج، گزارش‌ها و خروجی اکسل |
| [`docs/announcements.md`](docs/announcements.md) | اعلان تغییرات پرتال (پنجره «چه چیزی جدید است» با امکان «دیگر نشان نده») |
| [`docs/development.md`](docs/development.md) | راه‌اندازی محیط توسعه محلی |
| [`docs/deployment.md`](docs/deployment.md) | نصب/آپدیت روی سرور Production |
| [`docs/sync-engine.md`](docs/sync-engine.md) | راه‌اندازی Sync خودکار پرسنل |
| [`docs/notices.md`](docs/notices.md) | سیستم اطلاعیه‌ها |
| [`docs/payroll-notices.md`](docs/payroll-notices.md) | اطلاعیه فیش حقوقی (XML/XLSX) و فیش کارکرد (XLSX) |
| [`docs/employee-management.md`](docs/employee-management.md) | مدیریت پرسنل از پنل Admin |
| [`docs/rbac.md`](docs/rbac.md) | نقش‌ها، سطوح دسترسی، و انتصاب دسته‌جمعی نقش |
| [`docs/rate-limiting.md`](docs/rate-limiting.md) | قفل موقت ورود و محدودیت ارسال اطلاعیه |
| [`docs/ip-allowlist.md`](docs/ip-allowlist.md) | محدودکردن ورود به رنج‌های IP مجاز (ضدVPN) |
| [`docs/gps-attendance.md`](docs/gps-attendance.md) | حضور مبتنی بر GPS + ثبت ورود/خروج آزمایشی |
| [`docs/birthday-greetings.md`](docs/birthday-greetings.md) | پیام‌های تبریک تولد (ارسال خودکار روزانه) |
| [`docs/backup.md`](docs/backup.md) | پشتیبان‌گیری و بازیابی از پنل |
| [`docs/pgadmin.md`](docs/pgadmin.md) | ⚠️ نصب pgAdmin 4 برای مدیریت مستقیم دیتابیس (فقط شبکه محلی) |
| [`docs/usage-stats.md`](docs/usage-stats.md) | نمودار میزان استفاده از پرتال و مصرف سرور (CPU/RAM/دیسک) |
| [`docs/pwa.md`](docs/pwa.md) | PWA، Service Worker، و مشکلات نصب روی اندروید/iOS |
| [`docs/android-app-twa.md`](docs/android-app-twa.md) | ⚠️ بسته‌بندی به اپلیکیشن اندروید واقعی (TWA) — رفع محدودیت نصب مرورگری |
| [`docs/reverse-proxy-firewall.md`](docs/reverse-proxy-firewall.md) | ⚠️ محدودکردن دسترسی مستقیم به سرور (یافته امنیتی واقعی) |
| [`docs/design-decisions.md`](docs/design-decisions.md) | تصمیم‌های طراحی آگاهانه |

### گزارش‌های تست نفوذ (تاریخی)

نتیجه ممیزی‌های امنیتی قبلی، برای مرجع — یافته‌های واقعی همگی رفع شده‌اند
(نگاه کنید بخش‌های امنیتی اسناد بالا برای وضعیت فعلی):
[`docs/pentest-report-2026-08-16.md`](docs/pentest-report-2026-08-16.md),
[`docs/pentest-manual-checklist.md`](docs/pentest-manual-checklist.md).

> [راهنمای نگهداری سوابق نسخهٔ ۱۷۳ ](docs/storage-retention-fa.md)

> [انتقال فایل‌ها و بازیابی دو ZIP در نسخه ۱۷۴](docs/storage-174-fa.md)
> [حذف فایل پس از ثبت تصمیم و آزمون نسخهٔ ۱۷۵](docs/storage-175-fa.md)
> [راهنمای جاری حذف فایل‌ها و ارتقا از ۱۷۴ به ۱۷۶](docs/storage-176-fa.md)
> [اصلاح همگام‌سازی عکس و بررسی نسخه‌های تکراری پس از بازیابی](docs/storage-176-1-fa.md)
