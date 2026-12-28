import {useEffect,useRef,useState} from "react";
import {Alert,Box,Button,CircularProgress,Dialog,DialogActions,DialogContent,DialogTitle,MenuItem,Paper,Stack,TextField,Typography,TablePagination} from "@mui/material";
import {listAttendanceMarks,changeAttendanceMark} from "../api/leaveRequests";
import {gregorianToJalali} from "../utils/jalaliDate";
import JalaliMonthYearFilter from "./JalaliMonthYearFilter";

const dateLabel=d=>String(d).replace(/(....)(..)(..)/,"$1/$2/$3");
const time=t=>String(t).padStart(4,"0").replace(/(..)(..)/,"$1:$2");
const digits=s=>s.replace(/[۰-۹]/g,c=>"۰۱۲۳۴۵۶۷۸۹".indexOf(c)).replace(/[٠-٩]/g,c=>"٠١٢٣٤٥٦٧٨٩".indexOf(c));
const labels={supervisor:"در انتظار سرپرست",hr:"در انتظار منابع انسانی",execution:"تأیید شد، در انتظار اصلاح در کاراوب",rejected:"ابطال رد شد",approved:"ابطال شد",edited:"ویرایش مدیریتی"};
const title=r=>[r.title,dateLabel(r.day),r.end!==r.day && dateLabel(r.end),r.time!=null && "تردد "+time(r.time),!!r.duration && "مدت "+time(r.duration)].filter(Boolean).join(" · ");

export default function AttendanceMarks({site,period}){
  const [open,setOpen]=useState(false);
  const [id,setId]=useState("");
  const [code,setCode]=useState("");
  const [filter,setFilter]=useState(()=>{const {jy,jm}=gregorianToJalali(new Date());return {year:jy,month:jm};});
  const {year,month}=period||filter;
  return <Paper variant="outlined" sx={{p:1.5,mb:2,borderRadius:3}}>
    <Button aria-expanded={open} onClick={()=>setOpen(!open)}>{site?"مدیریت کارت دستگاه":"درخواست ابطال ثبت دستگاه یا منابع انسانی و پیگیری"}</Button>
    {open && site && <Stack spacing={1} direction={{xs:"column",md:"row"}} sx={{my:1}}>
      <TextField size="small" label="کد پرسنلی" value={id} onChange={e=>{setId(digits(e.target.value));setCode("");}} inputProps={{inputMode:"numeric"}}/>
      <JalaliMonthYearFilter year={year} month={month} onChange={setFilter}/>
      <Button disabled={!/^\d+$/.test(id)} onClick={()=>setCode(id)}>نمایش</Button>
    </Stack>}
    {open && (!site || code) && <Marks key={[site,year,month,code].join("-")} site={site} code={code} month={Number(year)*100+Number(month)}/>}
  </Paper>;
}

function Marks({site,code,month}){
  const [data,setData]=useState(null), [error,setError]=useState(""), [success,setSuccess]=useState("");
  const [row,setRow]=useState(null), [note,setNote]=useState(""), [busy,setBusy]=useState(false);
  const [card,setCard]=useState(""), [duration,setDuration]=useState(""), [page,setPage]=useState(0);
  const [revision,setRevision]=useState(0);
  const serial=useRef(0);
  useEffect(()=>{
    const seq=++serial.current;
    setError("");setData(null);setPage(0);
    listAttendanceMarks(month,site,code).then(d=>{if(seq===serial.current)setData(d);})
      .catch(e=>{if(seq===serial.current)setError(e.response?.data?.detail||"دریافت سوابق ممکن نشد.");});
    return ()=>{serial.current++;};
  },[month,site,code,revision]);
  async function save(){
    if(!row||busy||!note.trim())return;
    setBusy(true);setError("");setSuccess("");
    try{
      const payload={proof:row.proof,month,note:note.trim()};
      if(site)Object.assign(payload,{card,duration:Number(duration.replace(":",""))});
      await changeAttendanceMark(payload,site,code);
      setRow(null);setSuccess(site?"کارت دستگاه ویرایش شد.":"درخواست ابطال به سرپرست ارسال شد.");
      setRevision(v=>v+1);
    }catch(e){const msg=e.response?.data?.detail;setError(typeof msg==="string"?msg:"ثبت تغییر تأیید نشد. فهرست را تازه کنید.");}
    finally{setBusy(false);}
  }
  return <Stack spacing={1.5} mt={1}>
    <Typography variant="body2">{site?"فقط نوع و مدت کارت قابل ویرایش است. ساعت واقعی تردد ثابت می‌ماند.":"درخواست‌های ثبت‌شده در پرتال را از بخش درخواست‌های من ابطال کنید. اصلاح ثبت دستی فقط در کاراوب انجام می‌شود."}</Typography>
    {success&&<Alert severity="success">{success}</Alert>}
    {!row&&error&&<Alert severity="error">{error}</Alert>}
    {!data&&!error&&<CircularProgress size={22}/>}
    {data?.items.length===0&&<Typography>برای این ماه سابقه‌ای در این بخش وجود ندارد.</Typography>}
    {data?.items.slice(page*10,page*10+10).map((r,i)=><Box key={i} sx={{borderTop:1,borderColor:"divider",pt:1}}>
      <Typography fontWeight={600}>{title(r)}</Typography>
      <Typography variant="body2">{r.origin==="device"?"کارت دستگاه":"نیازمند اقدام منابع انسانی در کاراوب"}</Typography>
      {r.events?.map((e,j)=><Typography variant="body2" key={j} sx={{overflowWrap:"anywhere"}}>{new Date(e.at).toLocaleString("fa-IR")} · {labels[e.stage]} · {e.note}</Typography>)}
      {r.action&&<Button size="small" onClick={()=>{setRow(r);setCard(r.card);setDuration(time(r.duration));setNote("");setError("");}}>{site?"ویرایش کارت":"درخواست ابطال"}</Button>}
    </Box>)}
    {data?.items.length>10&&<TablePagination component="div" count={data.items.length} rowsPerPage={10} rowsPerPageOptions={[]} page={page} onPageChange={(_,p)=>setPage(p)} labelDisplayedRows={({from,to,count})=>from+" تا "+to+" از "+count}/>}
    <Button disabled={busy} onClick={()=>setRevision(v=>v+1)}>تازه‌سازی</Button>
    {row&&<Dialog open fullWidth maxWidth="xs" onClose={()=>!busy&&setRow(null)}>
      <DialogTitle>{site?"ویرایش کارت دستگاه":"درخواست ابطال"}</DialogTitle>
      <DialogContent><Stack spacing={2} mt={1}>
        <Typography>{title(row)}</Typography>
        {site?<><TextField select label="کارت" value={card} onChange={e=>setCard(e.target.value)}>
          {data.options.map(o=><MenuItem key={o.card} value={o.card}>{o.title}</MenuItem>)}
        </TextField><TextField label="مدت (ساعت و دقیقه)" value={duration} onChange={e=>setDuration(digits(e.target.value))} helperText="مثلاً ۰۰:۳۰ برای نیم ساعت. ۰۰:۰۰ یعنی محاسبه طبق تردد." /></>:<Alert severity="info">ابتدا سرپرست و سپس منابع انسانی بررسی می‌کنند. {row.origin==="device"?"فقط علامت و مدت وابسته حذف می‌شود. اصل تردد باقی می‌ماند.":"پس از تأیید، اصلاح را منابع انسانی در کاراوب انجام می‌دهد."}</Alert>}
        <TextField multiline required label={site?"دلیل ویرایش":"دلیل ابطال"} value={note} inputProps={{maxLength:500}} onChange={e=>setNote(e.target.value)}/>
        {error&&<Alert severity="error">{error}</Alert>}
      </Stack></DialogContent>
      <DialogActions><Button disabled={busy} onClick={()=>setRow(null)}>انصراف</Button><Button variant="contained" disabled={busy||!note.trim()||(site&&!/^([01]\d|2[0-3]):[0-5]\d$/.test(duration))} onClick={save}>{busy?"در حال ثبت…":site?"ثبت تغییر":"ارسال به سرپرست"}</Button></DialogActions>
    </Dialog>}
  </Stack>;
}
