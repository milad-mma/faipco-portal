import { useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Checkbox,
  Container,
  FormControlLabel,
  Stack,
  Typography,
} from "@mui/material";
import BrandLogo from "../components/BrandLogo";
import { apiClient } from "../api/client";
import { Fields, errorText } from "./careers/Fields";

function OpeningDescription({ opening, fallback }) {
  return opening.description_html ? (
    <Box dir="rtl" sx={{
      overflowX: "auto", overflowWrap: "anywhere", lineHeight: 1.9,
      "& p": { my: 0.5, minHeight: "1em" }, "& ul, & ol": { paddingInlineStart: 3 },
      "& table": { borderCollapse: "collapse", width: "100%" },
      "& th, & td": { border: 1, borderColor: "divider", px: 1, verticalAlign: "top" },
      "& blockquote": { borderInlineStart: "3px solid", borderColor: "divider", mx: 0, px: 2 },
    }} dangerouslySetInnerHTML={{ __html: opening.description_html }} />
  ) : <Typography sx={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{opening.description || fallback}</Typography>;
}

import { answerErrors, visible } from "./careers/answerErrors";

export default function CareersPage() {
  const [page, setPage] = useState(null),
    [choice, choose] = useState(null),
    [step, setStep] = useState(0),
    [answers, setAnswers] = useState({}),
    [files, setFiles] = useState({}),
    [consent, agree] = useState(false),
    [busy, setBusy] = useState(false),
    [done, setDone] = useState(false),
    [error, fail] = useState(""),
    [website, trap] = useState("");
  useEffect(() => {
    apiClient
      .get("/careers/page")
      .then((r) => setPage(r.data))
      .catch((e) => fail(errorText(e)));
  }, []);
  const forms = choice?.forms || [],
    general = {
      title: "درخواست همکاری عمومی",
      forms: page?.general_forms || [],
    };
  const stages = forms.flatMap((f) => {
    if (!f.stepped) return [{ ...f, stepTitle: f.title }];
    const sections = [...new Set(f.fields.map((q) => q.section || ""))];
    return sections.map((section) => ({
      ...f,
      fields: f.fields.filter((q) => (q.section || "") === section),
      stepTitle: section || f.title,
    }));
  });
  const [attempted, setAttempted] = useState(false);
  const stage = stages[step];
  const errors = stage ? answerErrors(stage.fields, answers[stage.id], files, String(stage.id)) : {};
  const finalStep = step >= stages.length - 1;
  function select(item) {
    setStep(0);
    choose(item);
    setAttempted(false);
    fail("");
    agree(false);
    window.scrollTo(0, 0);
  }
  async function submit(e) {
    e.preventDefault();
    if (busy) return;
    if (Object.keys(errors).length || (finalStep && !consent)) {
      setAttempted(true);
      requestAnimationFrame(() => {
        const invalid = document.querySelector('[data-career-invalid="true"]');
        invalid?.scrollIntoView({ block: "center" });
        invalid?.querySelector('input:not([aria-hidden=true]),textarea,[role=combobox],button')?.focus({ preventScroll: true });
      });
      return;
    }
    setAttempted(false);
    if (!finalStep) {
      setStep(step + 1);
      window.scrollTo(0, 0);
      return;
    }
    setBusy(true);
    fail("");
    try {
      const body = new FormData(),
        clean = {};
      for (const form of forms) {
        clean[form.id] = answers[form.id] || {};
        for (const f of form.fields.filter(
          (q) => q.type === "pdf" && visible(q, clean[form.id]),
        )) {
          const k = form.id + "." + f.key;
          if (files[k]) body.append(k, files[k]);
        }
      }
      body.append(
        "data",
        JSON.stringify({
          opening_id: choice.id ?? null,
          versions: forms.map((f) => f.id + ":" + f.revision),
          answers: clean,
          consent,
          website,
        }),
      );
      await apiClient.post("/careers/apply-with-resume", body, {
        timeout: 60000,
      });
      setDone(true);
    } catch (e) {
      fail(errorText(e));
      setStep(0);
      window.scrollTo(0, 0);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Container maxWidth="md" dir="rtl" sx={{ py: { xs: 3, md: 6 } }}>
      <Stack spacing={3}>
        <Stack direction="row" alignItems="center" gap={2}>
          <BrandLogo surface="login" override={{ logo_source: "default", default_logo: "app_logo", logo_size_mobile: 48, logo_size_desktop: 64, frame: "none" }} alt="لوگوی پرتال" />
          <Typography variant="h4" component="h1">
          {choice?.title || page?.title || "همکاری با ما"}
        </Typography>
        </Stack>
        {error && <Alert severity="error">{error}</Alert>}
        {!page ? (
          <Typography>در حال دریافت اطلاعات…</Typography>
        ) : done ? (
          <Alert severity="success">درخواست همکاری شما ثبت شد.</Alert>
        ) : !page.is_open ? (
          <Alert severity="info">دریافت درخواست در حال حاضر بسته است.</Alert>
        ) : choice ? (
          <form noValidate onSubmit={submit}>
            <Stack spacing={3}>
              <OpeningDescription opening={choice} fallback={page.instructions} />
              {stages.length > 1 && (
                <Typography color="text.secondary">
                  مرحله {step + 1} از {stages.length}
                </Typography>
              )}
              {stages.slice(step, step + 1).map((f) => (
                <Card key={f.id} variant="outlined">
                  <CardContent>
                    <Typography variant="h6" mb={2}>
                      {f.stepTitle}
                    </Typography>
                    <Fields
                      errors={attempted ? errors : {}}
                      fields={f.fields}
                      showSectionTitles={!f.stepped}
                      prefix={String(f.id)}
                      answers={answers[f.id]}
                      change={(v) => setAnswers((a) => ({ ...a, [f.id]: v }))}
                      files={files}
                      onFile={(k, v) => setFiles((a) => ({ ...a, [k]: v }))}
                    />
                  </CardContent>
                </Card>
              ))}
              <input
                hidden
                tabIndex={-1}
                autoComplete="off"
                value={website}
                onChange={(e) => trap(e.target.value)}
              />
              {finalStep && (
                <Stack data-career-invalid={attempted && !consent ? "true" : undefined}>
                <FormControlLabel
                  control={
                    <Checkbox
                      required
                      checked={consent}
                      onChange={(e) => agree(e.target.checked)}
                    />
                  }
                  label="صحت اطلاعات درج‌شده را تأیید می‌کنم."
                />
                {attempted && !consent && <Typography variant="caption" color="error" role="alert">برای ثبت درخواست، صحت اطلاعات را تأیید کنید.</Typography>}
                </Stack>
              )}
              <Stack direction="row" flexWrap="wrap" gap={1}>
                <Button disabled={busy} variant="contained" type="submit">
                  {finalStep ? "ثبت درخواست" : "مرحله بعد"}
                </Button>
                {step > 0 && (
                  <Button variant="outlined" disabled={busy} onClick={() => { setAttempted(false); setStep(step - 1); }}>
                    مرحله قبل
                  </Button>
                )}
                <Button variant="outlined" disabled={busy} onClick={() => select(null)}>
                  بازگشت به فرصت‌ها
                </Button>
              </Stack>
            </Stack>
          </form>
        ) : (
          <>
            <Typography sx={{ whiteSpace: "pre-line" }}>
              {page.introduction}
            </Typography>
            <Typography variant="h5">فرصت‌های شغلی فعال</Typography>
            {page.openings.length === 0 && (
              <Typography>در حال حاضر فرصت شغلی فعالی نداریم.</Typography>
            )}
            {page.openings.map((o) => (
              <Card variant="outlined" key={o.id}>
                <CardContent>
                  <Stack spacing={1}>
                    <Typography variant="h6">{o.title}</Typography>
                    <Typography color="text.secondary">
                      {o.site_name} · مهلت ثبت تا {o.ends}
                    </Typography>
                    <OpeningDescription opening={o} />
                    <Button
                      variant="contained" sx={{ alignSelf: "start" }}
                      disabled={!o.forms.length} onClick={() => select(o)}
                    >
                      مشاهده و ثبت درخواست
                    </Button>
                  </Stack>
                </CardContent>
              </Card>
            ))}
            {general.forms.length > 0 ? <Card variant="outlined">
              <CardContent>
                <Typography variant="h6">همکاری عمومی</Typography>
                <Typography my={1}>
                  برای ارسال درخواست مستقل از فرصت‌های شغلی، این فرم را تکمیل
                  کنید.
                </Typography>
                <Button variant="outlined" onClick={() => select(general)}>
                  ثبت درخواست همکاری عمومی
                </Button>
              </CardContent>
            </Card> : <Typography color="text.secondary">هنوز فرم همکاری عمومی منتشر نشده است.</Typography>}
          </>
        )}
      </Stack>
    </Container>
  );
}
