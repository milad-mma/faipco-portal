import JalaliCalendarField from "../../components/JalaliCalendarField";
import { useState } from "react";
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
function FieldEditor({ rows, setRows, nested = false }) {
  const [active, setActive] = useState(null);
  const move = (i, j) => {
    const copy = rows.slice();
    [copy[i], copy[j]] = [copy[j], copy[i]];
    setRows(copy);
  };
  return (
    <Stack spacing={1.5}>
      {rows.map((f, i) => {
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
          <Paper key={f.key} variant="outlined" sx={{ p: 2 }}>
            <Stack spacing={1.5}>
              <Stack direction="row" flexWrap="wrap" alignItems="center">
                <Button
                  onClick={() => setActive(active === f.key ? null : f.key)}
                >
                  {f.label || "فیلد جدید"} · {types[f.type]}
                </Button>
                <Button disabled={!i} onClick={() => move(i, i - 1)}>
                  بالا
                </Button>
                <Button
                  disabled={i === rows.length - 1}
                  onClick={() => move(i, i + 1)}
                >
                  پایین
                </Button>
                <Button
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
                <Button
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
                  {f.type === "number" && text("واحد (مثلاً ریال)", "unit")}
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
                  {previous.some((q) =>
                    ["select", "yesno", "multi"].includes(q.type),
                  ) && (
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
                      onChange={(when) => update({ when, equals: "" })}
                    />
                  )}
                  {controller && (
                    <Select
                      label="پاسخ مورد انتظار"
                      value={f.equals}
                      items={(controller.type === "yesno"
                        ? ["بله", "خیر"]
                        : controller.options || []
                      ).map((o) => [o, o])}
                      onChange={(equals) => update({ equals })}
                    />
                  )}
                  {f.type === "group" && (
                    <FieldEditor
                      rows={f.children || []}
                      setRows={(children) => update({ children })}
                      nested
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
    [preview, show] = useState(false),
    [mobile, narrow] = useState(false),
    [answers, answer] = useState({}),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const start = (def, id = null, version = 0) => {
    setEdit({ id, edit_version: version, definition: structuredClone(def) });
    show(false);
    answer({});
    fail("");
  };
  async function save(publish) {
    wait(true);
    fail("");
    try {
      await apiClient.post("/careers/forms", { ...edit, publish });
      await refresh();
      setEdit(null);
    } catch (e) {
      fail(errorText(e));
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
              <Button onClick={() => narrow(!mobile)}>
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
              rows={edit.definition.fields}
              setRows={(fields) =>
                setEdit({ ...edit, definition: { ...edit.definition, fields } })
              }
            />
          )}
          <Stack direction="row" flexWrap="wrap" gap={1}>
            <Button onClick={() => show(!preview)}>
              {preview ? "ویرایش" : "پیش‌نمایش متقاضی"}
            </Button>
            <Button disabled={busy} onClick={() => save(false)}>
              ذخیره پیش‌نویس
            </Button>
            <Button
              disabled={busy}
              variant="contained"
              onClick={() => save(true)}
            >
              انتشار نسخه
            </Button>
            <Button onClick={() => setEdit(null)}>بستن</Button>
          </Stack>
        </>
      ) : (
        <>
          <Stack direction="row" gap={1}>
            <Button
              variant="contained"
              onClick={() => start({ title: "", fields: [] })}
            >
              ساخت فرم خالی
            </Button>
            <Button variant="outlined" onClick={() => start(template)}>
              استفاده از الگوی فایپکو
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
                <Button onClick={() => start(f.draft, f.id, f.edit_version)}>
                  ویرایش فرم
                </Button>
              )}
              <Button onClick={() => start(f.published || f.draft)}>
                ساخت کپی
              </Button>
            </Paper>
          ))}
        </>
      )}
    </Stack>
  );
}
