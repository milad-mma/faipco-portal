// Only a published APK that can satisfy the minimum may block the portal.
export function androidUpdateMode(installed, published, minimum) {
  if (!(installed > 0 && published > installed)) return null;
  return installed < minimum && minimum <= published ? "required" : "optional";
}

export function releaseLines(notes) {
  if (typeof notes !== "string") return [];
  return notes.split(/\r\n?|\n/).map(line => line.trim().replace(/^[-*•✓✔]\s+/, "")).filter(Boolean);
}
