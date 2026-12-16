import { useEffect, useMemo, useState } from "react";
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Box, Button, Checkbox, Chip,
  CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  MenuItem, Stack, TextField, Typography,
} from "@mui/material";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import { Link } from "react-router-dom";
import { apiClient } from "../api/client";
import { useAuth } from "../context/AuthContext";

const url = "/performance/periods/form-rules";
const fa = n => n.toLocaleString("fa-IR");
const norm = s => s.toLowerCase().replace(/ي/g,"ی").replace(/ك/g,"ک").replace(/[۰-۹]/g,c=>"۰۱۲۳۴۵۶۷۸۹".indexOf(c)).trim();
const failure = e => typeof e.response?.data?.detail === "string" ? e.response.data.detail : "ارتباط با سرور برقرار نشد.";

function Picker({ forms, value, change, personal, label }) {
  return <TextField size="small" select fullWidth label={label} value={value ?? ""} SelectProps={{displayEmpty:true}} InputLabelProps={{shrink:true}}
    error={!!value && !forms.has(value)} onChange={e => change(e.target.value || null)}>
    <MenuItem value="">{personal ? "پیروی از فرم سمت" : "بدون تخصیص"}</MenuItem>
    {value && !forms.has(value) && <MenuItem disabled value={value}>فرم غیرفعال یا خارج از سایت</MenuItem>}
    {[...forms].map(([id,title]) => <MenuItem key={id} value={id}>{title}</MenuItem>)}
  </TextField>;
}

function Editor({ siteId, data, reload, dirty, setDirty }) {
  const [changes,setChanges] = useState({});
  const [search,setSearch] = useState("");
  const [onlyMissing,setOnlyMissing] = useState(false);
  const [selected,setSelected] = useState([]);
  const [bulk,setBulk] = useState(null);
  const [detail,setDetail] = useState(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [personalOnly,setPersonalOnly] = useState(false);
  const forms = useMemo(()=>new Map(data.forms.map(f=>[f.id,f.title])),[data]);
  const rules = {...data.rules,...changes};
  const effective = e => rules[e.personal] ?? rules[e.key];
  const missing = e => !e.outgoing && !e.exempt && !forms.has(effective(e));
  const count = data.people.filter(missing).length;
  function change(keys,value) {
    const next = {...changes};
    for (const k of keys) {
      if ((data.rules[k] ?? null) === value) delete next[k];
      else next[k] = value;
    }
    setChanges(next);
    setDirty(Object.keys(next).length > 0);
  }
  const departments = new Map();
  const groups = new Map();
  for (const e of data.people) {
    if (e.incoming) continue;
    const key = e.key || "unknown-" + e.dept;
    if (!departments.has(e.dept)) departments.set(e.dept,{name:e.department,positions:[]});
    if (!groups.has(key)) {
      const group={key,rule:e.key,title:e.dept ? e.title : "بدون واحد",code:e.dept ? e.position : null,people:[]};
      groups.set(key,group);
      departments.get(e.dept).positions.push(group);
    }
    groups.get(key).people.push(e);
  }
  for (const g of groups.values()) if (g.people.every(e=>e.outgoing)) g.rule=null;
  const filter = norm(search);
  const incoming=data.people.filter(e=>e.incoming && (!onlyMissing || missing(e)) &&
    (!personalOnly || rules[e.personal]) && norm([e.site,e.name,e.code,e.department,e.title].join(" ")).includes(filter));
  function matches(g,d) {
    return (!onlyMissing || g.people.some(missing)) &&
      (!personalOnly || g.people.some(e=>rules[e.personal])) &&
      (!filter || norm([d.name,g.title,g.code].join(" ")).includes(filter) ||
        g.people.some(e=>norm(e.name+" "+e.code).includes(filter)));
  }
  function toggle(keys,add) {
    setSelected(old=>add ? [...new Set([...old,...keys])] : old.filter(k=>!keys.includes(k)));
  }
  async function save() {
    setBusy(true);
    setError("");
    try {
      await apiClient.put(url,changes,{params:{site_id:siteId}});
      setDirty(false);
      reload();
    } catch(e) {setError(failure(e));setBusy(false);}
  }
  const current=groups.get(detail);
  return <Stack spacing={2}>
    <Stack direction="row" gap={1} flexWrap="wrap">
      <Chip label={fa(data.people.length)+" نفر فعال"} />
      <Chip color={count ? "error":"success"} label={fa(count)+" نفر مشمول بدون فرم"} />
      <Chip label={fa(data.people.filter(e=>rules[e.personal]).length)+" فرم شخصی"} />
    </Stack>
    {!forms.size && <Alert severity="warning">برای این سایت فرم فعال وجود ندارد. ابتدا فرم ارزیابی را فعال کنید.</Alert>}
    <Stack direction={{xs:"column",md:"row"}} gap={1}>
      <TextField size="small" label="جست‌وجوی واحد، سمت، نام یا کد پرسنلی" value={search}
        onChange={e=>setSearch(e.target.value)} sx={{flex:1}}/>
      <FormControlLabel control={<Checkbox checked={onlyMissing} onChange={e=>setOnlyMissing(e.target.checked)}/>} label="فقط بدون فرم" />
      <FormControlLabel control={<Checkbox checked={personalOnly} onChange={e=>setPersonalOnly(e.target.checked)}/>} label="دارای فرم شخصی" />
    </Stack>
    {!!selected.length && <Stack direction={{xs:"column",sm:"row"}} gap={1} alignItems="center">
      <Picker forms={forms} label="فرم گروهی" value={bulk} change={setBulk}/>
      <Button sx={{flexShrink:0}} variant="outlined" disabled={!bulk} onClick={()=>{change(selected,bulk);setSelected([]);}}>اعمال روی {fa(selected.length)} سمت</Button>
      <Button onClick={()=>setSelected([])}>لغو</Button>
    </Stack>}
    <Box>
      {!!incoming.length && <Box sx={{mb:2,p:2,border:1,borderColor:"divider",borderRadius:2}}>
        <Typography variant="subtitle1" fontWeight={700}>ارزیابی بین‌سایتی</Typography>
        {incoming.map(e=><Stack key={e.id} direction={{xs:"column",md:"row"}} alignItems="center" spacing={2} sx={{mt:2}}>
          <Box sx={{width:"100%"}}>
            <Typography>{e.name} ({e.code})</Typography>
            <Typography variant="body2" color={missing(e)?"error":"text.secondary"}>{e.site} · {e.department} · {e.title}{e.exempt?" · معاف":missing(e)?" · بدون فرم":""}</Typography>
          </Box>
          <Picker forms={forms} label="فرم ارزیابی فرد" value={rules[e.personal]} change={v=>change([e.personal],v)}/>
        </Stack>)}
      </Box>}
      {!incoming.length && ![...departments.values()].some(d=>d.positions.some(g=>matches(g,d))) && <Alert severity="info">موردی پیدا نشد.</Alert>}
      {[...departments].map(([id,d])=>{
        const visible=d.positions.filter(g=>matches(g,d));
        if (!visible.length) return null;
        const keys=visible.map(g=>g.rule).filter(Boolean);
        const incomplete=d.positions.filter(g=>g.people.some(missing)).length;
        return <Accordion key={id ?? "unknown"} disableGutters variant="outlined" TransitionProps={{unmountOnExit:true}}>
          <AccordionSummary expandIcon={<ExpandMoreIcon/>}>
            <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
              <Typography fontWeight={700}>{d.name}</Typography>
              <Typography color="text.secondary" variant="body2">{fa(d.positions.length)} سمت · {fa(d.positions.reduce((n,g)=>n+g.people.length,0))} نفر</Typography>
              {incomplete>0 && <Chip size="small" color="warning" label={fa(incomplete)+" ردیف ناقص"}/>}
            </Stack>
          </AccordionSummary>
          <AccordionDetails>
            {!!keys.length && <FormControlLabel control={<Checkbox checked={keys.every(k=>selected.includes(k))}
              onChange={e=>toggle(keys,e.target.checked)}/>} label="انتخاب همه سمت‌های نمایش داده شده در این واحد"/>}
            {visible.map(g=><Box key={g.key} sx={{display:"grid",gap:1,alignItems:"center",py:1.5,borderTop:1,borderColor:"divider",gridTemplateColumns:{xs:"1fr",md:"1fr 1fr auto"}}}>
              <Stack direction="row" alignItems="center">
                <Checkbox disabled={!g.rule} checked={selected.includes(g.rule)} onChange={e=>toggle([g.rule],e.target.checked)} inputProps={{"aria-label":g.title}}/>
                <Box><Typography>{g.title} {g.code && " · "+g.code}</Typography>
                  {g.people.some(missing) && <Typography color="error" variant="caption">{fa(g.people.filter(missing).length)} نفر بدون فرم</Typography>}
                </Box>
              </Stack>
              {g.people.every(e=>e.outgoing) ? <Chip label="تخصیص در سایت دیگر"/> : g.rule ? <Picker label="فرم سمت" forms={forms} value={rules[g.rule]} change={v=>change([g.rule],v)}/> :
                <Typography variant="body2">اطلاعات سازمانی ناقص است. از فرم شخصی استفاده کنید.</Typography>}
              <Button onClick={()=>setDetail(g.key)}>{fa(g.people.length)} نفر · فرم شخصی</Button>
            </Box>)}
          </AccordionDetails>
        </Accordion>;
      })}
    </Box>
    {!!Object.keys(data.unused).length && <Accordion variant="outlined">
      <AccordionSummary expandIcon={<ExpandMoreIcon/>}>تخصیص‌های بدون پرسنل فعال ({fa(Object.keys(data.unused).length)})</AccordionSummary>
      <AccordionDetails>{Object.entries(data.unused).map(([k,label])=>
        <Stack key={k} direction="row" alignItems="center" justifyContent="space-between">
          <Typography>{label} · {forms.get(data.rules[k]) || "غیرفعال"}</Typography>
          <Button onClick={()=>change([k],rules[k]?null:data.rules[k])}>{rules[k]?"لغو تخصیص":"بازگردانی"}</Button>
        </Stack>)}</AccordionDetails>
    </Accordion>}
    <Stack sx={{position:"sticky",bottom:0,bgcolor:"background.paper",p:1,zIndex:2}} gap={1}>
      {error && <Alert severity="error">{error}</Alert>}
      <Stack direction="row" gap={1}>
        <Button variant="contained" disabled={!dirty||busy} onClick={save}>ذخیره تغییرات ({fa(Object.keys(changes).length)})</Button>
        {dirty && <Button disabled={busy} onClick={()=>{setChanges({});setDirty(false);}}>انصراف</Button>}
      </Stack>
    </Stack>
    {current && <Dialog open onClose={()=>setDetail(null)} fullWidth maxWidth="sm">
      <DialogTitle>{current.title} · فرم شخصی</DialogTitle>
      <DialogContent dividers>
        <Alert severity="info">فرم شخصی تا زمان لغو بر فرم سمت اولویت دارد. برای لغو، «پیروی از فرم سمت» را انتخاب کنید. تغییرات را در فهرست اصلی ذخیره کنید.</Alert>
        {current.people.map(e=><Box key={e.id} sx={{py:1.5}}>
          <Typography fontWeight={700}>{e.name} · {e.code} {e.exempt && " · معاف"}</Typography>
          {e.outgoing ? <Chip label={"تعیین فرم در "+e.owner_name}/> : <>
          <Typography color={missing(e)?"error":"text.secondary"} variant="body2" sx={{mb:1}}>فرم مؤثر · {forms.get(effective(e)) || "تعیین نشده"}</Typography>
          <Picker forms={forms} personal label="فرم شخصی" value={rules[e.personal]} change={v=>change([e.personal],v)}/></>}
        </Box>)}
      </DialogContent>
      <DialogActions><Button onClick={()=>setDetail(null)}>بازگشت به فهرست</Button></DialogActions>
    </Dialog>}
  </Stack>;
}

export default function EvaluationMappingsPage(){
  const {user}=useAuth();
  const [sites,setSites]=useState(null);
  const [site,setSite]=useState("");
  const [data,setData]=useState(null);
  const [error,setError]=useState("");
  const [dirty,setDirty]=useState(false);
  const [version,reload]=useState(0);
  useEffect(()=>{
    apiClient.get("/sites/my-accessible",{params:{permission:"performance.assignments.manage",include_unrestricted_sites:true}})
      .then(({data})=>{const active=data.sites.filter(s=>s.is_active);setSites(active);if(active.length===1)setSite(active[0].id);})
      .catch(e=>setError(failure(e)));
  },[]);
  useEffect(()=>{
    if (!site) return;
    let active=true;
    setData(null);setError("");
    apiClient.get(url,{params:{site_id:site}}).then(r=>{if(active)setData(r.data);})
      .catch(e=>{if(active)setError(failure(e));});
    return ()=>{active=false;};
  },[site,version]);
  useEffect(()=>{
    if (!dirty) return;
    const leave=e=>{e.preventDefault();e.returnValue="";};
    window.addEventListener("beforeunload",leave);
    return ()=>window.removeEventListener("beforeunload",leave);
  },[dirty]);
  return <Stack spacing={2}>
    <Typography variant="h5" fontWeight={700}>تخصیص فرم‌های ارزیابی</Typography>
    <Typography color="text.secondary">برای هر سمت در هر واحد یک فرم فعال انتخاب کنید. تغییرات فقط در دوره‌های بعدی اعمال می‌شوند.</Typography>
    <Stack direction="row" gap={1}>
      <TextField fullWidth size="small" select label="سایت" value={site} disabled={dirty}
        onChange={e=>{setData(null);reload(0);setSite(e.target.value);}}>
        {(sites||[]).map(s=><MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>)}
      </TextField>
      {user?.can_manage_performance_periods && <Button disabled={dirty} sx={{flexShrink:0}} component={Link} to="/performance/periods">دوره‌های ارزیابی</Button>}
    </Stack>
    {error && <Alert severity="error">{error}</Alert>}
    {sites?.length===0 && <Alert severity="info">سایت فعالی برای تخصیص فرم در دسترس نیست.</Alert>}
    {(!sites || site && !data) && !error && <CircularProgress size={24}/>}
    {version>0 && !dirty && !error && <Alert severity="success">تغییرات ذخیره شد.</Alert>}
    {data && <Editor key={site+"-"+version} siteId={site} data={data} reload={()=>reload(v=>v+1)} dirty={dirty} setDirty={setDirty}/>}
  </Stack>;
}
