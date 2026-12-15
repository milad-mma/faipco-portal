# رابط کاربری پرتال فایپکو

این پوشه حاوی برنامهٔ React، MUI و Vite است. برای نصب کامل روی سرور به [راهنمای اصلی](../README.md) مراجعه کنید.

## اجرای محلی

ابتدا [بک‌اند](../docs/development.md) را راه‌اندازی کنید. با Node.js 24 و npm، از پوشهٔ `frontend` اجرا کنید.

```bash
npm ci
cp -n .env.example .env
npm run dev
```

رابط کاربری در [پورت ۳۰۰۰](http://localhost:3000) اجرا می‌شود. نشانی پیش‌فرض API در محیط توسعه `http://localhost:8000/api/v1` است. برای تغییر آن، مقدار `VITE_API_BASE_URL` را در `.env` همین پوشه تنظیم و سرور توسعه را دوباره اجرا کنید. مقادیر `VITE_*` به مرورگر می‌رسند؛ کلید محرمانه یا رمز عبور در آن‌ها قرار ندهید.

## آزمون و پیش‌نمایش

```bash
npm run test:unit
npm run build
npm run preview
```

پیش‌نمایش خروجی ساخته‌شده روی [پورت ۴۱۷۳](http://localhost:4173) در دسترس است. برای استقرار روی سرور از [نصب‌کنندهٔ پرتال](../docs/deployment.md) استفاده کنید.

[راهنمای PWA](../docs/pwa.md) · [طراحی رابط](../docs/design-system.md) · [تنظیم نام و لوگو](../docs/branding.md)
