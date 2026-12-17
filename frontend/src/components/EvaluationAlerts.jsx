import { useEffect, useState } from "react";
import { Alert, Box, Button, Stack, Typography } from "@mui/material";
import NotificationsOutlined from "@mui/icons-material/NotificationsOutlined";
import { useNavigate } from "react-router-dom";
import { apiClient } from "../api/client";

const dateFormat = new Intl.DateTimeFormat("fa-IR", {
  timeZone: "Asia/Tehran", dateStyle: "medium", timeStyle: "short",
});

// Mount once per account in the authenticated layout, not on every page change.
export default function EvaluationAlerts() {
  const [items, setItems] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(null);
  const navigate = useNavigate();
  useEffect(() => {
    let stopped = false, timer, loading = false, attempts = 0;
    async function sync() {
      if (stopped || loading) return;
      clearTimeout(timer);
      loading = true;
      try {
        const {data} = await apiClient.post("/performance/alerts/sync");
        if (!stopped) setItems(data);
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

  async function seen(item, open) {
    setBusy(item.id);
    setError("");
    try {
      await apiClient.post(`/performance/alerts/${item.id}/seen`);
      setItems(rows => rows.filter(row => row.id !== item.id));
      if (open) navigate(item.url);
    } catch {
      setError("ثبت مشاهده انجام نشد. دوباره تلاش کنید.");
    } finally {
      setBusy(null);
    }
  }

  if (!items.length) return null;
  return <Box component="section" aria-label="اعلان‌های ارزیابی" sx={{
    mb:2, border:1, borderColor:"divider", bgcolor:"background.paper", borderRadius:2,
  }}>
    <Stack direction="row" alignItems="center" spacing={1} sx={{p:1.5}}>
      <NotificationsOutlined color="primary" />
      <Typography fontWeight={700}>اعلان‌های ارزیابی عملکرد ({items.length.toLocaleString("fa-IR")})</Typography>
    </Stack>
    {error && <Alert severity="warning">{error}</Alert>}
    <Box sx={{maxHeight:"40vh", overflowY:"auto"}}>
      {items.map(item => <Stack key={item.id} direction={{xs:"column", sm:"row"}}
        alignItems={{sm:"center"}} spacing={1} sx={{p:1.5, borderTop:1, borderColor:"divider"}}>
        <Box sx={{flex:1, minWidth:0}}>
          <Typography variant="body2" fontWeight={700}>{item.title} · {item.period}</Typography>
          <Typography variant="caption" color="text.secondary">
            {dateFormat.format(new Date(item.created_at))}{item.historical && " · اکنون نیازی به اقدام نیست"}
          </Typography>
        </Box>
        <Stack direction="row" spacing={1}>
          {(!item.historical || item.url === "/notices") &&
            <Button size="small" variant="outlined" disabled={busy !== null} onClick={()=>seen(item,true)}>
              {item.url === "/notices" ? "اطلاعیه‌ها" : "مشاهده"}
            </Button>}
          <Button size="small" disabled={busy !== null} onClick={()=>seen(item,false)}>متوجه شدم</Button>
        </Stack>
      </Stack>)}
    </Box>
  </Box>;
}
