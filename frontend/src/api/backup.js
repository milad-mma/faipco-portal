/**
 * توابع فراخوانی API پشتیبان‌گیری و بازیابی.
 * دانلود/بازیابی فایل پشتیبان، وضعیت بازیابی، تنظیمات پشتیبان‌گیری،
 * تست مقصدها، اجرای فوری پشتیبان‌گیری و صف تلاش دوباره.
 */
import { apiClient } from "./client";

// GET /backup/export؛ خروجی: فایل پشتیبان کامل به صورت Blob (zip)
export async function downloadBackupArchive(onWarning) {
  const { data, headers } = await apiClient.get("/backup/export", {
    responseType: "blob",
    timeout: 30 * 60 * 1000, // دیتابیس و فایل‌های آپلودی؛ ممکن است چند دقیقه طول بکشد
  });
  if (headers["x-backup-warning"]) onWarning?.(decodeURIComponent(headers["x-backup-warning"]));
  return { blob:data, name:headers["x-database-name"], storage:headers["x-storage-name"] };
}

export async function downloadStorageArchive(name) {
  const {data}=await apiClient.get("/backup/companion/"+encodeURIComponent(name),{responseType:"blob",timeout:3600000});
  return data;
}

// POST /backup/restore؛ آپلود فایل پشتیبان همراه عبارت تأیید و شروع بازیابی؛ خروجی: پاسخ سرور
export async function restoreBackupArchive(file, confirmPhrase, password, onProgress, companion) {
  const formData = new FormData();
  formData.append("file", file);
  if (companion) formData.append("companion", companion);
  formData.append("confirm", confirmPhrase);
  if (password) formData.append("password", password);
  const { data } = await apiClient.post("/backup/restore", formData, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 60 * 60 * 1000, // آپلود فایل بزرگ بکاپ
    onUploadProgress: (e) => onProgress?.(e.total ? Math.round((e.loaded * 100) / e.total) : 0),
  });
  return data;
}

// GET /backup/restore-status؛ خروجی: لاگ و وضعیت اجرای بازیابی
export async function fetchRestoreStatus() {
  // Timeout کوتاه تا در زمان Stop/Start سرویس، درخواست سریع خطا دهد و فرانت‌اند فوراً دوباره تلاش کند
  const { data } = await apiClient.get("/backup/restore-status", { timeout: 5000 });
  return data; // { log, is_running, is_finished, is_failed }
}

// GET /backup/settings؛ خروجی: تنظیمات پشتیبان‌گیری (زمان‌بندی و مقصدهای راه‌دور)
export async function fetchBackupSettings() {
  const { data } = await apiClient.get("/backup/settings");
  return data;
}

// PUT /backup/settings؛ ذخیره‌ی تنظیمات پشتیبان‌گیری؛ خروجی: تنظیمات ذخیره‌شده
export async function updateBackupSettings(payload) {
  const { data } = await apiClient.put("/backup/settings", payload);
  return data;
}

// POST /backup/test-smb؛ تست اتصال به پوشه‌ی اشتراکی SMB؛ خروجی: نتیجه‌ی تست
export async function testSmbConnection(payload) {
  const { data } = await apiClient.post("/backup/test-smb", payload, { timeout: 30000 });
  return data;
}

// POST /backup/test-ftp؛ تست اتصال به سرور FTP؛ خروجی: نتیجه‌ی تست
export async function testFtpConnection(payload) {
  const { data } = await apiClient.post("/backup/test-ftp", payload, { timeout: 30000 });
  return data;
}

// POST /backup/run-now؛ ساخت پشتیبان در پس‌زمینه و ارسال به مقصدهای فعال؛ نتیجه در «آخرین اجرا»
export async function runBackupNow() {
  const { data } = await apiClient.post("/backup/run-now");
  return data;
}

// POST /backup/test-destination/{kind}؛ تست پوشه‌ی محلی (local)، SFTP یا S3 با مقادیر فرم
export async function testBackupDestination(kind, payload) {
  const { data } = await apiClient.post(`/backup/test-destination/${kind}`, payload, { timeout: 60000 });
  return data;
}

// GET /backup/retry-queue؛ فایل‌هایی که ارسالشان ناموفق بوده و منتظر تلاش دوباره‌اند
export async function fetchRetryQueue() {
  const { data } = await apiClient.get("/backup/retry-queue");
  return data; // { max_attempts, items: [{ filename, created_at, size, destinations: [...] }] }
}

// POST /backup/retry-queue/run؛ تلاش دوباره‌ی همه همین الان (پس‌زمینه)
export async function runRetryQueueNow() {
  const { data } = await apiClient.post("/backup/retry-queue/run");
  return data;
}

// DELETE /backup/retry-queue/{filename}؛ حذف یک فایل از صف
export async function discardRetryItem(filename, version) {
  const { data } = await apiClient.delete(`/backup/retry-queue/${encodeURIComponent(filename)}`, { params: { version } });
  return data;
}
