import NotificationTemplatesEditor from "../components/NotificationTemplatesEditor";
import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  CardContent,
  Chip,
  Container,
  Dialog,
  DialogContent,
  DialogActions,
  DialogTitle,
  MenuItem,
  Pagination,
  Stack,
  Paper,
  TextField,
  Typography,
} from "@mui/material";
import { apiClient } from "../api/client";
import PillTabs from "../components/PillTabs";
import Builder from "./careers/Builder";
import Openings, { FormPicker } from "./careers/Openings";
import { errorText } from "./careers/Fields";
import CareerPrintDocument from "./CareerPrintDocument";

const STATUS = {
  new: "جدید",
  reviewing: "در حال بررسی",
  interview: "دعوت به مصاحبه",
  accepted: "تأیید اولیه",
  rejected: "رد شده",
  archived: "بایگانی",
};
function CareerNotificationTexts({ ws }) {
  const [scope, setScope] = useState(ws.global ? "general" : ws.sites[0]?.id);
  const siteId = scope === "general" ? undefined : scope;
  const url = "/careers/notification-templates";
  const load = useCallback(() => apiClient.get(url, { params: { site_id: siteId } }).then(r => r.data), [siteId]);
  const save = texts => apiClient.put(url, { texts }, { params: { site_id: siteId } }).then(r => r.data);
  if (scope == null) return null;
  return <Stack spacing={2}>
    <TextField select size="small" label="محدودهٔ اعلان" value={scope} onChange={e => setScope(e.target.value)}>
      {ws.global && <MenuItem value="general">درخواست‌های همکاری عمومی</MenuItem>}
      {ws.sites.map(site => <MenuItem key={site.id} value={site.id}>{site.name}</MenuItem>)}
    </TextField>
    <NotificationTemplatesEditor key={scope} load={load} save={save}/>
  </Stack>;
}

export default function CareersAdminPage() {
  const [ws, setWs] = useState(null),
    [page, setPage] = useState({}),
    [general, setGeneral] = useState([]),
    [tab, setTab] = useState("cases");
  const [list, setList] = useState({ items: [], total: 0 }),
    [num, pageNum] = useState(1),
    [scope, filter] = useState(""),
    [status, filterStatus] = useState("");
  const [selected, open] = useState(null),
    [error, fail] = useState(""),
    [message, notify] = useState(""),
    [busy, wait] = useState(false);
  async function refresh() {
    const [w, p] = await Promise.all([
      apiClient.get("/careers/workspace"),
      apiClient.get("/careers/page"),
    ]);
    setWs(w.data);
    setPage(p.data);
    setGeneral(p.data.general_forms.map((f) => f.id));
  }
  const params = {
    page: num,
    status_filter: status || undefined,
    opening_id: scope === "" ? undefined : scope,
  };
  async function load() {
    setList((await apiClient.get("/careers/applications", { params })).data);
  }
  useEffect(() => {
    refresh().catch((e) => fail(errorText(e)));
  }, []);
  useEffect(() => {
    let current = true;
    apiClient
      .get("/careers/applications", { params })
      .then((r) => {
        if (current) setList(r.data);
      })
      .catch((e) => {
        if (current) fail(errorText(e));
      });
    return () => {
      current = false;
    };
  }, [num, scope, status]);
  async function run(action, msg) {
    wait(true);
    fail("");
    notify("");
    try {
      await action();
      if (msg) notify(msg);
    } catch (e) {
      fail(errorText(e));
    } finally {
      wait(false);
    }
  }
  const view = (id) =>
    apiClient.get("/careers/applications/" + id).then((r) => open(r.data));
  const download = async (field) => {
    const r = await apiClient.get(
      "/careers/applications/" + selected.id + "/resume",
      { params: { field }, responseType: "blob" },
    );
    const url = URL.createObjectURL(r.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = "resume.pdf";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const [confirmDelete, setConfirmDelete] = useState(false);
  const canReview = selected && (selected.opening_id || selected.mine);
  return (
    <Container maxWidth="lg" dir="rtl" sx={{ py: 3 }}>
      <Stack spacing={2}>
        <Typography variant="h5">مدیریت استخدام</Typography>
        <PillTabs value={tab} tabs={[
          { key: "cases", label: "درخواست‌ها" },
          { key: "openings", label: "موقعیت‌های شغلی" },
          { key: "forms", label: "فرم‌ساز" },
          { key: "texts", label: "متن اعلان‌ها" },
          ...(ws?.global ? [{ key: "general", label: "صفحه و فرم عمومی" }] : []),
        ]} onChange={t => { setTab(t); fail(""); notify(""); }} />
        <Paper component={Stack} spacing={2} variant="outlined" sx={{ borderRadius: 2, p: { xs: 2, md: 3 }, minWidth: 0 }}>
        {error && <Alert severity="error">{error}</Alert>}
        {message && <Alert severity="success">{message}</Alert>}
        {ws && tab === "texts" && <CareerNotificationTexts ws={ws} />}
        {ws && tab === "forms" && <Builder ws={ws} refresh={refresh} />}
        {ws && tab === "openings" && <Openings ws={ws} refresh={refresh} />}
        {ws && tab === "general" && (
          <Stack spacing={2}>
            {[
              ["title", "عنوان صفحه"],
              ["introduction", "معرفی"],
              ["instructions", "راهنما"],
            ].map(([k, l]) => (
              <TextField
                key={k}
                label={l}
                multiline
                value={page[k] || ""}
                onChange={(e) => setPage({ ...page, [k]: e.target.value })}
              />
            ))}
            <TextField
              select
              label="پذیرش درخواست"
              value={page.is_open ? "open" : "closed"}
              onChange={(e) =>
                setPage({ ...page, is_open: e.target.value === "open" })
              }
            >
              <MenuItem value="open">فعال</MenuItem>
              <MenuItem value="closed">بسته</MenuItem>
            </TextField>
            <Button variant="outlined"
              disabled={busy}
              onClick={() =>
                run(
                  () => apiClient.put("/careers/page", page),
                  "تنظیمات صفحه ذخیره شد.",
                )
              }
            >
              ذخیره صفحه عمومی
            </Button>
            <FormPicker ws={ws} ids={general} change={setGeneral} />
            <Button variant="outlined"
              disabled={busy || general.length !== 1}
              onClick={() =>
                run(
                  () =>
                    apiClient.put("/careers/general-forms", {
                      form_ids: general,
                    }),
                  "فرم عمومی ذخیره شد.",
                )
              }
            >
              ذخیره فرم عمومی
            </Button>
          </Stack>
        )}
        {tab === "cases" && (
          <>
            <Stack direction={{ xs: "column", sm: "row" }} gap={1}>
              <TextField
                select
                size="small" label="موقعیت"
                value={scope}
                sx={{ minWidth: 200 }}
                onChange={(e) => {
                  filter(e.target.value);
                  pageNum(1);
                }}
              >
                <MenuItem value="">همه</MenuItem>
                <MenuItem value={0}>همکاری عمومی</MenuItem>
                {ws?.openings.map((o) => (
                  <MenuItem key={o.id} value={o.id}>
                    {o.title} · {o.site_name} · {o.id}
                  </MenuItem>
                ))}
              </TextField>
              <TextField
                select
                size="small" label="وضعیت"
                value={status}
                sx={{ minWidth: 150 }}
                onChange={(e) => {
                  filterStatus(e.target.value);
                  pageNum(1);
                }}
              >
                <MenuItem value="">همه</MenuItem>
                {Object.entries(STATUS).map(([k, l]) => (
                  <MenuItem key={k} value={k}>
                    {l}
                  </MenuItem>
                ))}
              </TextField>
              <Button size="small" sx={{ height: 40, px: 2, alignSelf: { xs: "flex-start", sm: "center" } }} variant="outlined" onClick={() => run(load)}>به‌روزرسانی</Button>
            </Stack>
            <Typography>{list.total} درخواست</Typography>
            {list.items.map((a) => (
              <Card variant="outlined" key={a.id}>
                <CardContent>
                  <Stack
                    direction={{ xs: "column", sm: "row" }}
                    gap={2}
                    alignItems={{ sm: "center" }}
                  >
                    <Typography fontWeight={650}>{a.full_name}</Typography>
                    <Typography>{a.requested_position}</Typography>
                    <Chip size="small" label={STATUS[a.status]} />
                    <Typography>
                      {new Date(a.created_at).toLocaleDateString("fa-IR")}
                    </Typography>
                    <Button variant="outlined" onClick={() => run(() => view(a.id))}>
                      مشاهده پرونده
                    </Button>
                  </Stack>
                </CardContent>
              </Card>
            ))}
            <Pagination
              page={num}
              count={Math.max(1, Math.ceil(list.total / 20))}
              onChange={(_, v) => pageNum(v)}
            />
          </>
        )}
        </Paper>
      </Stack>
      <Dialog
        open={!!selected}
        onClose={() => open(null)}
        fullWidth
        maxWidth="md"
      >
        <DialogTitle>پرونده استخدام</DialogTitle>
        <DialogContent>
          {selected && (
            <Stack spacing={2}>
              {error && <Alert severity="error">{error}</Alert>}
              {!selected.opening_id && (
                <Typography>
                  {selected.claimed_by
                    ? "مسئول رسیدگی: " +
                      (selected.claimed_name || selected.claimed_by)
                    : "در انتظار پذیرش کارشناس"}
                </Typography>
              )}
              {!selected.opening_id && !selected.claimed_by && (
                <Button variant="outlined"
                  disabled={busy}
                  onClick={() =>
                    run(async () => {
                      await apiClient.post(
                        "/careers/applications/" + selected.id + "/claim",
                      );
                      await view(selected.id);
                      await load();
                    })
                  }
                >
                  پذیرش برای بررسی
                </Button>
              )}
              {canReview ? (
                <>
                  <TextField
                    select
                    label="وضعیت بررسی"
                    value={selected.status}
                    onChange={(e) =>
                      open({ ...selected, status: e.target.value })
                    }
                  >
                    {Object.entries(STATUS).map(([k, l]) => (
                      <MenuItem key={k} value={k}>
                        {l}
                      </MenuItem>
                    ))}
                  </TextField>
                  <TextField
                    multiline
                    label="نظر منابع انسانی"
                    value={selected.hr_note || ""}
                    onChange={(e) =>
                      open({ ...selected, hr_note: e.target.value })
                    }
                  />
                  <Button variant="outlined"
                    disabled={busy}
                    onClick={() =>
                      run(async () => {
                        await apiClient.put(
                          "/careers/applications/" + selected.id + "/review",
                          {
                            status: selected.status,
                            hr_note: selected.hr_note || "",
                          },
                        );
                        await load();
                        open(null);
                      }, "پرونده به‌روزرسانی شد.")
                    }
                  >
                    ذخیره بررسی
                  </Button>
                </>
              ) : null}
              {(selected.details.forms || []).flatMap((f) =>
                f.fields
                  .filter(
                    (q) =>
                      q.type === "pdf" &&
                      selected.details.answers[f.id]?.[q.key],
                  )
                  .map((q) => (
                    <Button variant="outlined"
                      key={f.id + "." + q.key}
                      onClick={() => run(() => download(f.id + "." + q.key))}
                    >
                      دریافت {q.label}
                    </Button>
                  )),
              )}
              {selected.details._resume_file && (
                <Button variant="outlined" onClick={() => run(() => download(""))}>
                  دریافت رزومه
                </Button>
              )}
              <Button variant="outlined"
                href={"/careers/admin/print/" + selected.id}
                target="_blank"
                rel="noopener"
              >
                چاپ / ذخیره PDF
              </Button>
              <CareerPrintDocument record={selected} />
              {(canReview || ws?.admin) && (
                <Button variant="outlined" color="error" disabled={busy} onClick={() => setConfirmDelete(true)}>
                  حذف درخواست
                </Button>
              )}
              <Button variant="outlined" onClick={() => open(null)}>بستن</Button>
            </Stack>
          )}
        </DialogContent>
      </Dialog>
      <Dialog open={confirmDelete && !!selected} onClose={() => !busy && setConfirmDelete(false)}>
        <DialogTitle>حذف درخواست استخدام</DialogTitle>
        <DialogContent>درخواست «{selected?.full_name}» و پیوست‌های آن برای همیشه حذف شوند؟</DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={() => setConfirmDelete(false)}>انصراف</Button>
          <Button variant="contained" color="error" disabled={busy} onClick={() => run(async () => {
            try {
              await apiClient.delete("/careers/applications/" + selected.id);
            } finally {
              setConfirmDelete(false);
            }
            open(null);
            if (num > 1 && list.items.length === 1) pageNum(num - 1);
            else await load();
          }, "درخواست استخدام حذف شد.")}>حذف قطعی</Button>
        </DialogActions>
      </Dialog>
    </Container>
  );
}
