import { useState, useEffect } from "react";

// One request at a time. Stop timers and pending work when the page is hidden.
export default function useAdminReport(fetchData, enabled = true) {
  const [state, set] = useState({data:null, failed:false});
  useEffect(() => {
    if (!enabled) return;
    let timer, controller;
    function stop() {
      clearTimeout(timer);
      controller?.abort();
    }
    async function refresh() {
      stop();
      if (document.hidden) return;
      controller = new AbortController();
      const {signal} = controller;
      try {
        const data = await fetchData(signal);
        if (!signal.aborted) set({data, failed:false, at:new Date()});
      } catch {
        if (!signal.aborted) set(old => ({...old, failed:true}));
      }
      if (!signal.aborted) timer = setTimeout(refresh, 60000);
    }
    document.addEventListener("visibilitychange", refresh);
    refresh();
    return () => {
      stop();
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [enabled, fetchData]);
  return state;
}
