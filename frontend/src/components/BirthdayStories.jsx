import { useCallback, useEffect, useRef, useState } from "react";
import { Box, Button, Dialog, IconButton, Stack, Typography, useMediaQuery } from "@mui/material";
import EmployeeAvatar from "./EmployeeAvatar";
import BirthdayReactionBar from "./BirthdayReactionBar";
import { playBirthdayCelebration } from "./birthdayCelebration";

import { avatarFrame, avatarOverlay, dragFrame, fullFrame } from "./storyWindowMotion";
import StoryClock from "./StoryClock";
import { fetchBirthdayPhotoThumbnailBlob } from "../api/employees";
import { swrAbortable } from "../api/swrCache";

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const SLIDE_TRANSITION_MS = 240;

function StoryFace({ person, slide, compact, angle, depth, moving, current, loading }) {
  return <Box aria-hidden={!current} style={{
    transform: "translateZ(-" + depth + "px) rotateY(" + angle + "deg) translateZ(" + depth + "px)",
    transition: moving ? "transform " + SLIDE_TRANSITION_MS + "ms ease-out" : "none",
  }} sx={{ position:"absolute", inset:0, backfaceVisibility:"hidden", display:"grid", alignContent:"center",
    justifyItems:"center", gap:.5, pt:5, pb:1, px:2, boxSizing:"border-box", pointerEvents:"none",
    background:"radial-gradient(ellipse at 16% 75%,#2b777b,transparent 65%),linear-gradient(145deg,#173552,#234f74)" }}>
    <Box sx={{ position:"relative", ...(loading ? {
      "&::after":{content:'""',position:"absolute",inset:0,borderRadius:"50%",border:"3px solid transparent",borderTopColor:"#ffad51",borderRightColor:"#d15ac5",animation:"photoSpin .6s linear infinite"},
      "@keyframes photoSpin":{to:{transform:"rotate(360deg)"}},
      "@media(prefers-reduced-motion: reduce)":{"&::after":{animation:"none"}}
    } : {}), border:"3px solid #fff8", borderRadius:"50%", overflow:"hidden", background:"#d5e5e8" }}>
      <EmployeeAvatar employeeId={person.id} hasPhoto={person.has_photo}
        size={compact ? "clamp(42px,13dvh,120px)" : "clamp(90px,22dvh,170px)"} />
    </Box>
    <Typography id={current ? "birthday-story-title" : undefined} variant="h6">{person.first_name} {person.last_name}</Typography>
    {person.department_name && <Typography variant="body2">{person.department_name}</Typography>}
    <Typography fontWeight={700}>{slide?.text || "تولدت مبارک!"}</Typography>
  </Box>;
}

const dateFormat = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Tehran" });
function loadSeen(key, day) {
  try {
    const value = JSON.parse(localStorage.getItem(key));
    return new Set(value?.day === day && Array.isArray(value.ids) ? value.ids : []);
  } catch { return new Set(); }
}

function Celebration() {
  const layer = useRef(null);
  useEffect(() => playBirthdayCelebration(layer.current), []);
  return <Box ref={layer} aria-hidden="true" sx={{ position: "absolute", inset: 0, overflow: "hidden", pointerEvents: "none" }} />;
}

export default function BirthdayStories({ people, viewerId, onChanged }) {
  const [activeId, setActiveId] = useState(null);
  const key = "faipco:birthday-stories:seen:" + viewerId;
  const today = dateFormat.format(new Date());
  const [history, setHistory] = useState(() => ({ day: today, ids: loadSeen(key, today) }));
  const seen = history.day === today ? history.ids : new Set();
  const [expanded, setExpanded] = useState(false);
  const [pending, setPending] = useState(null);
  const reduced = useMediaQuery("(prefers-reduced-motion: reduce)");
  const request = useRef(null);
  const rings = useRef(new Map());
  const paper = useRef(null);
  const motions = useRef([]);
  const launchRing = useRef(null);
  const [phase, setPhase] = useState("idle");
  const [pull, setPull] = useState(null);
  const dim = (alpha) => "rgba(0,0,0," + alpha + ")";
  const backdrop = () => paper.current?.closest(".MuiDialog-root")?.querySelector(".MuiBackdrop-root");
  function cancelMotion() {
    motions.current.forEach(animation => animation.cancel());
    motions.current = [];
  }
  function animateWindow(node, from, to, startDim, endDim, duration, done) {
    const timing = {duration, easing:"cubic-bezier(.22,.64,.32,1)", fill:"both"};
    const motion = node.animate([from,to],timing);
    motions.current.push(motion);
    const bg = backdrop();
    if (bg) motions.current.push(bg.animate([{backgroundColor:dim(startDim)},{backgroundColor:dim(endDim)}],timing));
    motion.onfinish = () => { motion.onfinish=null; done(); };
  }
  const mountPaper = useCallback(node => {
    if (!node) cancelMotion();
    paper.current = node;
    const ring = launchRing.current;
    if (!node || !ring) return;
    launchRing.current = null;
    const duration = reduced ? 70 : 250;
    const from = reduced ? {opacity:0} : avatarFrame(node,ring);
    if (!reduced) motions.current.push(avatarOverlay(node,ring,true,duration));
    animateWindow(node,from,reduced ? {opacity:1} : fullFrame,0,.56,duration,() => {
      cancelMotion(); setPhase("idle");
    });
  }, [reduced]);

  const [slide, setSlide] = useState(0);
  const [held, setHeld] = useState(false);
  const [manualPause, setManualPause] = useState(false);
  const [turn, setTurn] = useState(0);
  const [settling, setSettling] = useState(false);
  const [sheetHeight, setSheetHeight] = useState(null);
  const stage = useRef(null);
  const sheet = useRef(null);
  const animation = useRef(null);
  const frame = useRef(null);
  useEffect(() => () => { clearTimeout(animation.current); cancelAnimationFrame(frame.current); request.current?.abort(); cancelMotion(); }, []);
  async function enter(person) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    launchRing.current = rings.current.get(person.id);
    setPhase("entering");
    open(person);
    setPending(person.has_photo ? person.id : null);
    if (!person.has_photo) return;
    try {
      await swrAbortable("birthdayPhoto:" + person.id,
        signal => fetchBirthdayPhotoThumbnailBlob(person.id, signal), () => {},
        { maxAgeMs: 600000, signal: controller.signal });
    } catch { /* The avatar already handles a failed image request. */ }
    finally { if (!controller.signal.aborted) setPending(null); }
  }
  const sheetSwiped = useRef(false);

  const drag = useRef(null);
  const dragged = useRef(false);
  const swipe = useRef(null);
  const index = people.findIndex(person => person.id === activeId);
  const active = people[index];
  const self = active?.is_self;

  function open(person) {
    if (!person) return;
    setSlide(0); setTurn(0); setSettling(false); setSheetHeight(null); setHeld(false);
    setActiveId(person.id);
    setExpanded(false);
    const ids = new Set([...loadSeen(key, today), ...seen, person.id]);
    setHistory({ day: today, ids });
    try { localStorage.setItem(key, JSON.stringify({ day: today, ids: [...ids] })); } catch {}
  }

  function startDrag(event) {
    dragged.current = false;
    if (event.pointerType !== "mouse" || event.button !== 0) return;
    drag.current = { x: event.clientX, offset: event.currentTarget.scrollLeft };
  }

  function moveDrag(event) {
    if (!drag.current || event.pointerType !== "mouse") return;
    if (!event.buttons) { drag.current = null; return; }
    const distance = event.clientX - drag.current.x;
    if (!dragged.current && Math.abs(distance) < 4) return;
    if (!dragged.current) event.currentTarget.setPointerCapture(event.pointerId);
    dragged.current = true;
    event.currentTarget.scrollLeft = drag.current.offset - distance;
  }

  const collapsed = self ? 62 : 115;
  const neighbor = turn ? people[index + Math.sign(turn)] : null;
  function close() {
    const node = paper.current;
    if (!node || phase === "leaving") return;
    clearTimeout(animation.current); cancelAnimationFrame(frame.current);
    const from = {transform:getComputedStyle(node).transform,borderRadius:getComputedStyle(node).borderRadius};
    const bgColor = backdrop() && getComputedStyle(backdrop()).backgroundColor;
    const fromDim = bgColor?.startsWith("rgba") ? Number(bgColor.slice(5,-1).split(",")[3]) : .56;
    cancelMotion();
    // Measure the destination against the untransformed fullscreen dialog.
    node.style.transform = "none";
    const ring = rings.current.get(activeId);
    if (ring) {
      const strip = ring.closest("[data-story-strip]");
      const bounds = strip?.getBoundingClientRect(), pos = ring.getBoundingClientRect();
      if (bounds && (pos.left < bounds.left || pos.right > bounds.right)) strip.scrollLeft += (pos.left+pos.right-bounds.left-bounds.right)/2;
    }
    const to = ring && !reduced ? avatarFrame(node,ring) : {opacity:0};
    const duration = reduced ? 70 : 175;
    setPhase("leaving");
    if (ring && !reduced) motions.current.push(avatarOverlay(node,ring,false,duration));
    animateWindow(node,reduced ? {opacity:1} : from,to,fromDim,0,duration,() => {
      setSettling(false); setTurn(0); setHeld(false); setManualPause(false); setPull(null);
      setActiveId(null); setPhase("idle");
    });
  }
  function finishTurn(direction, commit) {
    const target = people[index + direction];
    const finish = () => {
      if (commit && target) open(target);
      else { setTurn(0); setSettling(false); }
    };
    if (reduced || !target) { finish(); return; }
    setSettling(true);
    const settle = () => {
      setTurn(commit ? direction : direction * 0.00001);
      animation.current = setTimeout(finish, SLIDE_TRANSITION_MS);
    };
    if (turn === 0 && commit) {
      setTurn(direction * 0.00001);
      frame.current = requestAnimationFrame(() => { frame.current = requestAnimationFrame(settle); });
    } else settle();
  }
  function navigate(direction, automatic = false) {
    if (settling || phase !== "idle") return;
    const following = slide + direction;
    if (following >= 0 && following < (active?.slides?.length || 1)) {
      setSlide(following); return;
    }
    if (people[index + direction]) finishTurn(direction, true);
    else if (automatic) close();
  }
  function startSwipe(event, panel) {
    if (!event.isPrimary || event.button !== 0 || settling || phase !== "idle") return;
    const scroller = sheet.current?.querySelector("[data-reactions]");
    swipe.current = { id:event.pointerId, x:event.clientX, y:event.clientY, time:performance.now(), panel,
      height:sheet.current.offsetHeight, max:sheet.current.parentElement.clientHeight / 2,
      scroll:panel && scroller?.contains(event.target) ? scroller : null,
      scrollTop:scroller?.scrollTop || 0, button:!!event.target.closest("button"), axis:null };
    setHeld(true); sheetSwiped.current=false;
    // Preserve the original click target until a drag actually starts.
    event.target.setPointerCapture(event.pointerId);
  }
  function moveSwipe(event) {
    const g=swipe.current;
    if (!g || g.id!==event.pointerId) return;
    const dx=event.clientX-g.x, dy=event.clientY-g.y;
    if (!g.axis && Math.max(Math.abs(dx),Math.abs(dy))>=5) {
      if (!g.panel && Math.abs(dx)>Math.abs(dy)) g.axis="x";
      else g.axis=!g.panel && !expanded && dy>0 ? "dismiss" : "y";
    }
    if (!g.axis) return;
    sheetSwiped.current=true;
    if (g.axis==="dismiss") { setPull({dx,dy:Math.max(0,dy)}); return; }
    if (g.axis==="x") {
      const value=-dx/stage.current.clientWidth;
      setTurn(people[index+Math.sign(value)] ? clamp(value,-1,1) : 0);
    } else {
      let offset=dy;
      if (g.scroll && expanded) {
        g.scroll.scrollTop=clamp(g.scrollTop-dy,0,g.scroll.scrollHeight-g.scroll.clientHeight);
        offset=Math.max(0,dy-g.scrollTop);
      }
      const height=clamp(g.height-offset,collapsed,g.max);
      g.lastHeight=height; setSheetHeight(height);
    }
  }
  function endSwipe(event, cancelled=false) {
    const g=swipe.current;
    if (!g || g.id!==event.pointerId) return;
    swipe.current=null; setHeld(false);
    const dx=event.clientX-g.x, dy=event.clientY-g.y;
    if (g.axis==="dismiss") {
      if (!cancelled && dy >= Math.min(110,paper.current.offsetHeight*.15)) { close(); return; }
      const node = paper.current;
      const from = {transform:getComputedStyle(node).transform,borderRadius:getComputedStyle(node).borderRadius};
      setPhase("returning"); setPull(null);
      animateWindow(node,from,fullFrame,.56*(1-clamp(dy/node.offsetHeight,0,1)),.56,reduced?0:180,() => {
        cancelMotion(); setPhase("idle");
      });
    } else if (g.axis==="y") {
      if (!cancelled && g.lastHeight!==g.height && Math.abs(dy)>28) setExpanded(dy<0);
      setSheetHeight(null);
    } else if (g.axis==="x") {
      const dir=Math.sign(-dx || turn);
      finishTurn(dir,!cancelled && Math.abs(dx)>=Math.min(70,stage.current.clientWidth*.17));
    } else if (!cancelled && !g.button && !g.panel && performance.now()-g.time<420) {
      const rect=stage.current.getBoundingClientRect(), x=(g.x-rect.left)/rect.width;
      if (x<.33) navigate(1);
      if (x>.67) navigate(-1);
    }
  }
  function gestures(panel) {
    return {
      onPointerDown:e=>startSwipe(e,panel), onPointerMove:moveSwipe,
      onPointerUp:e=>endSwipe(e), onPointerCancel:e=>endSwipe(e,true),
      onLostPointerCapture:e=>endSwipe(e,true),
      onClickCapture:e=>{if(sheetSwiped.current && e.detail){e.stopPropagation(); sheetSwiped.current=false;}},
    };
  }

  return <>
    <Box data-story-strip aria-label="متولدین امروز" onPointerDown={startDrag} onPointerMove={moveDrag}
      onPointerUp={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }}
      onClickCapture={event => { if (dragged.current && event.detail) event.stopPropagation(); }}
      sx={{ display: "flex", minWidth: 0, gap: 1, overflowX: "auto", overflowY: "hidden",
        userSelect: "none", cursor: "grab", scrollbarWidth: "none", "&::-webkit-scrollbar": { display: "none" } }}>
      {people.map(person => <Button key={person.id} onClick={() => enter(person)} aria-busy={pending===person.id} sx={{
        color: "text.primary", flex: "0 0 78px", width: 78, px: 0.25, py: 0.5,
        flexDirection: "column", gap: 0.4, cursor: "inherit",
      }}>
        <Box ref={node=>{if(node) rings.current.set(person.id,node); else rings.current.delete(person.id);}} sx={{ position:"relative", ...((pending===person.id || (phase==="entering" && activeId===person.id)) ? {
          "&::after":{content:'""',position:"absolute",inset:-1,background:"conic-gradient(from 10deg,#faaf41 0deg,#e8439b 75deg,transparent 120deg,transparent 165deg,#8646dd 180deg,#ff7360 260deg,transparent 310deg)",mask:"radial-gradient(farthest-side,transparent calc(100% - 4px),#000 calc(100% - 3px))",borderRadius:"50%",animation:"storySpin .55s linear infinite"},
          "@keyframes storySpin":{to:{transform:"rotate(360deg)"}},
          "@media(prefers-reduced-motion: reduce)":{"&::after":{animation:"none"}}
        }:{}), p: "3px", borderRadius: "50%", background: seen.has(person.id) ? "#9caeb4" : "linear-gradient(45deg,#ecab53,#cb6194,#6a62c3)" }}>
          <Box sx={{ bgcolor: "background.paper", p: "2px", borderRadius: "50%" }}>
            <EmployeeAvatar employeeId={person.id} hasPhoto={person.has_photo} size={48} />
          </Box>
        </Box>
        <Typography component="span" noWrap sx={{ maxWidth: "100%", fontSize: 12 }}>{person.first_name} {person.last_name}</Typography>
        <Typography component="span" color="text.secondary" noWrap sx={{ maxWidth: "100%", fontSize: 10 }}>{person.department_name}</Typography>
      </Button>)}
    </Box>
    {active && <Dialog open fullScreen transitionDuration={0} BackdropProps={{style:{backgroundColor:dim(pull ? .56*(1-clamp(pull.dy/(paper.current?.offsetHeight || 1)*1.7,0,1)) : .56)}}} onClose={close}
      aria-labelledby="birthday-story-title" PaperProps={{ ref:mountPaper, style:{ transformOrigin:"0 0", ...(pull && phase!=="leaving" ? dragFrame(pull.dx,pull.dy,paper.current?.offsetHeight || window.innerHeight) : {}) }, sx:{height:"100dvh",position:"relative",overflow:"hidden"} }}>

      <Box ref={stage} {...gestures(false)} sx={{position:"relative", flex:1, minHeight:0, overflow:"hidden",
        perspective:"950px", color:"white", bgcolor:"#173552", textAlign:"center", touchAction:"none",userSelect:"none"}}>
        <StoryFace key={active.id} person={active} slide={active.slides?.[slide]} current loading={pending===active.id || phase==="entering"} compact={expanded}
          angle={reduced ? 0 : -90*turn} depth={(stage.current?.clientWidth || 0)/2} moving={settling}/>
        {neighbor && !reduced && <StoryFace key={neighbor.id} person={neighbor} slide={neighbor.slides?.[0]} compact={expanded}
          angle={90*(Math.sign(turn)-turn)} depth={stage.current.clientWidth/2} moving={settling}/>}
        <Box sx={{position:"absolute",top:8,insetInline:12}}>
          <StoryClock key={active.id+":"+slide} paused={phase!=="idle" || held || expanded || manualPause || settling} advance={()=>navigate(1,true)}/>
          <Stack direction="row" alignItems="center">
            <IconButton aria-label="بستن" onClick={close} sx={{color:"inherit"}}>×</IconButton>
            <Typography variant="caption" sx={{flex:1}}>{(index+1).toLocaleString("fa-IR")} از {people.length.toLocaleString("fa-IR")}</Typography>
            <IconButton aria-label={manualPause?"ادامه":"مکث"} onClick={()=>setManualPause(!manualPause)} sx={{color:"inherit",fontSize:16}}>{manualPause?"▶":"Ⅱ"}</IconButton>
            <IconButton aria-label="همکار قبلی" disabled={!index && !slide} onClick={()=>navigate(-1)} sx={{color:"inherit"}}>→</IconButton>
            <IconButton aria-label="همکار بعدی" disabled={index===people.length-1 && slide===(active.slides?.length || 1)-1} onClick={()=>navigate(1)} sx={{color:"inherit"}}>←</IconButton>
          </Stack>
        </Box>
      </Box>
      <Box component="section" ref={sheet} {...gestures(true)} aria-label="پنل تبریک" sx={{
        touchAction:"none", userSelect:"none", height: sheetHeight ?? (expanded ? "50%" : collapsed), boxSizing: "border-box", flexShrink: 0,
        bgcolor: "background.paper", px: 1.5, pb: 1, display: "flex", flexDirection: "column",
        transition: sheetHeight!==null ? "none" : "height .22s ease", "@media (prefers-reduced-motion: reduce)": { transition: "none" },
      }}
      >
        <Button aria-expanded={expanded} onClick={() => setExpanded(value => !value)}
          sx={{ alignSelf: "center", flexShrink: 0, color: "text.primary", display: "flex", flexDirection: "column", gap: .5, touchAction: "none" }}>
          <Box component="span" sx={{ width: 32, height: 4, borderRadius: 3, bgcolor: "text.disabled" }} />
          {expanded || self ? "تبریک‌های همکاران" : "با یک لمس تبریک بگو"}
        </Button>
        <Box data-reactions sx={{ overflowY: expanded ? "auto" : "hidden", minHeight: 0, overscrollBehavior: "contain" }}>
          <BirthdayReactionBar key={active.id} person={active} onChanged={onChanged} expanded={expanded || (sheetHeight??0)>collapsed+15} onExpand={() => setExpanded(true)} />
        </Box>
      </Box>
      {self && phase==="idle" && <Celebration key={active.id} />}
    </Dialog>}
  </>;
}
