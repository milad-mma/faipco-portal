import { useEffect, useRef, useState } from "react";
import {
  Alert, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogTitle, DialogContent,
  DialogActions, LinearProgress, MenuItem, Pagination, Stack, TextField, Typography,
} from "@mui/material";
import { payrollReview, previewInstallments, confirmInstallments } from "../../api/loans";
import { errText, formatRial } from "./LoanShared";
import PillTabs from "../PillTabs";

const initial = { code: "", month: "", notices: "", state: "", page: 1, history: false };
const tabs = [{key:"due", label:"اقساط سررسیدشده"}, {key:"history", label:"سوابق پرداخت"}];
const num = n => Number(n).toLocaleString("fa-IR");
const sum = counts => Object.values(counts).reduce((a,b) => a+b, 0);

function Installment({row:r}) {
  const paid = r.state.startsWith("paid_");
  return <Card variant="outlined"><CardContent>
    <Stack direction={{xs:"column",sm:"row"}} gap={1} alignItems={{xs:"start",sm:"center"}} justifyContent="space-between">
      <Typography fontWeight="bold">{r.name} · {r.code}</Typography>
      <Chip size="small" variant="outlined" label={r.label} color={paid?"success":r.state==="ready"?"info":"warning"}/>
    </Stack>
    <Typography variant="body2" color="text.secondary" sx={{mt:1}}>
      <bdi>{r.month}</bdi> · وام {num(r.loan)} · قسط {num(r.seq)} از {num(r.count)}
      {r.notice ? ` · اطلاعیه ${num(r.notice)}` : ""}
    </Typography>
    <Box sx={{display:"grid",gridTemplateColumns:{xs:"1fr",md:"1fr 1fr"},gap:0.5,mt:1}}>
      <Typography variant="body2">مبلغ قسط {formatRial(r.amount)}</Typography>
      {!paid && <Typography variant="body2">کسر فیش {formatRial(r.deduction)}</Typography>}
      <Typography variant="body2">مانده طبق جدول {formatRial(r.expected)}</Typography>
      {!paid && <Typography variant="body2">مانده در فیش {formatRial(r.balance)}</Typography>}
    </Box>
  </CardContent></Card>;
}

export default function PayrollReview({site}) {
  const [params,setParams]=useState(initial);
  const [result,setResult]=useState(null);
  const [periods,setPeriods]=useState([]);
  const [options,setOptions]=useState([]);
  const [labels,setLabels]=useState({});
  const [files,setFiles]=useState({});
  const [error,setError]=useState("");
  const [version,reload]=useState(0);
  const [preview,setPreview]=useState(null);
  const [page,setPage]=useState(1);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const active=useRef(null);
  const ids=params.notices?params.notices.split(","):[];
  useEffect(()=>()=>active.current?.abort(),[]);
  useEffect(()=>{
    const controller=new AbortController();
    setResult(null); setError("");
    const timer=setTimeout(async()=>{
      try {
        const data=await payrollReview(site,params,controller.signal);
        if (!controller.signal.aborted) {
          setResult(data);setLabels(data.labels);setOptions(data.notices);setPeriods(data.periods);
        }
      } catch(e) {if (!controller.signal.aborted) setError(errText(e,"دریافت فهرست انجام نشد."));}
    },300);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[site,params,version]);

  function change(patch) {
    if (busy) return;
    setMessage("");setResult(null);
    const reset="month" in patch || "history" in patch || "code" in patch;
    if(reset){setFiles({});setOptions([]);}
    setParams({...params,page:1,...(reset?{notices:"",state:""}:{}),...patch});
  }
  async function run(action) {
    if(active.current)return;
    const c=new AbortController();
    active.current=c;setBusy(true);setError("");setMessage("");
    try {
      if(action==="export"){
        const blob=await payrollReview(site,{...params,export:true},c.signal);
        if(c.signal.aborted)return;
        const a=document.createElement("a");
        a.href=URL.createObjectURL(blob);a.download="loan-review.xlsx";a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),1000);
      } else if(action==="confirm") {
        const data=await confirmInstallments(site,preview,c.signal);
        if(c.signal.aborted)return;
        setPreview(null);setFiles({});setOptions([]);setResult(null);
        setMessage(`${num(data.paid)} قسط از ${num(data.receipts)} فیش ثبت شد. فیش جدیدی ارسال نشد.`);
        setParams({...params,page:1,notices:"",state:""});
      } else {
        const data=await previewInstallments(site,params,files,c.signal);
        if(!c.signal.aborted){setPreview(data);setPage(1);}
      }
    } catch(e) {
      if(!c.signal.aborted){
        setPreview(null);
        setError(errText(e,action==="confirm"?"نتیجه ثبت مشخص نیست. پیش از تلاش مجدد فهرست را تازه کنید.":"عملیات انجام نشد."));
      }
    } finally {if(!c.signal.aborted){active.current=null;setBusy(false);}}
  }

  const history=params.history;
  const ready=preview?.counts.ready||0;
  const canPreview=!history && !!result?.total && (ids.length>0 || params.month.trim()) && (!params.state||params.state==="ready");
  return <Stack spacing={2} dir="rtl">
    <PillTabs tabs={tabs} value={history?"history":"due"} onChange={v=>change({history:v==="history"})} sx={{mb:0}}/>
    {!history&&<Typography variant="body2">فقط اقساط پرداخت‌نشده تا ماه جاری نمایش داده می‌شوند. برای بررسی گروهی یک دوره یا چند اطلاعیه انتخاب کنید.</Typography>}
    <Stack direction={{xs:"column",md:"row"}} gap={1}>
      <TextField size="small" disabled={busy} label="کد پرسنلی" value={params.code} onChange={e=>change({code:e.target.value})}/>
      <TextField select size="small" disabled={busy} sx={{minWidth:150}} label="ماه سررسید" value={params.month} onChange={e=>change({month:e.target.value})}>
        <MenuItem value="">همه ماه‌ها</MenuItem>
        {[...new Set([...periods,params.month].filter(Boolean))].map(m=><MenuItem key={m} value={m}><bdi>{m}</bdi></MenuItem>)}
      </TextField>
      <TextField select size="small" disabled={busy} sx={{minWidth:180}} label="نتیجه" value={params.state} onChange={e=>change({state:e.target.value})}>
        <MenuItem value="">همه</MenuItem>
        {Object.entries(labels).map(([k,v])=><MenuItem key={k} value={k}>{v}</MenuItem>)}
      </TextField>
      <Button disabled={busy} onClick={()=>change({...initial,history})}>پاک کردن فیلترها</Button>
      <Button disabled={busy||!result?.total} onClick={()=>run("export")}>خروجی اکسل</Button>
    </Stack>
    {!history&&<>
      <TextField select label="اطلاعیه‌های حقوق" disabled={busy||!options.length} size="small" value={ids}
        SelectProps={{multiple:true,renderValue:values=>values.map(id=>`شماره ${num(id)}`).join("، ")}}
        onChange={e=>change({notices:e.target.value.join(","),state:""})}>
        {options.map(n=><MenuItem key={n.id} value={String(n.id)}>
          <Checkbox checked={ids.includes(String(n.id))}/>{n.title} · {num(n.id)} · {n.months.join("، ")}
        </MenuItem>)}
      </TextField>
      {options.some(n=>n.needs_file&&!ids.length)&&<Alert severity="info">برای تکمیل اطلاعات ناقص اکسل، اطلاعیه مربوط را انتخاب کنید و فایل اصلی آن را بارگذاری کنید.</Alert>}
      {options.filter(n=>n.needs_file&&ids.includes(String(n.id))).map(n=>
        <Stack key={n.id} direction="row" gap={1} alignItems="center">
          <Button variant="outlined" component="label" disabled={busy}>
            فایل اصلی اکسل اطلاعیه {num(n.id)}
            <input hidden type="file" accept=".xlsx,.xlsm" onChange={e=>setFiles({...files,[n.id]:e.target.files[0]})}/>
          </Button>
          <Typography variant="caption">{files[n.id]?.name||"فایل را یک بار برای همه افراد انتخاب کنید."}</Typography>
        </Stack>)}
      {result&&<Stack gap={1} direction="row" flexWrap="wrap">
        <Chip label={`سررسیدشده ${num(sum(result.counts))}`}/>
        <Chip color="success" variant="outlined" label={`منطبق ${num(result.counts.ready||0)}`}/>
        <Chip color="warning" variant="outlined" label={`نیازمند بررسی ${num(sum(result.counts)-(result.counts.ready||0))}`}/>
      </Stack>}
      <Button disabled={busy||!canPreview} variant="contained" onClick={()=>run("preview")}>پیش‌نمایش گروهی همه صفحات</Button>
    </>}
    {message&&<Alert severity="success">{message}</Alert>}
    {error&&<Alert severity="error" action={<Button onClick={()=>reload(v=>v+1)}>تازه‌سازی</Button>}>{error}</Alert>}
    {(!result&&!error||busy)&&<LinearProgress/>}
    {result?.total===0&&<Alert severity="info">{history?"پرداختی یافت نشد.":"قسط پرداخت‌نشده‌ای در این محدوده نیست."}</Alert>}
    {result?.items.map(r=><Installment key={r.id} row={r}/>)}
    {result?.total>25&&<Pagination count={Math.ceil(result.total/25)} page={params.page} onChange={(_,page)=>change({page})}/>}
    <Dialog open={!!preview} fullWidth maxWidth="md" onClose={()=>{if(!busy)setPreview(null);}}>
      <DialogTitle>تأیید گروهی اقساط</DialogTitle>
      <DialogContent dividers><Stack spacing={1.5}>
        {busy&&<LinearProgress/>}
        <Alert severity={ready?"info":"warning"}>
          {num(ready)} قسط منطبق از {num(preview?.items.length||0)} قسط در همه صفحات ثبت خواهد شد. موارد دارای مغایرت تغییری نمی‌کنند.
          فیش جدید صادر نمی‌شود. تسویه وام می‌تواند اعلان عادی وام ایجاد کند.
        </Alert>
        {preview?.items.slice((page-1)*15,page*15).map(r=><Installment key={r.id} row={r}/>)}
        {preview?.items.length>15&&<Pagination page={page} count={Math.ceil(preview.items.length/15)} onChange={(_,v)=>setPage(v)}/>}
      </Stack></DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={()=>setPreview(null)}>انصراف</Button>
        <Button disabled={busy||!preview?.proof||!ready} variant="contained" onClick={()=>run("confirm")}>تأیید و ثبت {num(ready)} قسط</Button>
      </DialogActions>
    </Dialog>
  </Stack>;
}
