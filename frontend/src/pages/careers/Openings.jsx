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
import LetterEditor from "../../components/oa/LetterEditor";
import JalaliCalendarField from "../../components/JalaliCalendarField";
import { apiClient } from "../../api/client";
import { errorText } from "./Fields";
export function FormPicker({ ws, ids, change }) {
  const options = [
    [0, "درخواست همکاری پایه"],
    ...ws.forms
      .filter((f) => f.published)
      .map((f) => [f.id, f.published.title]),
  ];
  return (
    <Stack>
      <Typography fontWeight={650}>فرم‌های متقاضی</Typography>
      {options.map(([id, title]) => (
        <FormControlLabel
          key={id}
          control={
            <Checkbox
              checked={ids.includes(id)}
              onChange={(e) =>
                change(
                  e.target.checked ? [...ids, id] : ids.filter((n) => n !== id),
                )
              }
            />
          }
          label={title}
        />
      ))}
      {ids.length > 1 && (
        <Typography variant="body2">
          ترتیب نمایش بر اساس ترتیب انتخاب:{" "}
          {ids.map((id) => options.find((o) => o[0] === id)?.[1]).join(" ← ")}
        </Typography>
      )}
    </Stack>
  );
}
export default function Openings({ ws, refresh }) {
  const [edit, set] = useState(null),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const [reviewers,setReviewers]=useState([]);
  useEffect(()=>{
    if(!ws.admin || !edit?.id)return;
    let current=true;
    apiClient.get("/careers/reviewers/"+edit.site_id).then(r=>{if(current)setReviewers(r.data);}).catch(e=>{if(current)fail(errorText(e));});
    return ()=>{current=false;};
  },[edit?.id,edit?.site_id,ws.admin]);
  const change = (k, v) => set(current => ({ ...current, [k]: v }));
  async function save(e) {
    e.preventDefault();
    wait(true);
    fail("");
    try {
      await apiClient.post("/careers/openings", edit);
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
              onChange={(e) => change("site_id", e.target.value)}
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
            {ws.admin && edit.id && <TextField select label="مسئول رسیدگی به آگهی" value={edit.owner_id} onChange={e=>change("owner_id",e.target.value)}>
             {!reviewers.some(r=>r.id===edit.owner_id)&&<MenuItem value={edit.owner_id}>کارشناس {edit.owner_id}</MenuItem>}{reviewers.map(r=><MenuItem key={r.id} value={r.id}>{r.username}</MenuItem>)}</TextField>}
            <Stack direction="row" flexWrap="wrap" gap={1}>
              <Button disabled={busy} type="submit" variant="contained">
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
                starts: "",
                ends: "",
                form_ids: [0],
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
              <Button variant="outlined"
                onClick={() =>
                  set({ ...o, description_html: o.description_html ?? o.description.split(/\r?\n/).map(line => {
                    const node = document.createElement("p");
                    node.textContent = line;
                    return node.outerHTML;
                  }).join(""), form_ids: o.forms.map((f) => f.id) })
                }
              >
                ویرایش موقعیت
              </Button>
            </Paper>
          ))}
        </>
      )}
    </Stack>
  );
}
