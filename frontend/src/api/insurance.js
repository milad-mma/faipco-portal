// توابع فراخوانی API ماژول بیمه تکمیلی (پیشوند /insurance در بک‌اند).
// هر تابع یک درخواست HTTP می‌فرستد و بدنه‌ی پاسخ (data) را برمی‌گرداند.
import { apiClient } from "./client";

// آدرس کامل دانلود/پیش‌نمایش یک مدرک؛ inline=true برای نمایش در مرورگر به‌جای دانلود
export const INSURANCE_DOCUMENT_URL = (id, inline = false) =>
  `${apiClient.defaults.baseURL}/insurance/documents/${id}${inline ? "?inline=true" : ""}`;

// ---------- پرسنل ----------

// داده‌ی کامل صفحه‌ی بیمه برای کاربر جاری
export async function fetchMyInsurance(contract_id) {
  const { data } = await apiClient.get("/insurance/me", {
    params: { contract_id },
  });
  return data; // { enabled, employee, registration, rate_table, notes, bank_codes, account_types, member_types }
}

// ثبت یا ویرایش فرم ثبت‌نام؛ خروجی ثبت‌نام ذخیره‌شده است
export async function saveMyInsurance(payload, contract_id) {
  const { data } = await apiClient.put("/insurance/me", payload, {
    params: { contract_id },
  });
  return data;
}

// آپلود یک فایل مدرک به‌صورت multipart؛ onProgress با درصد پیشرفت (۰ تا ۱۰۰) صدا زده می‌شود
export async function uploadInsuranceDocument(file, onProgress, contract_id) {
  const formData = new FormData();
  formData.append("file", file);
  const { data } = await apiClient.post("/insurance/me/documents", formData, {
    params: { contract_id },
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 3 * 60 * 1000, // عکس گوشی (چند مگابایت) روی اینترنت همراه بیش از ۲۰ ثانیه‌ی پیش‌فرض طول می‌کشد
    onUploadProgress: (e) =>
      onProgress?.(e.total ? Math.round((e.loaded * 100) / e.total) : 0),
  });
  return data; // { id, file_name, content_type, size_bytes, uploaded_at }
}

// حذف مدرک متعلق به خود کاربر
export async function deleteMyInsuranceDocument(id) {
  await apiClient.delete(`/insurance/me/documents/${id}`);
}

// دریافت محتوای یک مدرک به‌صورت Blob (برای پیش‌نمایش/ذخیره در کلاینت)
export async function downloadInsuranceDocument(id) {
  const { data } = await apiClient.get(`/insurance/documents/${id}`, {
    responseType: "blob",
  });
  return data;
}

// ---------- مدیریت ----------

// تنظیمات ماژول برای صفحه‌ی مدیریت
export async function fetchInsuranceSettings() {
  const { data } = await apiClient.get("/insurance/settings");
  return data; // { rate_table, notes, reject_notice_title, reject_notice_body }
}

// وضعیت فعال/غیرفعال ثبت‌نام در سایت‌هایی که کاربر insurance.manage دارد: [{ site_id, site_name, enabled }]
export async function fetchInsuranceSiteStatuses() {
  const { data } = await apiClient.get("/insurance/sites");
  return data;
}

// فعال/غیرفعال کردن ثبت‌نام یک سایت؛ خروجی فهرست به‌روز
export async function setInsuranceSiteEnabled(siteId, enabled) {
  const { data } = await apiClient.put(`/insurance/sites/${siteId}`, {
    enabled,
  });
  return data;
}

// تغییر بخشی از تنظیمات؛ فقط کلیدهای موجود در payload اعمال می‌شوند
export async function updateInsuranceSettings(payload) {
  const { data } = await apiClient.put("/insurance/settings", payload);
  return data;
}

// فهرست ثبت‌نام‌ها با پارامترهای search / site_id / page / page_size
export async function fetchInsuranceRegistrations(params = {}) {
  const { data } = await apiClient.get("/insurance/registrations", { params });
  return data; // { items, total, registered, eligible }
}

// جزئیات یک ثبت‌نام همراه اعضا و مدارک
export async function fetchInsuranceRegistration(id) {
  const { data } = await apiClient.get(`/insurance/registrations/${id}`);
  return data;
}

// رد مدرک کفالت یک عضو (حذف فایل + اطلاعیه برای ثبت‌نام‌کننده)؛ notice: { title, body } ویرایش‌شده (اختیاری)
// خروجی: { member_name, notice_id }
export async function rejectInsuranceDocument(
  registrationId,
  memberId,
  notice,
) {
  const { data } = await apiClient.post(
    `/insurance/registrations/${registrationId}/members/${memberId}/reject-document`,
    notice || {},
  );
  return data;
}

// حذف کامل یک ثبت‌نام (نیاز به مجوز insurance.manage)
export async function deleteInsuranceRegistration(id) {
  await apiClient.delete(`/insurance/registrations/${id}`);
}

// دریافت فایل Excel ثبت‌نام‌ها به‌صورت Blob؛ siteId اختیاری برای محدود کردن به یک سایت
export async function downloadInsuranceExport(siteId, contract_id, member_filter, search) {
  const { data } = await apiClient.get("/insurance/export", {
    params: { site_id: siteId || undefined, contract_id, member_filter, search },
    responseType: "blob",
  });
  return data;
}

// GET /insurance/invoice-guide؛ خروجی: { text } — راهنمای «پیگیری فاکتورهای ارسالی» (متن ساده با لینک)
export async function fetchInsuranceInvoiceGuide() {
  const { data } = await apiClient.get("/insurance/invoice-guide");
  return data;
}

// POST /insurance/registrations/{id}/review-left؛ هشدار ترک کار یک ثبت‌نام «بررسی شد» (ثبت‌نام حذف نمی‌شود)
export async function reviewInsuranceLeft(registrationId) {
  await apiClient.post(
    `/insurance/registrations/${registrationId}/review-left`,
  );
}

// GET /insurance/grants؛ بازه‌های ثبت‌نام اختصاصی افراد خاص (includePast → قبلی‌ها هم)
export async function fetchInsuranceGrants(
  includePast = false,
  contract_id,
  page,
) {
  const { data } = await apiClient.get("/insurance/grants", {
    params: { contract_id, page, include_past: includePast || undefined },
  });
  return data;
}

// POST /insurance/grants؛ باز کردن ثبت‌نام برای یک پرسنل در یک بازه‌ی زمانی
export async function addInsuranceGrant(payload) {
  const { data } = await apiClient.post("/insurance/grants", payload);
  return data;
}

// DELETE /insurance/grants/{id}
export async function deleteInsuranceGrant(id) {
  await apiClient.delete(`/insurance/grants/${id}`);
}
