import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Alert, Box, Button, CircularProgress, Stack, Typography } from "@mui/material";
import { apiClient } from "../api/client";
import CareerPrintDocument from "./CareerPrintDocument";

export default function CareerPrintPage() {
 const {id} = useParams(); const [item,setItem] = useState(null); const [error,setError] = useState("");
 useEffect(()=>{apiClient.get(`/careers/applications/${id}`).then(r=>setItem(r.data)).catch(()=>setError("دریافت پرونده امکان‌پذیر نبود."));},[id]);
 const sheet = useRef(null);
 useEffect(() => {
   if (!item) return;
   const container = sheet.current;
   const doc = container.firstElementChild;
   function fit() {
     const style = getComputedStyle(container);
     const height = container.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom) - 1;
     if (height <= 0) return;
     doc.style.minHeight = "0";
     const width = container.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
     function applyScale(scale) {
       doc.style.width = (width / scale) + "px";
       doc.style.transform = "scale(" + scale + ")";
     }
     applyScale(1);
     let scale = 1;
     if (doc.getBoundingClientRect().height > height) {
       // At each size let the grid reflow across the entire printable width.
       let low = Math.min(1, height / doc.getBoundingClientRect().height), high = 1;
       for (let n = 0; n < 12; n++) {
         const mid = (low + high) / 2;
         applyScale(mid);
         if (doc.getBoundingClientRect().height <= height) low = mid;
         else high = mid;
       }
       scale = low;
     }
     applyScale(scale);
     doc.style.minHeight = (height / scale) + "px";
   }
   const observer = new ResizeObserver(fit);
   observer.observe(container);
   let mounted = true;
   document.fonts.ready.then(() => { if (mounted) fit(); });
   fit();
   window.addEventListener("beforeprint", fit);
   return () => { mounted = false; observer.disconnect(); window.removeEventListener("beforeprint", fit); };
 }, [item]);
 return <Box className="career-print-page" dir="rtl" sx={{p:2,backgroundColor:"#eee",minHeight:"100vh"}}>
  <Stack className="print-toolbar" direction="row" spacing={1} useFlexGap mb={2} alignItems="center"><Button variant="contained" disabled={!item} onClick={()=>window.print()}>چاپ / ذخیره PDF</Button><Button onClick={()=>window.close()}>بستن</Button><Typography variant="caption">پیش‌نمایش چاپ A4 پرسشنامه استخدامی؛ انتخاب چاپگر یا ذخیره PDF</Typography></Stack>
  {error?<Alert severity="error">{error}</Alert>:!item?<CircularProgress/>:<div ref={sheet} className="career-print-sheet"><CareerPrintDocument record={item}/></div>}
 </Box>;
}
