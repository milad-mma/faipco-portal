import { useEffect, useRef } from "react";

const SLIDE_MS = 8000;

export default function StoryClock({ paused, advance }) {
  const fill = useRef(null);
  const elapsed = useRef(0);
  const next = useRef(advance);
  next.current = advance;
  useEffect(() => {
    if (paused) return;
    let frame;
    let started = performance.now();
    function tick(now) {
      if (document.hidden) { started = now; frame = requestAnimationFrame(tick); return; }
      elapsed.current = Math.min(SLIDE_MS, elapsed.current + now - started);
      started = now;
      fill.current.style.transform = "scaleX(" + elapsed.current / SLIDE_MS + ")";
      if (elapsed.current >= SLIDE_MS) next.current();
      else frame = requestAnimationFrame(tick);
    }
    function resetBaseline() { started = performance.now(); }
    document.addEventListener("visibilitychange", resetBaseline);
    frame = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(frame); document.removeEventListener("visibilitychange", resetBaseline); };
  }, [paused]);
  return <div aria-label="زمان نمایش استوری" style={{height:3,background:"#ffffff48",borderRadius:4,overflow:"hidden"}}>
    <div ref={fill} style={{height:"100%",background:"white",transformOrigin:"right",transform:"scaleX(0)"}} />
  </div>;
}
