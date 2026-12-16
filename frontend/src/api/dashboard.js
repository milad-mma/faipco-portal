import { apiClient } from "./client";

export async function fetchDashboardSiteStats(signal) {
  return (await apiClient.get("/dashboard/site-stats", {signal, background:true})).data;
}

export async function fetchOperations(signal) {
  return (await apiClient.get("/dashboard/operations", {signal, background:true})).data;
}
