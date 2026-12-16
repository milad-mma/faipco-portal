import ReportHelp from "./ReportHelp";
import { ResourceDials, TechnicalReport } from "./ResourceOverview";
import { useEffect, useMemo, useState } from "react";
import { Card, CircularProgress, Stack, Chip, Typography, useMediaQuery } from "@mui/material";
import DnsOutlinedIcon from "@mui/icons-material/DnsOutlined";
import { fetchServerStats, fetchLiveServerStats } from "../api/system";
import UsageLineChart from "./UsageLineChart";
import { gregorianToJalali, JALALI_MONTH_NAMES } from "../utils/jalaliDate";
import PillTabs from "./PillTabs";

// زمان ISO را به «روز ماه شمسی، ساعت hh:mm» تبدیل می‌کند
function formatDateTimeFa(isoString) {
  return new Date(isoString).toLocaleString("fa-IR", {
    timeZone:"Asia/Tehran", day:"numeric", month:"short", hour:"2-digit", minute:"2-digit",
  });
}

const tehranHour = new Intl.DateTimeFormat("sv-SE", {
  timeZone:"Asia/Tehran", year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", hourCycle:"h23",
});

// نمونه‌ها را در بازه‌ی hoursBack ساعت اخیر به دسته‌های ساعتی تقسیم و میانگین metricKey هر ساعت را برمی‌گرداند.
// خروجی: [{label (ساعت), value (میانگین با یک رقم اعشار)}] مرتب بر اساس زمان
function aggregateHourly(rawData, metricKey, hoursBack) {
  const cutoff = Date.now() - hoursBack * 60 * 60 * 1000;
  const buckets = new Map(); // key: "YYYY-MM-DDTHH", value: {sum, count, timestamp}
  rawData.forEach((row) => {
    const t = new Date(row.recorded_at).getTime();
    if (t < cutoff) return;
    const bucketKey = tehranHour.format(t);
    if (!buckets.has(bucketKey)) buckets.set(bucketKey, { sum: 0, count: 0, timestamp: t });
    const bucket = buckets.get(bucketKey);
    bucket.sum += row[metricKey];
    bucket.count += 1;
  });
  return Array.from(buckets.entries())
    .sort(([a], [b]) => (a > b ? 1 : -1))
    .map(([_, bucket]) => {
      const d = new Date(bucket.timestamp);
      const label = d.toLocaleTimeString("fa-IR", { hour: "2-digit", timeZone:"Asia/Tehran" });
      return { label, value: Math.round((bucket.sum / bucket.count) * 10) / 10 };
    });
}

// نمونه‌ها را در بازه‌ی daysBack روز اخیر به دسته‌های روز شمسی تقسیم و میانگین metricKey هر روز را برمی‌گرداند.
// خروجی: [{label (روز ماه شمسی), value}] مرتب بر اساس کلید تاریخ
function aggregateDaily(rawData, metricKey, daysBack) {
  const cutoff = Date.now() - daysBack * 24 * 60 * 60 * 1000;
  const buckets = new Map();
  rawData.forEach((row) => {
    const t = new Date(row.recorded_at).getTime();
    if (t < cutoff) return;
    const { jy, jm, jd } = gregorianToJalali(new Date(new Date(t).toLocaleDateString("sv-SE",{timeZone:"Asia/Tehran"})+"T12:00:00"));
    const key = `${jy}-${jm}-${jd}`;
    if (!buckets.has(key)) buckets.set(key, { sum: 0, count: 0, jm, jd, sortKey: t });
    const bucket = buckets.get(key);
    bucket.sum += row[metricKey];
    bucket.count += 1;
  });
  return Array.from(buckets.values())
    .sort((a, b) => (a.sortKey > b.sortKey ? 1 : -1))
    .map((bucket) => ({
      label: `${bucket.jd} ${JALALI_MONTH_NAMES[bucket.jm - 1]}`,
      value: Math.round((bucket.sum / bucket.count) * 10) / 10,
    }));
}

// نمونه‌ای که بیشترین مقدار metricKey را دارد؛ برای آرایه‌ی خالی null
function findPeak(rawData, metricKey) {
  if (rawData.length === 0) return null;
  const peak = rawData.reduce((max, cur) => (cur[metricKey] > max[metricKey] ? cur : max), rawData[0]);
  return peak;
}

/**
 * روند مصرف دیسک از نمونه‌های ذخیره‌شده (حداکثر ۷ روز): میزان افزایش در این بازه و
 * تخمین زمان پر شدن با همان نرخ. خروجی: یک رشته‌ی توضیحی.
 * اگر بازه کمتر از یک روز باشد یا رشد کمتر از ۰٫۱ گیگابایت باشد، تخمینی داده نمی‌شود.
 */
function diskTrend(rawData) {
  const notEnough = "روند دیسک: برای محاسبه، حداقل یک روز داده لازم است";
  if (!rawData || rawData.length < 2) return notEnough;
  const first = rawData[0];
  const last = rawData[rawData.length - 1];
  const days = (new Date(last.recorded_at) - new Date(first.recorded_at)) / 86400000;
  if (days < 1) return notEnough;
  const growth = last.disk_used_gb - first.disk_used_gb;
  const spanLabel = `${Math.round(days).toLocaleString("fa-IR")} روز اخیر`;
  if (growth < 0.1) return `روند دیسک: بدون افزایش محسوس در ${spanLabel}`;
  const perDay = growth / days;
  const free = last.disk_total_gb - last.disk_used_gb;
  const daysLeft = free / perDay;
  const leftLabel =
    daysLeft > 730
      ? "بیش از ۲ سال"
      : daysLeft > 60
        ? `حدود ${Math.round(daysLeft / 30).toLocaleString("fa-IR")} ماه`
        : `حدود ${Math.round(daysLeft).toLocaleString("fa-IR")} روز`;
  return `روند دیسک: ${growth.toFixed(1)} گیگابایت افزایش در ${spanLabel} — با این روند ${leftLabel} تا پر شدن`;
}

const TIME_TABS = [  // بازه‌های زمانی قابل انتخاب برای نمودار
  { key: "live", label: "۵ دقیقه" },
  { key: "24h", label: "۲۴ ساعت" },
  { key: "7d", label: "۷ روز" },
];

/**
 * کارت اصلی منابع سرور؛ بدون ورودی (props).
 * نمونه‌های ذخیره‌شده را از سرور می‌گیرد و سه کارت خلاصه (CPU، RAM، دیسک) و نمودار خطی روند CPU/RAM
 * (ساعتی برای ۲۴ ساعت یا روزانه برای ۷ روز) نمایش می‌دهد.
 */
export default function ServerStatsCard() {
  const narrow = useMediaQuery("(max-width: 700px)");
  const [rawData, setRawData] = useState(null);  // نمونه‌های مصرف منابع؛ null = در حال بارگذاری
  const [timeTab, setTimeTab] = useState("live");

  const [live, setLive] = useState(null);
  const [offline, setOffline] = useState(false);
  const [historyFailed, setHistoryFailed] = useState(false);

  useEffect(() => {
    let controller, timer, historyAt = 0;
    function stop() {
      clearTimeout(timer);
      controller?.abort();
    }
    function resume() {
      stop();
      if (document.hidden) return;
      controller = new AbortController();
      const { signal } = controller;
      setLive(null);
      setOffline(false);
      async function poll() {
        if (signal.aborted || document.hidden) return;
        const started = Date.now();
        if (started >= historyAt) {
          historyAt = started + 600000;
          fetchServerStats(signal).then(rows => {
            if (signal.aborted) return;
            setRawData(rows);
            setHistoryFailed(false);
          }).catch(() => {
            if (signal.aborted) return;
            setHistoryFailed(true);
            historyAt = Date.now() + 60000;
          });
        }
        try {
          const next = await fetchLiveServerStats(signal);
          if (signal.aborted) return;
          setLive(next);
          setOffline(false);
        } catch {
          if (signal.aborted) return;
          setOffline(true);
        }
        if (!signal.aborted) timer = setTimeout(poll, Math.max(500, 5000 - (Date.now() - started)));
      }
      poll();
    }
    document.addEventListener("visibilitychange", resume);
    resume();
    return () => {
      stop();
      document.removeEventListener("visibilitychange", resume);
    };
  }, []);

  const latest = live?.sample;
  const recent = live?.recent;
  const clock = iso => new Date(iso).toLocaleTimeString("fa-IR", { hour12: false, timeZone:"Asia/Tehran" });
  const fa = n => n.toLocaleString("fa-IR", { maximumFractionDigits: 1 });
  const period = recent?.seconds >= 300 ? "۵ دقیقه" : fa(recent?.seconds ?? 0) + " ثانیه";
  const updated = latest ? clock(latest.recorded_at) : "";
  // بیشینه‌ی مصرف هر شاخص در کل نمونه‌ها
  const peaks = useMemo(() => {
    if (!rawData || rawData.length === 0) return null;
    const cpuPeak = findPeak(rawData, "cpu_percent");
    const ramPeak = findPeak(rawData, "ram_percent");
    const diskPeak = findPeak(rawData, "disk_percent");
    return { cpu: cpuPeak, ram: ramPeak, disk: diskPeak };
  }, [rawData]);

  // داده‌ی نمودار یک شاخص بر اساس بازه‌ی انتخاب‌شده (تجمیع ساعتی یا روزانه)
  function chartFor(metricKey) {
    if (timeTab === "live") {
      return (live?.trend || []).map(([at, cpu, ram]) => ({
        label: clock(at), value: metricKey === "cpu_percent" ? cpu : ram,
      }));
    }
    if (!rawData) return null;
    return timeTab === "24h" ? aggregateHourly(rawData, metricKey, 24) : aggregateDaily(rawData, metricKey, 7);
  }

  return (
    <Card variant="outlined" sx={{ p: {xs:1.5, sm:2.5}, borderRadius: 3 }}>
      <Stack direction="row" flexWrap="wrap" gap={1} alignItems="center" sx={{ mb: 2 }}>
        <DnsOutlinedIcon fontSize="small" color="primary" />
        <Typography variant="subtitle1" fontWeight={700}>
          منابع سرور <ReportHelp text="مصرف کل سرور برای همهٔ سایت‌ها، هر ۵ ثانیه."/>
        </Typography>

        <Chip size="small" variant="outlined" color={offline ? "warning" : latest ? "success" : "default"}
          label={offline ? "ارتباط قطع است" : latest ? "زنده · هر ۵ ثانیه" : "در انتظار نمونه"} />
        {updated && <Typography variant="caption" color="text.secondary">
          {offline ? "آخرین دادهٔ دریافتی" : "زمان نمونه"} · {updated}
        </Typography>}
        {!offline && live?.backup_or_files && <Chip size="small" color="info" label="بکاپ یا عملیات فایل" />}
        {!offline && live?.auto_sync && <Chip size="small" color="info" label="بررسی یا اجرای همگام‌سازی خودکار" />}
      </Stack>
      {latest ? (
        <ResourceDials sample={latest} recent={recent} host={live.details?.host} period={period} />
      ) : (
        <Stack alignItems="center" sx={{ py: 2 }}>
          {offline ? "دادهٔ زنده در دسترس نیست. تلاش مجدد خودکار است." : <CircularProgress size={24} />}
        </Stack>
      )}
      {historyFailed && <Typography color="warning.main" variant="body2">به‌روزرسانی سوابق انجام نشد.</Typography>}
      <>
          <PillTabs
            value={timeTab}
            onChange={setTimeTab}
            tabs={TIME_TABS.map((t) => ({ key: t.key, label: t.label }))}
            sx={{ mb: 2 }}
          />

          {/* نمودار مشترک CPU و RAM (هر دو درصد) با محور ثابت ۰ تا ۱۰۰٪ و خط هشدار ۸۰٪.
              دیسک نمودار ندارد؛ روند و تخمین پر شدنش در کارت خلاصه‌ی دیسک نمایش داده می‌شود. */}
          <Typography variant="caption" color="text.secondary" gutterBottom display="block">
            {timeTab === "live" ? "پردازنده و حافظه · نمونه‌های ۵ ثانیه‌ای" :
              `روند مصرف پردازنده و حافظه · میانگین ${timeTab === "24h" ? "ساعتی" : "روزانه"}`}
            <ReportHelp text="خط قرمز مرز ۸۰٪ است. یک جهش کوتاه لزوماً مشکل نیست."/>
          </Typography>
          <UsageLineChart
            key={timeTab}
            axisLabels={narrow ? 3 : 7}
            emptyMessage={timeTab === "live" ? (offline ? "دادهٔ زنده در دسترس نیست" : "در انتظار اولین نمونه") : "هنوز سابقه‌ای برای این بازه ثبت نشده است"}
            series={[
              { name: "پردازنده (CPU)", color: "#2563eb", data: chartFor("cpu_percent") || [] },
              { name: "حافظه (RAM)", color: "#009f87", data: chartFor("ram_percent") || [] },
            ]}
            yMax={100}
            unit="٪"
            threshold={{ value: 80, label: "۸۰٪" }}
          />
          {peaks && <Typography variant="caption" color="text.secondary" display="block">
            اوج نمونه‌های ۷ روز اخیر <ReportHelp text="بالاترین میانگین ثبت‌شده، نه اوج لحظه‌ای."/> · پردازنده {fa(peaks.cpu.cpu_percent)}٪ ({formatDateTimeFa(peaks.cpu.recorded_at)}) · حافظه {fa(peaks.ram.ram_percent)}٪ ({formatDateTimeFa(peaks.ram.recorded_at)})<br/>
            {diskTrend(rawData)} <ReportHelp text="تخمین بر اساس تغییر فضای مصرف‌شده در روزهای اخیر."/>
          </Typography>}
      </>
      {latest && <TechnicalReport live={live} />}
    </Card>
  );
}
