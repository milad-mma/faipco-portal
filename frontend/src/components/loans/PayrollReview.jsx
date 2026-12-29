import { useEffect, useRef, useState } from "react";
import { Alert, Button, Card, CardContent, Dialog, DialogTitle, DialogContent, DialogActions,
  LinearProgress, MenuItem, Pagination, Stack, TextField, Typography } from "@mui/material";
import { payrollReview, reviewReceipt } from "../../api/loans";

const amounts = rows => rows.map(([a,b],i) =>
  <Typography key={i} variant="body2">قسط {a.toLocaleString("fa-IR")} ریال · مانده {b.toLocaleString("fa-IR")} ریال</Typography>);
const errorText = e => typeof e.response?.data?.detail === "string" ? e.response.data.detail : "عملیات انجام نشد. دوباره تلاش کنید.";

export default function PayrollReview({site}) {
  const [params, setParams] = useState({code:"", month:"", state:"", page:1});
  const [result,setResult]=useState(null);
  const [labels,setLabels]=useState({});
  const [error,setError]=useState("");
  const [version,reload]=useState(0);
  const [item,select]=useState(null);
  const [preview,setPreview]=useState(null);
  const [file,setFile]=useState(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const active=useRef(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  useEffect(()=>{
    const controller=new AbortController();
    setResult(null); setError("");
    const timer=setTimeout(async()=>{
      try {
        const data=await payrollReview(site,params,controller.signal);
        if (!controller.signal.aborted) {setResult(data);setLabels(data.labels);}
      } catch(e) {if (!controller.signal.aborted) setError(errorText(e));}
    },300);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[site,params,version]);
  function filter(key) {return e=>setParams({...params,page:1,[key]:e.target.value});}
  async function run(action) {
    if (busy) return;
    const c=new AbortController();
    active.current=c;setBusy(true);setError("");setMessage("");
    try {
      if(action==="export"){
        const blob=await payrollReview(site,{...params,export:true},c.signal);
        if(c.signal.aborted)return;
        const a=document.createElement("a");
        a.href=URL.createObjectURL(blob);a.download="loan-review.xlsx";a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),1000);
      } else {
        const data=await reviewReceipt(site,item.id,action==="apply"?preview.token:null,file,c.signal);
        if(c.signal.aborted)return;
        if(action==="apply"){
          select(null);setMessage("پرداخت ثبت شد. فیش جدیدی ارسال نشد.");reload(v=>v+1);
        } else setPreview(data);
      }
    } catch(e){if(!c.signal.aborted){setPreview(null);setError(errorText(e));}}
    finally {if(!c.signal.aborted)setBusy(false);}
  }
  return <Stack spacing={2} dir="rtl">
    <Typography variant="body2">تطبیق اقساط بر اساس دوره، مبلغ و مانده انجام می‌شود. برای فیش‌های قبلی ابتدا پیش‌نمایش بگیرید.</Typography>
    <Stack direction={{xs:"column",md:"row"}} gap={1}>
      <TextField size="small" label="کد پرسنلی" value={params.code} onChange={filter("code")}/>
      <TextField size="small" label="دوره مانند ۱۴۰۵/۰۸" value={params.month} onChange={filter("month")}/>
      <TextField select size="small" sx={{minWidth:190}} label="نتیجه" value={params.state} onChange={filter("state")}>
        <MenuItem value="">همه</MenuItem>
        {Object.entries(labels).filter(([k])=>!["ready","deleted","empty"].includes(k)).map(([k,v])=><MenuItem key={k} value={k}>{v}</MenuItem>)}
      </TextField>
      <Button disabled={busy||!result?.total} onClick={()=>run("export")}>خروجی اکسل</Button>
    </Stack>
    {!!message&&<Alert severity="success">{message}</Alert>}
    {!item&&error&&<Alert severity="error" action={<Button onClick={()=>reload(v=>v+1)}>تلاش دوباره</Button>}>{error}</Alert>}
    {(!result&&!error||busy)&&<LinearProgress/>}
    {result?.total===0&&<Alert severity="info">موردی پیدا نشد.</Alert>}
    {result?.items.map(r=><Card key={r.id} variant="outlined"><CardContent>
      <Stack direction={{xs:"column",md:"row"}} justifyContent="space-between" gap={1}>
        <Stack spacing={0.5}>
          <Typography fontWeight="bold">{r.code} · {r.month||"دوره نامشخص"} · اطلاعیه {r.notice}</Typography>
          {amounts(r.rows)}
          <Typography color="text.secondary">{r.label}{r.deleted?" · اطلاعیه حذف شده":""}</Typography>
        </Stack>
        {!r.deleted&&<Button disabled={busy} onClick={()=>{select(r);setPreview(null);setFile(null);setError("");}}>بررسی فیش</Button>}
      </Stack>
    </CardContent></Card>)}
    {result?.total>25&&<Pagination count={Math.ceil(result.total/25)} page={params.page} onChange={(_,page)=>setParams({...params,page})}/>}
    <Dialog open={!!item} fullWidth onClose={()=>{if(!busy)select(null);}}>
      <DialogTitle>بررسی قسط · {item?.code} · اطلاعیه {item?.notice}</DialogTitle>
      <DialogContent><Stack spacing={2}>
        {error&&<Alert severity="error">{error}</Alert>}
        {busy&&<LinearProgress/>}
        {item?.state==="old"&&<Button component="label" disabled={busy}>{file?.name||"فایل اصلی اکسل در صورت ناقص بودن اطلاعات قبلی"}
          <input hidden type="file" accept=".xlsx,.xlsm" onChange={e=>{setFile(e.target.files[0]);setPreview(null);}}/></Button>}
        {preview&&<>
          <Alert severity={preview.token?"info":"warning"}>{preview.month} · {preview.label}</Alert>
          {amounts(preview.rows)}
          {preview.pairs.map(([loan,id,n])=><Typography key={id}>وام شماره {loan} · قسط شماره {n}</Typography>)}
          {preview.token&&<Typography>پس از تأیید، پرداخت‌های بالا در سوابق مالی ثبت می‌شوند. در صورت تسویه، اعلان عادی وام در صف قرار می‌گیرد.</Typography>}
        </>}
      </Stack></DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={()=>{select(null);setError("");}}>بستن</Button>
        <Button disabled={busy} onClick={()=>run("preview")}>پیش‌نمایش</Button>
        {preview?.token&&<Button disabled={busy} variant="contained" onClick={()=>run("apply")}>تأیید و ثبت پرداخت</Button>}
      </DialogActions>
    </Dialog>
  </Stack>;
}
