import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Alert, Box, Card, Chip, Stack, Typography, Skeleton, Button } from "@mui/material";
import { fetchTodayBirthdays } from "../api/employees";
import { fetchDashboardSiteStats, fetchOperations } from "../api/dashboard";
import { useAuth } from "../context/AuthContext";
import UsageStatsCard from "../components/UsageStatsCard";
import ServerStatsCard from "../components/ServerStatsCard";
import ReportHelp from "../components/ReportHelp";
import useAdminReport from "../components/useAdminReport";
import PillTabs from "../components/PillTabs";

const fa = n => n.toLocaleString("fa-IR");
const time = (iso, date=false) => new Date(iso).toLocaleString("fa-IR", {
  timeZone:"Asia/Tehran", hour:"2-digit", minute:"2-digit",
  ...(date ? {day:"numeric",month:"short"} : {}),
});
const labels = { success:"موفق", failed:"ناموفق", partial:"ناقص", running:"در حال اجرا", not_run:"اجرا نشده" };
const panels = [{key:"server",label:"منابع سرور"},{key:"usage",label:"ترافیک پرتال"},{key:"sites",label:"جزئیات سایت‌ها"},{key:"birthdays",label:"متولدین امروز"}];

function Metric({title, tip, value, note, color="text.primary", to}) {
  return <Card variant="outlined" sx={{p:{xs:1.2,sm:2},borderRadius:3}}>
    <Typography variant="body2" color="text.secondary">{title} <ReportHelp text={tip}/></Typography>
    <Typography variant="h5" fontWeight={800} color={color} my={.5}>
      {value ?? <Skeleton width={62}/>}
    </Typography>
    {to ? <Typography component={Link} to={to} variant="caption" color="primary.main">{note} ‹</Typography>
      : <Typography variant="caption" color="text.secondary">{note}</Typography>}
  </Card>;
}

function Birthdays({site}) {
  const [people,setPeople] = useState(null);
  const [failed,setFailed] = useState(false);
  useEffect(()=>{
    let active=true;
    fetchTodayBirthdays().then(data=>{if(active)setPeople(data);}).catch(()=>{if(active)setFailed(true);});
    return ()=>{active=false;};
  },[]);
  const list = people?.filter(e=>site==="all" || e.site_id===site);
  return <Card variant="outlined" sx={{p:2}}>
    <b>متولدین امروز</b> <ReportHelp text="تولدهای امروز در سایت‌های مجاز شما."/>
    {failed ? <Alert severity="warning">دریافت تولدها انجام نشد.</Alert> : !list ? <Skeleton/> : !list.length ?
      <Typography>امروز در این محدوده تولدی ثبت نشده است.</Typography> :
      list.map(e=><Box key={e.id} py={1}>{e.first_name} {e.last_name} · {[e.department_name,e.site_name].filter(Boolean).join("، ")}</Box>)}
  </Card>;
}

function Sites({rows,admin,activity}) {
  return <Stack spacing={1}>
    {rows.map(s=><Card key={s.site_id} variant="outlined" sx={{p:2}}>
      <Typography fontWeight={700} mb={1}>{s.site_name}</Typography>
      <Stack direction="row" gap={1.5} flexWrap="wrap">
        {[
          ["پرسنل فعال",s.employees_active,"پرسنلی که هنوز در شرکت فعال‌اند."],
          ["بدون دسترسی",s.portal_disabled,"پرسنل فعالی که دسترسی پرتالشان بسته است."],
          ["واحدها",s.departments_total,"تعداد واحدهای سازمانی این سایت."],
          ["بدون سرپرست",s.departments_without_supervisor,"هنوز کسی برای سرپرستی این واحدها تعیین نشده."],
          ["اطلاعیهٔ هفتگی",s.notices_week,"اطلاعیه‌های ۷ روز اخیر برای این سایت، بدون هدف‌گیری نقش."],
          ["همگام‌سازی",labels[s.sync_today],"آخرین اجرای امروز کاراوب به وقت تهران."],
          ...(admin && activity ? [["آنلاین",activity[s.site_id]?.online||0,"افراد متصل به پرتال، بدون تکرار."],["امروز",activity[s.site_id]?.today||0,"افراد متصل از نیمه‌شب تهران، بدون تکرار."]] : []),
        ].filter(([,v])=>v!=null).map(([k,v,t])=><Box key={k} fontSize={13}>{k} <b>{fa(v)}</b><ReportHelp text={t}/></Box>)}
      </Stack>
    </Card>)}
  </Stack>;
}

export default function DashboardPage() {
  const {user}=useAuth();
  const admin=Boolean(user?.is_superuser);
  const [site,select]=useState("all");
  const [tab,setTab]=useState("server");
  const stats=useAdminReport(fetchDashboardSiteStats);
  const ops=useAdminReport(fetchOperations,admin);
  const data=ops.data;
  const sites=stats.data;
  const rows=sites?.filter(s=>site==="all"||s.site_id===site) || [];
  const activity=data && Object.fromEntries(data.sites.map(s=>[s.site_id,s]));
  const total=(key,online=false)=> !rows.length || (online&&!data) ? "—" :
    fa(rows.reduce((n,s)=>n+((online?activity[s.site_id]:s)?.[key]||0),0));
  const synced=rows.filter(s=>s.sync_today!=null);
  const bad=synced.filter(s=>["failed","partial"].includes(s.sync_today));
  const without=rows.reduce((n,s)=>n+s.departments_without_supervisor,0);
  const last=data?.last_run_success;
  const notice=rows.find(s=>s.notices_week!=null);
  return <Stack spacing={2}>
    <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1}>
      <Typography variant="h5" fontWeight={800}>داشبورد مدیریت</Typography>
      {stats.at && <Typography variant="caption" color="text.secondary">آمار سایت‌ها · {time(stats.at)} تهران <ReportHelp text="خلاصه هر دقیقه تازه می‌شود."/></Typography>}
    </Stack>
    {stats.failed && <Alert severity="warning">آمار سایت‌ها به‌روز نشد. تلاش دوباره خودکار است.</Alert>}
    {admin && ops.failed && <Alert severity="warning">گزارش اتصال، خطا و بکاپ به‌روز نشد. {data && "آخرین دریافت "+time(data.at)}</Alert>}
    {sites?.length>1 && <Stack direction="row" flexWrap="wrap" gap={1}>
      {[{site_id:"all",site_name:"همهٔ سایت‌ها"},...sites].map(s=><Chip key={s.site_id} label={s.site_name}
        color={site===s.site_id?"primary":"default"} onClick={()=>select(s.site_id)}/>)}
    </Stack>}
    {!sites && !stats.failed && <Skeleton height={110}/>}
    {sites && !rows.length && <Alert severity="info">سایتی در این محدوده در دسترس نیست.</Alert>}
    {!!rows.length && <>
      <Box sx={{display:"grid",gridTemplateColumns:{xs:"repeat(2,1fr)",md:"repeat(4,1fr)"},gap:1.3}}>
        <Metric title="پرسنل فعال" value={total("employees_active")} note={total("portal_disabled")+" دسترسی بسته"} tip="پرسنل شاغل، حتی اگر دسترسی پرتالشان بسته باشد."/>
        {admin && <>
          <Metric title="آنلاین در پرتال" value={total("online",true)} note="نفر در آخرین بررسی" color="success.main" tip="پرتال باز است و در ۳ دقیقهٔ اخیر از دستگاه خبر داریم."/>
          <Metric title="متصل‌شده‌های امروز" value={total("today",true)} note="نفر بدون تکرار" tip="از نیمه‌شب تهران پرتال را باز داشته‌اند، حتی با چند دستگاه فقط یک بار."/>
        </>}
        {!!synced.length && <Metric title="همگام‌سازی امروز" tip="آخرین اجرای موفق امروز در چند سایت ثبت شده؟"
          value={fa(synced.filter(s=>s.sync_today==="success").length)+" از "+fa(synced.length)}
          color={bad.length?"error.main":"text.primary"} note={synced.map(s=>s.site_name+" · "+labels[s.sync_today]).join("، ")}/>}
        {!admin && <Metric title="واحدها" tip="تعداد واحدهای سازمانی در سایت‌های انتخابی." value={total("departments_total")} note={fa(without)+" بدون سرپرست"}/>}
        {!admin && notice && <Metric title="اطلاعیه‌های هفته" tip="هر اطلاعیهٔ مشترک فقط یک بار حساب می‌شود." value={fa(site==="all"?notice.notices_unique:notice.notices_week)} note="۷ روز گذشته"/>}
      </Box>
      {(!!bad.length||!!without) && <Alert severity="warning">
        {bad.length>0 && <>همگام‌سازی ناقص یا ناموفق در {bad.map(s=>s.site_name).join("، ")}. {user.can_view_sync && <Button component={Link} to="/sync" size="small">بررسی</Button>} </>}
        {without>0 && <>{fa(without)} واحد بدون سرپرست <ReportHelp text="هنوز برای این واحدها سرپرست تعیین نشده است."/></>}
      </Alert>}
    </>}
    {admin && <>
      <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
        <Typography fontWeight={700}>وضعیت کل پرتال</Typography>
        <ReportHelp text="بکاپ، خطا، ترافیک و منابع مربوط به همهٔ سایت‌ها هستند."/>
        {data && <>
          <Chip component={Link} to="/backup" clickable variant="outlined" color={last===false?"error":last?"success":"default"}
            label={"آخرین بکاپ · "+(last==null?"بدون نتیجه":last?"موفق":"ناموفق")+(data.last_run_at?" · "+time(data.last_run_at,true):"")}/>
          <ReportHelp text="نتیجهٔ آخرین بکاپ ثبت‌شده، حتی پس از راه‌اندازی دوباره."/>
          {!data.schedule_enabled && <Chip color="warning" label="بکاپ خودکار خاموش"/>}
          <Chip component={Link} to="/error-logs" clickable variant="outlined" color={data.errors?"error":"default"} label={fa(data.errors)+" خطای باز سرور امروز"}/>
          <ReportHelp text="خطاهای رفع‌نشده‌ای که امروز رخ داده‌اند. موارد تکراری یک بار شمرده می‌شوند."/>
        </>}
      </Stack>
      <PillTabs tabs={panels} value={tab} onChange={setTab} sx={{gridTemplateColumns:{xs:"repeat(2,1fr)",sm:"repeat(4,1fr)"},borderRadius:3}}/>
      {tab==="server" && <ServerStatsCard/>}
      {tab==="usage" && <UsageStatsCard/>}
    </>}
    {(!admin||tab==="sites") && <Sites rows={rows} admin={admin} activity={activity}/>}
    {(!admin||tab==="birthdays") && <Birthdays site={site}/>}
  </Stack>;
}
