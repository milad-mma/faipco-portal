import { Alert, Link } from "@mui/material";
import { Link as RouterLink } from "react-router-dom";

export default function LeaveConflict({message}) {
  const text = typeof message === "string" ? message : "اطلاعات واردشده را بررسی کنید.";
  const anchor = "منوی گزارش تردد";
  const pos = text.lastIndexOf(anchor);
  const date = text.match(/([۰-۹0-9]{4})\/([۰-۹0-9]{2})\/[۰-۹0-9]{2}/);
  const num = part => Number(part.replace(/[۰-۹]/g, c => "۰۱۲۳۴۵۶۷۸۹".indexOf(c)));
  const url = date ? `/monthly-attendance?year=${num(date[1])}&month=${num(date[2])}` : "/monthly-attendance";
  return <Alert severity="error">{pos < 0 ? text : <>
    {text.slice(0,pos)}<Link component={RouterLink} to={url} underline="always" color="inherit"
      sx={{fontWeight:700}}>{anchor}</Link>{text.slice(pos+anchor.length)}
  </>}</Alert>;
}
