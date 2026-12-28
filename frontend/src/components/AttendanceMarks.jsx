import {useEffect,useRef,useState} from "react";
import {Alert,Box,Button,CircularProgress,Dialog,DialogActions,DialogContent,DialogTitle,Paper,Stack,TextField,Typography,TablePagination} from "@mui/material";
import {listAttendanceMarks,changeAttendanceMark} from "../api/leaveRequests";

const dateLabel=d=>String(d).replace(/(....)(..)(..)/,"$1/$2/$3");
const time=t=>String(t).padStart(4,"0").replace(/(..)(..)/,"$1:$2");
const labels={supervisor:"در انتظار سرپرست",hr:"در انتظار منابع انسانی",execution:"نیازمند اقدام منابع انسانی",rejected:"ابطال رد شد",approved:"ابطال شد",edited:"ویرایش مدیریتی"};
const title=r=>[r.title,dateLabel(r.day),r.end!==r.day && dateLabel(r.end),r.time!=null && "تردد "+time(r.time),!!r.duration && "مدت "+time(r.duration)].filter(Boolean).join(" · ");

export default function AttendanceMarks({period}){
  const month=Number(period.year)*100+Number(period.month);
  const [data,setData]=useState(null), [error,setError]=useState(""), [success,setSuccess]=useState("");
  const [row,setRow]=useState(null), [note,setNote]=useState(""), [busy,setBusy]=useState(false);
  const [page,setPage]=useState(0);
  const [revision,setRevision]=useState(0);
  const serial=useRef(0);
  useEffect(()=>{
    const seq=++serial.current;
    setError("");setData(null);setPage(0);
    listAttendanceMarks(month).then(d=>{if(seq===serial.current)setData(d);})
      .catch(e=>{if(seq===serial.current)setError(e.response?.data?.detail||"دریافت سوابق ممکن نشد.");});
    return ()=>{serial.current++;};
  },[month,revision]);
  async function save(){
    if(!row||busy||!note.trim())return;
    setBusy(true);setError("");setSuccess("");
    try{
      const payload={proof:row.proof,month,note:note.trim()};
      await changeAttendanceMark(payload);
      setRow(null);setSuccess("درخواست ابطال به سرپرست ارسال شد.");
      setRevision(v=>v+1);
    }catch(e){const msg=e.response?.data?.detail;setError(typeof msg==="string"?msg:"ثبت تغییر تأیید نشد. فهرست را تازه کنید.");}
    finally{setBusy(false);}
  }
  return <Stack spacing={1.5} mt={1}>
    {success&&<Alert severity="success">{success}</Alert>}
    {!row&&error&&<Alert severity="error">{error}</Alert>}
    {!data&&!error&&<CircularProgress size={22}/>}
    {data?.items.length===0&&<Typography>برای این ماه سابقه‌ای در این بخش وجود ندارد.</Typography>}
    {data?.items.slice(page*10,page*10+10).map((r,i)=><Box key={i} sx={{borderTop:1,borderColor:"divider",pt:1}}>
      <Typography fontWeight={600}>{title(r)}</Typography>
      {r.origin==="manual" && r.action && <Typography variant="body2">نیازمند اقدام منابع انسانی</Typography>}
      {r.events?.map((e,j)=><Typography variant="body2" key={j} sx={{overflowWrap:"anywhere"}}>{new Date(e.at).toLocaleString("fa-IR")} · {labels[e.stage]} · {e.note}</Typography>)}
      {r.action&&<Button size="small" onClick={()=>{setRow(r);setNote("");setError("");}}>{"درخواست ابطال"}</Button>}
    </Box>)}
    {data?.items.length>10&&<TablePagination component="div" count={data.items.length} rowsPerPage={10} rowsPerPageOptions={[]} page={page} onPageChange={(_,p)=>setPage(p)} labelDisplayedRows={({from,to,count})=>from+" تا "+to+" از "+count}/>}
    <Button disabled={busy} onClick={()=>setRevision(v=>v+1)}>تازه‌سازی</Button>
    {row&&<Dialog open fullWidth maxWidth="xs" onClose={()=>!busy&&setRow(null)}>
      <DialogTitle>{"درخواست ابطال"}</DialogTitle>
      <DialogContent><Stack spacing={2} mt={1}>
        <Typography>{title(row)}</Typography>
        <Alert severity="info">ابتدا سرپرست و سپس منابع انسانی درخواست شما را بررسی می‌کنند.</Alert>
        <TextField multiline required label={"دلیل ابطال"} value={note} inputProps={{maxLength:500}} onChange={e=>setNote(e.target.value)}/>
        {error&&<Alert severity="error">{error}</Alert>}
      </Stack></DialogContent>
      <DialogActions><Button disabled={busy} onClick={()=>setRow(null)}>انصراف</Button><Button variant="contained" disabled={busy||!note.trim()} onClick={save}>{busy?"در حال ثبت…":"ارسال به سرپرست"}</Button></DialogActions>
    </Dialog>}
  </Stack>;
}

