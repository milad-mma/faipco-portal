import FeedbackText from "./FeedbackText";
import { useEffect, useState } from "react";
import {
  Alert,
  Autocomplete,
  Box,
  Button,
  Card,
  CardActionArea,
  Chip,
  CircularProgress,
  Collapse,
  Divider,
  Pagination,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import ForwardToInboxOutlined from "@mui/icons-material/ForwardToInboxOutlined";
import { apiClient } from "../api/client";

const date = (value) => new Date(value).toLocaleString("fa-IR");
const reason = (e) =>
  typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "دریافت یا ثبت ارجاع انجام نشد. دوباره تلاش کنید.";
const actions = {
  assign: "ارجاع",
  replace: "تغییر گیرنده",
  cancel: "لغو ارجاع",
};

export function ReferralPanel({ thread, assigned, onUpdate }) {
  const { message: m, referrals = [], can_refer, referral_version } = thread;
  const [editing, edit] = useState(false),
    [history, show] = useState(false);
  const [options, setOptions] = useState(null),
    [person, choose] = useState(null),
    [note, write] = useState("");
  const [error, fail] = useState(""),
    [busy, saving] = useState(false);
  useEffect(() => {
    if (!editing) return;
    let live = true;
    setOptions(null);
    fail("");
    apiClient
      .get("/feedback/" + m.id + "/referral-options")
      .then(({ data }) => {
        if (live) setOptions(data);
      })
      .catch((e) => {
        if (live) {
          fail(reason(e));
          setOptions([]);
        }
      });
    return () => {
      live = false;
    };
  }, [editing, m.id]);
  async function save(cancel = false) {
    if (
      cancel &&
      !window.confirm(
        "ارجاع لغو شود؟ دسترسی گیرنده از طریق این ارجاع قطع می‌شود.",
      )
    )
      return;
    saving(true);
    fail("");
    try {
      const { data } = await apiClient.put("/feedback/" + m.id + "/referral", {
        version: referral_version,
        recipient: cancel ? null : person.id,
        note: cancel ? "" : note.trim(),
      });
      edit(false);
      choose(null);
      write("");
      onUpdate(data);
    } catch (e) {
      fail(reason(e));
    } finally {
      saving(false);
    }
  }
  if (!can_refer && !assigned) return null;
  const last = referrals[referrals.length - 1];
  const open = m.status !== "closed";
  return (
    <Stack spacing={1.2}>
      {last && (
        <Box
          sx={{
            p: 1.5,
            borderRadius: 2,
            bgcolor: "action.hover",
            overflowWrap: "anywhere",
          }}
        >
          <Typography variant="subtitle2">
            {assigned
              ? "ارجاع از " + last.actor
              : last.recipient
                ? "ارجاع به " + last.recipient
                : "ارجاع لغو شد"}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            {date(last.at)}
          </Typography>
          {last.note && (
            <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", mt: 1 }}>
              یادداشت داخلی — {last.note}
            </Typography>
          )}
        </Box>
      )}
      {can_refer && (
        <>
          <Stack direction="row" flexWrap="wrap" gap={1}>
            {open && !editing && (
              <Button
                size="small"
                variant="outlined"
                startIcon={<ForwardToInboxOutlined />}
                onClick={() => edit(true)}
              >
                {m.referral_name ? "تغییر گیرنده" : "ارجاع"}
              </Button>
            )}
            {m.referral_name && !editing && (
              <Button
                color="error"
                size="small"
                disabled={busy}
                onClick={() => save(true)}
              >
                لغو ارجاع
              </Button>
            )}
            {referrals.length > 0 && (
              <Button size="small" onClick={() => show(!history)}>
                سابقه ارجاع
              </Button>
            )}
          </Stack>
          <Collapse in={history}>
            <Stack spacing={1} divider={<Divider />}>
              {[...referrals].reverse().map((r, i) => (
                <Box key={i} sx={{ overflowWrap: "anywhere" }}>
                  <Typography variant="body2">
                    {actions[r.action]} {r.recipient && "به " + r.recipient}{" "}
                    توسط {r.actor}
                  </Typography>
                  <Typography variant="caption">{date(r.at)}</Typography>
                  {r.note && (
                    <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
                      {r.note}
                    </Typography>
                  )}
                </Box>
              ))}
            </Stack>
          </Collapse>
          {editing && open && (
            <Stack
              spacing={1.5}
              sx={{
                p: 1.5,
                borderRadius: 2,
                border: "1px solid",
                borderColor: "divider",
              }}
            >
              <Autocomplete
                size="small"
                options={options || []}
                loading={!options}
                loadingText="در حال دریافت…"
                noOptionsText="گیرنده‌ای پیدا نشد"
                value={person}
                disabled={busy}
                getOptionKey={(p) => p.id}
                getOptionLabel={(p) =>
                  [p.name, p.department, p.code].filter(Boolean).join(" · ")
                }
                onChange={(_, v) => choose(v)}
                renderInput={(params) => (
                  <TextField
                    {...params}
                    label="ارجاع به"
                    placeholder="نام، واحد یا کد پرسنلی"
                  />
                )}
              />
              <TextField
                size="small"
                multiline
                minRows={2}
                label="توضیحات داخلی (اختیاری)"
                helperText="فقط شما و گیرندهٔ این ارجاع می‌بینید. اطلاعات هویتی فرستنده را ننویسید."
                inputProps={{ maxLength: 1000 }}
                value={note}
                onChange={(e) => write(e.target.value)}
                disabled={busy}
              />
              <Stack direction="row" gap={1}>
                <Button
                  variant="contained"
                  disabled={busy || !person}
                  onClick={() => save()}
                >
                  تأیید ارجاع
                </Button>
                <Button
                  disabled={busy}
                  onClick={() => {
                    edit(false);
                    choose(null);
                    write("");
                    fail("");
                  }}
                >
                  انصراف
                </Button>
              </Stack>
            </Stack>
          )}
          {error && <Alert severity="error">{error}</Alert>}
        </>
      )}
    </Stack>
  );
}

export function AssignedList({ onCount, onOpen }) {
  const [data, setData] = useState(null),
    [page, setPage] = useState(1),
    [error, fail] = useState(""),
    [retry, refresh] = useState(0);
  useEffect(() => {
    let live = true;
    fail("");
    setData(null);
    apiClient
      .get("/feedback/assigned", { params: { page } })
      .then(({ data: d }) => {
        if (!live) return;
        if (!d.items.length && page > 1) {
          setPage(1);
          return;
        }
        setData(d);
        onCount(d.total);
      })
      .catch((e) => {
        if (live) fail(reason(e));
      });
    return () => {
      live = false;
    };
  }, [page, retry, onCount]);
  if (error)
    return (
      <Alert
        severity="error"
        action={
          <Button onClick={() => refresh((n) => n + 1)}>تلاش مجدد</Button>
        }
      >
        {error}
      </Alert>
    );
  if (!data)
    return (
      <Box textAlign="center">
        <CircularProgress size={24} />
      </Box>
    );
  return (
    <Stack spacing={1.5}>
      {!data.total && (
        <Alert severity="info">پیامی برای پاسخ در انتظار شما نیست.</Alert>
      )}
      {data.items.map((m) => (
        <Card variant="outlined" key={m.id} sx={{ borderRadius: 3 }}>
          <CardActionArea
            onClick={() => onOpen(m.id)}
            sx={{ p: 2, textAlign: "start" }}
          >
            <Stack
              direction="row"
              gap={1}
              alignItems="center"
              justifyContent="space-between"
            >
              <Typography fontWeight={700} noWrap>
                <FeedbackText text={m.title || "پیام"} marks={m.title_marks} />
              </Typography>
              <Chip
                size="small"
                label="ارجاع شده"
                sx={{ bgcolor: "#007677", color: "white", flexShrink: 0 }}
              />
            </Stack>
            <Typography variant="body2" noWrap sx={{ my: 1 }}>
              <FeedbackText text={m.message} marks={m.message_marks} />
            </Typography>
            <Typography variant="caption" color="text.secondary">
              زمان ارجاع {date(m.referred_at)}
            </Typography>
          </CardActionArea>
        </Card>
      ))}
      {data.total > 10 && (
        <Pagination
          size="small"
          siblingCount={0}
          page={page}
          count={Math.ceil(data.total / 10)}
          onChange={(_, n) => setPage(n)}
        />
      )}
    </Stack>
  );
}
