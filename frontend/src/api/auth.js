/**
 * توابع فراخوانی API احراز هویت و حساب کاربری جاری.
 * ورود، گرفتن کاربر جاری، تغییر رمز، فراموشی/بازنشانی رمز و ویرایش اطلاعات تماس.
 */
import { apiClient } from "./client";

// POST /auth/login با نام کاربری و رمز (و در صورت نیاز کپچا: { captcha_id, captcha_answer })؛
// خروجی: توکن‌های دسترسی و رفرش. پاسخ 401 فیلد captcha_required دارد.
export async function loginRequest(username, password, captcha = null) {
  const { data } = await apiClient.post("/auth/login", {
    username,
    password,
    ...(captcha || {}),
  });
  return data; // { access_token, refresh_token, token_type }
}

export async function requestMobileCode(mobile, captcha) {
  const { data } = await apiClient.post("/auth/login/mobile/request", { mobile, ...captcha });
  return data;
}

export async function verifyMobileCode(mobile, code, captcha) {
  const { data } = await apiClient.post("/auth/login/mobile/verify", { mobile, code, ...captcha });
  return data;
}

// GET /auth/me؛ خروجی: اطلاعات و مجوزهای کاربر واردشده
export async function fetchCurrentUser() {
  const { data } = await apiClient.get("/auth/me");
  return data;
}

// PUT /auth/me/password؛ تغییر رمز کاربر جاری. تأیید هویت با otpCode (کد پیامک/ایمیل) یا، اگر کاربر کانالی
// ندارد، currentPassword؛ خروجی ندارد (client.js توکن‌های تازه را خودش ذخیره می‌کند)
export async function changePasswordRequest({
  currentPassword,
  otpCode,
  newPassword,
}) {
  await apiClient.put("/auth/me/password", {
    ...(otpCode ? { otp_code: otpCode } : {}),
    ...(currentPassword ? { current_password: currentPassword } : {}),
    new_password: newPassword,
  });
}

// GET /auth/me/password/otp-options؛ خروجی: { otp_required, channels: { sms?, email? } (ماسک‌شده),
// code_ttl_seconds, resend_cooldown_seconds }
export async function fetchPasswordOtpOptions() {
  const { data } = await apiClient.get("/auth/me/password/otp-options");
  return data;
}

// POST /auth/me/password/otp؛ ارسال کد تغییر رمز. channel: "sms" | "email"؛
// خروجی: { masked_contact, expires_in_seconds, resend_cooldown_seconds }
export async function sendPasswordOtp(channel) {
  const { data } = await apiClient.post("/auth/me/password/otp", { channel });
  return data;
}

// POST /auth/me/mobile/otp؛ پیامک کد تأیید به شماره‌ی موبایل جدید؛ خروجی مثل sendPasswordOtp
export async function sendMobileOtp(mobile) {
  const { data } = await apiClient.post("/auth/me/mobile/otp", { mobile });
  return data;
}

// POST /auth/forgot-password؛ ارسال کد بازیابی از طریق کانال انتخابی (پیش‌فرض پیامک)؛ خروجی: پاسخ سرور
export async function forgotPasswordRequest(
  identifier,
  channel = "sms",
  captcha = null,
) {
  const { data } = await apiClient.post("/auth/forgot-password", {
    identifier,
    channel,
    ...(captcha || {}),
  });
  return data;
}

// POST /auth/verify-reset-code؛ اعتبارسنجی کد/توکن بازیابی. identifier (شناسه‌ی مرحله‌ی اول) برای کد
// ۶ رقمی پیامکی الزامی است و کد به همان حساب مقید می‌شود؛ خروجی: نتیجه‌ی بررسی
export async function verifyResetCodeRequest(token, identifier = null) {
  const { data } = await apiClient.post("/auth/verify-reset-code", {
    token,
    ...(identifier ? { identifier } : {}),
  });
  return data;
}

// POST /auth/reset-password؛ تنظیم رمز جدید با توکن بازیابی (identifier برای کد پیامکی الزامی)؛ خروجی: پاسخ سرور
export async function resetPasswordRequest(
  token,
  newPassword,
  identifier = null,
) {
  const { data } = await apiClient.post("/auth/reset-password", {
    token,
    new_password: newPassword,
    ...(identifier ? { identifier } : {}),
  });
  return data;
}

// PUT /auth/me/contact-info؛ فقط فیلدهای ارسال‌شده (ایمیل/موبایل) را به‌روز می‌کند؛ خروجی: اطلاعات به‌روزشده.
// تغییر موبایل: mobileOtpCode (کد پیامک‌شده به شماره‌ی جدید)؛ فقط اگر سرویس پیامک خاموش باشد currentPassword.
// تغییر ایمیل با کد پیامکی شمارهٔ ثبت‌شده
export async function updateMyContactInfo({
  email,
  mobile,
  currentPassword,
  mobileOtpCode,
  emailOtpCode,
}) {
  const payload = {};
  if (email !== undefined) payload.email = email;
  if (mobile !== undefined) payload.mobile = mobile;
  if (currentPassword) payload.current_password = currentPassword;
  if (emailOtpCode) payload.email_otp_code = emailOtpCode;
  if (mobileOtpCode) payload.mobile_otp_code = mobileOtpCode;
  const { data } = await apiClient.put("/auth/me/contact-info", payload);
  return data;
}

// GET /auth/me/sessions؛ دستگاه‌های (نشست‌های) فعال کاربر جاری؛
// خروجی: { items: [{ id, device, client_app, ip, created_at, last_seen_at, current }], max_sessions }
export async function fetchMySessions() {
  const { data } = await apiClient.get("/auth/me/sessions");
  return data;
}

// DELETE /auth/me/sessions/{id}؛ خروج از راه دور یکی از دستگاه‌های دیگر خودم (دستگاه جاری: 400)
export async function revokeMySession(id) {
  await apiClient.delete(`/auth/me/sessions/${id}`);
}

// POST /auth/me/sessions/revoke-others؛ خروج از همه‌ی دستگاه‌های دیگر به‌جز دستگاه جاری (204)
export async function revokeOtherSessions() {
  await apiClient.post("/auth/me/sessions/revoke-others");
}

// GET /auth/captcha؛ کپچای تصویری داخلی. purpose: "login" | "forgot"
// خروجی: { required, captcha_id?, image? (data URL), expires_in? }
export async function fetchCaptcha(purpose = "login") {
  const { data } = await apiClient.get("/auth/captcha", {
    params: { purpose },
  });
  return data;
}

// GET /auth/captcha-status؛ آیا ورود بعدی کپچا لازم دارد (بر اساس IP و شناسه)؛ خروجی: { required }
export async function fetchCaptchaStatus(identifier = "") {
  const { data } = await apiClient.get("/auth/captcha-status", {
    params: identifier ? { identifier } : {},
  });
  return data;
}

/** سقف دستگاه‌های هم‌زمان خودم (۱ تا ۳)؛ از ورود بعدی اعمال می‌شود */
export async function setMySessionLimit(maxSessions) {
  const { data } = await apiClient.put("/auth/me/sessions/limit", {
    max_sessions: maxSessions,
  });
  return data;
}

export async function sendEmailChangeOtp(email) {
  const { data } = await apiClient.post("/auth/me/email/otp", { email });
  return data;
}
