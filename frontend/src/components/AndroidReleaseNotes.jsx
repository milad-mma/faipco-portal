import { Box, Stack, TextField, Typography } from "@mui/material";
import CheckRoundedIcon from "@mui/icons-material/CheckRounded";
import { releaseLines } from "../utils/androidRelease";

export default function AndroidReleaseNotes({ notes }) {
  const lines = releaseLines(notes);
  if (!lines.length) return null;
  return (
    <Box component="section" dir="rtl" aria-label="تغییرات این نسخه"
      sx={{ bgcolor: "action.hover", borderRadius: 2, p: 2, minWidth: 0 }}>
      <Typography component="h3" variant="subtitle1" fontWeight={800} mb={1}>
        تغییرات این نسخه
      </Typography>
      <Box component="ul" tabIndex={0} aria-label="فهرست تغییرات"
        sx={{ m: 0, p: 0, listStyle: "none", maxHeight: "min(32dvh, 240px)", overflowY: "auto", maxWidth: "100%" }}>
        {lines.map((line, i) => (
          <Box component="li" key={i} sx={{ display: "flex", gap: 1, py: 0.4 }}>
            <CheckRoundedIcon color="secondary" fontSize="small" sx={{ mt: 0.25 }} />
            <Typography variant="body2" dir="auto" sx={{ minWidth: 0, overflowWrap: "anywhere" }}>{line}</Typography>
          </Box>
        ))}
      </Box>
    </Box>
  );
}

export function ReleaseNotesField({ value, onChange }) {
  return (
    <Stack spacing={1}>
      <TextField
        size="small" fullWidth multiline minRows={3} maxRows={8}
        label="تغییرات این نسخه (اختیاری)"
        value={value}
        onChange={e => onChange(e.target.value)}
        inputProps={{ maxLength: 2000, dir: "rtl", enterKeyHint: "enter" }}
        helperText="هر تغییر را در یک خط بنویسید. با Enter به خط بعد بروید. حداکثر ۲۰۰۰ کاراکتر."
      />
      {value.trim() && <>
        <Typography variant="caption" color="text.secondary">پیش‌نمایش برای کاربران</Typography>
        <AndroidReleaseNotes notes={value} />
      </>}
    </Stack>
  );
}
