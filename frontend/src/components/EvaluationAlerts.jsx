import { useEffect } from "react";
import { apiClient } from "../api/client";

// Claim first-login events silently. No in-page notification or implicit read receipt.
export default function EvaluationAlerts() {
  useEffect(() => {
    let stopped = false, timer, loading = false, attempts = 0;
    async function sync() {
      if (stopped || loading) return;
      clearTimeout(timer);
      loading = true;
      try {
        await apiClient.post("/performance/alerts/sync");
        window.removeEventListener("online", sync);
      } catch (e) {
        if (stopped || [400,401,403,404].includes(e.response?.status)) return;
        window.addEventListener("online", sync);
        if (attempts < 3) timer = setTimeout(sync, [3000,15000,60000][attempts++]);
      } finally {
        loading = false;
      }
    }
    sync();
    return () => {
      stopped = true;
      clearTimeout(timer);
      window.removeEventListener("online", sync);
    };
  }, []);

  return null;
}
