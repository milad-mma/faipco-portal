/**
 * توابع فراخوانی API سایت‌ها.
 * فهرست و مدیریت سایت‌ها، موقعیت GPS، تنظیمات اتصال به دیتابیس سایت، کشف ساختار جداول،
 * نگاشت ستون‌های پرسنل و حضور و پیشنهاد خودکار نگاشت ستون‌ها.
 */
import { apiClient, sharedGet } from "./client";

// GET /sites؛ خروجی: همه‌ی سایت‌های سیستم
export async function fetchSites() {
  const { data } = await sharedGet("/sites");
  return data;
}

/**
 * GET /sites/my-accessible؛ سایت‌هایی که کاربر جاری برای Permission Code داده‌شده به آن‌ها دسترسی دارد
 * (برای فیلتر «سایت» در صفحات گزارش). خروجی: { unrestricted, sites }
 * اگر unrestricted درست باشد (Admin یا انتصاب سراسری)، باید از fetchSites (همه‌ی سایت‌ها) استفاده کرد.
 */
export async function fetchMyAccessibleSites(permission) {
  const { data } = await sharedGet("/sites/my-accessible", { params: { permission } });
  return data;
}

// فهرست آماده برای فیلتر گزارش‌ها، حتی برای کاربر با دسترسی سراسری
export async function fetchSiteOptions(permission) {
  if (!permission) return fetchSites();
  const { data } = await sharedGet("/sites/my-accessible", {
    params: { permission, include_unrestricted_sites: true },
  });
  return data.sites;
}

// POST /sites؛ ایجاد سایت؛ خروجی: سایت ساخته‌شده
export async function createSite(payload) {
  const { data } = await apiClient.post("/sites", payload);
  return data;
}

// PATCH /sites/{id}؛ فعال/غیرفعال کردن سایت؛ خروجی: سایت به‌روزشده
export async function setSiteActive(siteId, isActive) {
  const { data } = await apiClient.patch(`/sites/${siteId}`, { is_active: isActive });
  return data;
}

// DELETE /sites/{id}؛ حذف سایت
export async function deleteSite(siteId) {
  await apiClient.delete(`/sites/${siteId}`);
}

// A null GET is an explicit absence only with matching site and section metadata.
// Keep plain reads (e.g. SyncPage) compatible with the existing data contract.
export async function settingRequest(method, siteId, section, payload, options) {
  const url = section === "leave-mapping" ? `/leave-requests/sites/${siteId}/mapping` : `/sites/${siteId}/${section}`;
  if (method !== "get" && !options?.revision) throw new Error("Missing settings revision");
  const response = await apiClient.request({
    method, url, data: payload, signal: options?.signal,
    headers: options?.revision ? { "X-Settings-Revision": options.revision } : undefined,
  });
  if (!options) return response.data;
  const revision = response.headers?.["x-settings-revision"];
  const data = method === "delete" ? null : response.data;
  const id = section === "gps" ? data?.id : data?.site_id;
  const prefix = `${siteId}.${section}.`;
  if (!revision?.startsWith(prefix) || !/^[a-f0-9]{64}$/.test(revision.slice(prefix.length)) ||
      (data === null ? method === "put" || section === "gps" : String(id) !== String(siteId))) {
    throw Object.assign(new Error("Invalid settings snapshot"), { invalidSnapshot: true });
  }
  return { data, revision };
}

export const fetchSiteGps = (id, options) => settingRequest("get", id, "gps", undefined, options);
export const updateSiteGpsLocation = (id, data, options) => settingRequest("put", id, "gps", data, options);
export const fetchSiteConnection = (id, options) => settingRequest("get", id, "connection", undefined, options);

// GET /sites/{id}/discover-schema؛ خروجی: جداول و ستون‌های دیتابیس سایت
export async function discoverSiteSchema(siteId) {
  const { data } = await apiClient.get(`/sites/${siteId}/discover-schema`, { timeout: 30000 });
  return data;
}

// PUT /sites/{id}/connection؛ ایجاد یا ویرایش تنظیمات اتصال؛ خروجی: اتصال ذخیره‌شده
export const upsertSiteConnection = (id, data, options) => settingRequest("put", id, "connection", data, options);

// DELETE /sites/{id}/connection؛ حذف تنظیمات اتصال سایت
export const deleteSiteConnection = (id, options) => settingRequest("delete", id, "connection", undefined, options);

// PATCH /sites/{id}/connection/status؛ فعال/غیرفعال کردن اتصال؛ خروجی: اتصال به‌روزشده
export async function setSiteConnectionActive(siteId, isActive) {
  const { data } = await apiClient.patch(`/sites/${siteId}/connection/status`, { is_active: isActive });
  return data;
}

// GET /sites/{id}/mapping؛ خروجی: نگاشت ستون‌های جدول پرسنل سایت
export const fetchSiteMapping = (id, options) => settingRequest("get", id, "mapping", undefined, options);

// PUT /sites/{id}/mapping؛ ایجاد یا ویرایش نگاشت پرسنل؛ خروجی: نگاشت ذخیره‌شده
export const upsertSiteMapping = (id, data, options) => settingRequest("put", id, "mapping", data, options);

// POST /sites/{id}/mapping/org-preview؛ پیش‌نمایش فیلتر واحد ریشه با نگاشت فرم (بدون ذخیره)؛
// خروجی: { units, sites, unassigned_active_employees, error }
export async function previewSiteOrgFilter(siteId, payload) {
  const { data } = await apiClient.post(`/sites/${siteId}/mapping/org-preview`, payload);
  return data;
}

// DELETE /sites/{id}/mapping؛ حذف نگاشت پرسنل
export const deleteSiteMapping = (id, options) => settingRequest("delete", id, "mapping", undefined, options);

// GET /sites/{id}/attendance-mapping؛ خروجی: نگاشت ستون‌های جدول تردد سایت
export const fetchSiteAttendanceMapping = (id, options) => settingRequest("get", id, "attendance-mapping", undefined, options);

// PUT /sites/{id}/attendance-mapping؛ ایجاد یا ویرایش نگاشت تردد؛ خروجی: نگاشت ذخیره‌شده
export const upsertSiteAttendanceMapping = (id, data, options) => settingRequest("put", id, "attendance-mapping", data, options);

// DELETE /sites/{id}/attendance-mapping؛ حذف نگاشت تردد
export const deleteSiteAttendanceMapping = (id, options) => settingRequest("delete", id, "attendance-mapping", undefined, options);

// POST /mapping-suggestions؛ پیشنهاد تطبیق ستون‌ها با مفاهیم؛ خروجی: نگاشت پیشنهادی
export async function suggestColumnMapping(columns, concepts) {
  const { data } = await apiClient.post("/mapping-suggestions", { columns, concepts });
  return data;
}

// POST /sites/{id}/suggest-mapping؛ پیشنهاد نگاشت برای یک جدول سایت؛ خروجی: نگاشت پیشنهادی
export async function suggestMappingForSite(siteId, tableName, columns, concepts) {
  const { data } = await apiClient.post(`/sites/${siteId}/suggest-mapping`, {
    table_name: tableName,
    columns,
    concepts,
  });
  return data;
}
