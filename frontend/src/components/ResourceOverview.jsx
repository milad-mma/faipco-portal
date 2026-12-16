import ReportHelp from "./ReportHelp";

const tips = {
  CPU:"چقدر از توان پردازنده مشغول است؟",
  RAM:"برنامه‌ها چقدر از حافظه را گرفته‌اند؟",
  DISK:"چقدر از دیسک اصلی سرور پر است؟",
  SWAP:"وقتی رم کم می‌آید، سیستم از دیسک کمک می‌گیرد.",
  "درخواست در ثانیه":"هر ثانیه چند درخواست به پرتال می‌رسد؟",
  "میانگین پاسخ":"به‌طور میانگین چند میلی‌ثانیه تا شروع پاسخ طول می‌کشد؟",
  "زمان پاسخ ۹۵٪ درخواست‌ها":"مثلاً ۱۵۰ یعنی از هر ۱۰۰ درخواست، حدود ۹۵ تا در ۱۵۰ میلی‌ثانیه یا کمتر جواب می‌گیرند.",
  "خطای سرور (5xx)":"چند درصد درخواست‌ها با خطای سرور روبه‌رو شدند؟",
  "اتصال‌های پرتال":"تعداد ارتباط‌های باز با دیتابیس پرتال.",
  "فعال":"چند اتصال همین الان مشغول کارند؟",
  "منتظر قفل":"چند اتصال منتظرند کار دیگری تمام شود؟",
  "کل اتصال‌های PostgreSQL":"چند جای اتصال از ظرفیت کل دیتابیس پر شده؟",
  "شروع آخرین بکاپ":"شروع آخرین بکاپی که این سرویس دیده است.",
  "وضعیت":"آیا همهٔ مراحل با موفقیت تمام شده‌اند؟",
  "ساخت دو فایل":"آماده‌کردن فایل‌های دیتابیس و پیوست‌ها چقدر طول کشید؟",
  "زمان کل":"از شروع ساخت تا پایان همهٔ مراحل.",
  "ارسال":"فرستادن این فایل چقدر طول کشید؟",
  "بررسی":"کنترل سالم رسیدن فایل چقدر طول کشید؟",
  "سرعت ارسال":"در هر ثانیه چه حجمی ارسال شد؟",
  "کل":"زمان این مقصد با اتصال و کارهای جانبی.",
  "PID":"شمارهٔ این برنامه در سیستم‌عامل.",
  "حافظه (RSS)":"حافظهٔ درگیر این برنامه، شامل بخش‌های مشترک.",
  "پردازنده":"سهم این برنامه از توان کل سرور.",
  "زمان اجرا":"اجرای همین دستور دیتابیس چقدر طول کشید؟",
  "شناسه":"کد کوتاه برای تشخیص دستورهای تکراری.",
};
import { useId, useState } from "react";
import { Box, Stack, Typography, Tabs, Tab, TableContainer, Table, TableHead, TableBody, TableRow, TableCell } from "@mui/material";
import { alpha } from "@mui/material/styles";

const fa = (v, precision = 1) => Number.isFinite(v) ? v.toLocaleString("fa-IR", { maximumFractionDigits: precision }) : "—";
const clock = t => new Date(t).toLocaleTimeString("fa-IR", { hour12: false, timeZone:"Asia/Tehran" });
const seconds = n => n == null ? "—" : fa(n, 3) + " ثانیه";
const capacity = (used, total) => fa(used, 2) + " از " + fa(total, 2) + " گیگابایت";
const rate = n => n == null ? "—" : n >= 1048576 ? fa(n / 1048576, 2) + " MiB/s" : fa(n / 1024) + " KiB/s";

function Dial({ title, code, value, colors, info, note }) {
  const id = useId().replace(/:/g, "");
  const [ink, light] = colors;
  const amount = Math.min(100, Math.max(0, value || 0));
  return <Box sx={theme => ({
    minWidth: 0, textAlign: "center", p: {xs:1, sm:1.6}, borderRadius: 3,
    border: "1px solid", borderColor: alpha(ink, .16),
    background: `linear-gradient(160deg,${alpha(light, .09)},${alpha(ink, .015)})`,
    color: theme.palette.text.primary,
  })}>
    <Typography variant="body2" fontWeight={700}>{title}<ReportHelp text={tips[code]}/></Typography>
    <Box sx={{position:"relative", maxWidth:150, mx:"auto", my:.5}}>
      <svg viewBox="0 0 144 144" width="100%" aria-hidden="true" style={{display:"block"}}>
        <defs><linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
          <stop stopColor={light}/><stop offset="100%" stopColor={ink}/>
        </linearGradient></defs>
        <circle cx="72" cy="72" r="67" fill="none" stroke={alpha(ink,.3)} strokeWidth="3" pathLength="100" strokeDasharray=".22 4.78"/>
        <circle cx="72" cy="72" r="55" fill="none" stroke={alpha(ink,.12)} strokeWidth="12"/>
        {amount > 0 && <g transform="rotate(-90 72 72)">
          <circle cx="72" cy="72" r="55" fill="none" stroke={`url(#${id})`} strokeWidth="12"
            pathLength="100" strokeDasharray={`${amount} 100`} strokeLinecap="round" style={{transition:"stroke-dasharray .45s ease"}}/>
        </g>}
      </svg>
      <Stack alignItems="center" justifyContent="center" sx={{position:"absolute",inset:0}}>
        <Typography dir="ltr" fontWeight={800} sx={{fontSize:{xs:20,sm:24},lineHeight:1.25}}>{value == null ? "—" : fa(value)+"٪"}</Typography>
        <Box dir="ltr" sx={{fontSize:11,fontWeight:700,letterSpacing:1.3,color:t=>t.palette.mode==="dark"?light:ink}}>{code}</Box>
      </Stack>
    </Box>
    <Typography fontSize={13} fontWeight={600}>{info}</Typography>
    <Typography variant="caption" color="text.secondary">{note}</Typography>
  </Box>;
}

export function ResourceDials({sample:s, recent:r, host:h, period}) {
  const uptime = h && (fa(Math.floor(h.uptime/86400))+" روز و "+fa(Math.floor(h.uptime/3600)%24)+" ساعت");
  return <>
    <Box sx={{display:"grid",gridTemplateColumns:{xs:"repeat(2,1fr)",md:"repeat(4,1fr)"},gap:{xs:1,sm:1.5}}}>
      <Dial title="پردازنده" code="CPU" colors={["#2353d8","#53bfff"]} value={s.cpu_percent}
        info={h ? fa(h.cores)+" هستهٔ منطقی" : "مصرف کل سیستم"} note={"میانگین "+period+" اخیر "+fa(r?.cpu)+"٪"}/>
      <Dial title="حافظه" code="RAM" colors={["#008273","#38dfba"]} value={s.ram_percent}
        info={capacity(s.ram_used_mb/1024,s.ram_total_mb/1024)} note={"میانگین "+period+" اخیر "+fa(r?.ram)+"٪"}/>
      <Dial title="فضای دیسک" code="DISK" colors={["#7340d8","#b697ff"]} value={s.disk_percent}
        info={capacity(s.disk_used_gb,s.disk_total_gb)} note={fa(s.disk_free_gb)+" گیگابایت آزاد"}/>
      <Dial title="حافظهٔ مجازی" code="SWAP" colors={["#bb5709","#ffc04a"]} value={h?.swap_total ? h.swap_percent : null}
        info={!h ? "در انتظار نمونه" : h.swap_total ? capacity(h.swap_used,h.swap_total) : "غیرفعال"}
        note={h?.swap_total ? fa(h.swap_total-h.swap_used,2)+" گیگابایت آزاد" : "فضای کمکی حافظه"}/>
    </Box>
    <Stack direction="row" flexWrap="wrap" justifyContent="space-between" gap={.5} sx={{my:1.5,color:"text.secondary"}}>
      {r && <Typography variant="caption">اوج پردازنده در {period} اخیر · {fa(r.peak)}٪ در {clock(r.peak_at)}</Typography>}
      {h && <Typography variant="caption">زمان روشن بودن سرور · {uptime}</Typography>}
    </Stack>
  </>;
}

function Summary({items}) {
  return <Box sx={{display:"grid",gridTemplateColumns:{xs:"repeat(2,1fr)",md:"repeat(4,1fr)"},gap:1,my:1}}>
    {items.map(([label,value])=><Box key={label} sx={{p:1.25,bgcolor:"action.hover",borderRadius:2}}>
      <Typography variant="caption" color="text.secondary">{label}<ReportHelp text={tips[label]}/></Typography>
      <Typography fontWeight={700}><bdi>{value}</bdi></Typography>
    </Box>)}
  </Box>;
}

function Rows({headers,rows}) {
  return <TableContainer><Table size="small" sx={{"& th, & td":{whiteSpace:"nowrap",px:1.25,textAlign:"start"}}}>
    <TableHead><TableRow>{headers.map(v=><TableCell key={v}>{v}{tips[v] && <ReportHelp text={tips[v]}/>}</TableCell>)}</TableRow></TableHead>
    <TableBody>{rows.map((row,i)=><TableRow key={i}>{row.map((v,j)=><TableCell key={j}><bdi>{v}</bdi></TableCell>)}</TableRow>)}</TableBody>
  </Table></TableContainer>;
}

const status = {running:"در حال اجرا",failed:"ناموفق",ok:"موفق",upload:"در حال ارسال",verify:"در حال بررسی"};
function Backup({run}) {
  if (!run) return "از زمان شروع سرویس، گزارشی از بکاپ در دسترس نیست.";
  return <>
    <Summary items={[["شروع آخرین بکاپ",new Date(run.at*1000).toLocaleString("fa-IR",{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",timeZone:"Asia/Tehran"})],["وضعیت",status[run.state]],["ساخت دو فایل",seconds(run.build)],["زمان کل",seconds(run.duration)]]}/>
    {!!run.parts.length && <Rows headers={["مقصد","فایل","حجم","ارسال","بررسی","سرعت ارسال","کل","وضعیت"]}
      rows={run.parts.map(p=>[p.kind.toUpperCase(),p.part==="storage"?"پیوست‌ها":"دیتابیس",p.size==null?"—":fa(p.size/1048576)+" MiB",
        seconds(p.upload),seconds(p.verify),p.upload>0 && p.state==="ok" && p.size ? rate(p.size/p.upload):"—",seconds(p.duration),status[p.phase||p.state]])}/>}
    زمان کل شامل اتصال و عملیات جانبی است. خط تیره یعنی زمان جداگانه ثبت نشده است.
  </>;
}

export function TechnicalReport({live}) {
  const [tab,setTab] = useState(0);
  const {host:h, api:a} = live.details || {};
  const db = live.postgres;
  if (!h || !a || !db) return <Typography variant="caption">جزئیات فنی در دسترس نیست.</Typography>;
  return <Box sx={{mt:2,pt:1,borderTop:"1px solid",borderColor:"divider",fontSize:13,lineHeight:2}}>
    <Tabs value={tab} onChange={(_,v)=>setTab(v)} variant="fullWidth" aria-label="جزئیات عملکرد سرور"
      sx={{mb:1,"& .MuiTab-root":{minWidth:0,px:.25,fontSize:{xs:12,sm:14},fontWeight:700}}}>
      {["API و شبکه","پایگاه داده","پردازش‌ها","بکاپ"].map(t=><Tab key={t} label={t}/>)}
    </Tabs>
    {tab===0 && <>
      <Summary items={[["درخواست در ثانیه",fa(a.rps,2)],["میانگین پاسخ",a.avg==null?"—":fa(a.avg)+" ms"],
        ["زمان پاسخ ۹۵٪ درخواست‌ها",a.p95==null?"—":fa(a.p95)+" ms"],["خطای سرور (5xx)",a.count?fa(a.failed*100/a.count,2)+"٪":"—"]]}/>
      <Stack direction="row" gap={2} flexWrap="wrap">
        <b>دریافت شبکه <ReportHelp text="حجم ورودی کل سرور در هر ثانیه."/>↓ <bdi dir="ltr">{rate(h.received_rate)}</bdi></b>
        <b>ارسال شبکه <ReportHelp text="حجم خروجی کل سرور در هر ثانیه."/>↑ <bdi dir="ltr">{rate(h.sent_rate)}</bdi></b>
        <Box color="text.secondary">{fa(a.count)} درخواست در {fa(a.seconds)} ثانیه · {fa(a.failed)} خطای سرور · {fa(a.workers)} پردازش وب <ReportHelp text="چند نسخه از برنامه هم‌زمان درخواست‌ها را پاسخ می‌دهند؟"/></Box>
      </Stack>
    </>}
    {tab===1 && <>
      <Summary items={[["اتصال‌های پرتال",fa(db.connections)],["فعال",fa(db.active)],["منتظر قفل",fa(db.waiting)],["کل اتصال‌های PostgreSQL",fa(db.cluster)+" از "+fa(db.capacity)]]}/>
      کندترین پرس‌وجوهای موفق پرتال در ۵ دقیقهٔ اخیر · حداقل ۱۰۰ میلی‌ثانیه <ReportHelp text="پنج دستور کندتر دیتابیس در نمونه‌های اخیر."/>
      {a.slow.length ? <Rows headers={["عملیات","جدول","زمان اجرا","ساعت","شناسه"]} rows={a.slow.map(q=>[q.op,q.table||"—",fa(q.ms)+" ms",clock(q.at*1000),q.key])}/> : " · موردی ثبت نشده است."}
    </>}
    {tab===2 && <>برنامه‌های پرمصرف <ReportHelp text="هشت برنامه با بیشترین مصرف پردازنده در این لحظه."/>
      <Rows headers={["پردازش","PID","پردازنده","حافظه (RSS)"]} rows={h.processes.map(p=>[p.name,p.pid,fa(p.cpu,2)+"٪",fa(p.mb)+" MiB"])}/>
    </>}
    {tab===3 && <Backup run={a.backup}/>}
  </Box>;
}
