import { useEffect, useRef, useState } from "react";
import { Box, Button, Dialog, IconButton, Stack, Typography, useMediaQuery } from "@mui/material";
import EmployeeAvatar from "./EmployeeAvatar";
import BirthdayReactionBar from "./BirthdayReactionBar";
import { playBirthdayCelebration } from "./birthdayCelebration";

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
  const sheetTouch = useRef(null);
  const sheetSwiped = useRef(false);
  const small = useMediaQuery(theme => theme.breakpoints.down("sm"));
  const drag = useRef(null);
  const dragged = useRef(false);
  const swipe = useRef(null);
  const index = people.findIndex(person => person.id === activeId);
  const active = people[index];
  const self = active?.is_self;

  function open(person) {
    if (!person) return;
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

  function startSwipe(event) {
    if (!event.isPrimary || event.button !== 0 || event.target.closest("button")) return;
    swipe.current = { id: event.pointerId, x: event.clientX, y: event.clientY };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function endSwipe(event) {
    const start = swipe.current;
    swipe.current = null;
    if (start?.id !== event.pointerId) return;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    if (Math.abs(dy) >= 32 && Math.abs(dy) > 1.2 * Math.abs(dx)) {
      setExpanded(dy < 0);
      return;
    }
    if (Math.max(Math.abs(dx), Math.abs(dy)) < 9) {
      const rect = event.currentTarget.getBoundingClientRect();
      const x = (start.x - rect.left) / rect.width;
      if (x < 0.33) open(people[index + 1]);
      if (x > 0.67) open(people[index - 1]);
      return;
    }
    if (Math.abs(dx) >= 40 && Math.abs(dx) > 1.2 * Math.abs(dy)) {
      open(people[index + (dx < 0 ? 1 : -1)]);
    }
  }

  return <>
    <Box aria-label="متولدین امروز" onPointerDown={startDrag} onPointerMove={moveDrag}
      onPointerUp={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }}
      onClickCapture={event => { if (dragged.current && event.detail) event.stopPropagation(); }}
      sx={{ display: "flex", minWidth: 0, gap: 1, overflowX: "auto", overflowY: "hidden",
        userSelect: "none", cursor: "grab", scrollbarWidth: "none", "&::-webkit-scrollbar": { display: "none" } }}>
      {people.map(person => <Button key={person.id} onClick={() => open(person)} sx={{
        color: "text.primary", flex: "0 0 78px", width: 78, px: 0.25, py: 0.5,
        flexDirection: "column", gap: 0.4, cursor: "inherit",
      }}>
        <Box sx={{ p: "3px", borderRadius: "50%", background: seen.has(person.id) ? "#9caeb4" : "linear-gradient(45deg,#ecab53,#cb6194,#6a62c3)" }}>
          <Box sx={{ bgcolor: "background.paper", p: "2px", borderRadius: "50%" }}>
            <EmployeeAvatar employeeId={person.id} hasPhoto={person.has_photo} size={48} />
          </Box>
        </Box>
        <Typography component="span" noWrap sx={{ maxWidth: "100%", fontSize: 12 }}>{person.first_name} {person.last_name}</Typography>
        <Typography component="span" color="text.secondary" noWrap sx={{ maxWidth: "100%", fontSize: 10 }}>{person.department_name}</Typography>
      </Button>)}
    </Box>
    {active && <Dialog open fullScreen={small} fullWidth maxWidth="xs" onClose={() => setActiveId(null)}
      aria-labelledby="birthday-story-title" PaperProps={{ sx: { height: small ? "100dvh" : "min(760px,88dvh)", position: "relative", borderRadius: small ? 0 : 3, overflow: "hidden" } }}>

        <Box onPointerDown={startSwipe} onPointerUp={endSwipe} onPointerCancel={() => { swipe.current = null; }}
          sx={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column", background: "radial-gradient(ellipse at 16% 75%,#2b777b,transparent 65%),linear-gradient(145deg,#173552,#234f74)", color: "white", px: 2, pt: 1,
            textAlign: "center", touchAction: "none", userSelect: "none" }}>
          <Stack direction="row" alignItems="center" gap={1}>
            <IconButton aria-label="بستن" onClick={() => setActiveId(null)} sx={{ color: "inherit" }}>×</IconButton>
            <Typography variant="caption" sx={{ flex: 1 }}>{(index+1).toLocaleString("fa-IR")} از {people.length.toLocaleString("fa-IR")}</Typography>
            <IconButton aria-label="همکار قبلی" disabled={!index} onClick={() => open(people[index-1])} sx={{ color: "inherit" }}>→</IconButton>
            <IconButton aria-label="همکار بعدی" disabled={index===people.length-1} onClick={() => open(people[index+1])} sx={{ color: "inherit" }}>←</IconButton>
          </Stack>
          <Stack alignItems="center" justifyContent="center" gap={0.5} sx={{ flex: 1, minHeight: 0, pb: 1 }}>
            <Box sx={{ border: "3px solid #fff8", borderRadius: "50%", overflow: "hidden", background: "#d5e5e8" }}>
              <EmployeeAvatar key={active.id} employeeId={active.id} hasPhoto={active.has_photo}
                size={expanded ? "clamp(42px,13dvh,120px)" : "clamp(90px,22dvh,170px)"} />
            </Box>
            <Typography id="birthday-story-title" variant="h6">{active.first_name} {active.last_name}</Typography>
            {active.department_name && <Typography variant="body2">{active.department_name}</Typography>}
            <Typography fontWeight={700}>تولدت مبارک!</Typography>
          </Stack>
        </Box>
      <Box component="section" aria-label="پنل تبریک" sx={{
        height: expanded ? "50%" : self ? 62 : 115, boxSizing: "border-box", flexShrink: 0,
        bgcolor: "background.paper", px: 1.5, pb: 1, display: "flex", flexDirection: "column",
        transition: "height .22s ease", "@media (prefers-reduced-motion: reduce)": { transition: "none" },
      }}
        onClickCapture={event => { if (sheetSwiped.current && event.detail) { event.stopPropagation(); sheetSwiped.current = false; } }}
        onPointerDownCapture={() => { sheetSwiped.current = false; }}
        onTouchStart={event => {
          const point = event.touches[0];
          const scroll = event.currentTarget.querySelector("[data-reactions]");
          sheetTouch.current = { x: point.clientX, y: point.clientY, canClose: !scroll.contains(event.target) || scroll.scrollTop <= 1 };
        }}
        onTouchEnd={event => {
          const start = sheetTouch.current;
          sheetTouch.current = null;
          if (!start) return;
          const point = event.changedTouches[0], dy = point.clientY - start.y;
          if (Math.abs(dy) > 32 && Math.abs(dy) > 1.2 * Math.abs(point.clientX-start.x) && (dy < 0 || start.canClose)) {
            sheetSwiped.current = true;
            setExpanded(dy < 0);
          }
        }} onTouchCancel={() => { sheetTouch.current = null; }}>
        <Button aria-expanded={expanded} onClick={() => setExpanded(value => !value)}
          sx={{ alignSelf: "center", flexShrink: 0, color: "text.primary", display: "flex", flexDirection: "column", gap: .5, touchAction: "none" }}>
          <Box component="span" sx={{ width: 32, height: 4, borderRadius: 3, bgcolor: "text.disabled" }} />
          {expanded || self ? "تبریک‌های همکاران" : "با یک لمس تبریک بگو"}
        </Button>
        <Box data-reactions sx={{ overflowY: expanded ? "auto" : "hidden", minHeight: 0, overscrollBehavior: "contain" }}>
          <BirthdayReactionBar key={active.id} person={active} onChanged={onChanged} expanded={expanded} onExpand={() => setExpanded(true)} />
        </Box>
      </Box>
      {self && <Celebration key={active.id} />}
    </Dialog>}
  </>;
}
