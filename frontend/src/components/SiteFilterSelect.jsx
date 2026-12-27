import { createContext, useContext, useEffect, useState } from "react";
import { Alert, Button, LinearProgress, MenuItem, TextField } from "@mui/material";
import { fetchSiteOptions } from "../api/sites";
import { useReadScope } from "../context/AuthContext";

const Choices = createContext(null);

// The query is bound to the permission and viewer. A failed request never
// emits onChange(null), nor does it mean the user has unrestricted access.
export function useSiteChoices(permission, enabled = true) {
  const scope = useReadScope();
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState(null);
  const key = JSON.stringify([scope, permission, attempt]);
  useEffect(() => {
    if (!enabled) {
      setResult(null);
      return;
    }
    let active = true;
    fetchSiteOptions(permission).then(sites => {
      if (!Array.isArray(sites) || sites.some(s => !Number.isInteger(s?.id))) throw Error("Invalid sites");
      if (active) setResult({ key, sites });
    }).catch(err => {
      if (active) setResult({ key, error: err.response?.status === 403
        ? "اجازهٔ دریافت فهرست سایت‌ها را ندارید."
        : "دریافت فهرست سایت‌ها ناموفق بود." });
    });
    return () => { active = false; };
  }, [enabled, key, permission]);
  const current = enabled && result?.key === key ? result : null;
  const sites = current?.sites ?? [];
  const ready = sites.length > 0;
  const retry = () => setAttempt(n => n + 1);
  const status = !current ? <LinearProgress aria-label="دریافت سایت‌ها" sx={{ minWidth: 160 }} />
    : !ready ? <Alert severity={current.error ? "error" : "info"}
        action={<Button color="inherit" onClick={retry}>تلاش دوباره</Button>}>
        {current.error || "سایتی برای این بخش در دسترس نیست."}
      </Alert> : null;
  const accepts = value => ready && (value == null || value === "" || sites.some(s => s.id === Number(value)));
  return { permission, sites, status, accepts, key };
}

// Mount only the report/tab that depends on the verified list. Other tabs,
// such as bank definitions and insurance settings, remain independent.
export function SiteFilterScope({ permission, children }) {
  const options = useSiteChoices(permission);
  const selection = useState(null);
  if (options.status) return options.status;
  if (!options.accepts(selection[0])) {
    return <SiteFilterSelect permission={permission} choices={options} value={selection[0]} onChange={selection[1]} />;
  }
  return <Choices.Provider key={options.key} value={{ ...options, selection }}>{children}</Choices.Provider>;
}

export function useReportSite() {
  return useContext(Choices).selection;
}

export function useReportSites() {
  return useContext(Choices).sites;
}

export default function SiteFilterSelect({ value, onChange, permission, choices, size = "small", sx }) {
  const inherited = useContext(Choices);
  const options = choices ?? inherited;
  if (!options || options.permission !== permission) return <Alert severity="error">فهرست سایت‌ها معتبر نیست.</Alert>;
  if (options.status) return options.status;
  const valid = options.accepts(value);
  return (
    <TextField
      select label="سایت" size={size}
      value={valid ? value ?? "" : "invalid"}
      error={!valid}
      helperText={!valid ? "سایت قبلی در دسترس نیست. دوباره انتخاب کنید." : undefined}
      onChange={e => {
        const next = e.target.value === "" ? null : Number(e.target.value);
        if (options.accepts(next)) onChange(next);
      }}
      sx={{ minWidth: 180, ...sx }}
    >
      {!valid && <MenuItem disabled value="invalid">انتخاب سایت</MenuItem>}
      <MenuItem value="">همه سایت‌ها</MenuItem>
      {options.sites.map(site => <MenuItem key={site.id} value={site.id}>{site.name}</MenuItem>)}
    </TextField>
  );
}
