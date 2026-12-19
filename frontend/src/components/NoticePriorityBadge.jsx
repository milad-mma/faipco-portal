import { Box } from "@mui/material";

// برچسب و رنگ نشان اولویت هر اطلاعیه
const PRIORITY_LABELS = {
  // کم = خاکستری خنثی، عادی = رنگ Secondary پروژه، بالا = قرمز کم‌رنگ، فوری = قرمز کامل
  // (بالا و فوری رنگ متفاوت دارند تا از هم قابل تشخیص باشند)
  low: { label: "کم", bg: "action.selected", color: "text.secondary" },
  normal: { label: "عادی", bg: "secondary.main", color: "secondary.contrastText" },
  high: { label: "بالا", bg: "error.light", color: "common.white" },
  urgent: { label: "فوری", bg: "error.main", color: "error.contrastText" },
};

// نشان گرد اولویت اطلاعیه؛ ورودی: priority (low/normal/high/urgent، پیش‌فرض normal)
export default function NoticePriorityBadge({ priority }) {
  const cfg = PRIORITY_LABELS[priority] || PRIORITY_LABELS.normal;
  return (
    <Box
      sx={{
        borderRadius: 999,
        bgcolor: cfg.bg,
        color: cfg.color,
        height: 28,
        minWidth: 44,
        px: 1,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        fontSize: 12,
        fontWeight: 800,
        flexShrink: 0,
      }}
    >
      {cfg.label}
    </Box>
  );
}
