import { digitHint, numberText, visible } from "./answerErrors";
import { Fragment } from "react";
import {
  Box,
  Button,
  Checkbox,
  FormControlLabel,
  MenuItem,
  Stack,
  TextField,
  Typography,
  Paper,
} from "@mui/material";
import JalaliCalendarField from "../../components/JalaliCalendarField";

export const types = {
  text: "متن کوتاه",
  longtext: "متن بلند",
  national_id: "کد ملی (۱۰ رقم)",
  digits: "شماره و شناسه",
  number: "عدد",
  date: "تاریخ شمسی",
  select: "فهرست انتخابی",
  multi: "چندانتخابی",
  yesno: "بله / خیر",
  confirm: "تأیید",
  group: "گروه تکرارشونده",
  pdf: "پیوست PDF",
};
export function Fields({
  fields,
  errors = {},
  showSectionTitles = true,
  answers = {},
  change,
  prefix = "",
  files = {},
  onFile = () => {},
}) {
  return (
    <Box sx={{ display: "grid", gridTemplateColumns: { xs: "minmax(0,1fr)", sm: "repeat(2,minmax(0,1fr))", md: "repeat(3,minmax(0,1fr))" }, gap: 2 }}>
      {fields
        .filter((f) => visible(f, answers))
        .map((f, i, list) => {
          const v = answers[f.key],
            set = (value) => change({ ...answers, [f.key]: value });
          const path = prefix + "." + f.key;
          const error = errors[path];
          const props = {
            error: Boolean(error),
            fullWidth: true,
            label: f.label,
            required: f.required,
            helperText:
              error || [f.hint, f.unit, f.type === "number" && digitHint(f)].filter(Boolean).join(" · ") || undefined,
          };
          let input;
          if (f.type === "group") {
            const rows = v || [];
            input = (
              <Stack spacing={1}>
                <Typography fontWeight={650}>
                  {f.label}
                  {f.required ? " *" : ""}
                </Typography>
                {rows.map((row, index) => (
                  <Paper variant="outlined" sx={{ p: 2 }} key={index}>
                    <Fields
                      fields={f.children}
                      prefix={path + "." + index}
                      errors={errors}
                      answers={row}
                      change={(next) =>
                        set(rows.map((r, j) => (j === index ? next : r)))
                      }
                    />
                    <Button variant="outlined"
                      color="error"
                      onClick={() => set(rows.filter((_, j) => j !== index))}
                    >
                      حذف ردیف
                    </Button>
                  </Paper>
                ))}
                <Button variant="outlined"
                  disabled={rows.length >= (f.maximum ?? 20)}
                  onClick={() => set([...rows, {}])}
                >
                  افزودن ردیف {f.label}
                </Button>
              </Stack>
            );
          } else if (f.type === "date") {
            input = (
              <JalaliCalendarField
                {...props}
                disableFuture={f.date_rule === "past"}
                disablePast={f.date_rule === "future"}
                minDate={[f.earliest, f.after && answers[f.after]]
                  .filter(Boolean)
                  .sort()
                  .pop()}
                maxDate={f.latest}
                value={v || null}
                onChange={set}
              />
            );
          } else if (f.type === "pdf") {
            input = (
              <Stack>
                <Typography>
                  {f.label}
                  {f.required ? " *" : ""}
                </Typography>
                <input
                  aria-label={f.label}
                  type="file"
                  accept="application/pdf"
                  required={f.required && !files[prefix + "." + f.key]}
                  onChange={(e) =>
                    onFile(prefix + "." + f.key, e.target.files[0])
                  }
                />
                <small>
                  {files[prefix + "." + f.key]?.name || "PDF تا ۳ مگابایت"}
                </small>
              </Stack>
            );
          } else if (f.type === "confirm") {
            input = (
              <FormControlLabel
                control={
                  <Checkbox
                    checked={!!v}
                    required={f.required}
                    onChange={(e) => set(e.target.checked)}
                  />
                }
                label={f.label}
              />
            );
          } else if (["select", "multi", "yesno"].includes(f.type)) {
            const multiple = f.type === "multi";
            const items = f.type === "yesno" ? ["بله", "خیر"] : f.options || [];
            const allow =
              f.allow_other && f.type !== "yesno" && !items.includes("سایر");
            const selected = multiple ? v || [] : [v || ""];
            const other = allow
              ? selected.find((x) => x.startsWith("سایر: "))
              : null;
            const menuValue = selected.map((x) =>
              allow && x.startsWith("سایر: ") ? "سایر" : x,
            );
            function pick(value) {
              const values = (multiple ? value : [value]).map((x) =>
                allow && x === "سایر" ? other || "سایر: " : x,
              );
              set(multiple ? values : values[0]);
            }
            input = (
              <Stack spacing={1}>
                <TextField
                  {...props}
                  select
                  SelectProps={{ multiple }}
                  value={multiple ? menuValue : menuValue[0]}
                  onChange={(e) => pick(e.target.value)}
                >
                  {!multiple && !f.required && (
                    <MenuItem value="">بدون انتخاب</MenuItem>
                  )}
                  {[...items, ...(allow ? ["سایر"] : [])].map((o) => (
                    <MenuItem key={o} value={o}>
                      {o}
                    </MenuItem>
                  ))}
                </TextField>
                {other && (
                  <TextField
                    label="توضیح سایر"
                    required
                    value={other.slice(6)}
                    inputProps={{ maxLength: 160 }}
                    onChange={(e) => {
                      const next = "سایر: " + e.target.value;
                      set(
                        multiple
                          ? selected.map((x) => (x === other ? next : x))
                          : next,
                      );
                    }}
                  />
                )}
              </Stack>
            );
          } else {
            const numeric = ["number", "digits"].includes(f.type);
            input = (
              <TextField
                {...props}
                multiline={f.type === "longtext"}
                minRows={f.type === "longtext" ? 3 : undefined}
                value={v || ""}
                onChange={(e) => set(e.target.value)}
                onBlur={f.type === "number" && f.keep_leading_zeros === false
                  ? (e) => {
                      const raw = e.target.value;
                      const clean = numberText(f, raw);
                      if (clean !== raw) set(clean);
                    }
                  : undefined}
                inputProps={{
                  inputMode: f.type === "national_id" ? "numeric" : numeric ? "decimal" : "text",
                  maxLength: f.type !== "number" ? (f.maximum ?? 4000) : 30,
                  minLength:
                    f.type !== "number" ? (f.minimum ?? undefined) : undefined,
                }}
              />
            );
          }
          return (
            <Fragment key={f.key}>
              {showSectionTitles && f.section && list[i - 1]?.section !== f.section && (
                <Typography sx={{ gridColumn: "1 / -1" }} variant="h6">{f.section}</Typography>
              )}
              <div style={{ minWidth: 0, gridColumn: ["group", "longtext", "confirm", "multi"].includes(f.type) ? "1 / -1" : undefined }} data-career-invalid={error ? "true" : undefined}>
                {input}
                {error && ["pdf", "confirm", "group"].includes(f.type) && (
                  <Typography color="error" variant="caption" role="alert">{error}</Typography>
                )}
              </div>
            </Fragment>
          );
        })}
    </Box>
  );
}

export function errorText(e) {
  const detail = e.response?.data?.detail;
  if (typeof detail === "string") return detail;
  return Array.isArray(detail)
    ? detail.map((d) => d.msg).join("، ")
    : "دریافت یا ثبت اطلاعات ناموفق بود.";
}
