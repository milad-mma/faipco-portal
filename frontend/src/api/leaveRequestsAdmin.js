import { apiClient } from "./client";

import { settingRequest } from "./sites";

export const fetchLeaveRequestMapping = (id, options) => settingRequest("get", id, "leave-mapping", undefined, options);
export const saveLeaveRequestMapping = (id, data, options) => settingRequest("put", id, "leave-mapping", data, options);
export const deleteLeaveRequestMapping = (id, options) => settingRequest("delete", id, "leave-mapping", undefined, options);

export async function fetchLeaveRequestTypes(siteId) {
  const { data } = await apiClient.get(`/leave-requests/sites/${siteId}/types`);
  return data;
}

export async function addLeaveRequestType(siteId, payload) {
  const { data } = await apiClient.post(
    `/leave-requests/sites/${siteId}/types`,
    payload,
  );
  return data;
}

export async function updateLeaveRequestType(typeId, payload) {
  const { data } = await apiClient.put(
    `/leave-requests/types/${typeId}`,
    payload,
  );
  return data;
}

export async function deleteLeaveRequestType(typeId) {
  await apiClient.delete(`/leave-requests/types/${typeId}`);
}

export async function fetchLeaveRequestApprovers(siteId) {
  const { data } = await apiClient.get(
    `/leave-requests/sites/${siteId}/approvers`,
  );
  return data;
}

export async function setLeaveRequestApprover(
  departmentId,
  approverEmployeeId,
) {
  const { data } = await apiClient.put(
    `/leave-requests/departments/${departmentId}/approver`,
    {
      approver_employee_id: approverEmployeeId,
    },
  );
  return data;
}

export async function removeLeaveRequestApprover(departmentId) {
  await apiClient.delete(
    `/leave-requests/departments/${departmentId}/approver`,
  );
}

export async function fetchLeaveRequestModuleStatus(siteId) {
  const { data } = await apiClient.get(
    `/leave-requests/sites/${siteId}/module-status`,
  );
  return data; // { has_mapping, is_disabled }
}

export async function setLeaveRequestModuleDisabled(siteId, isDisabled) {
  const { data } = await apiClient.put(
    `/leave-requests/sites/${siteId}/module-status`,
    { is_disabled: isDisabled },
  );
  return data;
}

// تلرانس (دقیقه) تطبیق تردد با مرخصی/ماموریت ساعتی این سایت؛ خروجی: وضعیت ماژول
export async function setLeavePunchTolerance(siteId, minutes) {
  const { data } = await apiClient.put(
    `/leave-requests/sites/${siteId}/punch-tolerance`,
    { minutes },
  );
  return data;
}

export async function fetchLeaveRequestHrOfficer(siteId) {
  const { data } = await apiClient.get(
    `/leave-requests/sites/${siteId}/hr-officer`,
  );
  return data;
}

export async function setLeaveRequestHrOfficer(siteId, employeeId) {
  const { data } = await apiClient.put(
    `/leave-requests/sites/${siteId}/hr-officer`,
    { employee_id: employeeId },
  );
  return data;
}

export async function removeLeaveRequestHrOfficer(siteId) {
  await apiClient.delete(`/leave-requests/sites/${siteId}/hr-officer`);
}

// فهرست همه‌ی درخواست‌های سایت با فیلترهای سرور؛ search: جست‌وجوی متنی (نام، کد پرسنلی، نوع، توضیح) که سمت سرور اعمال می‌شود
export async function fetchAllLeaveRequestsForSite(
  siteId,
  { search, ...filters } = {},
) {
  const { data } = await apiClient.get(`/leave-requests/sites/${siteId}/all`, {
    params: { ...filters, search: search || undefined },
  });
  return data;
}

export async function exportLeaveRequests(siteId, filters = {}) {
  const response = await apiClient.get(
    `/leave-requests/sites/${siteId}/export`,
    {
      params: filters,
      responseType: "blob",
    },
  );
  return response.data;
}

export async function fetchActionLookup(siteId) {
  const { data } = await apiClient.get(
    `/leave-requests/sites/${siteId}/action-lookup`,
  );
  return data;
}

export async function fetchOperationLookup(siteId) {
  const { data } = await apiClient.get(
    `/leave-requests/sites/${siteId}/operation-lookup`,
  );
  return data;
}

export async function fetchCardLookup(siteId) {
  const { data } = await apiClient.get(
    `/leave-requests/sites/${siteId}/card-lookup`,
  );
  return data;
}

export async function adminUpdateLeaveRequest(siteId, requestId, payload) {
  const { data } = await apiClient.put(
    `/leave-requests/sites/${siteId}/requests/${requestId}`,
    payload,
  );
  return data;
}

export async function adminDeleteLeaveRequest(siteId, requestId, stamp) {
  await apiClient.delete(
    `/leave-requests/sites/${siteId}/requests/${requestId}`,
    stamp ? { headers: { "X-Leave-Stamp": stamp } } : {},
  );
}

export async function fetchKaraSchemaDefaults() {
  const { data } = await apiClient.get("/leave-requests/kara-schema-defaults");
  return data;
}

// متن اعلان‌های مرخصی/ماموریت و تردد فراموش‌شده‌ی این سایت (قابل‌ویرایش)
export async function fetchLeaveNotificationTemplates(siteId) {
  const { data } = await apiClient.get(
    `/leave-requests/sites/${siteId}/notification-templates`,
  );
  return data;
}

export async function saveLeaveNotificationTemplates(siteId, texts) {
  const { data } = await apiClient.put(
    `/leave-requests/sites/${siteId}/notification-templates`,
    { texts },
  );
  return data;
}

// درخواست‌های بدون تصمیمی که پیش تأییدکننده‌ی ترک‌کار مانده‌اند (docs/leave-requests.md «انتقال تأییدکننده»)
export async function fetchLeaveStuckRequests(siteId) {
  const { data } = await apiClient.get(`/leave-requests/sites/${siteId}/stuck-approvers`);
  return data;
}

// «انتقال به تأییدکننده‌های فعلی»؛ خروجی: { reassigned, unresolved }
export async function reassignLeaveApprovers(siteId) {
  const { data } = await apiClient.post(`/leave-requests/sites/${siteId}/reassign-approvers`);
  return data;
}

export async function inspectLeaveRequest(site, id) {
  const {data} = await apiClient.get(`/leave-requests/sites/${site}/requests/${id}/inspection`);
  return data;
}
