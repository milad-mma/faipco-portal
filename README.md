<div align="center">
  <img src="frontend/public/icons/icon-192.png" width="88" height="88" alt="فایپکو">
  <h1>FAIPCO Portal</h1>
  <p dir="rtl">پرتال سازمانی فایپکو برای خدمات پرسنلی، حضور و غیاب و اتوماسیون اداری</p>
  <p dir="rtl">
    <a href="https://github.com/milad-mma/faipco-portal/releases/latest">آخرین انتشار</a> ·
    <a href="docs/deployment.md">راهنمای استقرار</a> ·
    <a href="docs/storage-174-fa.md">بکاپ و بازیابی</a> ·
    <a href="docs/development.md">توسعهٔ محلی</a>
  </p>
</div>

## نصب

روی **Ubuntu Server 22.04 یا 24.04** با دسترسی `sudo` و ابزار `curl`، یکی از روش‌های زیر را اجرا کنید. مسیر پیش‌فرض نصب `/var/www/html` است.

### نصب با بررسی هش

از [راهنمای راه‌انداز و بررسی وابستگی‌ها](docs/deployment.md) و هش شناسنامهٔ بستهٔ تأییدشده استفاده کنید. روش‌های قدیمی زیر مرجع مستقل برای اعتبارسنجی اولیه ندارند.

### روش قدیمی

```bash
curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh | sudo bash
```

نصب‌کننده از `main` دریافت می‌شود. نصب تازه به‌طور پیش‌فرض آخرین انتشار پایدار GitHub را نصب می‌کند.

> [!IMPORTANT]
> در نصب تازه، پیش از باز کردن دسترسی عمومی، رمز پیش‌فرض مدیر را تغییر دهید. برای تعیین رمز هنگام نصب، بخش «مدیر اولیه و مسیر سفارشی» را باز کنید.

### نصب با دامنه

دامنهٔ `portal.example.com` و IP نمونهٔ `192.0.2.10` را با مقادیر خودتان جایگزین کنید.

**پشت پراکسی معکوس** — اگر گواهی روی پراکسی است، IP مبدأ اتصال پراکسی به سرور پرتال را وارد کنید.

```bash
curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh | sudo bash -s -- \
  --domain portal.example.com --reverse-proxy-ip 192.0.2.10
```

**HTTPS مستقیم** — اگر دامنه به خود سرور اشاره می‌کند و پورت‌های ۸۰ و ۴۴۳ در دسترس‌اند، صدور و تمدید گواهی را به نصب‌کننده بسپارید.

```bash
curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh | sudo bash -s -- \
  --ssl --domain portal.example.com
```

<details dir="rtl">
<summary><strong>مدیر اولیه و مسیر سفارشی</strong></summary>

این مثال برای نصب تازه است. رمز در ترمینال نمایش داده نمی‌شود. مسیر جدید باید خالی باشد. اگر قصد نصب با دامنه دارید، گزینه‌های یکی از دو روش بالا را به فرمان `sudo` داخل این مثال اضافه کنید.

<div dir="ltr">

```bash
(
  set -e
  installer=$(mktemp)
  trap 'rm -f -- "$installer"' EXIT
  curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh -o "$installer"
  bash -n "$installer"
  read -rsp 'Admin password: ' FAIPCO_ADMIN_PASSWORD
  echo
  test -n "$FAIPCO_ADMIN_PASSWORD"
  export FAIPCO_ADMIN_PASSWORD
  sudo --preserve-env=FAIPCO_ADMIN_PASSWORD bash "$installer" \
    --admin-username portaladmin --install-dir /opt/faipco-portal
)
```

</div>

این مثال به مجوز حفظ متغیر محیطی در `sudo` نیاز دارد. برای ارتقا، همان مسیر را به `--install-dir` بدهید. اجرای مجدد نصب‌کننده رمز مدیر موجود را عوض نمی‌کند.

</details>

## آپدیت

ابتدا از **دیتابیس و فایل‌ها** بکاپ بگیرید و هر دو ZIP با شناسهٔ یکسان را نگه دارید. تغییرات محلی فایل‌های تحت کنترل Git هنگام نصب ممکن است جایگزین شوند.

**از پنل** — با حساب مدیر اصلی وارد «بررسی و اعمال آپدیت» و سپس «عملیات نگهداری پرتال» شوید. حالت و کامیت را بررسی کنید. رمز فعلی خودتان و عبارت همان حالت را وارد کنید. انتخاب فقط برای همان اجراست. پیش‌فرض Auto است.

| حالت | آرگومان ترمینال | تأیید پنل | اثر |
|---|---|---|---|
| به‌روزرسانی هوشمند | `--auto` | `UPDATE` | مقصد کانال را بررسی می‌کند. در صورت تأیید همان نسخه، ساخت و راه‌اندازی مجدد انجام نمی‌شود. در غیر این صورت ممکن است نصب کامل انجام شود. |
| بررسی سلامت | `--check` | `CHECK` | نسخهٔ محلی، سرویس‌ها، وابستگی‌ها و ساختار دیتابیس را بدون نصب یا Restart بررسی می‌کند. |
| تعمیر | `--repair` | `REPAIR` | نسخهٔ محلی را نگه می‌دارد. ممکن است سرویس خاموش را روشن کند یا وابستگی‌ها و رابط را بازسازی و سرویس را راه‌اندازی مجدد کند. مهاجرت اجرا نمی‌شود. |
| نصب مجدد کامل | `--force` | `FORCE` | نسخهٔ مقصد کانال را حتی در صورت یکسان بودن دوباره نصب می‌کند. مهاجرت، ساخت و راه‌اندازی مجدد انجام می‌شود. تغییرات محلی سورس ممکن است از بین بروند. ابتدا پشتیبان و مقصد را بررسی کنید. |

در هر اجرا فقط یک حالت انتخاب کنید. برای Check و Repair نسخهٔ نصب‌شده و پیکربندی معتبر لازم است. این دو حالت نسخهٔ جدید مخزن را دریافت نمی‌کنند. در تعمیر ممکن است دریافت بسته‌های وابسته لازم باشد. گزینه‌های تغییر منبع و تنظیمات را با آن‌ها ترکیب نکنید. اگر بک‌اند در دسترس نیست، از SSH استفاده کنید.

**مثال بررسی بدون نصب** در مسیر مورد اعتماد نسخهٔ نصب‌شده

```bash
cd /var/www/html
sudo bash install.sh --check
```

برای سایر حالت‌ها فقط آرگومان آخر را با گزینهٔ جدول عوض کنید. حذف آرگومان حالت به معنی Auto است. `--check-only` در راه‌انداز تأیید هش، فقط فایل نصاب را کنترل می‌کند. بخش «بررسی‌های پروژه» پنل هم مستقل است.

نتیجهٔ اجرای پنل با شناسهٔ همان عملیات دنبال می‌شود. «آخرین گزارش نصب» ممکن است مربوط به اجرای دیگری از SSH باشد. در وضعیت نامشخص، پیش از تکرار عملیات نسخهٔ فعال و وضعیت سرور را بررسی کنید. نتیجهٔ Check در پنل به‌صورت موقت ثبت می‌شود و جای گزارش آخرین نصب را نمی‌گیرد.

**از ترمینال** — برای نصب موجود در مسیر پیش‌فرض، دستور زیر کانال ذخیره‌شدهٔ سرور را حفظ می‌کند.

```bash
curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh | sudo bash
```

| محیط | کانال پیشنهادی | مقصد |
|---|---|---|
| سرور اصلی | `tag` | آخرین Release پایدار GitHub |
| سرور تست | `branch` | آخرین کامیت شاخهٔ انتخاب‌شده، معمولاً `main` |

<details dir="rtl">
<summary><strong>بررسی نسخهٔ فعلی و مقصد آپدیت بدون نصب</strong></summary>

در مسیر نصب موجود، فرمان زیر کامیت فعلی، کانال و نسخهٔ قابل نصب را نشان می‌دهد. برای استعلام مقصد، دسترسی به GitHub لازم است.

<div dir="ltr">

```bash
(
  set -e
  cd /var/www/html
  git log -1 --oneline
  git status --short --untracked-files=no
  channel=$(sed -n 's/^UPDATE_CHANNEL=//p' backend/.env | head -n 1)
  branch=$(sed -n 's/^UPDATE_BRANCH=//p' backend/.env | head -n 1)
  printf 'Channel: %s | Branch: %s\n' "${channel:-tag}" "${branch:-main}"
  bash install.sh --resolve-update "${channel:-tag}" "$(git remote get-url origin)" "${branch:-main}"
)
```

</div>

خروجی خط آخر نام تگ یا شاخه و شناسهٔ کامیت مقصد است. اگر تغییرات محلی دارید، پیش از آپدیت آن‌ها را بررسی کنید.

</details>

<details dir="rtl">
<summary><strong>انتخاب صریح کانال برای نصب یا آپدیت</strong></summary>

انتخاب کانال در `backend/.env` ذخیره می‌شود و روی آپدیت‌های بعدی هم اثر دارد. اگر کانال فعلی درست است، از دستور معمول آپدیت استفاده کنید.

**سرور اصلی** — ارسال تگ به‌تنهایی کافی نیست. باید Release پایدار منتشر شود. در نبود انتشار معتبر، نصب متوقف می‌شود.

<div dir="ltr">

```bash
curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh | sudo env FAIPCO_UPDATE_CHANNEL=tag bash
```

</div>

**سرور تست** — این دستور کانال شاخه را فعال و `main` را انتخاب می‌کند.

<div dir="ltr">

```bash
curl -fsSL https://raw.githubusercontent.com/milad-mma/faipco-portal/main/install.sh | sudo env FAIPCO_UPDATE_CHANNEL=branch bash -s -- --branch main
```

</div>

اگر نسخهٔ سرور تست از انتشار پایدار جلوتر باشد، نصب‌کننده بازگشت به کامیت قدیمی‌تر را متوقف می‌کند. برای ارتقای نخست از نصب‌کننده‌های قدیمی، [راهنمای ارتقا](docs/update-176-2-fa.md) را بخوانید.

</details>

<details dir="rtl">
<summary><strong>بررسی سلامت و مشاهدهٔ گزارش‌ها</strong></summary>

برای نصب در مسیر پیش‌فرض، پس از پایان عملیات اجرا کنید.

<div dir="ltr">

```bash
(
  set -e
  cd /var/www/html
  git log -1 --oneline
  systemctl is-active faipco-backend
  curl -fsS http://127.0.0.1:8000/api/health
  echo
  cd backend
  sudo -u www-data .venv/bin/alembic current
  sudo -u www-data .venv/bin/python -m app.storage_admin check
)
```

</div>

کامیت را با نسخهٔ مقصد تطبیق دهید. سرویس باید `active` و نسخهٔ دیتابیس در وضعیت `head` باشد. در گزارش فایل‌ها، `missing`، `damaged` و `unlinked` را بررسی کنید. دستور `check` فایلی را حذف نمی‌کند.

<div dir="ltr">

```bash
sudo tail -n 80 /var/log/faipco-install.log
sudo journalctl -u faipco-backend -n 80 --no-pager
```

</div>
</details>

## مرجع نصب‌کننده

<details dir="rtl">
<summary><strong>۱۲ آرگومان نصب و متغیرهای محیطی</strong></summary>

| آرگومان | کاربرد و مقدار پیش‌فرض | متغیر محیطی |
|---|---|---|
| `--auto` | نصب هوشمند، حالت پیش‌فرض | ندارد |
| `--check` | بررسی سلامت نصب محلی | ندارد |
| `--repair` | تعمیر کامیت نصب‌شده | ندارد |
| `--force` | نصب مجدد کامل مقصد کانال | ندارد |
| `--domain` | دامنه بدون پروتکل، مانند `portal.example.com` | `FAIPCO_DOMAIN` |
| `--ssl` | فعال‌سازی HTTPS مستقیم، در نصب تازه همراه دامنه | ندارد |
| `--reverse-proxy-ip` | IP پراکسی، ناسازگار با `--ssl` | `FAIPCO_REVERSE_PROXY_IP` |
| `--admin-username` | نام مدیر اولیه، پیش‌فرض `admin` | `FAIPCO_ADMIN_USERNAME` |
| `--admin-password` | رمز مدیر اولیه، برای نصب تازه مقدار اختصاصی تعیین کنید | `FAIPCO_ADMIN_PASSWORD` |
| `--install-dir` | مسیر نصب، پیش‌فرض `/var/www/html` | `FAIPCO_INSTALL_DIR` |
| `--repo` | مخزن نصب تازه، پیش‌فرض [مخزن فایپکو](https://github.com/milad-mma/faipco-portal) | `FAIPCO_REPO_URL` |
| `--branch` | نام شاخه، پیش‌فرض `main` | `FAIPCO_BRANCH` |

کانال با `FAIPCO_UPDATE_CHANNEL` انتخاب می‌شود. در نبود آن، نصب‌کننده `UPDATE_CHANNEL` را از `backend/.env` می‌خواند. پیش‌فرض `tag` است. تعیین `--branch` به‌تنهایی کانال را تغییر نمی‌دهد. در نصب موجود، آدرس مخزن از `origin` خوانده می‌شود.

</details>

<details dir="rtl">
<summary><strong>۲ فرمان ویژهٔ بررسی و اجرای آپدیت</strong></summary>

- `--resolve-update CHANNEL REPO BRANCH [INSTALLED_SHA]` مقصد را بدون نصب بررسی می‌کند. در کانال شاخه، ارسال شناسهٔ فعلی امکان تشخیص تگ متناظر با نسخهٔ نصب‌شده را فراهم می‌کند.
- `--panel-target CHANNEL REF SHA [MODE RUN_ID]` فقط برای ارتباط داخلی پنل و نصاب است. دو مقدار آخر برای پنل جدید با هم و در قالب کنترل‌شده ارسال می‌شوند. فرم سه‌مقداری پیشین برای سازگاری Auto حفظ شده است. این مسیر برای استفادهٔ دستی نیست.

</details>

## مستندات

<details>
<summary><strong>بکاپ، بازیابی و محل فایل‌ها</strong></summary>

[مراحل انتقال و بازیابی](docs/storage-174-fa.md)

در نسخه‌های دارای ذخیره‌سازی مجزا، بکاپ کامل شامل دو فایل با شناسهٔ یکسان است. هر دو را کنار هم نگه دارید.

| فایل | محتوا |
|---|---|
| `*-database.zip` | دیتابیس، تنظیمات ذخیره‌شده در آن و ارجاع به فایل‌ها |
| `*-storage.zip` | تصاویر، مدارک، پیوست‌ها، APK و سایر فایل‌های موجود در فهرست بکاپ |

بازیابی دیتابیس به‌تنهایی محتوای فایل‌های مفقود را برنمی‌گرداند. برای بازگرداندن فایل‌های مفقود می‌توانید از بازیابی مستقل فایل‌ها در پنل استفاده کنید. تنظیمات محلی و کلیدهای `backend/.env` را جداگانه در محل امن نگه دارید.

| داده | مسیر پیش‌فرض روی سرور |
|---|---|
| تصاویر، مدارک و فایل‌های پرتال | `/var/lib/faipco/storage` |
| اتوماسیون اداری | `/var/lib/faipco/oa-files` |
| رزومه‌های استخدام | `/var/lib/faipco/careers-resumes` |

در ارتقا از نسخه‌هایی که فایل‌ها را در دیتابیس نگه می‌داشتند، [مراحل کپی، اعتبارسنجی و آزمون بازیابی](docs/storage-174-fa.md) را به‌ترتیب انجام دهید. پس از تکمیل انتقال، تکرار آن برای هر آپدیت لازم نیست.

- [زمان‌بندی بکاپ و مقصدها](docs/backup-scheduling.md) · [راهنمای پنل بکاپ](docs/backup.md) · [سقف بارگذاری](docs/upload-limit.md)
- [نگهداری سوابق و ساعت پاک‌سازی](docs/storage-retention-fa.md) · [حذف فایل پس از ثبت تغییرات](docs/storage-176-fa.md) · [ترمیم تصاویر پس از بازیابی](docs/storage-176-1-fa.md)

</details>

<details>
<summary><strong>راه‌اندازی محیط توسعه</strong></summary>

[راهنمای کامل توسعه](docs/development.md)

بک‌اند با FastAPI و PostgreSQL و رابط کاربری با React، MUI و Vite اجرا می‌شود. برای توسعه از دیتابیس مستقل، Python همراه `venv` و Node.js 24 همراه npm استفاده کنید.

از ریشهٔ مخزن، محیط بک‌اند را بسازید.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

قبل از ادامه، دیتابیس محلی را ایجاد و `DATABASE_URL`، `SECRET_KEY` و `DB_CREDENTIALS_ENCRYPTION_KEY` را در `backend/.env` تنظیم کنید. [راهنمای توسعه](docs/development.md) روش ساخت کلیدها، تعریف نقش‌ها و ایجاد مدیر اولیه را توضیح می‌دهد.

در همان ترمینال و از پوشهٔ `backend` اجرا کنید.

```bash
python -m alembic upgrade head
python -m uvicorn app.main:app --reload
```

در ترمینال دوم، از ریشهٔ مخزن اجرا کنید.

```bash
cd frontend
npm ci
cp -n .env.example .env
npm run dev
```

[رابط محلی](http://localhost:3000) · [سلامت بک‌اند](http://localhost:8000/api/health) · [راهنمای فرانت‌اند](frontend/README.md) · [اجرای تست‌ها](docs/testing.md)

</details>

<details>
<summary><strong>راهنمای ماژول‌ها</strong></summary>

| حوزه | مستندات |
|---|---|
| سازمان و کارکنان | [چند سایت](docs/multi-site.md) · [پرسنل](docs/employee-management.md) · [خانواده](docs/family-info.md) · [عکس پروفایل](docs/profile-photo-upload.md) · [اطلاعات تماس](docs/self-service-contact-info.md) |
| اتصال به منابع اطلاعاتی | [شناخت ساختار دیتابیس](docs/schema-discovery.md) · [همگام‌سازی](docs/sync-engine.md) · [کاراوب](docs/kara-integration.md) |
| حضور و غیاب | [تردد ماهانه](docs/monthly-attendance.md) · [موقعیت مکانی](docs/gps-attendance.md) · [مرخصی، مأموریت و تردد فراموش‌شده](docs/leave-requests.md) |
| مالی و رفاهی | [حساب بانکی](docs/bank-accounts.md) · [فیش‌ها](docs/payroll-notices.md) · [وام](docs/loans.md) · [مساعده](docs/advances.md) · [بیمه تکمیلی و قراردادها](docs/insurance-168-fa.md) |
| منابع انسانی | [درخواست استخدام](docs/careers-feature.md) · [ساختار ارزیابی](docs/performance-evaluation-structure.md) · [تخصیص فرم به سمت‌ها](docs/evaluation-position-forms-fa.md) · [دوره‌های ارزیابی](docs/evaluation.md) |
| ارتباطات | [اتوماسیون اداری](docs/office-automation.md) · [اطلاعیه‌ها](docs/notices.md) · [قالب اعلان‌ها](docs/notification-templates.md) · [تولد](docs/birthday-greetings.md) · [پیشنهادها](docs/feedback.md) · [اعلان تغییرات](docs/announcements.md) |
| دسترسی و ورود | [مجوزها](docs/rbac.md) · [مدیریت نقش‌ها](docs/role-management.md) · [امنیت ورود](docs/login-security.md) · [محدودیت درخواست‌ها](docs/rate-limiting.md) · [IPهای مجاز](docs/ip-allowlist.md) |
| حساب کاربری | [کد تأیید](docs/profile-otp.md) · [بازیابی با پیامک](docs/sms-password-reset.md) · [ایمیل و SMTP](docs/smtp-and-password-reset.md) |
| وب و موبایل | [وب‌اپ](docs/pwa.md) · [اپ اندروید](docs/android-app.md) · [تنظیم محیط اندروید](docs/android-environment-handoff-fa.md) · [ظاهر پرتال](docs/branding.md) |
| عملیات و پایش | [گزارش خطاها](docs/error-logs.md) · [آمار مصرف](docs/usage-stats.md) · [خودروها](docs/vehicles.md) · [pgAdmin](docs/pgadmin.md) |

</details>

<details>
<summary><strong>معماری، طراحی و سوابق پروژه</strong></summary>

- [معماری](docs/architecture.md) · [امکانات پرتال](docs/features.md) · [تنظیم پراکسی](docs/reverse-proxy-firewall.md) · [استقرار](docs/deployment.md)
- [ساختار مخزن](docs/project-structure.md) · [تصمیم‌های طراحی](docs/design-decisions.md) · [طراحی رابط](docs/design-system.md) · [کارایی](docs/performance.md)
- [بایگانی کد](docs/removed-code-archive.md) · [بسته‌بندی TWA](docs/android-app-twa.md) · [تغییرات PWA](docs/pwa-update-feedback-v9.md) · [اصلاحات اعلان‌ها](docs/push-notifications-v9.3.3.md) · [انتقال فایل‌ها در ۱۷۵](docs/storage-175-fa.md)
- [گزارش تاریخی ارزیابی امنیتی](docs/pentest-report-2026-08-16.md) · [چک‌لیست بررسی دستی](docs/pentest-manual-checklist.md). گزارش‌های قدیمی وضعیت همان نسخه را توصیف می‌کنند.

</details>
