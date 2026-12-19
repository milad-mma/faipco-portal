import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Alert, Box, Button, Card, CircularProgress } from "@mui/material";
import CampaignOutlined from "@mui/icons-material/CampaignOutlined";
import BackLink from "../components/BackLink";
import NoticeHeading from "../components/NoticeHeading";
import NoticeContent from "../components/NoticeContent";
import { fetchReceivedNotice, markNoticeRead } from "../api/notices";
import { useAuth } from "../context/AuthContext";

export default function NoticeDetailPage() {
  const { noticeId } = useParams();
  const { user } = useAuth();
  return <Detail key={String(user?.id) + ":" + noticeId} id={noticeId} />;
}

function Detail({ id }) {
  const [notice, setNotice] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [readError, setReadError] = useState(false);
  const [readAttempt, setReadAttempt] = useState(0);
  useEffect(() => {
    if (!/^[1-9]\d{0,9}$/.test(id) || Number(id) > 2147483647) {
      setError("missing");
      return;
    }
    const controller = new AbortController();
    setError(null);
    fetchReceivedNotice(id, controller.signal).then(data => {
      if (!controller.signal.aborted) setNotice(data);
    }).catch(err => {
      if (!controller.signal.aborted)
        setError([403, 404].includes(err.response?.status) ? "missing" : "network");
    });
    return () => controller.abort();
  }, [id, attempt]);

  // A push receipt, background tab or failed response must not count as a read.
  useEffect(() => {
    if (!notice || notice.is_read) return;
    let active = true;
    let sent = false;
    let frame;
    function visible() {
      if (sent || document.visibilityState !== "visible") return;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!active || document.visibilityState !== "visible") return;
        sent = true;
        markNoticeRead(notice.id).catch(err => {
          if (!active) return;
          if ([403, 404].includes(err.response?.status)) {
            setNotice(null);
            setError("missing");
          } else setReadError(true);
        });
      });
    }
    visible();
    document.addEventListener("visibilitychange", visible);
    return () => {
      active = false;
      cancelAnimationFrame(frame);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [notice, readAttempt]);

  return (
    <Box sx={{ maxWidth: 760, mx: "auto" }}>
      <BackLink to="/my-dashboard" />
      {error === "missing" ? <Alert severity="info">این اطلاعیه دیگر در دسترس نیست.</Alert>
        : error ? <Alert severity="warning" action={<Button onClick={() => setAttempt(n => n + 1)}>تلاش دوباره</Button>}>دریافت اطلاعیه انجام نشد.</Alert>
        : !notice ? <Box sx={{ display:"flex", justifyContent:"center", py:6 }}><CircularProgress aria-label="در حال دریافت اطلاعیه" /></Box>
        : <Card variant="outlined" sx={{ borderRadius:2, p:{xs:2.25,md:3.5} }}>
            <NoticeHeading notice={notice} />
            <NoticeContent notice={notice} detail />
            {readError && <Alert sx={{ mt:2 }} severity="warning" action={<Button onClick={() => {
              setReadError(false);
              setReadAttempt(n => n + 1);
            }}>تلاش دوباره</Button>}>مطالعهٔ اطلاعیه ثبت نشد.</Alert>}
          </Card>}
      <Button fullWidth component={Link} to="/notices" variant="outlined" sx={{ mt:2, py:1.15 }}
        startIcon={<CampaignOutlined />}>مشاهده همه اطلاعیه‌ها</Button>
    </Box>
  );
}
