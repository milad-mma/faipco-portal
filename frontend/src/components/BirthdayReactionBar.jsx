import { useState } from "react";
import { Box, Collapse, Stack, Typography } from "@mui/material";

import EmployeeAvatar from "./EmployeeAvatar";
import { setBirthdayReaction } from "../api/employees";

// پنج ایموجی ثابت تبریک؛ key همان مقداری است که به سرور فرستاده می‌شود و meaning بعد از انتخاب
// (و روی دسکتاپ به‌صورت title هنگام hover) نمایش داده می‌شود
const EMOJIS = [
  { key: "party", char: "🎉", meaning: "تبریک پرانرژی و ایجاد نشاط تیمی؛ مناسب برای همه" },
  { key: "cake", char: "🎂", meaning: "استانداردترین تبریک اداری؛ کاملاً رسمی، خنثی و ایمن برای همه رده‌ها" },
  { key: "white_heart", char: "🤍", meaning: "نماد احترام، پاکی و آرزوی سلامتی؛ گزینه‌ای محترمانه و بی‌طرف" },
  { key: "blue_heart", char: "💙", meaning: "نماد وفاداری سازمانی و روحیه تیمی؛ مناسب برای هم‌رده‌ها و اعضای تیم" },
  { key: "balloon", char: "🎈", meaning: "یک تبریک شاد و صمیمانه برای روز تولد همکار" },
];

// نگاشت key ایموجی به کاراکتر آن
const EMOJI_BY_KEY = Object.fromEntries(EMOJIS.map((e) => [e.key, e.char]));

// متن تعداد تبریک‌ها با فعل مطابق تعداد («۱ نفر تبریک گفت» / «۳ نفر تبریک گفتند»)؛
// هر دو محل نمایش این متن از همین تابع استفاده می‌کنند
function greetingLabel(total) {
  const verb = total === 1 ? "گفت" : "گفتند";
  return `${total.toLocaleString("fa-IR")} نفر تبریک ${verb}`;
}

export default function BirthdayReactionBar({ person, onChanged, expanded, onExpand }) {
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState(null); // key ایموجی تازه انتخاب‌شده برای نمایش معنی آن؛ null = چیزی نمایش داده نشود
  const [error, setError] = useState("");

  const counts = person.reaction_counts || {}; // تعداد هر ایموجی به تفکیک key
  const reactors = person.reactors || [];
  const total = reactors.length;

  // ثبت/تغییر/برداشتن ری‌اکشن؛ اگر سرور emoji خالی برگرداند (ری‌اکشن برداشته شد) معنی پنهان می‌شود
  async function handleClick(emojiKey) {
    if (person.is_self || busy) return;
    setError("");
    setBusy(true);
    onExpand();
    try {
      const result = await setBirthdayReaction(person.id, emojiKey);
      setHint(result.emoji ? emojiKey : null);
      onChanged();
    } catch (err) {
      setError(err.response?.data?.detail || "ثبت تبریک با خطا مواجه شد.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Box sx={{ mt: 0.75 }}>
      {/* دکمه‌های ایموجی؛ ایموجی انتخاب‌شده‌ی کاربر با کادر رنگ اصلی مشخص می‌شود */}
      {!person.is_self && <Stack direction="row" justifyContent="center" spacing={0.75} useFlexGap>
        {EMOJIS.map((e) => {
          const n = counts[e.key] || 0;
          const mine = person.my_reaction === e.key;
          return (
            <Box
              key={e.key}
              component="button"
              type="button"
              title={e.meaning}
              disabled={busy}
              aria-pressed={mine}
              onClick={() => handleClick(e.key)}
              sx={{
                display: "flex",
                alignItems: "center",
                gap: 0.5,
                position: "relative", width: "min(15vw, 56px)", height: 50, justifyContent: "center", px: 0,
                py: 0.35,
                borderRadius: 999,
                fontSize: 32, lineHeight: 1,
                cursor: busy ? "default" : "pointer",
                bgcolor: mine ? "action.selected" : "transparent",
                border: "1px solid",
                borderColor: mine ? "primary.main" : "divider",
                // رنگ صریح متن: عنصر <button> رنگ پیش‌فرض مرورگر را می‌گیرد نه رنگ تم (مهم در دارک‌مود)
                color: "text.primary",
                "&:hover": { bgcolor: "action.hover" },
              }}
            >
              <span>{e.char}</span>
              {n > 0 && (
                <Typography
                  component="span"
                  sx={{
                    fontSize: 10, position: "absolute", bottom: 0, insetInlineEnd: 0, bgcolor: "background.paper", borderRadius: 4, px: 0.4,
                    fontWeight: 700,
                    // رنگ صریح عدد از تم تا در دارک‌مود رنگ پیش‌فرض دکمه (مشکی) را نگیرد
                    color: mine ? "primary.main" : "text.secondary",
                  }}
                >
                  {n.toLocaleString("fa-IR")}
                </Typography>
              )}
            </Box>
          );
        })}
      </Stack>}

      {/* خطای ثبت تبریک */}
      {error && (
        <Typography variant="caption" color="error" display="block" sx={{ mt: 0.5 }}>
          {error}
        </Typography>
      )}

      {/* معنی ایموجی انتخاب‌شده - فقط بعد از انتخاب */}
      <Collapse in={expanded && Boolean(hint)}>
        {hint && (
          <Typography
            variant="caption"
            sx={{ mt: 0.75, display: "block", p: 0.75, borderRadius: 1, bgcolor: "action.hover", lineHeight: 1.6 }}
          >
            {EMOJI_BY_KEY[hint]} {EMOJIS.find((e) => e.key === hint)?.meaning}
          </Typography>
        )}
      </Collapse>

      {expanded && <>
        <Typography variant="subtitle2" sx={{ mt: 1 }}>{total ? greetingLabel(total) : "هنوز کسی تبریک نگفته است."}</Typography>
        <ReactorList open={expanded} reactors={reactors} />
      </>}
    </Box>
  );
}

/**
 * فهرست تاشوی تبریک‌گویندگان.
 * ورودی: open (باز/بسته) و reactors (هر مورد: employee_id، has_photo، name، department، emoji).
 * خروجی: Collapse شامل ردیف‌های آواتار، نام، واحد و ایموجی هر نفر.
 */
function ReactorList({ open, reactors }) {
  return (
    <Collapse in={open} unmountOnExit>
      <Stack spacing={0.5} sx={{ mt: 0.75, pt: 0.75, borderTop: "1px solid", borderColor: "divider" }}>
        {/* هر ردیف به همان ترتیب ردیف فرد متولد: آواتار (سمت راست در RTL)، نام، واحد سازمانی
            و در انتها ری‌اکشن آن شخص. */}
        {reactors.map((r, i) => (
          <Stack key={`${r.user_id}-${i}`} direction="row" alignItems="center" spacing={1}>
            <EmployeeAvatar employeeId={r.employee_id} hasPhoto={r.has_photo} size={36} />
            <Typography sx={{ fontSize: 12, minWidth: 0, flex: 1 }} noWrap>
              {r.name}
              {r.department && (
                <Typography component="span" sx={{ fontSize: 11, ml: 0.75 }} color="text.secondary">
                  — {r.department}
                </Typography>
              )}
            </Typography>
            {/* ایموجی بیرون از بلوک noWrap و با flexShrink:0 است تا با کوتاه شدن نام/واحد بلند («…»)
                همیشه دیده شود. */}
            <Typography sx={{ fontSize: 22, lineHeight: 1.25, flexShrink: 0 }}>
              {EMOJI_BY_KEY[r.emoji] || "•"}
            </Typography>
          </Stack>
        ))}
      </Stack>
    </Collapse>
  );
}
