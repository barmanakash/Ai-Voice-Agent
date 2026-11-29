import { useEffect, useRef } from "react";

const PARTICLE_COUNT = 1100;

// Concentric rings: size (in vmin), seconds per full turn, and spin direction
const RINGS = [
  { size: 22, dur: 9, dir: "normal" },
  { size: 32, dur: 13, dir: "reverse" },
  { size: 43, dur: 10, dir: "normal" },
  { size: 55, dur: 17, dir: "reverse" },
  { size: 68, dur: 12, dir: "normal" },
  { size: 82, dur: 20, dir: "reverse" },
  { size: 98, dur: 15, dir: "normal" },
];

/**
 * Full-screen animated background (no image):
 *  1. A canvas of live particles flowing along a rainbow ribbon
 *  2. Rotating concentric purple rings
 */
export default function AnimatedBackground({ theme = "dark" }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas.getContext("2d");
    if (!ctx) return undefined;

    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    let w = 0;
    let h = 0;
    let raf = 0;

    const resize = () => {
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();

    const parts = Array.from({ length: PARTICLE_COUNT }, () => ({
      t: Math.random(),
      s: Math.random() * 2 - 1,
      r: 0.6 + Math.random() * 1.5,
      sp: 0.4 + Math.random() * 0.9,
      ph: Math.random() * Math.PI * 2,
      a: 0.35 + Math.random() * 0.55,
    }));

    const light = theme === "light";

    const draw = (ms) => {
      const time = ms / 1000;
      ctx.clearRect(0, 0, w, h);
      // Dark: additive glow. Light: normal blending with deeper colours.
      ctx.globalCompositeOperation = light ? "source-over" : "lighter";

      for (const p of parts) {
        // Flow along the ribbon, wrapping around
        const along = (p.t + time * 0.025 * p.sp) % 1;
        const x = along * (w * 1.2) - w * 0.1;
        const base = h * (0.78 - 0.55 * along);
        const wave =
          Math.sin(along * 7 + time * 0.9) * h * 0.07 +
          Math.sin(along * 13 - time * 0.6) * h * 0.02;
        const thick = h * (0.05 + 0.09 * Math.abs(Math.sin(along * Math.PI * 1.5 + time * 0.5)));
        const y =
          base +
          wave +
          p.s * thick * Math.cos(along * 6 + time * 0.7 + p.ph * 0.1) +
          Math.sin(time * 1.4 + p.ph) * 3;

        const hue = (along * 320 + time * 25 + 260) % 360;
        const twinkle = 0.6 + 0.4 * Math.sin(time * 2 + p.ph * 3);
        const edgeFade = Math.sin(along * Math.PI);

        ctx.fillStyle = light
          ? `hsla(${hue}, 80%, 46%, ${p.a * twinkle * edgeFade * 0.85})`
          : `hsla(${hue}, 95%, 65%, ${p.a * twinkle * edgeFade})`;
        ctx.beginPath();
        ctx.arc(x, y, p.r, 0, Math.PI * 2);
        ctx.fill();
      }
    };

    const loop = (ms) => {
      draw(ms);
      raf = requestAnimationFrame(loop);
    };

    const start = () => {
      if (!raf && !reduceMotion) raf = requestAnimationFrame(loop);
    };
    const stop = () => {
      cancelAnimationFrame(raf);
      raf = 0;
    };

    const onVisibility = () => (document.hidden ? stop() : start());
    const onResize = () => {
      resize();
      if (reduceMotion) draw(4000);
    };

    if (reduceMotion) draw(4000); // one static frame
    else start();

    window.addEventListener("resize", onResize);
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      stop();
      window.removeEventListener("resize", onResize);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [theme]);

  return (
    <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden bg-ink-950" aria-hidden="true">
      {/* Live flowing particles */}
      <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" />

      {/* Rotating concentric rings */}
      <div className="bg-rings">
        {RINGS.map((r, i) => (
          <span key={i} className="bg-ring" style={{ "--s": r.size, "--d": `${r.dur}s`, "--dir": r.dir }} />
        ))}
      </div>
    </div>
  );
}
