// All particles originate at the top edge. The caller owns the overlay and its lifetime.
export function playBirthdayCelebration(layer) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const colors = ["#ffcf63", "#69e3e2", "#ffa3c1", "#c5adff"];
  const animations = [];
  const height = layer.clientHeight;
  const width = layer.clientWidth;

  function animateParticle(x, text, color, frames, duration, delay) {
    const particle = document.createElement("span");
    Object.assign(particle.style, {
      position: "absolute", top: "0", left: x + "px", fontSize: "25px",
      width: text ? "auto" : "5px", height: text ? "auto" : "11px",
      borderRadius: "3px", background: text ? "transparent" : color,
    });
    particle.textContent = text;
    layer.append(particle);
    const animation = particle.animate(frames, { duration, delay, fill: "both" });
    animation.onfinish = () => particle.remove();
    animations.push(animation);
  }

  for (let i = 0; i < 20; i++) {
    const symbol = i % 6 === 0 ? "🎈" : i % 5 === 0 ? "🌸" : "";
    animateParticle(width * ((i * 37 + 2) % 95) / 100, symbol, colors[i % 4], [
      { transform: "translateY(-32px)", opacity: 0 },
      { opacity: 1, offset: 0.14 },
      { transform: "translate(" + ((i % 5 - 2) * 13) + "px," + height + "px) rotate(" + (symbol ? 20 : 160) + "deg)", opacity: 0 },
    ], 1750 + (i % 4) * 140, (i % 6) * 65);
  }

  // Two descending sparks bloom into radial trails in the upper part of the story.
  for (const [burst, fraction] of [0.27, 0.74].entries()) {
    const centerY = Math.min(116, height * 0.24);
    const radius = Math.min(width * 0.17, 80);
    for (let ray = 0; ray < 14; ray++) {
      const angle = ray * 2 * Math.PI / 14;
      const dx = Math.cos(angle) * radius;
      const dy = Math.sin(angle) * radius;
      animateParticle(width * fraction, "", colors[(ray + burst) % 4], [
        { transform: "translateY(-12px) scale(.4)", opacity: 0 },
        { transform: "translateY(" + centerY + "px) scale(.5)", opacity: 1, offset: 0.35 },
        { transform: "translate(" + dx + "px," + (centerY + dy) + "px) rotate(" + (angle + Math.PI / 2) + "rad)", opacity: 1, offset: 0.7 },
        { transform: "translate(" + (dx * 1.16) + "px," + (centerY + dy * 1.16 + 12) + "px) scale(.25)", opacity: 0 },
      ], 1100, 110 + burst * 370);
    }
  }
  return () => {
    animations.forEach(animation => animation.cancel());
    layer.replaceChildren();
  };
}
