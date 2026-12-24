import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Autocomplete,
  Box,
  Button,
  ButtonBase,
  Drawer,
  IconButton,
  LinearProgress,
  MenuItem,
  Pagination,
  PaginationItem,
  Paper,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import {
  Refresh,
  Tune,
  ScheduleRounded,
  ManageSearchRounded,
  TaskAltRounded,
  LockOutlined,
  ForumOutlined,
} from "@mui/icons-material";
import JalaliCalendarField from "./JalaliCalendarField";
import { jalaliToGregorian } from "../utils/jalaliDate";
import { apiClient } from "../api/client";

const noResults = [];
const buckets = {
  waiting: "در انتظار پاسخ",
  in_review: "در دست بررسی",
  answered: "پاسخ داده شده",
  closed: "بسته شده",
  "": "همه پیام‌ها",
};
const stylesByQueue = {
  referred: [ForumOutlined, "#007677", "#DEF7F5", "#75E5E0"],
  waiting: [ScheduleRounded, "#A04409", "#FFF2DF", "#FFD090"],
  in_review: [ManageSearchRounded, "#1754AA", "#EAF3FF", "#A9D1FF"],
  answered: [TaskAltRounded, "#08734F", "#E4F8EF", "#84E3BB"],
  closed: [LockOutlined, "#475569", "#EFF2F6", "#CFD9E7"],
  "": [ForumOutlined, "#6D36AF", "#F3ECFF", "#D9BCFF"],
};

function FeedbackQueues({ counts, value, onSelect, personal }) {
  const groups = personal ? buckets : { ...buckets, referred: "ارجاع شده" };
  if (!personal) {delete groups[""];groups[""]="همه پیام‌ها"}
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
  return (
    <Box sx={{ containerType: "inline-size", mb: 1.5 }}>
      <Box
        role="group"
        aria-label="وضعیت پیام‌ها"
        sx={{
          display: "grid",
          gap: 1,
          gridTemplateColumns: "repeat(2,minmax(0,1fr))",
          "@container (min-width: 600px)": {
            gridTemplateColumns: personal ? "repeat(5,minmax(0,1fr))" : "repeat(6,minmax(0,1fr))",
          },
        }}
      >
        {Object.entries(groups).map(([key, label]) => {
          const [Icon, tone, tint, night] = stylesByQueue[key];
          const selected = value === key;
          const count = key ? counts[key] || 0 : total;
          return (
            <ButtonBase
              key={key}
              aria-pressed={selected}
              onClick={() => onSelect(key)}
              sx={(theme) => {
                const dark = theme.palette.mode === "dark";
                const ink = dark ? night : tone;
                return {
                  minWidth: 0,
                  minHeight: key || !personal ? 64 : 44,
                  borderRadius: "14px",
                  display: "flex",
                  flexDirection: key || !personal ? "column" : "row",
                  gap: key || !personal ? 0.25 : 1,
                  gridColumn: key || !personal ? "auto" : "1 / -1",
                  p: 0.75,
                  "@container (min-width: 600px)": {
                    gridColumn: "auto",
                    flexDirection: "column",
                    gap: 0.5,
                    minHeight: 76,
                  },
                  color: selected ? "#fff" : ink,
                  bgcolor: selected ? tone : dark ? tone + "35" : tint,
                  border: "1px solid",
                  borderColor: selected ? ink : ink + "40",
                  boxShadow: selected ? "0 3px 9px " + tone + "40" : "none",
                  "&:hover": { borderColor: ink },
                  "&.Mui-focusVisible": {
                    outline: "2px solid",
                    outlineColor: ink,
                    outlineOffset: 2,
                  },
                };
              }}
            >
              <Box
                component="span"
                sx={{ display: "flex", alignItems: "center", gap: 0.75 }}
              >
                <Icon sx={{ fontSize: 19 }} />
                <Typography
                  component="span"
                  fontWeight={800}
                  fontSize={17}
                  lineHeight={1.35}
                >
                  {fa(count)}
                </Typography>
              </Box>
              <Typography
                component="span"
                fontWeight={700}
                fontSize={13}
                lineHeight={1.6}
              >
                {label}
              </Typography>
            </ButtonBase>
          );
        })}
      </Box>
    </Box>
  );
}

const topics = { complaint: "انتقاد", suggestion: "پیشنهاد", comment: "نظر" };
const fa = (n) => n.toLocaleString("fa-IR");
const empty = {
  category: "",
  is_anonymous: "",
  sender_id: "",
  site_id: "",
  from: "",
  to: "",
};
function midnight(value, next = false) {
  if (!value) return undefined;
  const date = jalaliToGregorian(...value.split("/").map(Number));
  return new Date(
    Date.UTC(
      date.getFullYear(),
      date.getMonth(),
      date.getDate() + Number(next),
    ) -
      210 * 60000,
  ).toISOString();
}
export function statusText(m) {
  if (m.referral_name && ["new","in_review"].includes(m.status)) return "ارجاع شده";
  if (m.awaiting_reviewer)
    return m.reply_count ? "در انتظار پاسخ مجدد" : "جدید";
  return buckets[m.status] || "جدید";
}
export function WaitTime({ message }) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!message.awaiting_reviewer) return;
    const t = setInterval(() => tick((x) => x + 1), 60000);
    return () => clearInterval(t);
  }, [message.awaiting_reviewer]);
  if (!message.awaiting_reviewer) return null;
  const mins = Math.max(
    0,
    Math.floor(
      (Date.now() - Date.parse(message.last_reply_at || message.created_at)) /
        60000,
    ),
  );
  const text =
    mins < 1
      ? "کمتر از یک دقیقه"
      : mins < 60
        ? fa(mins) + " دقیقه"
        : mins < 1440
          ? fa(Math.floor(mins / 60)) + " ساعت"
          : fa(Math.floor(mins / 1440)) + " روز";
  return (
    <Typography
      variant="caption"
      color={
        mins >= 7200
          ? "error.main"
          : mins >= 2880
            ? "warning.dark"
            : "text.secondary"
      }
    >
      زمان انتظار‌ {text}
    </Typography>
  );
}
export function useFeedbackList({ personal = false, skip = false } = {}) {
  const [filters, setFilters] = useState({
    ...empty,
    queue: personal ? "" : "waiting",
  });
  const [search, input] = useState(""),
    [query, term] = useState(""),
    [page, go] = useState(1),
    [revision, reload] = useState(0);
  const [data, setData] = useState(null),
    [error, fail] = useState(""),
    [busy, loading] = useState(false);
  const options = useRef(null);
  const refresh = () => {
    options.current = null;
    reload((n) => n + 1);
  };
  useEffect(() => {
    if (search.trim() === query) return;
    const t = setTimeout(() => {
      go(1);
      term(search.trim());
    }, 300);
    return () => clearTimeout(t);
  }, [search, query]);
  useEffect(() => {
    if (skip) return;
    const controller = new AbortController();
    const { from, to, ...others } = filters;
    const params = {
      page,
      date_from: midnight(from),
      until: midnight(to, true),
    };
    for (const [k, v] of Object.entries({ ...others, q: query }))
      if (v !== "") params[k] = v;
    if (!personal) {
      params.page_size = 10;
      params.options = !options.current;
    }
    fail("");
    loading(true);
    apiClient
      .get(personal ? "/feedback/mine/page" : "/feedback", {
        params,
        signal: controller.signal,
      })
      .then(({ data: d }) => {
        if (controller.signal.aborted) return;
        if (d.options) options.current = d.options;
        const last = Math.max(1, Math.ceil(d.total / 10));
        if (page > last) {
          go(last);
          return;
        }
        setData(d);
      })
      .catch(() => {
        if (!controller.signal.aborted) fail("دریافت پیام‌ها با خطا مواجه شد.");
      })
      .finally(() => {
        if (!controller.signal.aborted) loading(false);
      });
    return () => controller.abort();
  }, [skip, personal, page, revision, filters, query]);
  function change(k, v) {
    go(1);
    setFilters((prev) => ({ ...prev, [k]: v || "" }));
  }
  function clear() {
    go(1);
    term("");
    input("");
    setFilters({ ...empty, queue: "" });
  }
  const controls = skip ? null : (
    <Filters
      {...{
        personal,
        filters,
        change,
        search,
        input,
        clear,
        refresh,
        busy,
        error,
      }}
      counts={data?.counts || {}}
      choices={options.current}
    />
  );
  const pager =
    !skip && data?.total > 10 ? (
      <Box display="flex" justifyContent="center" py={2}>
        <Pagination
          color="primary"
          page={page}
          count={Math.ceil(data.total / 10)}
          siblingCount={0}
          size="small"
          disabled={busy}
          onChange={(_, n) => go(n)}
          renderItem={(item) => (
            <PaginationItem
              {...item}
              page={item.page == null ? null : fa(item.page)}
            />
          )}
        />
      </Box>
    ) : null;
  return {
    controls,
    pager,
    refresh,
    items: error ? noResults : (data?.items ?? null),
    page,
    filters,
    query,
  };
}
function Filters({
  personal,
  filters,
  change,
  search,
  input,
  clear,
  refresh,
  busy,
  error,
  counts,
  choices,
}) {
  const root = useRef(null);
  const [wide, setWide] = useState(false),
    [sheet, show] = useState(false);
  useEffect(() => {
    const el = root.current,
      resize = () => setWide(el.clientWidth >= (personal ? 600 : 900));
    resize();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    return () => observer.disconnect();
  }, [personal]);
  const active = Object.keys(empty).filter((k) => filters[k]).length;
  const field = (k, title, values) => (
    <TextField
      fullWidth
      size="small"
      select
      label={title}
      value={filters[k]}
      onChange={(e) => change(k, e.target.value)}
    >
      <MenuItem value="">همه</MenuItem>
      {Object.entries(values).map(([v, n]) => (
        <MenuItem key={v} value={v}>
          {n}
        </MenuItem>
      ))}
    </TextField>
  );
  const topic = field("category", "موضوع", topics);
  const names = choices?.senders || {};
  const extra = (
    <>
      {!personal && (
        <Autocomplete
          size="small"
          options={Object.keys(names)}
          getOptionLabel={(id) => names[id] || ""}
          getOptionKey={(id) => id}
          value={filters.sender_id || null}
          onChange={(_, v) => change("sender_id", v)}
          renderInput={(params) => <TextField {...params} label="فرستنده" />}
        />
      )}
      {field("is_anonymous", "نوع ارسال", {
        true: "ناشناس",
        false: "غیرناشناس",
      })}
      <JalaliCalendarField
        label="از تاریخ"
        value={filters.from}
        onChange={(v) => change("from", v)}
        maxDate={filters.to || undefined}
        disableFuture
      />
      <JalaliCalendarField
        label="تا تاریخ"
        value={filters.to}
        onChange={(v) => change("to", v)}
        minDate={filters.from || undefined}
        disableFuture
      />
    </>
  );
  const site = !personal && field("site_id", "سایت", choices?.sites || {});
  return (
    <Box ref={root} sx={{ minWidth: 0, mb: 1.5 }}>
      <FeedbackQueues personal={personal}
        counts={counts}
        value={filters.queue}
        onSelect={(v) => change("queue", v)}
      />
      <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 3 }}>
        <Stack spacing={1.5}>
          <Stack direction="row" gap={1} alignItems="center">
            <TextField
              size="small"
              label="جست‌وجو در عنوان و متن"
              value={search}
              onChange={(e) => input(e.target.value)}
              inputProps={{ maxLength: 150 }}
              sx={{ minWidth: 0, flex: 1.45 }}
            />
            {wide ? (
              <>
                <Box flex={1} minWidth={0}>
                  {topic}
                </Box>
                {site && (
                  <Box flex={1} minWidth={0}>
                    {site}
                  </Box>
                )}
              </>
            ) : (
              <Button startIcon={<Tune />} onClick={() => show(true)}>
                فیلتر{active ? " (" + fa(active) + ")" : ""}
              </Button>
            )}
            <IconButton
              aria-label="تازه‌سازی"
              disabled={busy}
              onClick={refresh}
            >
              <Refresh />
            </IconButton>
          </Stack>
          {wide && (
            <Box
              sx={{
                display: "grid",
                gridTemplateColumns:
                  "repeat(" + (personal ? 3 : 4) + ",minmax(0,1fr))",
                gap: 1,
              }}
            >
              {extra}
            </Box>
          )}
          {!!(active || search) && (
            <Button
              sx={{ alignSelf: "flex-start" }}
              size="small"
              onClick={clear}
            >
              پاک کردن فیلترها
            </Button>
          )}
        </Stack>
      </Paper>
      <Drawer anchor="bottom" open={sheet && !wide} onClose={() => show(false)}>
        <Stack
          spacing={2}
          sx={{ p: 2, pb: "calc(16px + env(safe-area-inset-bottom))" }}
        >
          <Typography fontWeight={700}>فیلتر پیام‌ها</Typography>
          {topic}
          {site}
          {extra}
          <Stack direction="row" gap={1}>
            <Button variant="contained" fullWidth onClick={() => show(false)}>
              نمایش نتایج
            </Button>
            <Button
              fullWidth
              onClick={() => {
                clear();
                show(false);
              }}
            >
              پاک کردن
            </Button>
          </Stack>
        </Stack>
      </Drawer>
      <Box height={4}>{busy && <LinearProgress />}</Box>
      {error && <Alert severity="error">{error}</Alert>}
    </Box>
  );
}
