/**
 * گفتگوی یک پیام «انتقادات و پیشنهادات» — مشترک بین بازبین (گزارش) و فرستنده (پیام‌های من).
 *
 * ناشناس بودن در Backend اعمال می‌شود: برای بازبین، author_name پاسخ‌های فرستنده null می‌آید و اینجا
 * «فرستنده» نمایش داده می‌شود؛ پاسخ بازبین همیشه با نام خودش. هیچ «خوانده شد»ی به بازبین نشان داده نمی‌شود.
 *
 * ورودی: replies (فهرست پاسخ‌ها)، canReply، onSend(body) → Promise، closed (گفتگو بسته است)،
 * senderNote (تذکر ناشناس بودن برای فرستنده)، emptyText، hideSenderName (فرستنده درخواست ناشناس داشته: نام پاسخ‌های او
 * — که فقط Admin می‌گیرد — پشت «ناشناس» و با کلیک).
 */
import { useEffect, useRef, useState } from "react";
import { Alert, Box, Button, CircularProgress, Stack, MenuItem, TextField, Typography } from "@mui/material";
import SendOutlinedIcon from "@mui/icons-material/SendOutlined";
import AnonymousName from "./AnonymousName";

export const FEEDBACK_STATUS_LABELS = {
  new: "جدید",
  in_review: "در دست بررسی",
  answered: "پاسخ داده شد",
  closed: "بسته",
};
export const FEEDBACK_STATUS_COLORS = { new: "warning", in_review: "info", answered: "success", closed: "default" };

export default function FeedbackThread({ allowTemplates = false, focusReply, replies, canReply, onSend, closed, senderNote, emptyText, hideSenderName = false }) {
  const target = useRef(null);
  useEffect(() => {
    if (!focusReply) return;
    // Allow the dialog/collapse transition to finish before positioning the reply.
    const timer = setTimeout(() => target.current?.scrollIntoView({ block: "center" }), 300);
    return () => clearTimeout(timer);
  }, [focusReply]);
  const [body, setBody] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState("");

  async function handleSend() {
    const text = body.trim();
    if (!text) return;
    setError("");
    setIsSending(true);
    try {
      await onSend(text);
      setBody("");
    } catch (err) {
      setError(err.response?.data?.detail || "ارسال پاسخ با خطا مواجه شد.");
    } finally {
      setIsSending(false);
    }
  }

  return (
    <Stack spacing={1.5}>
      {replies.length === 0 ? (
        <Typography variant="body2" color="text.secondary" textAlign="center" sx={{ py: 1 }}>
          {emptyText || "هنوز پاسخی ثبت نشده است."}
        </Typography>
      ) : (
        <Stack spacing={1}>
          {replies.map((r) => (
            <Box
              key={r.id}
              ref={focusReply === r.id ? target : null}
              sx={{
                ...(focusReply === r.id && { outline: "2px solid", outlineColor: "primary.main", outlineOffset: 2 }),
                alignSelf: r.is_mine ? "flex-start" : "flex-end",
                maxWidth: "88%",
                px: 1.5,
                py: 1,
                borderRadius: r.is_mine ? "16px 4px 16px 16px" : "4px 16px 16px 16px",
                overflowWrap: "anywhere",
                bgcolor: r.is_mine ? "primary.main" : "action.hover",
                color: r.is_mine ? "primary.contrastText" : "text.primary",
              }}
            >
              {focusReply === r.id && (
                <Typography variant="caption" fontWeight={700}>پاسخ مربوط به اعلان</Typography>
              )}
              <Stack direction="row" justifyContent="space-between" spacing={1.5} sx={{ mb: 0.25 }}>
                <Typography variant="caption" fontWeight={700}>
                  {r.is_mine ? (
                    "شما"
                  ) : r.is_from_sender && hideSenderName && r.author_name ? (
                    // فرستنده‌ی ناشناس: نام (که فقط Admin دارد) با کلیک آشکار می‌شود
                    <AnonymousName name={r.author_name} />
                  ) : (
                    r.author_name || (r.is_from_sender ? "فرستنده" : "بازبین")
                  )}
                </Typography>
                <Typography variant="caption" sx={{ opacity: 0.75, whiteSpace: "nowrap" }}>
                  {new Date(r.created_at).toLocaleString("fa-IR")}
                </Typography>
              </Stack>
              <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
                {r.body}
              </Typography>
            </Box>
          ))}
        </Stack>
      )}

      {closed && (
        <Alert severity="info" icon={false}>
          این گفتگو بسته شده است.
        </Alert>
      )}

      {canReply && !closed && (
        <Stack spacing={1}>
          {senderNote && (
            <Typography variant="caption" color="text.secondary">
              {senderNote}
            </Typography>
          )}
          {allowTemplates && (
            <TextField select size="small" label="پاسخ آماده" value="" disabled={isSending}
              onChange={e => setBody(prev => [prev, e.target.value].filter(Boolean).join("\n"))}>
              {[
                "از اینکه دیدگاهتان را با ما در میان گذاشتید سپاسگزاریم.",
                "پیام شما در دست بررسی است. نتیجه را همین‌جا اعلام می‌کنیم.",
                "لطفاً برای بررسی دقیق‌تر، جزئیات بیشتری بنویسید.",
              ].map(text => <MenuItem key={text} value={text} disabled={body.length + text.length + 1 > 5000}
                sx={{ whiteSpace: "normal" }}>{text}</MenuItem>)}
            </TextField>
          )}
          <TextField
            multiline
            minRows={2}
            maxRows={6}
            size="small"
            placeholder="پاسخ خود را بنویسید..."
            value={body}
            onChange={(e) => setBody(e.target.value)}
            disabled={isSending}
            inputProps={{ maxLength: 5000 }}
            fullWidth
          />
          {error && <Alert severity="error">{error}</Alert>}
          <Box sx={{ display: "flex", justifyContent: "flex-end" }}>
            <Button
              variant="contained"
              size="small"
              onClick={handleSend}
              disabled={isSending || !body.trim()}
              startIcon={isSending ? <CircularProgress size={14} color="inherit" /> : <SendOutlinedIcon />}
            >
              ارسال پاسخ
            </Button>
          </Box>
        </Stack>
      )}
    </Stack>
  );
}
