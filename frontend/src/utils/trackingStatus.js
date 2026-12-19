export function deviceStatus(device) {
  if (device.opened_at) return "clicked";
  return device.received_at ? "device_received" : device.display_status || device.status;
}

export function overallStatus(event, data) {
  if (data?.clicked ?? event.clicked) return "clicked";
  const status = data?.job_status ?? event.status;
  const single = data?.target_count === 1 || (event.user_id != null && !event.multiple_users);
  const accepted = event.source === "office" ? status === "sent" : status === "accepted";
  if (accepted && single &&
      (event.received_count || event.opened_count || data?.items?.some(d => d.received_at || d.opened_at))) {
    return "device_received";
  }
  return status;
}
