import { useEffect, useRef, useState } from "react";
import { Box, Button, Dialog, IconButton, Stack, Typography, useMediaQuery } from "@mui/material";
import EmployeeAvatar from "./EmployeeAvatar";
import BirthdayReactionBar from "./BirthdayReactionBar";
import { playBirthdayCelebration } from "./birthdayCelebration";

function Celebration() {
  const layer = useRef(null);
  useEffect(() => playBirthdayCelebration(layer.current), []);
  return <Box ref={layer} aria-hidden="true" sx={{ position: "absolute", inset: 0, overflow: "hidden", pointerEvents: "none" }} />;
}

export default function BirthdayStories({ people, onChanged }) {
  const [activeId, setActiveId] = useState(null);
  const [seen, setSeen] = useState(() => new Set());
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
    setSeen(previous => new Set(previous).add(person.id));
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
    if (Math.abs(dx) >= 40 && Math.abs(dx) > 1.4 * Math.abs(event.clientY - start.y)) {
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
      aria-labelledby="birthday-story-title" PaperProps={{ sx: { position: "relative", borderRadius: small ? 0 : 3, overflow: "hidden" } }}>
      <Box sx={{ overflowY: "auto", minHeight: 0 }}>
        <Box onPointerDown={startSwipe} onPointerUp={endSwipe} onPointerCancel={() => { swipe.current = null; }}
          sx={{ background: "linear-gradient(145deg,#173552,#246878)", color: "white", p: 2.5,
            textAlign: "center", touchAction: "pan-y", userSelect: "none" }}>
          <Stack direction="row" alignItems="center" gap={1}>
            <IconButton aria-label="بستن" onClick={() => setActiveId(null)} sx={{ color: "inherit" }}>×</IconButton>
            <Typography variant="caption" sx={{ flex: 1 }}>{(index+1).toLocaleString("fa-IR")} از {people.length.toLocaleString("fa-IR")}</Typography>
            <IconButton aria-label="همکار قبلی" disabled={!index} onClick={() => open(people[index-1])} sx={{ color: "inherit" }}>→</IconButton>
            <IconButton aria-label="همکار بعدی" disabled={index===people.length-1} onClick={() => open(people[index+1])} sx={{ color: "inherit" }}>←</IconButton>
          </Stack>
          <Stack alignItems="center" gap={1} sx={{ py: 3 }}>
            <Typography aria-hidden="true" fontSize={42}>🎂</Typography>
            <EmployeeAvatar key={active.id} employeeId={active.id} hasPhoto={active.has_photo} size={68} />
            <Typography id="birthday-story-title" variant="h6">{active.first_name} {active.last_name}</Typography>
            {active.department_name && <Typography variant="body2">{active.department_name}</Typography>}
            <Typography fontWeight={700}>تولدت مبارک!</Typography>
          </Stack>
        </Box>
        <Box sx={{ p: 2 }}>
          <Typography variant="subtitle2">{self ? "تبریک‌های همکاران" : "با یک لمس تبریک بگو"}</Typography>
          {self && !active.reactors?.length && <Typography variant="caption">هنوز تبریکی ثبت نشده است.</Typography>}
          <BirthdayReactionBar key={active.id} person={active} onChanged={onChanged} />
        </Box>
      </Box>
      {self && <Celebration key={active.id} />}
    </Dialog>}
  </>;
}
