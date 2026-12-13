import JalaliCalendarField from "../../components/JalaliCalendarField";
import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  FormControlLabel,
  MenuItem,
  Paper,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { apiClient } from "../../api/client";
import { Fields, errorText, types } from "./Fields";
import template from "./faipco-template.json";

const uid = () => "q" + crypto.randomUUID().replaceAll("-", "");
const fresh = () => ({
  key: uid(),
  label: "",
  type: "text",
  options: [],
  children: [],
  required: false,
});
function Select({ label, value, onChange, items }) {
  return (
    <TextField
      select
      fullWidth
      size="small"
      label={label}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value)}
    >
      {items.map(([k, v]) => (
        <MenuItem key={k} value={k}>
          {v}
        </MenuItem>
      ))}
    </TextField>
  );
}
function FieldEditor({ rows, setRows, nested = false, issue }) {
  const [active, setActive] = useState(null);
  useEffect(() => {
    if (!issue?.path.length) return;
    const index = issue.path[0];
    setActive(rows[index]?.key);
  }, [issue?.stamp]);
  const move = (i, j) => {
    const copy = rows.slice();
    [copy[i], copy[j]] = [copy[j], copy[i]];
    setRows(copy);
  };
  return (
    <Stack spacing={1.5}>
      {rows.map((f, i) => {
        const affected = issue?.path[0] === i;
        const update = (diff) =>
          setRows(rows.map((q, j) => (i === j ? { ...q, ...diff } : q)));
        const previous = rows.slice(0, i),
          controller = previous.find((q) => q.key === f.when);
        const text = (label, key) => (
          <TextField
            size="small"
            label={label}
            value={f[key] || ""}
            onChange={(e) => update({ [key]: e.target.value })}
          />
        );
        return (
          <Paper key={f.key} variant="outlined" sx={{ p: 2, borderColor: affected ? "error.main" : undefined }}>
            {affected && issue.path.length === 1 && (
              <Alert severity="error" ref={(el) => el?.scrollIntoView({ block: "nearest" })}>{issue.message}</Alert>
            )}
            <Stack spacing={1.5}>
              <Stack direction="row" flexWrap="wrap" gap={1} alignItems="center">
                <Button variant="outlined"
                  onClick={() => setActive(active === f.key ? null : f.key)}
                >
                  {f.label || "فیلد جدید"} · {types[f.type]}
                </Button>
                <Button variant="outlined" disabled={!i} onClick={() => move(i, i - 1)}>
                  بالا
                </Button>
                <Button variant="outlined"
                  disabled={i === rows.length - 1}
                  onClick={() => move(i, i + 1)}
                >
                  پایین
                </Button>
                <Button variant="outlined"
                  onClick={() => {
                    const copy = {
                      ...structuredClone(f),
                      key: uid(),
                      label: f.label + " (کپی)",
                    };
                    setRows([
                      ...rows.slice(0, i + 1),
                      copy,
                      ...rows.slice(i + 1),
                    ]);
                    setActive(copy.key);
                  }}
                >
                  کپی
                </Button>
                <Button variant="outlined"
                  color="error"
                  onClick={() => setRows(rows.filter((q) => q.key !== f.key))}
                >
                  حذف
                </Button>
              </Stack>
              {active === f.key && (
                <>
                  {text("عنوان سؤال", "label")}
                  <Select
                    label="نوع فیلد"
                    value={f.type}
                    items={Object.entries(types).filter(
                      ([k]) => !nested || !["group", "pdf"].includes(k),
                    )}
                    onChange={(type) =>
                      update({
                        type,
                        role: "",
                        options: [],
                        children: [],
                        minimum: null,
                        maximum: null,
                        min_digits: null,
                        max_digits: null,
                        keep_leading_zeros: false,
                        after: "",
                      })
                    }
                  />
                  {text("راهنما", "hint")}
                  {!nested && text("عنوان بخش", "section")}
                  <FormControlLabel
                    control={
                      <Checkbox
                        checked={!!f.required}
                        onChange={(e) => update({ required: e.target.checked })}
                      />
                    }
                    label="پاسخ اجباری"
                  />
                  {[
                    "text",
                    "digits",
                    "longtext",
                    "number",
                    "multi",
                    "group",
                  ].includes(f.type) && (
                    <Stack direction="row" spacing={1}>
                      {["minimum", "maximum"].map((k, n) => (
                        <TextField
                          key={k}
                          size="small"
                          type="number"
                          label={
                            (n ? "حداکثر " : "حداقل ") +
                            (f.type === "number"
                              ? "مقدار"
                              : ["multi", "group"].includes(f.type)
                                ? "تعداد"
                                : "طول")
                          }
                          value={f[k] ?? ""}
                          onChange={(e) =>
                            update({
                              [k]:
                                e.target.value === ""
                                  ? null
                                  : Number(e.target.value),
                            })
                          }
                        />
                      ))}
                    </Stack>
                  )}
                  {f.type === "number" && (
                    <>
                      <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
                        {["min_digits", "max_digits"].map((key, index) => (
                          <TextField
                            key={key}
                            fullWidth
                            size="small"
                            type="number"
                            label={index ? "حداکثر تعداد رقم" : "حداقل تعداد رقم"}
                            inputProps={{ min: 1, max: 18 + (f.decimals ?? 0), step: 1 }}
                            value={f[key] ?? ""}
                            onChange={e => update({ [key]: e.target.value === "" ? null : Number(e.target.value) })}
                          />
                        ))}
                      </Stack>
                      <FormControlLabel
                        control={<Checkbox
                          checked={f.keep_leading_zeros ?? true}
                          onChange={e => update({ keep_leading_zeros: e.target.checked })}
                        />}
                        label="حفظ صفرهای ابتدای عدد"
                      />
                      <Typography variant="caption" color="text.secondary">
                        {f.keep_leading_zeros === false
                          ? "۰۰۱۲۳ به شکل ۱۲۳ ذخیره می‌شود و ۳ رقم دارد."
                          : "۰۰۱۲۳ با هر دو صفر ذخیره می‌شود و ۵ رقم دارد."}
                        {" "}رقم‌های اعشار شمرده می‌شوند و ممیز و علامت منفی شمرده نمی‌شوند.
                      </Typography>
                      {text("واحد (مثلاً ریال)", "unit")}
                    </>
                  )}
                  {f.type === "number" && (
                    <TextField
                      label="تعداد رقم اعشار"
                      type="number"
                      value={f.decimals ?? 0}
                      onChange={(e) =>
                        update({ decimals: Number(e.target.value) })
                      }
                    />
                  )}
                  {["multi", "select"].includes(f.type) && (
                    <TextField
                      multiline
                      minRows={3}
                      label="گزینه‌ها (هر گزینه در یک خط)"
                      value={(f.options || []).join("\n")}
                      onChange={(e) =>
                        update({ options: e.target.value.split("\n") })
                      }
                    />
                  )}
                  {["select", "multi"].includes(f.type) && (
                    <FormControlLabel
                      control={
                        <Checkbox
                          checked={!!f.allow_other}
                          onChange={(e) =>
                            update({ allow_other: e.target.checked })
                          }
                        />
                      }
                      label="گزینه سایر با توضیح"
                    />
                  )}
                  {!nested && ["text", "digits"].includes(f.type) && (
                    <Select
                      label="کاربرد در کارتابل"
                      value={f.role}
                      items={[
                        ["", "پاسخ معمولی"],
                        f.type === "text"
                          ? ["name", "نام نمایشی متقاضی"]
                          : ["mobile", "شماره تماس و تشخیص درخواست تکراری"],
                      ]}
                      onChange={(role) => update({ role })}
                    />
                  )}
                  {f.type === "date" && (
                    <>
                      <Select
                        label="محدوده تاریخ"
                        value={f.date_rule}
                        onChange={(date_rule) => update({ date_rule })}
                        items={[
                          ["", "آزاد"],
                          ["past", "تا امروز"],
                          ["future", "از امروز"],
                        ]}
                      />
                      <JalaliCalendarField
                        label="اولین تاریخ مجاز"
                        value={f.earliest || null}
                        onChange={(v) => update({ earliest: v || "" })}
                      />
                      <JalaliCalendarField
                        label="آخرین تاریخ مجاز"
                        value={f.latest || null}
                        onChange={(v) => update({ latest: v || "" })}
                      />
                      <Select
                        label="برابر یا بعد از تاریخ"
                        value={f.after}
                        items={[
                          ["", "بدون وابستگی"],
                          ...previous
                            .filter((q) => q.type === "date")
                            .map((q) => [q.key, q.label]),
                        ]}
                        onChange={(after) => update({ after })}
                      />
                    </>
                  )}
                  {(f.when || previous.some((q) =>
                    ["select", "yesno", "multi"].includes(q.type),
                  )) && (
                    <Select
                      label="نمایش مشروط به پاسخ"
                      value={f.when}
                      items={[
                        ["", "همیشه نمایش بده"],
                        ...previous
                          .filter((q) =>
                            ["select", "yesno", "multi"].includes(q.type),
                          )
                          .map((q) => [q.key, q.label]),
                      ]}
                      onChange={(when) => {
                        const source = previous.find(q => q.key === when);
                        const values = source?.type === "yesno" ? ["بله", "خیر"] : source?.options || [];
                        update({ when, equals: values.includes(f.equals) ? f.equals : "" });
                      }}
                    />
                  )}
                  {controller && (
                    <Select
                      label="پاسخ مورد انتظار"
                      value={f.equals}
                      items={[["", "انتخاب پاسخ"], ...(controller.type === "yesno"
                        ? ["بله", "خیر"]
                        : controller.options || []
                      ).map((o) => [o, o])]}
                      onChange={(equals) => update({ equals })}
                    />
                  )}
                  {f.type === "group" && (
                    <FieldEditor
                      rows={f.children || []}
                      setRows={(children) => update({ children })}
                      nested
                      issue={affected ? { ...issue, path: issue.path.slice(1) } : null}
                    />
                  )}
                </>
              )}
            </Stack>
          </Paper>
        );
      })}
      <Button
        variant="outlined"
        onClick={() => {
          const field = fresh();
          setRows([...rows, field]);
          setActive(field.key);
        }}
      >
        {nested ? "افزودن ستون گروه" : "افزودن فیلد"}
      </Button>
    </Stack>
  );
}

export default function Builder({ ws, refresh }) {
  const [edit, setEdit] = useState(null),
    [issue, setIssue] = useState(null),
    [preview, show] = useState(false),
    [mobile, narrow] = useState(false),
    [answers, answer] = useState({}),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const start = (def, id = null, version = 0) => {
    setEdit({ id, edit_version: version, definition: structuredClone(def) });
    setIssue(null);
    show(false);
    answer({});
    fail("");
  };
  async function save(publish) {
    setIssue(null);
    wait(true);
    fail("");
    try {
      await apiClient.post("/careers/forms", { ...edit, publish });
      await refresh();
      setEdit(null);
    } catch (e) {
      const detail = e.validationDetails || e.response?.data?.detail;
      let found = detail?.path ? detail : null;
      if (Array.isArray(detail)) {
        const err = detail.find(d => d.loc?.includes("fields"));
        if (err) {
          const path = err.loc.filter(Number.isInteger);
          let rows = edit.definition.fields;
          const labels = path.map(i => {
            const field = rows?.[i];
            rows = field?.children;
            return (i + 1) + ". " + (field?.label || "بدون عنوان");
          });
          const prop = err.loc.at(-1);
          found = { path, message: labels.join(" / ") + " — " +
            ({
              label: "عنوان سؤال را وارد یا اصلاح کنید.",
              options: "گزینه‌های سؤال را بررسی کنید.",
              min_digits: "حداقل تعداد رقم را به صورت عدد صحیح مثبت تا ۲۶ وارد کنید.",
              max_digits: "حداکثر تعداد رقم را به صورت عدد صحیح مثبت تا ۲۶ وارد کنید.",
            }[prop] || err.msg) };
        }
      }
      if (found?.path.length) {
        setIssue({ ...found, stamp: Date.now() });
        show(false);
      }
      fail(found?.message || errorText(e));
    } finally {
      wait(false);
    }
  }
  return (
    <Stack spacing={2}>
      {error && <Alert severity="error">{error}</Alert>}
      {edit ? (
        <>
          <TextField
            label="عنوان فرم"
            value={edit.definition.title}
            onChange={(e) =>
              setEdit({
                ...edit,
                definition: { ...edit.definition, title: e.target.value },
              })
            }
          />
          <FormControlLabel
            control={
              <Checkbox
                checked={!!edit.definition.stepped}
                onChange={(e) =>
                  setEdit({
                    ...edit,
                    definition: {
                      ...edit.definition,
                      stepped: e.target.checked,
                    },
                  })
                }
              />
            }
            label="نمایش مرحله‌ای بخش‌ها"
          />
          {preview ? (
            <Stack
              spacing={2}
              sx={{ width: mobile ? "min(100%, 390px)" : "100%" }}
            >
              <Button variant="outlined" onClick={() => narrow(!mobile)}>
                {mobile ? "نمایش دسکتاپ" : "نمایش موبایل"}
              </Button>
              <Fields
                fields={edit.definition.fields}
                answers={answers}
                change={answer}
              />
            </Stack>
          ) : (
            <FieldEditor
              issue={issue}
              rows={edit.definition.fields}
              setRows={(fields) =>
                { setIssue(null); fail(""); setEdit({ ...edit, definition: { ...edit.definition, fields } }); }
              }
            />
          )}
          <Stack direction="row" flexWrap="wrap" gap={1}>
            <Button variant="outlined" onClick={() => show(!preview)}>
              {preview ? "ویرایش" : "پیش‌نمایش متقاضی"}
            </Button>
            <Button variant="outlined" disabled={busy} onClick={() => save(false)}>
              ذخیره پیش‌نویس
            </Button>
            <Button
              disabled={busy}
              variant="contained"
              onClick={() => save(true)}
            >
              انتشار نسخه
            </Button>
            <Button variant="outlined" onClick={() => setEdit(null)}>بستن</Button>
          </Stack>
        </>
      ) : (
        <>
          <Stack direction="row" flexWrap="wrap" gap={1}>
            <Button
              variant="contained"
              onClick={() => start({ title: "", fields: [] })}
            >
              ساخت فرم خالی
            </Button>
            <Button variant="outlined" onClick={() => start(template)}>
              استفاده از الگوی نمونه
            </Button>
          </Stack>
          {ws.forms.map((f) => (
            <Paper variant="outlined" sx={{ p: 2 }} key={f.id}>
              <Typography fontWeight={650}>
                {(f.draft || f.published).title}
              </Typography>
              <Typography variant="body2">
                {f.revision ? "نسخهٔ منتشرشده " + f.revision : "پیش‌نویس"}
              </Typography>
              {f.draft && (
                <Button variant="outlined" onClick={() => start(f.draft, f.id, f.edit_version)}>
                  ویرایش فرم
                </Button>
              )}
              <Button variant="outlined" onClick={() => start(f.published || f.draft)}>
                ساخت کپی
              </Button>
            </Paper>
          ))}
        </>
      )}
    </Stack>
  );
}
