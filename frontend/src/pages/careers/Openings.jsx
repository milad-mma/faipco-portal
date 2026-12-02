import { useEffect, useState } from "react";
import {
  Alert,
  Autocomplete,
  Button,
  Checkbox,
  FormControlLabel,
  MenuItem,
  Paper,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import LetterEditor from "../../components/oa/LetterEditor";
import JalaliCalendarField from "../../components/JalaliCalendarField";
import { apiClient } from "../../api/client";
import { errorText } from "./Fields";
export function FormPicker({ ws, ids, change }) {
  const options = [
    ...ws.forms
      .filter((f) => f.published)
      .map((f) => [f.id, f.published.title]),
  ];
  return (
    <TextField select required label="فرم متقاضی" value={ids.length === 1 ? ids[0] : ""}
      helperText={!options.length ? "ابتدا یک فرم در فرم‌ساز منتشر کنید." : ids.length > 1 ? "برای جایگزینی انتخاب قبلی، یک فرم انتخاب کنید." : undefined}
      onChange={e => change([e.target.value])}>
      {options.map(([id, title]) => <MenuItem key={id} value={id}>{title}</MenuItem>)}
    </TextField>
  );
}

function reviewerLabel(person) {
  return person.personnel_code ? person.name + " — " + person.personnel_code : person.name + " (بدون کد پرسنلی)";
}

export default function Openings({ ws, refresh }) {
  const [edit, set] = useState(null),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const [reviewers,setReviewers]=useState([]);
  useEffect(()=>{
    setReviewers([]);
    if (!edit?.site_id) return;
    let current=true;
    apiClient.get("/careers/reviewers/"+edit.site_id).then(r=>{if(current)setReviewers(r.data);}).catch(e=>{if(current)fail(errorText(e));});
    return ()=>{current=false;};
  },[edit?.site_id]);
  const change = (k, v) => set(current => ({ ...current, [k]: v }));
  async function save(e) {
    e.preventDefault();
    wait(true);
    fail("");
    try {
      const { owner_id, reviewers: previousReviewers, ...payload } = edit;
      await apiClient.post("/careers/openings", payload);
      await refresh();
      set(null);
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
        <form onSubmit={save}>
          <Stack spacing={2}>
            <TextField
              required
              label="عنوان موقعیت"
              value={edit.title}
              onChange={(e) => change("title", e.target.value)}
            />
            <TextField
              select
              required
              disabled={!!edit.id}
              label="سایت"
              value={edit.site_id}
              onChange={(e) => set({ ...edit, site_id: e.target.value, reviewer_ids: [ws.user_id], reviewers: [] })}
            >
              {ws.sites.map((s) => (
                <MenuItem key={s.id} value={s.id}>
                  {s.name}
                </MenuItem>
              ))}
            </TextField>
            <Stack spacing={1}>
              <Typography variant="subtitle1" fontWeight={700}>شرح موقعیت و شرایط همکاری</Typography>
              <LetterEditor value={edit.description_html} onChange={(html) => change("description_html", html)} />
            </Stack>
            <JalaliCalendarField
              label="شروع ثبت درخواست"
              required
              value={edit.starts}
              onChange={(v) => change("starts", v)}
            />
            <JalaliCalendarField
              label="پایان ثبت درخواست (شامل این روز)"
              required
              value={edit.ends}
              onChange={(v) => change("ends", v)}
            />
            <FormPicker
              ws={ws}
              ids={edit.form_ids}
              change={(v) => change("form_ids", v)}
            />
            <TextField
              select
              label="وضعیت انتشار"
              value={edit.state}
              onChange={(e) => change("state", e.target.value)}
            >
              {Object.entries({
                draft: "پیش‌نویس",
                published: "انتشار در بازهٔ انتخابی",
                closed: "بستن آگهی",
              }).map(([k, l]) => (
                <MenuItem key={k} value={k}>
                  {l}
                </MenuItem>
              ))}
            </TextField>
            {edit.id&&<FormControlLabel control={<Checkbox checked={!!edit.refresh_forms} onChange={e=>change("refresh_forms",e.target.checked)}/>} label="به‌روزرسانی فرم‌های این آگهی به آخرین نسخه منتشرشده"/>}
            <Autocomplete multiple filterSelectedOptions options={reviewers}
              value={edit.reviewer_ids.map(id => reviewers.find(r => r.id === id) || edit.reviewers?.find(r => r.id === id)).filter(Boolean)}
              isOptionEqualToValue={(a,b) => a.id === b.id}
              getOptionLabel={reviewerLabel}
              onChange={(_, people) => change("reviewer_ids", people.map(r => r.id))}
              renderInput={params => <TextField {...params} label="مسئولان رسیدگی به آگهی"
                helperText="با نام یا کد پرسنلی جست‌وجو کنید." />}
              noOptionsText="کارشناس دیگری یافت نشد" />
            <Stack direction="row" flexWrap="wrap" gap={1}>
              <Button disabled={busy || !edit.reviewer_ids.length || edit.form_ids.length !== 1 || !reviewers.length} type="submit" variant="contained">
                ذخیره موقعیت
              </Button>
              <Button variant="outlined" onClick={() => set(null)}>انصراف</Button>
            </Stack>
          </Stack>
        </form>
      ) : (
        <>
          <Button
            variant="contained"
            sx={{ alignSelf: "start" }}
            onClick={() =>
              set({
                title: "",
                description: "",
                description_html: "",
                site_id: ws.sites[0]?.id || "",
                state: "draft",
                reviewer_ids: [ws.user_id],
                starts: "",
                ends: "",
                form_ids: ws.forms.filter(f => f.published).slice(0, 1).map(f => f.id),
              })
            }
          >
            تعریف موقعیت شغلی
          </Button>
          {ws.openings.map((o) => (
            <Paper variant="outlined" sx={{ p: 2 }} key={o.id}>
              <Typography fontWeight={650}>
                {o.title} · {o.site_name}
              </Typography>
              <Typography>
                {o.starts} تا {o.ends} ·{" "}
                {
                  { draft: "پیش‌نویس", published: "منتشرشده", closed: "بسته" }[
                    o.state
                  ]
                }
              </Typography>
              <Typography variant="body2">مسئولان رسیدگی: {o.reviewers.map(reviewerLabel).join("، ")}</Typography>
              {(ws.admin || o.owner_id === ws.user_id) && <Button variant="outlined"
                onClick={() =>
                  set({ ...o, reviewer_ids: o.reviewers.map(r => r.id), description_html: o.description_html ?? o.description.split(/\r?\n/).map(line => {
                    const node = document.createElement("p");
                    node.textContent = line;
                    return node.outerHTML;
                  }).join(""), form_ids: o.forms.map((f) => f.id) })
                }
              >
                ویرایش موقعیت
              </Button>}
            </Paper>
          ))}
        </>
      )}
    </Stack>
  );
}
