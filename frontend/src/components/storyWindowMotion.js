// Measure in viewport coordinates. The dialog stays in layout while its visual bounds animate.
export function avatarFrame(paper, ring) {
  const rect = paper.getBoundingClientRect();
  const avatar = ring.getBoundingClientRect();
  return {
    transform: `translate(${avatar.left - rect.left}px,${avatar.top - rect.top}px) scale(${avatar.width / rect.width},${avatar.height / rect.height})`,
    borderRadius: "50%",
  };
}

export const fullFrame = { transform: "translate(0px,0px) scale(1)", borderRadius: "0%" };

export function dragFrame(dx, dy, height) {
  const progress = Math.min(1, Math.max(0, dy) / (height * 0.7));
  const scale = 1 - 0.38 * progress;
  return {
    transform: `translate(calc(${(1 - scale)*50}% + ${dx * .32}px),${Math.max(0, dy)*.8}px) scale(${scale})`,
    borderRadius: `${progress*9}%`,
  };
}

// Copy the real thumbnail (canvas is not copied by cloneNode) into the circular end of the morph.
export function avatarOverlay(paper, ring, entering, duration) {
  const source = ring.querySelector("canvas");
  const overlay = document.createElement("div");
  Object.assign(overlay.style, {position:"absolute",inset:"0",zIndex:"2",pointerEvents:"none",
    overflow:"hidden",background:"#d5e5e8",display:"grid",placeItems:"center",color:"#56717e"});
  if (source && getComputedStyle(source).display !== "none" && source.width) {
    const copy = document.createElement("canvas");
    copy.width = 128; copy.height = 128;
    copy.getContext("2d")?.drawImage(source,0,0,copy.width,copy.height);
    Object.assign(copy.style,{width:"100%",height:"100%"});
    overlay.append(copy);
  } else {
    const icon = ring.querySelector("svg")?.cloneNode(true);
    if (icon) overlay.append(icon);
  }
  if (entering) {
    const arc = document.createElement("div");
    Object.assign(arc.style,{position:"absolute",inset:"1%",borderRadius:"50%",pointerEvents:"none",
      background:"conic-gradient(#ffad51, #d34eb8 85deg, transparent 145deg, #855cdc 215deg, transparent 325deg)",
      mask:"radial-gradient(closest-side,transparent 89%,black 91%)"});
    overlay.append(arc);
    arc.animate([{transform:"rotate(0deg)"},{transform:"rotate(140deg)"}],{duration,fill:"both"});
  }
  paper.append(overlay);
  const frames = entering ? [{opacity:1},{opacity:0,offset:.42},{opacity:0}] :
    [{opacity:0},{opacity:0,offset:.55},{opacity:1}];
  const animation = overlay.animate(frames,{duration,fill:"both"});
  if (entering) animation.onfinish = () => overlay.remove();
  animation.oncancel = () => overlay.remove();
  return animation;
}
