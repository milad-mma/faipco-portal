import { Box, Stack, Typography, Divider } from "@mui/material";
import CampaignOutlined from "@mui/icons-material/CampaignOutlined";
import AccessTimeOutlined from "@mui/icons-material/AccessTimeOutlined";

import NoticePriorityBadge from "./NoticePriorityBadge";

export default function NoticeHeading({ notice }) {
  return <>
    <Stack direction="row" alignItems="center" spacing={1.2}>
      <Box sx={{ width:42,height:42,display:"grid",placeItems:"center",bgcolor:"action.selected",color:"primary.main",borderRadius:"50%",flexShrink:0 }}>
        <CampaignOutlined />
      </Box>
      <Box sx={{flex:1,minWidth:0}}>
        <Typography fontWeight={700} variant="body2" sx={{ overflowWrap: "anywhere" }}>
          <bdi>{notice.sender_name || "—"}</bdi>
        </Typography>
        {notice.sender_department_name && (
          <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: "anywhere" }}>
            <bdi>{notice.sender_department_name}</bdi>
          </Typography>
        )}
        <Stack direction="row" alignItems="center" spacing={0.5} color="text.secondary">
          <AccessTimeOutlined sx={{fontSize:14}}/>
          <Typography variant="caption">{new Date(notice.publish_at || notice.created_at).toLocaleString("fa-IR",{year:"numeric",month:"long",day:"numeric",hour:"2-digit",minute:"2-digit"})}</Typography>
        </Stack>
      </Box>
      <NoticePriorityBadge priority={notice.priority} />
    </Stack>
    <Divider sx={{my:2}}/>
    <Typography component="h1" variant="h5" fontWeight={800} sx={{overflowWrap:"anywhere",lineHeight:1.75,mb:1.5}}>{notice.title}</Typography>
  </>;
}
