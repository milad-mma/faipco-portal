import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  ButtonBase,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Drawer,
  IconButton,
  LinearProgress,
  MenuItem,
  Pagination,
  PaginationItem,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  Close,
  ExpandMore,
  Refresh,
  Tune,
  Schedule,
} from "@mui/icons-material";
import JalaliCalendarField from "./JalaliCalendarField";
import { apiClient } from "../api/client";

const api = "/certificates";
const groups = {
  approval: "تأیید مدیریت",
  issue: "تأیید و صدور",
  receive: "دریافت فیزیکی",
  delivery: "تحویل",
  void: "ابطال",
};
const tasks = {
  unit: "تأیید سرپرست",
  manager: "تأیید مدیر سایت",
  hr: "تأیید منابع انسانی",
  hq: "تأیید دفتر مرکزی",
  issue: "تأیید و صدور",
  issueHQ: "صدور دفتر مرکزی",
  receive: "دریافت فیزیکی",
  delivery: "ثبت تحویل",
  voidReview: "بررسی ابطال",
};
const fa = (n) => String(n ?? "").replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
const clock = new Intl.DateTimeFormat("fa-IR", {
  timeZone: "Asia/Tehran",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const when = (t) => clock.format(new Date(t));
const line = {
  whiteSpace: "nowrap",
  overflow: "hidden",
  textOverflow: "ellipsis",
  display: "block",
  minWidth: 0,
};
function Line({ children, sx = {} }) {
  return (
    <Tooltip title={children || ""}>
      <Box component="span" sx={{ ...line, ...sx }}>
        {children || "—"}
      </Box>
    </Tooltip>
  );
}
function Age({ r }) {
  if (r.days < 2) return null;
  return (
    <Tooltip title={"در این مرحله از " + when(r.at)}>
      <Box
        component="span"
        sx={{
          display: "inline-flex",
          alignItems: "center",
          gap: 0.35,
          fontSize: 12,
          color: r.days >= 5 ? "error.main" : "warning.dark",
          whiteSpace: "nowrap",
        }}
      >
        <Schedule sx={{ fontSize: 14 }} />
        {fa(r.days)} روز
      </Box>
    </Tooltip>
  );
}
const initial = {
  kind: "",
  sid: "",
  group: "",
  state: "",
  action: "",
  since: "",
  until: "",
};
export default function CertificateWorklist({
  view,
  revision,
  busy,
  renderDetail,
  kinds,
  labels,
  errorText,
  onSuccess,
}) {
  const past = view === "past";
  const root = useRef(null);
  const expandedCard = useRef(null);
  const previousRevision = useRef(revision);
  const [wide, setWide] = useState(false),
    [filters, setFilters] = useState(initial),
    [sheet, setSheet] = useState(false);
  const [search, input] = useState(""),
    [term, setTerm] = useState(""),
    [quick, setQuick] = useState(false);
  const [page, go] = useState(1),
    [data, setData] = useState(null),
    [loading, load] = useState(true),
    [error, fail] = useState(""),
    [retry, reload] = useState(0);
  const [selected, select] = useState([]),
    [confirm, ask] = useState(false),
    [note, setNote] = useState(""),
    [posting, post] = useState(false),
    [batchError, setBatchError] = useState("");
  const [open, expand] = useState(null),
    [detail, show] = useState(null),
    [detailError, warn] = useState("");
  const waiting = busy || posting;
  const dirty = search.trim() !== term;
  const disabled = waiting || loading || dirty || !!error;
  useEffect(() => {
    const el = root.current,
      resize = () => setWide(el.clientWidth >= 940);
    resize();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", resize);
      return () => window.removeEventListener("resize", resize);
    }
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (!dirty) return;
    const timer = setTimeout(() => {
      go(1);
      setTerm(search.trim());
    }, 300);
    return () => clearTimeout(timer);
  }, [search, dirty]);
  useEffect(() => {
    const controller = new AbortController(),
      signal = controller.signal;
    if (previousRevision.current !== revision) {
      previousRevision.current = revision;
      if (!wide && expandedCard.current?.getBoundingClientRect().top < 0) {
        expandedCard.current.scrollIntoView({ block: "start" });
      }
    }
    expand(null);
    select([]);
    load(true);
    fail("");
    if (quick && !term) {
      load(false);
      return;
    }
    const params = {
      view,
      page,
      ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)),
    };
    if (term) params[quick ? "delivery_code" : "q"] = term;
    apiClient
      .get(api + "/worklist", { params, signal })
      .then(({ data: d }) => {
        if (signal.aborted) return;
        const end = Math.max(1, Math.ceil(d.total / d.page_size));
        if (page > end) {
          go(end);
          return;
        }
        setData(d);
      })
      .catch((e) => {
        if (!signal.aborted) fail(errorText(e));
      })
      .finally(() => {
        if (!signal.aborted) load(false);
      });
    return () => controller.abort();
  }, [view, revision, page, filters, term, quick, retry]);
  useEffect(() => {
    if (open == null) return;
    const controller = new AbortController(),
      signal = controller.signal;
    apiClient
      .get(api, { params: { view, id: open, page: 1 }, signal })
      .then(({ data: d }) => {
        if (signal.aborted) return;
        const row = d.items.find((x) => x.id === open);
        if (!row)
          warn("درخواست از این فهرست خارج شده است. فهرست را تازه کنید.");
        else show(row);
      })
      .catch((e) => {
        if (!signal.aborted) warn(errorText(e));
      });
    return () => controller.abort();
  }, [open, view]);
  function toggle(id) {
    if (disabled) return;
    warn("");
    show(null);
    expand(open === id ? null : id);
  }
  function change(key, value) {
    go(1);
    setFilters((f) => ({ ...f, [key]: value || "" }));
  }
  function reset(mode = false) {
    setQuick(mode);
    input("");
    setTerm("");
    go(1);
    setFilters({ ...initial, group: mode ? "delivery" : "" });
    setSheet(false);
    expand(null);
    select([]);
  }
  const rows = quick && (!term || dirty || loading) ? [] : data?.items || [];
  const sites = data?.sites || [];
  const multi =
    sites.length > 1 ||
    !!filters.sid ||
    rows.some((r) => ["issueHQ", "hq"].includes(r.step));
  const candidates = rows.filter((r) => r.batch);
  const picked = candidates.filter((r) => selected.includes(r.id));
  const selectable = candidates.length > 0;
  async function approve() {
    if (disabled || !picked.length) return;
    post(true);
    setBatchError("");
    try {
      const res = await apiClient.post(api + "/batch-approve", {
        items: picked.map(({ id, version }) => ({ id, version })),
        note: note.trim(),
      });
      ask(false);
      select([]);
      onSuccess(res.data.approved);
    } catch (e) {
      setBatchError(errorText(e));
    } finally {
      post(false);
    }
  }
  const field = (k, title, options) => (
    <TextField
      select
      size="small"
      label={title}
      value={filters[k]}
      onChange={(e) => change(k, e.target.value)}
      sx={{ minWidth: 0, flex: 1 }}
    >
      <MenuItem value="">همه</MenuItem>
      {Object.entries(options).map(([v, label]) => (
        <MenuItem key={v} value={v}>
          {label}
        </MenuItem>
      ))}
    </TextField>
  );
  const options = (keys) =>
    Object.fromEntries(keys.split(" ").map((k) => [k, labels[k]]));
  const basic = (
    <>
      {field("kind", "نوع گواهی", kinds)}
      {(sites.length > 1 || filters.sid) &&
        field(
          "sid",
          "سایت مبدأ",
          Object.fromEntries([
            ...(filters.sid && !sites.some((s) => String(s.id) === filters.sid)
              ? [[filters.sid, "سایت انتخابی"]]
              : []),
            ...sites.map((s) => [s.id, s.name]),
          ]),
        )}
    </>
  );
  const extra = past && (
    <>
      {field(
        "action",
        "اقدام من",
        options(
          "approve reject return issue refer receive deliver approve_void deny_void",
        ),
      )}
      {field(
        "state",
        "وضعیت فعلی",
        options(
          "pending returned rejected transit issued delivered void_pending voided",
        ),
      )}
      <JalaliCalendarField
        label="اقدام از تاریخ"
        value={filters.since}
        onChange={(v) => change("since", v)}
        disableFuture
        maxDate={filters.until || undefined}
      />
      <JalaliCalendarField
        label="تا تاریخ"
        value={filters.until}
        onChange={(v) => change("until", v)}
        disableFuture
        minDate={filters.since || undefined}
      />
    </>
  );
  const active = Object.entries(filters).filter(
    ([k, v]) => k !== "group" && v,
  ).length;
  const refresh = (
    <IconButton
      aria-label="تازه‌سازی"
      disabled={waiting || loading}
      onClick={() => reload((v) => v + 1)}
    >
      <Refresh />
    </IconButton>
  );
  const checkbox = (r) => (
    <Checkbox
      size="small"
      disabled={disabled}
      checked={selected.includes(r.id)}
      inputProps={{ "aria-label": "انتخاب " + r.name }}
      onChange={(_, v) =>
        select((ids) => (v ? [...ids, r.id] : ids.filter((x) => x !== r.id)))
      }
    />
  );
  const task = (r) =>
    past
      ? labels[r.action]
      : r.mandatory
        ? "ارجاع به دفتر مرکزی"
        : tasks[r.step];
  const kind = (r) =>
    r.kind === "employment"
      ? "اشتغال به کار"
      : r.guarantee
        ? "کسر از حقوق · ضمانت"
        : "کسر از حقوق · شخصی";
  const badge = (r) => (
    <Tooltip title={task(r) || ""}>
      <Chip
        size="small"
        color={
          past
            ? ["reject", "deny_void"].includes(r.action)
              ? "error"
              : "success"
            : r.step === "voidReview"
              ? "warning"
              : "primary"
        }
        variant="outlined"
        label={task(r)}
        sx={{ maxWidth: "100%", fontWeight: 600, fontSize: 12 }}
      />
    </Tooltip>
  );
  const sub = { fontSize: 12, color: "text.secondary" };
  const content = detailError ? (
    <Alert severity="warning" action={refresh}>
      {detailError}
    </Alert>
  ) : detail?.id === open ? (
    renderDetail(detail)
  ) : (
    <Box textAlign="center" p={3}>
      <CircularProgress size={24} />
    </Box>
  );
  return (
    <Stack ref={root} spacing={1.5} sx={{ minWidth: 0 }}>
      <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 3 }}>
        <Stack spacing={1.5}>
          <Stack direction="row" gap={1} alignItems="center">
            <TextField
              size="small"
              label={quick ? "کد دقیق پرسنلی" : "نام یا کد پرسنلی"}
              value={search}
              onChange={(e) => input(e.target.value)}
              inputProps={{
                maxLength: quick ? 64 : 100,
                inputMode: quick ? "numeric" : "text",
              }}
              sx={{ minWidth: 0, flex: 1.45 }}
            />
            {wide && !quick && basic}
            {!wide && !quick && (
              <Button onClick={() => setSheet(true)} startIcon={<Tune />}>
                فیلتر{active ? " (" + fa(active) + ")" : ""}
              </Button>
            )}
            {refresh}
          </Stack>
          {wide && past && (
            <Box
              sx={{
                display: "grid",
                gridTemplateColumns: "repeat(4,minmax(0,1fr))",
                gap: 1,
              }}
            >
              {extra}
            </Box>
          )}
          {!past && (data?.hr || quick || filters.group) && (
            <Stack
              direction="row"
              useFlexGap
              gap={0.75}
              flexWrap="wrap"
              alignItems="center"
            >
              {!quick &&
                Object.entries({ "": "همه", ...groups }).map(([g, label]) =>
                  g === "approval" &&
                  !data?.counts.approval &&
                  filters.group !== g ? null : (
                    <Chip
                      size="small"
                      key={g}
                      label={
                        label +
                        " " +
                        fa(
                          g
                            ? data?.counts[g]
                            : Object.values(data?.counts || {}).reduce(
                                (a, b) => a + b,
                                0,
                              ),
                        )
                      }
                      color={filters.group === g ? "primary" : "default"}
                      variant={filters.group === g ? "filled" : "outlined"}
                      onClick={() => change("group", g)}
                    />
                  ),
                )}
              <Button
                size="small"
                sx={{ marginInlineStart: "auto" }}
                variant="outlined"
                onClick={() => reset(!quick)}
              >
                {quick ? "بازگشت به فهرست" : "تحویل سریع"}
              </Button>
            </Stack>
          )}
          {!quick && !!(active || search || filters.group) && (
            <Box>
              <Button size="small" onClick={() => reset()}>
                پاک کردن فیلترها
              </Button>
            </Box>
          )}
        </Stack>
      </Paper>
      <Drawer
        anchor="bottom"
        open={sheet && !wide}
        onClose={() => setSheet(false)}
      >
        <Stack
          spacing={2}
          sx={{ p: 2, pb: "calc(16px + env(safe-area-inset-bottom))" }}
        >
          <Typography fontWeight={700}>فیلتر درخواست‌ها</Typography>
          {basic}
          {extra}
          <Stack direction="row" gap={1}>
            <Button
              variant="contained"
              fullWidth
              onClick={() => setSheet(false)}
            >
              نمایش نتایج
            </Button>
            <Button fullWidth onClick={() => reset()}>
              پاک کردن
            </Button>
          </Stack>
        </Stack>
      </Drawer>
      <Box sx={{ height: 4 }}>{(loading || dirty) && <LinearProgress />}</Box>
      {error ? (
        <Alert severity="error" action={refresh}>
          {error}
        </Alert>
      ) : quick && !term ? (
        <Typography align="center">
          کد پرسنلی را وارد کنید تا گواهی‌های آمادهٔ تحویل نمایش داده شوند.
        </Typography>
      ) : (
        data && (
          <>
            <Stack
              direction="row"
              alignItems="center"
              gap={1}
              useFlexGap
              flexWrap="wrap"
              sx={{
                position: selectable ? "sticky" : "static",
                top: 0,
                zIndex: 1,
                bgcolor: "background.default",
                minHeight: 40,
              }}
            >
              {selectable && (
                <Box component="label" sx={{ fontSize: 13 }}>
                  <Checkbox
                    size="small"
                    disabled={disabled}
                    checked={picked.length === candidates.length}
                    indeterminate={
                      !!picked.length && picked.length < candidates.length
                    }
                    onChange={(_, v) =>
                      select(v ? candidates.map((r) => r.id) : [])
                    }
                  />
                  انتخاب همهٔ موارد مجاز
                </Box>
              )}
              {picked.length > 0 ? (
                <Button
                  size="small"
                  variant="contained"
                  disabled={disabled}
                  onClick={() => {
                    setNote("");
                    setBatchError("");
                    ask(true);
                  }}
                >
                  تأیید گروهی ({fa(picked.length)})
                </Button>
              ) : (
                <Typography variant="caption" color="text.secondary">
                  {fa(data.total)} درخواست ·{" "}
                  {past
                    ? "آخرین اقدام من"
                    : quick
                      ? "آمادهٔ تحویل"
                      : "قدیمی‌ترین نوبت ابتدا"}
                </Typography>
              )}
            </Stack>
            {!rows.length && !loading && !dirty && (
              <Paper variant="outlined" sx={{ p: 4, textAlign: "center" }}>
                {quick
                  ? "گواهی آمادهٔ تحویل برای این کد پیدا نشد."
                  : "درخواستی در این فهرست وجود ندارد."}
              </Paper>
            )}
            {!!rows.length &&
              (wide ? (
                <Paper
                  variant="outlined"
                  sx={{ borderRadius: 3, overflow: "hidden" }}
                >
                  <Table
                    size="small"
                    sx={{
                      tableLayout: "fixed",
                      "& th,& td": {
                        px: 1,
                        py: 1,
                        overflow: "hidden",
                        textAlign: "start",
                      },
                      "& th": {
                        bgcolor: "action.hover",
                        fontWeight: 700,
                        fontSize: 13,
                      },
                    }}
                  >
                    <TableHead>
                      <TableRow>
                        {selectable && <TableCell width={52} />}
                        <TableCell>نام و کد پرسنلی</TableCell>
                        <TableCell>واحد{multi ? " / سایت مبدأ" : ""}</TableCell>
                        <TableCell width="17%">نوع گواهی</TableCell>
                        <TableCell>جهت ارائه به</TableCell>
                        <TableCell width={158}>
                          {past ? "زمان اقدام من" : "زمان ثبت"}
                        </TableCell>
                        <TableCell width={155}>
                          {past ? "اقدام من" : "اقدام لازم"}
                        </TableCell>
                        {past && <TableCell>وضعیت فعلی</TableCell>}
                        <TableCell width={42} />
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {rows.map((r) => (
                        <TableRow
                          key={r.id}
                          hover
                          selected={open === r.id}
                          onClick={() => toggle(r.id)}
                          sx={{ cursor: "pointer", height: 66 }}
                        >
                          {selectable && (
                            <TableCell onClick={(e) => e.stopPropagation()}>
                              {r.batch && checkbox(r)}
                            </TableCell>
                          )}
                          <TableCell>
                            <Line sx={{ fontWeight: 700 }}>{r.name}</Line>
                            <Line sx={sub}>{fa(r.code)}</Line>
                          </TableCell>
                          <TableCell>
                            <Line>{r.unit}</Line>
                            {multi && <Line sx={sub}>{r.site_name}</Line>}
                          </TableCell>
                          <TableCell>
                            <Line>{kind(r)}</Line>
                          </TableCell>
                          <TableCell>
                            <Line>{r.recipient}</Line>
                          </TableCell>
                          <TableCell>
                            <Line sx={{ fontSize: 13 }}>
                              {when(past ? r.at : r.created)}
                            </Line>
                            {!past && <Age r={r} />}
                          </TableCell>
                          <TableCell>{badge(r)}</TableCell>
                          {past && (
                            <TableCell>
                              <Line>{labels[r.state]}</Line>
                            </TableCell>
                          )}
                          <TableCell>
                            <IconButton
                              size="small"
                              aria-label={"جزئیات " + r.name}
                            >
                              <ExpandMore sx={{ transform: "rotate(90deg)" }} />
                            </IconButton>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </Paper>
              ) : (
                rows.map((r) => (
                  <Paper
                    key={r.id}
                    ref={open === r.id ? expandedCard : null}
                    variant="outlined"
                    sx={{
                      borderRadius: 3,
                      scrollMarginTop: 116,
                      borderColor: open === r.id ? "primary.main" : "divider",
                      minWidth: 0,
                    }}
                  >
                    <Box
                      sx={{ display: "flex", alignItems: "center", px: 0.75 }}
                    >
                      {selectable && (
                        <Box sx={{ width: 32, flexShrink: 0 }}>
                          {r.batch && checkbox(r)}
                        </Box>
                      )}
                      <ButtonBase
                        aria-expanded={open === r.id}
                        onClick={() => toggle(r.id)}
                        sx={{
                          textAlign: "start",
                          flex: 1,
                          minWidth: 0,
                          display: "grid",
                          gridTemplateColumns: "minmax(0,1fr) min(46%,148px)",
                          gridTemplateRows: "28px 24px 24px",
                          columnGap: 0.75,
                          py: 1.25,
                          px: 0.5,
                        }}
                      >
                        <Box
                          component="span"
                          sx={{
                            display: "grid",
                            gridTemplateColumns: "minmax(0,1fr) min(44%,58px)",
                            gap: 0.6,
                            minWidth: 0,
                            alignItems: "center",
                          }}
                        >
                          <Line sx={{ fontWeight: 700, fontSize: 14 }}>
                            {r.name}
                          </Line>
                          <Line sx={{ ...sub, textAlign: "end" }}>
                            {fa(r.code)}
                          </Line>
                        </Box>
                        <Box
                          component="span"
                          sx={{ minWidth: 0, textAlign: "end" }}
                        >
                          {badge(r)}
                        </Box>
                        <Line sx={{ fontSize: 13 }}>{kind(r)}</Line>
                        <Box
                          component="span"
                          sx={{
                            ...sub,
                            display: "flex",
                            justifyContent: "flex-end",
                            gap: 0.4,
                            minWidth: 0,
                          }}
                        >
                          {past ? (
                            <Line>{labels[r.state]}</Line>
                          ) : (
                            <>
                              {multi && <Line>{r.site_name}</Line>}
                              <Age r={r} />
                            </>
                          )}
                        </Box>
                        <Line sx={sub}>{"به " + r.recipient}</Line>
                        <Box
                          component="span"
                          sx={{
                            ...sub,
                            display: "flex",
                            justifyContent: "flex-end",
                            alignItems: "center",
                          }}
                        >
                          <Line>{when(past ? r.at : r.created)}</Line>
                          <ExpandMore
                            sx={{
                              fontSize: 16,
                              transform:
                                open === r.id ? "rotate(180deg)" : "none",
                            }}
                          />
                        </Box>
                      </ButtonBase>
                    </Box>
                    {open === r.id && (
                      <Box sx={{ p: 1, overflowWrap: "anywhere" }}>
                        {content}
                      </Box>
                    )}
                  </Paper>
                ))
              ))}
            {data.total > data.page_size && (
              <Pagination
                sx={{ alignSelf: "center" }}
                page={page}
                count={Math.ceil(data.total / data.page_size)}
                size={wide ? "medium" : "small"}
                siblingCount={0}
                disabled={disabled}
                onChange={(_, n) => {
                  go(n);
                  root.current.scrollIntoView({ block: "start" });
                }}
                renderItem={(item) => (
                  <PaginationItem
                    {...item}
                    page={item.page == null ? null : fa(item.page)}
                  />
                )}
              />
            )}
          </>
        )
      )}
      <Drawer
        open={wide && open != null}
        anchor="left"
        onClose={() => !waiting && expand(null)}
        PaperProps={{
          sx: { width: "min(560px,92vw)", p: 2, overflowWrap: "anywhere" },
        }}
      >
        <Stack
          direction="row"
          alignItems="center"
          justifyContent="space-between"
          mb={1}
        >
          <Typography fontWeight={700}>جزئیات درخواست گواهی</Typography>
          <IconButton
            aria-label="بستن"
            disabled={waiting}
            onClick={() => expand(null)}
          >
            <Close />
          </IconButton>
        </Stack>
        {content}
      </Drawer>
      <Dialog
        open={confirm}
        onClose={() => !posting && ask(false)}
        fullWidth
        maxWidth="xs"
      >
        <DialogTitle>تأیید گروهی {fa(picked.length)} درخواست</DialogTitle>
        <DialogContent>
          <Typography variant="body2">
            این درخواست‌ها پس از تأیید به مرحلهٔ بعد می‌روند.
          </Typography>
          {picked.map((r) => (
            <Box
              key={r.id}
              sx={{
                py: 1,
                borderBottom: 1,
                borderColor: "divider",
                overflowWrap: "anywhere",
              }}
            >
              <Typography fontWeight={700}>
                {r.name} · {fa(r.code)}
              </Typography>
              <Typography variant="body2">
                {kind(r)} · {r.recipient}
              </Typography>
            </Box>
          ))}
          <TextField
            fullWidth
            multiline
            label="توضیح مشترک (اختیاری)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            sx={{ mt: 2 }}
            inputProps={{ maxLength: 1000 }}
          />
          {batchError && <Alert severity="error">{batchError}</Alert>}
        </DialogContent>
        <DialogActions>
          <Button
            disabled={posting}
            onClick={() => {
              ask(false);
              if (batchError) reload((n) => n + 1);
            }}
          >
            انصراف
          </Button>
          <Button
            variant="contained"
            disabled={disabled || !picked.length || !!batchError}
            onClick={approve}
          >
            تأیید درخواست‌ها
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
