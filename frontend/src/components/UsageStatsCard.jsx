import useAdminReport from "./useAdminReport";
import ReportHelp from "./ReportHelp";
import { useState } from "react";
import { Card, CircularProgress, Stack, Alert, Box, Tooltip, Typography } from "@mui/material";
import BarChartOutlinedIcon from "@mui/icons-material/BarChartOutlined";
import { fetchUsageStats } from "../api/system";
import UsageBarChart from "./UsageBarChart";
import { gregorianToJalali, JALALI_MONTH_NAMES } from "../utils/jalaliDate";
import PillTabs from "./PillTabs";

// تاریخ ISO میلادی (YYYY-MM-DD) را به برچسب «روز ماه شمسی» تبدیل می‌کند
function toJalaliDayLabel(isoDate) {
  const [y, m, d] = isoDate.split("-").map(Number);
  const { jm, jd } = gregorianToJalali(new Date(y, m - 1, d));
  return `${jd} ${JALALI_MONTH_NAMES[jm - 1]}`;
}

function toJalaliWeekKey(isoDate) {
  const d = new Date(isoDate+"T12:00:00Z");
  d.setUTCDate(d.getUTCDate() - (d.getUTCDay()+1)%7);
  const key = d.toISOString().slice(0,10);
  return {key, label:"از "+toJalaliDayLabel(key)};
}

/** روزهای میلادی داده‌ی خام را به هفته‌ی شمسی گروه‌بندی و جمع می‌کند؛ خروجی: ۱۲ هفته‌ی آخر [{label, value}] */
function aggregateByWeek(rawData) {
  const map = new Map();
  rawData.forEach(({ date, request_count }) => {
    const { key, label } = toJalaliWeekKey(date);
    map.set(key, { label, value: (map.get(key)?.value || 0) + request_count, sortKey: key });
  });
  return Array.from(map.values())
    .sort((a, b) => (a.sortKey > b.sortKey ? 1 : -1))
    .slice(-12);
}

// جمع درخواست‌ها به تفکیک روز؛ خروجی: ۱۴ روز آخر با برچسب شمسی
function aggregateByDay(rawData) {
  const map = new Map();
  rawData.forEach(({ date, request_count }) => {
    map.set(date, (map.get(date) || 0) + request_count);
  });
  return Array.from(map.entries())
    .sort(([a], [b]) => (a > b ? 1 : -1))
    .slice(-14)
    .map(([date, value]) => ({ label: toJalaliDayLabel(date), value }));
}

// جمع درخواست‌ها به تفکیک ماه شمسی؛ خروجی مرتب بر اساس سال-ماه
function aggregateByMonth(rawData) {
  const map = new Map();
  rawData.forEach(({ date, request_count }) => {
    const [y, m, d] = date.split("-").map(Number);
    const { jy, jm } = gregorianToJalali(new Date(y, m - 1, d));
    // گروه‌بندی بر اساس ماه شمسی واقعی انجام می‌شود نه برش رشته‌ی تاریخ میلادی، چون مرز ماه‌های شمسی
    // با ماه‌های میلادی هم‌راستا نیست و یک ماه شمسی به دو ماه میلادی می‌افتد.
    const monthKey = `${jy}-${String(jm).padStart(2, "0")}`;
    if (!map.has(monthKey)) {
      map.set(monthKey, { label: `${JALALI_MONTH_NAMES[jm - 1]} ${jy}`, value: 0, sortKey: monthKey });
    }
    map.get(monthKey).value += request_count;
  });
  return Array.from(map.values()).sort((a, b) => (a.sortKey > b.sortKey ? 1 : -1));
}

// جمع درخواست‌ها در ۲۴ دسته‌ی ساعت شبانه‌روز (تجمیع همه‌ی روزها)
function aggregateByHour(rawData) {
  const buckets = Array.from({ length: 24 }, () => 0);
  rawData.forEach(({ hour, request_count }) => {
    buckets[hour] += request_count;
  });
  return buckets.map((value, hour) => ({ label: `${String(hour).padStart(2, "0")}`, value }));
}

const TABS = [  // تب‌های نوع تجمیع نمودار
  { key: "daily", label: "روزانه" },
  { key: "weekly", label: "هفتگی" },
  { key: "monthly", label: "ماهانه" },
  { key: "hourly", label: "بر اساس ساعت روز" },
];

const fa = n => n.toLocaleString("fa-IR");
const days = ["شنبه","یکشنبه","دوشنبه","سه‌شنبه","چهارشنبه","پنجشنبه","جمعه"];

function Heatmap({rows}) {
  const cells = days.map(()=>Array(24).fill(0));
  for (const row of rows) {
    const day = (new Date(row.date+"T12:00Z").getUTCDay()+1)%7;
    cells[day][row.hour] += row.request_count;
  }
  const max = Math.max(1,...cells.flat());
  return <Box sx={{mt:2}}>
    <b>ساعت‌های شلوغ هفته</b> <ReportHelp text="هر خانه ترافیک یک ساعت را در ۴ هفته نشان می‌دهد."/>
    <Box sx={{overflowX:"auto",mt:1}}>
      <Box sx={{display:"grid",minWidth:590,gridTemplateColumns:"62px repeat(24,1fr)",gap:.45,fontSize:12,textAlign:"center"}}>
        <Box/>
        {cells[0].map((_,h)=><Box key={h}>{fa(h)}</Box>)}
        {cells.map((row,d)=><Box key={d} sx={{display:"contents"}}>
          <Box>{days[d]}</Box>
          {row.map((v,h)=>{
            const text=days[d]+" ساعت "+fa(h)+" · "+fa(v)+" درخواست";
            return <Tooltip key={h} title={text} enterTouchDelay={0}>
              <Box aria-label={text} role="img" sx={{height:22,borderRadius:.7,bgcolor:"primary.main",opacity:.07+.93*v/max}}/>
            </Tooltip>;
          })}
        </Box>)}
      </Box>
    </Box>
    <Typography variant="caption" color="text.secondary">۲۸ روز گذشته تا دیشب · رنگ پررنگ‌تر یعنی درخواست بیشتر</Typography>
  </Box>;
}

export default function UsageStatsCard() {
  const {data,failed,at}=useAdminReport(fetchUsageStats);
  const [tab,setTab]=useState("daily");
  if (!data) return failed ? <Alert severity="warning">دریافت ترافیک انجام نشد. تلاش مجدد خودکار است.</Alert> : <CircularProgress/>;
  const today=at.toLocaleDateString("sv-SE",{timeZone:"Asia/Tehran"});
  const before=n=>new Date(Date.parse(today)-n*86400000).toISOString().slice(0,10);
  const rows=data.filter(r=>r.date>=before(89)&&r.date<=today);
  const sum=d=>rows.filter(r=>r.date===d).reduce((n,r)=>n+r.request_count,0);
  const hours=aggregateByHour(rows.filter(r=>r.date===today));
  const peak=hours.reduce((best,row)=>row.value>best.value?row:best);
  const chart={daily:aggregateByDay,weekly:aggregateByWeek,monthly:aggregateByMonth,hourly:aggregateByHour}[tab](rows);
  const last=rows.reduce((max,r)=>r.date>max?r.date:max,"");
  const partial=Boolean(last && (tab==="daily"?last===today:tab==="weekly"?toJalaliWeekKey(last).key===toJalaliWeekKey(today).key:
    tab==="monthly"&&aggregateByMonth([{date:last,request_count:0},{date:today,request_count:0}]).length===1));
  return <Card variant="outlined" sx={{p:{xs:1.5,sm:2.5},borderRadius:3}}>
    <Stack direction="row" alignItems="center" gap={1}>
      <BarChartOutlinedIcon color="primary"/><b>ترافیک پرتال</b>
      <ReportHelp text="درخواست‌های دارای هدر ورود، شامل کارهای خودکار. یک نفر می‌تواند چندین درخواست بفرستد."/>
    </Stack>
    {failed && <Alert severity="warning">داده‌ها به‌روز نشدند. آخرین گزارش نمایش داده شده است.</Alert>}
    <Typography variant="caption" color="text.secondary">کل سایت‌ها · به وقت تهران · شامل درخواست‌های خودکار</Typography>
    <Box sx={{display:"grid",gridTemplateColumns:"repeat(3,1fr)",gap:1,my:2}}>
      {[
        ["امروز",sum(today),"درخواست‌ها از نیمه‌شب تا این لحظه."],
        ["دیروز",sum(before(1)),"کل درخواست‌های روز گذشته."],
        ["اوج امروز",peak.value?fa(Number(peak.label))+" تا "+fa(Number(peak.label)+1):"—","ساعتی که بیشترین درخواست ثبت شد."],
      ].map(([label,v,t])=><Box key={label} sx={{p:1,bgcolor:"action.hover",borderRadius:2}}>
        <Typography variant="caption">{label}<ReportHelp text={t}/></Typography>
        <Typography fontWeight={700}>{fa(v)}</Typography>
      </Box>)}
    </Box>
    <PillTabs value={tab} onChange={setTab} tabs={TABS} sx={{gridTemplateColumns:{xs:"repeat(2,1fr)",sm:"repeat(4,1fr)"},borderRadius:3,mb:1}}/>
    <Typography variant="caption">{{daily:"۱۴ روز دارای داده",weekly:"۱۲ هفته از شنبه",monthly:"ماه‌های شمسی در ۹۰ روز اخیر",hourly:"مجموع هر ساعت در ۹۰ روز اخیر"}[tab]}
      <ReportHelp text="ارتفاع هر ستون تعداد درخواست‌هاست. ستون کم‌رنگ هنوز کامل نشده است."/>
    </Typography>
    <UsageBarChart data={chart} partialLast={partial} unit=" درخواست" emptyMessage="داده‌ای ثبت نشده است"/>
    {rows.length>0 && <Heatmap rows={rows.filter(r=>r.date>=before(28)&&r.date<today)}/>}
  </Card>;
}
