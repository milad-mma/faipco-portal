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
     // The print area is 186 × 273 mm after the two 12 mm margins.
     const available = 272 * 96 / 25.4;
     container.style.setProperty("--career-scale", Math.min(1, available / doc.offsetHeight));
   }
   const observer = new ResizeObserver(fit);
   observer.observe(doc);
   fit();
   window.addEventListener("beforeprint", fit);
   return () => { observer.disconnect(); window.removeEventListener("beforeprint", fit); };
 }, [item]);
 return <Box className="career-print-page" dir="rtl" sx={{p:2,backgroundColor:"#eee",minHeight:"100vh"}}>
  <Stack className="print-toolbar" direction="row" spacing={1} useFlexGap mb={2} alignItems="center"><Button variant="contained" disabled={!item} onClick={()=>window.print()}>چاپ / ذخیره PDF</Button><Button onClick={()=>window.close()}>بستن</Button><Typography variant="caption">پیش‌نمایش چاپ A4 پرسشنامه استخدامی؛ انتخاب چاپگر یا ذخیره PDF</Typography></Stack>
  {error?<Alert severity="error">{error}</Alert>:!item?<CircularProgress/>:<div ref={sheet} className="career-print-sheet"><CareerPrintDocument record={item}/></div>}
 </Box>;
}
