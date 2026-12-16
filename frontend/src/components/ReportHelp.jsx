import { useState } from "react";
import { ClickAwayListener, IconButton, Tooltip } from "@mui/material";
import ErrorOutline from "@mui/icons-material/ErrorOutline";

export default function ReportHelp({ text }) {
  const [open, setOpen] = useState(false);
  if (!text) return null;
  return <ClickAwayListener onClickAway={() => setOpen(false)}>
    <Tooltip arrow placement="top" title={text} open={open} disableTouchListener
      onOpen={() => setOpen(true)} onClose={() => setOpen(false)}
      componentsProps={{ tooltip: { sx: { fontSize: 13, lineHeight: 1.8, maxWidth: 250, px: 1.5 } } }}>
      <IconButton size="small" aria-label={"راهنما، " + text}
        onClick={e => { e.stopPropagation(); setOpen(true); }}
        onBlur={() => setOpen(false)}
        sx={{ verticalAlign: "middle", color: "text.secondary", p: .5 }}>
        <ErrorOutline sx={{ fontSize: 16 }}/>
      </IconButton>
    </Tooltip>
  </ClickAwayListener>;
}
