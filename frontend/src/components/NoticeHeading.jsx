import { Box, Stack, Typography, Chip, Divider } from "@mui/material";
import CampaignOutlined from "@mui/icons-material/CampaignOutlined";
import AccessTimeOutlined from "@mui/icons-material/AccessTimeOutlined";

export default function NoticeHeading({ notice }) {
  const priority = { urgent: ["فوری", "error"], high: ["اولویت بالا", "warning"], normal: ["عادی", "primary"], low: ["اولویت کم", "default"] }[notice.priority] || ["عادی", "primary"];
  return <>
    <Stack direction="row" alignItems="center" spacing={1.2}>
      <Box sx={{ width:42,height:42,display:"grid",placeItems:"center",bgcolor:"action.selected",color:"primary.main",borderRadius:"50%",flexShrink:0 }}>
        <CampaignOutlined />
      </Box>
      <Box sx={{flex:1,minWidth:0}}>
        <Typography fontWeight={700} variant="body2" sx={{overflowWrap:"anywhere"}}>{notice.sender_department_name || notice.sender_name}</Typography>
        <Stack direction="row" alignItems="center" spacing={0.5} color="text.secondary">
          <AccessTimeOutlined sx={{fontSize:14}}/>
          <Typography variant="caption">{new Date(notice.publish_at || notice.created_at).toLocaleString("fa-IR",{year:"numeric",month:"long",day:"numeric",hour:"2-digit",minute:"2-digit"})}</Typography>
        </Stack>
      </Box>
      <Chip size="small" variant="outlined" color={priority[1]} label={priority[0]} sx={{fontWeight:700,fontSize:11}}/>
    </Stack>
    <Divider sx={{my:2}}/>
    <Typography component="h1" variant="h5" fontWeight={800} sx={{overflowWrap:"anywhere",lineHeight:1.75,mb:1.5}}>{notice.title}</Typography>
  </>;
}
