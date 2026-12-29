import { useEffect, useRef, useState } from "react";
import {
  Alert, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogTitle, DialogContent,
  DialogActions, FormControlLabel, LinearProgress, MenuItem, Pagination, Stack, TextField, Typography,
} from "@mui/material";
import { payrollReview, previewInstallments, confirmInstallments } from "../../api/loans";
import { errText, formatRial } from "./LoanShared";
import PillTabs from "../PillTabs";

const initial = { code: "", month: "", notices: "", state: "", page: 1, history: false, include_new:true, replace:false };
const tabs = [{key:"due", label:"اقساط سررسیدشده"}, {key:"history", label:"سوابق پرداخت"}];
const num = n => Number(n).toLocaleString("fa-IR");
const sum = counts => Object.values(counts).reduce((a,b) => a+b, 0);

function Installment({row:r,onPick,pick,busy}) {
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
    {r.prior && r.prior!=="new" && <Alert severity="warning" sx={{mt:1}}>
      {r.prior==="manual_paid"?"پرداخت دستی مالی":r.prior==="manual_cancel"?"لغو دستی پرداخت":`پرداخت از فیش دیگر · اطلاعیه ${r.prior_notice??"—"}`}
      {" ← ثبت از فیش انتخابی"}
    </Alert>}
    {!paid && !!r.details?.length && <Box component="details" sx={{mt:1}}>
      <Typography component="summary" color="primary" sx={{cursor:"pointer"}}>جزئیات تطبیق</Typography>
      <Stack spacing={1} sx={{mt:1}}>
        {r.details.map(d=><Box key={d.row} sx={{p:1,border:1,borderRadius:2,borderColor:d.selected?"success.main":"divider"}}>
          <Typography variant="body2" fontWeight={600}>ردیف {num(d.row)} · {d.name||"وام بدون عنوان"}</Typography>
          <Typography variant="body2">کسر {formatRial(d.amount)} · مانده {formatRial(d.balance)}</Typography>
          <Typography variant="body2" color={d.selected?"success.main":"text.secondary"}>
            {d.used?"متصل به قسط دیگر":d.selected?"انتخاب‌شده برای این قسط":d.fits?"مبلغ و مانده منطبق":d.amount===r.amount?"مانده متفاوت":"مبلغ متفاوت"}
          </Typography>
        </Box>)}
      </Stack>
    </Box>}
    {onPick && (r.state==="ambiguous" || pick) && <TextField fullWidth select size="small" sx={{mt:2}}
      disabled={busy} label="ردیف فیش برای این قسط" value={pick||""} onChange={e=>onPick(r.id,e.target.value)}>
      <MenuItem value="">بدون انتخاب دستی</MenuItem>
      {r.details.filter(d=>d.fits&&!d.used).map(d=><MenuItem key={d.row} value={d.row}>
        ردیف {num(d.row)} · {d.name||"بدون عنوان"} · {formatRial(d.amount)}
      </MenuItem>)}
    </TextField>}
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
  const [approved,approve]=useState(false);
  const [picks,setPicks]=useState({});
  const [dirty,setDirty]=useState(false);
  function choose(id,n) {
    const next={...picks};
    if(n) next[id]=n; else delete next[id];
    setPicks(next);setDirty(true);approve(false);
  }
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
    if ("history" in patch) patch={...patch,replace:false,include_new:true};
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
        const data=await confirmInstallments(site,preview,c.signal,approved);
        if(c.signal.aborted)return;
        setPreview(null);setFiles({});setOptions([]);setResult(null);
        setMessage(`${num(data.paid)} قسط از ${num(data.receipts)} فیش ثبت شد. فیش جدیدی ارسال نشد.`);
        setParams({...params,page:1,notices:"",state:"",replace:false,include_new:true});
      } else {
        approve(false);
        if(action==="preview")setPicks({});
        const data=await previewInstallments(site,params,files,c.signal,action==="refresh"?picks:{});
        if(!c.signal.aborted){setPreview(data);setDirty(false);if(action!=="refresh")setPage(1);}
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
  const replacements=preview?.counts.replace||0;
  const canPreview=(params.include_new||params.replace)&&!history && !!result?.total && (ids.length>0 || params.month.trim()) && !params.state;
  return <Stack spacing={2} dir="rtl">
    <PillTabs tabs={tabs} value={history?"history":"due"} onChange={v=>change({history:v==="history"})} sx={{mb:0}}/>
    {!history&&<Typography variant="body2">برای بررسی گروهی، یک ماه یا چند اطلاعیه انتخاب کنید. با فعال کردن جایگزینی، پرداخت‌های قبلی همان دوره هم بررسی می‌شوند.</Typography>}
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
      <Stack>
        <FormControlLabel control={<Checkbox checked={params.include_new} disabled={busy}
          onChange={e=>change({include_new:e.target.checked,state:""})}/>} label="ثبت اقساط منطبق و پرداخت‌نشده"/>
        <FormControlLabel control={<Checkbox checked={params.replace} disabled={busy}
          onChange={e=>change({replace:e.target.checked,state:""})}/>} label="جایگزینی پرداخت‌ها و تصمیم‌های قبلی مالی با فیش منطبق"/>
      </Stack>
      {params.replace&&<Alert severity="warning">برای تغییر منبع پرداخت، اطلاعیه مقصد را انتخاب کنید. پرداخت قبلی دوباره از بدهی کم نمی‌شود. حذف فیش جایگزین، وضعیت قبلی را برمی‌گرداند مگر اینکه مالی بعداً تصمیم دیگری گرفته باشد.</Alert>}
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
        {params.replace&&<Chip color="warning" variant="outlined" label={`جایگزینی ${num(result.counts.replace||0)}`}/>}
        <Chip variant="outlined" label={`سایر موارد ${num(sum(result.counts)-(result.counts.ready||0)-(result.counts.replace||0))}`}/>
      </Stack>}
      {params.state&&<Alert severity="info">برای پیش‌نمایش همه اقساط محدوده، فیلتر نتیجه را روی «همه» بگذارید.</Alert>}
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
        <Alert severity={ready+replacements?"info":"warning"}>
          {num(ready)} ثبت جدید و {num(replacements)} جایگزینی از {num(preview?.items.length||0)} قسط در همه صفحات. موارد دارای مغایرت تغییری نمی‌کنند.
          فیش جدید صادر نمی‌شود. تسویه وام می‌تواند اعلان عادی وام ایجاد کند.
        </Alert>
        {preview?.counts.ambiguous>0&&<Alert severity="info">برای موارد مبهم، جزئیات را ببینید و ردیف منطبق را انتخاب کنید. هر ردیف فقط یک بار قابل انتخاب است.</Alert>}
        {preview?.items.slice((page-1)*15,page*15).map(r=><Installment key={r.id} row={r} onPick={choose} pick={picks[r.id]} busy={busy}/>)}
        {preview?.items.length>15&&<Pagination page={page} count={Math.ceil(preview.items.length/15)} onChange={(_,v)=>setPage(v)}/>}
        {replacements>0&&!dirty&&<FormControlLabel control={<Checkbox checked={approved} disabled={busy} onChange={e=>approve(e.target.checked)}/>}
          label={`جایگزینی ${num(replacements)} تصمیم یا پرداخت قبلی را تأیید می‌کنم`}/>}
      </Stack></DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={()=>setPreview(null)}>انصراف</Button>
        {dirty?<Button disabled={busy} variant="contained" onClick={()=>run("refresh")}>بررسی دوباره انتخاب‌ها</Button>:
        <Button disabled={busy||!preview?.proof||!(ready+replacements)||(replacements>0&&!approved)} variant="contained" onClick={()=>run("confirm")}>تأیید و ثبت {num(ready+replacements)} قسط</Button>}
      </DialogActions>
    </Dialog>
  </Stack>;
}
