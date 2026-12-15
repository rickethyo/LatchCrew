/* TurnHub Visual Language — Ambient Canvas, Festive Strands & Brand Crests
 * Ports TurnHub's Mardi Gras Edition (Fleur-de-lis, masquerade mask, parade beads,
 * carnival confetti), Christmas Edition (snowflakes, holly sprig, twinkling lights,
 * snowfall), and Graphite horology gear ambient scenes to HTML5 Canvas.
 * Purely decorative (aria-hidden); respects prefers-reduced-motion and visibility.
 */
(() => {
  "use strict";

  const TWO_PI = Math.PI * 2;

  const MARDI = {
    purple: "#B36BFF",
    purpleDeep: "#5A21A8",
    gold: "#FFD038",
    goldDeep: "#C48A08",
    green: "#34E088",
    greenDeep: "#0E7A44",
    amethyst: "#A855F7",
    bg: "#130B22",
    cord: "#3E2A5C",
    eyeBg: "#130B22",
  };

  const BEAD_COLORS = [
    [MARDI.purple, MARDI.purpleDeep],
    [MARDI.gold, MARDI.goldDeep],
    [MARDI.green, MARDI.greenDeep],
  ];

  const HOLIDAY = {
    bg: "#0C1C16",
    red: "#FF5463",
    gold: "#FFD257",
    ice: "#9AD4FF",
    goldGlint: "#FFE08A",
    iceGlint: "#BBE6FF",
    wire: "#1A1418",
    bulbs: ["#FF4D5E", "#FFD257", "#7CD4FF", "#FF8A4C", "#56E896"],
  };

  const GRAPHITE = {
    bg: "#0B0D13",
    accent: "#F6BB4A",
    accentHi: "#FFE299",
    accentLo: "#C48A20",
    active: "#3DDBB1",
    warn: "#FFA24C",
  };

  const LIGHT = {
    bg: "#F3F4F8",
    accent: "#9A5D00",
    accentHi: "#C27A0A",
    accentLo: "#7E4C00",
    active: "#00775E",
    warn: "#A35200",
  };

  function rgba(hex, alpha) {
    const h = hex.replace("#", "");
    const n = parseInt(h, 16);
    const r = (n >> 16) & 255;
    const g = (n >> 8) & 255;
    const b = n & 255;
    const a = Math.max(0, Math.min(1, alpha));
    return `rgba(${r},${g},${b},${a.toFixed(4)})`;
  }

  function triangleWave(t, period) {
    const p = ((t % period) + period) % period / period;
    const tri = p < 0.5 ? p * 2 : (1 - p) * 2;
    return 0.5 - 0.5 * Math.cos(tri * Math.PI);
  }

  function drawSparkleStar(ctx, cx, cy, r, color) {
    const inner = r * 0.24;
    ctx.beginPath();
    ctx.moveTo(cx, cy - r);
    ctx.quadraticCurveTo(cx + inner * 0.4, cy - inner * 0.4, cx + r, cy);
    ctx.quadraticCurveTo(cx + inner * 0.4, cy + inner * 0.4, cx, cy + r);
    ctx.quadraticCurveTo(cx - inner * 0.4, cy + inner * 0.4, cx - r, cy);
    ctx.quadraticCurveTo(cx - inner * 0.4, cy - inner * 0.4, cx, cy - r);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  }

  function drawFleurDeLis(ctx, cx, cy, r, color, outlineOnly) {
    const bandY = cy + r * 0.30;

    function traceCenter() {
      ctx.beginPath();
      ctx.moveTo(cx, cy - r * 0.98);
      ctx.bezierCurveTo(cx + r * 0.28, cy - r * 0.60, cx + r * 0.25, cy - r * 0.05, cx + r * 0.13, bandY);
      ctx.lineTo(cx - r * 0.13, bandY);
      ctx.bezierCurveTo(cx - r * 0.25, cy - r * 0.05, cx - r * 0.28, cy - r * 0.60, cx, cy - r * 0.98);
      ctx.closePath();
    }

    function traceSide(sign) {
      ctx.beginPath();
      ctx.moveTo(cx + sign * r * 0.10, bandY);
      ctx.bezierCurveTo(
        cx + sign * r * 0.26, cy - r * 0.46,
        cx + sign * r * 0.92, cy - r * 0.48,
        cx + sign * r * 0.86, cy + r * 0.04
      );
      ctx.bezierCurveTo(
        cx + sign * r * 0.82, cy + r * 0.28,
        cx + sign * r * 0.54, cy + r * 0.26,
        cx + sign * r * 0.52, cy + r * 0.06
      );
      ctx.bezierCurveTo(
        cx + sign * r * 0.56, cy + r * 0.08,
        cx + sign * r * 0.66, cy + r * 0.04,
        cx + sign * r * 0.64, cy - r * 0.08
      );
      ctx.bezierCurveTo(
        cx + sign * r * 0.60, cy - r * 0.28,
        cx + sign * r * 0.34, cy - r * 0.14,
        cx + sign * r * 0.24, bandY
      );
      ctx.closePath();
    }

    function traceBase() {
      ctx.beginPath();
      ctx.moveTo(cx - r * 0.18, bandY + r * 0.14);
      ctx.lineTo(cx + r * 0.18, bandY + r * 0.14);
      ctx.bezierCurveTo(cx + r * 0.32, cy + r * 0.72, cx + r * 0.18, cy + r * 0.82, cx, cy + r * 0.94);
      ctx.bezierCurveTo(cx - r * 0.18, cy + r * 0.82, cx - r * 0.32, cy + r * 0.72, cx - r * 0.18, bandY + r * 0.14);
      ctx.closePath();
    }

    function traceBand(wFrac, hFrac, yOff) {
      const bx = cx - r * (wFrac / 2);
      const by = bandY + r * yOff;
      const bw = r * wFrac;
      const bh = r * hFrac;
      const cr = Math.min(r * 0.08, bh / 2);
      ctx.beginPath();
      if (ctx.roundRect) {
        ctx.roundRect(bx, by, bw, bh, cr);
      } else {
        ctx.rect(bx, by, bw, bh);
      }
    }

    ctx.save();
    if (outlineOnly) {
      ctx.strokeStyle = color;
      ctx.lineWidth = Math.max(1.2, r * 0.055);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      traceCenter(); ctx.stroke();
      traceSide(-1); ctx.stroke();
      traceSide(1); ctx.stroke();
      traceBase(); ctx.stroke();
      traceBand(0.88, 0.17, -0.03); ctx.stroke();
    } else {
      ctx.fillStyle = color;
      traceCenter(); ctx.fill();
      traceSide(-1); ctx.fill();
      traceSide(1); ctx.fill();
      traceBase(); ctx.fill();
      traceBand(0.92, 0.16, -0.02); ctx.fill();
    }
    ctx.restore();
  }

  function drawSnowflake(ctx, cx, cy, radius, color, strokeWidth) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = strokeWidth;
    ctx.lineCap = "round";
    for (let i = 0; i < 6; i++) {
      const a = (i * Math.PI) / 3 - Math.PI / 2;
      const ca = Math.cos(a);
      const sa = Math.sin(a);
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(cx + radius * ca, cy + radius * sa);
      ctx.stroke();

      for (const at of [0.45, 0.72]) {
        const bx = cx + radius * at * ca;
        const by = cy + radius * at * sa;
        const len = radius * (at < 0.6 ? 0.30 : 0.20);
        for (const side of [-1, 1]) {
          const b = a + side * (Math.PI / 4);
          ctx.beginPath();
          ctx.moveTo(bx, by);
          ctx.lineTo(bx + len * Math.cos(b), by + len * Math.sin(b));
          ctx.stroke();
        }
      }
    }
    ctx.restore();
  }

  function traceGearPath(ctx, cx, cy, dim) {
    const outer = dim * 0.47;
    const body = dim * 0.38;
    const teeth = 12;
    ctx.beginPath();
    for (let i = 0; i < teeth * 2; i++) {
      const a0 = (i / (teeth * 2)) * TWO_PI - Math.PI / 2;
      const a1 = ((i + 1) / (teeth * 2)) * TWO_PI - Math.PI / 2;
      const rad = i % 2 === 0 ? outer : body;
      const x0 = cx + rad * Math.cos(a0);
      const y0 = cy + rad * Math.sin(a0);
      const x1 = cx + rad * Math.cos(a1);
      const y1 = cy + rad * Math.sin(a1);
      if (i === 0) ctx.moveTo(x0, y0);
      else ctx.lineTo(x0, y0);
      ctx.lineTo(x1, y1);
    }
    ctx.closePath();
  }

  function drawGearCutout(ctx, cx, cy, dim, angleRad, fillStyle) {
    const hole = dim * 0.15;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(angleRad);
    traceGearPath(ctx, 0, 0, dim);
    ctx.moveTo(hole, 0);
    ctx.arc(0, 0, hole, 0, TWO_PI, true);
    ctx.fillStyle = fillStyle;
    ctx.fill("evenodd");
    ctx.restore();
  }

  function drawGearOutline(ctx, cx, cy, dim, angleRad, strokeColor) {
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(angleRad);
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = 1.1;
    traceGearPath(ctx, 0, 0, dim);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(0, 0, dim * 0.15, 0, TWO_PI);
    ctx.stroke();
    ctx.restore();
  }

  function drawCarnivalConfetti(ctx, w, h, t, pieces) {
    const count = pieces || 56;
    for (let i = 0; i < count; i++) {
      const h1 = ((i * 7919) % 1000) / 1000;
      const h2 = ((i * 104729 + 31) % 1000) / 1000;
      const h3 = ((i * 1299709 + 11) % 1000) / 1000;
      const speed = 1 + (i % 3);
      const y = ((h2 + t * speed) % 1) * h;
      const sway = 0.028 * Math.sin(t * TWO_PI * speed + i * 1.1);
      const x = (((h1 + sway) % 1) + 1) % 1 * w;
      const alpha = 0.22 + 0.30 * h3;
      const spin = ((t * TWO_PI * speed) + (i * 47 * Math.PI) / 180) % TWO_PI;
      const hex = i % 3 === 0 ? MARDI.gold : (i % 3 === 1 ? MARDI.green : MARDI.purple);

      const kind = i % 4;
      if (kind === 0) {
        const r = 2.0 + 1.8 * h3;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, TWO_PI);
        ctx.fillStyle = rgba(hex, alpha);
        ctx.fill();
        ctx.beginPath();
        ctx.arc(x - r * 0.28, y - r * 0.28, r * 0.36, 0, TWO_PI);
        ctx.fillStyle = `rgba(255,255,255,${(alpha * 0.55).toFixed(4)})`;
        ctx.fill();
      } else if (kind === 1) {
        const rw = 3.4 + 2.4 * h3;
        const rh = 1.6 + 1.1 * h3;
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(spin);
        ctx.fillStyle = rgba(hex, alpha);
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(-rw / 2, -rh / 2, rw, rh, 1);
        else ctx.rect(-rw / 2, -rh / 2, rw, rh);
        ctx.fill();
        ctx.restore();
      } else if (kind === 2) {
        const r = 2.6 + 2.0 * h3;
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(spin * 0.5);
        ctx.beginPath();
        ctx.moveTo(0, -r);
        ctx.lineTo(r * 0.68, 0);
        ctx.lineTo(0, r);
        ctx.lineTo(-r * 0.68, 0);
        ctx.closePath();
        ctx.fillStyle = rgba(hex, alpha);
        ctx.fill();
        ctx.restore();
      } else {
        const r = 2.6 + 2.4 * h3;
        drawSparkleStar(ctx, x, y, r, rgba(hex, Math.min(1, alpha * 1.1)));
      }
    }
  }

  function drawSnowfall(ctx, w, h, t, flakes) {
    const count = flakes || 64;
    for (let i = 0; i < count; i++) {
      const h1 = ((i * 7919) % 1000) / 1000;
      const h2 = ((i * 104729 + 17) % 1000) / 1000;
      const h3 = ((i * 1299709 + 5) % 1000) / 1000;
      const speed = 1 + (i % 3);
      const y = ((h2 + t * speed) % 1) * h;
      const x = (((h1 + 0.024 * Math.sin(t * TWO_PI * speed + i)) % 1) + 1) % 1 * w;
      const r = 1.2 + 2.4 * h3;
      const tint = i % 9 === 0 ? HOLIDAY.goldGlint : (i % 7 === 0 ? HOLIDAY.iceGlint : "#FFFFFF");
      if (r > 2.8) {
        drawSnowflake(ctx, x, y, r * 1.75, rgba(tint, 0.34 + 0.26 * h3), 0.95);
      } else {
        ctx.beginPath();
        ctx.arc(x, y, r, 0, TWO_PI);
        ctx.fillStyle = rgba(tint, 0.24 + 0.34 * h3);
        ctx.fill();
      }
    }
  }

  function drawAmbientBackdrop(ctx, w, h, theme, nowSec, reduceMotion) {
    ctx.clearRect(0, 0, w, h);
    if (theme === "xp") return;

    const isMardi = theme === "mardi_gras";
    const isHoliday = theme === "christmas";
    const isLight = theme === "light";
    const pal = isMardi ? MARDI : (isHoliday ? HOLIDAY : (isLight ? LIGHT : GRAPHITE));

    ctx.fillStyle = pal.bg;
    ctx.fillRect(0, 0, w, h);

    const amber = reduceMotion ? 0.40 : triangleWave(nowSec, 22);
    const copper = reduceMotion ? 0.65 : 1 - triangleWave(nowSec, 34);
    const gold = reduceMotion ? 0.30 : triangleWave(nowSec, 26);
    const rotRad = reduceMotion ? (12 * Math.PI) / 180 : ((nowSec / 240) * TWO_PI) % TWO_PI;
    const wave = reduceMotion ? 0.35 : (nowSec % 6.4) / 6.4;
    const fall = reduceMotion ? 0.30 : (nowSec % 48) / 48;

    const minDim = Math.min(w, h);
    const radius = minDim * 0.85;
    const baseAlpha = isMardi || isHoliday ? 0.34 : (isLight ? 0.10 : 0.22);

    function wash(hex, cx, cy, phase, spread) {
      const r = radius * spread;
      const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
      grad.addColorStop(0, rgba(hex, baseAlpha * (0.6 + 0.4 * phase)));
      grad.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, TWO_PI);
      ctx.fill();
    }

    if (isHoliday) {
      wash(HOLIDAY.red, w * 0.04, h * (0.18 + 0.04 * amber), amber, 0.95 + 0.18 * amber);
      wash(HOLIDAY.gold, w * 0.96, h * (0.48 - 0.05 * copper), copper, 0.90 + 0.18 * copper);
      wash(HOLIDAY.red, w * 0.86, h * 0.92, gold, 0.85 + 0.15 * gold);
      wash(HOLIDAY.ice, w * 0.16, h * 0.82, copper, 0.72 + 0.14 * amber);
    } else if (isMardi) {
      wash(MARDI.green, w * 0.04, h * (0.18 + 0.04 * amber), amber, 0.94 + 0.18 * amber);
      wash(MARDI.gold, w * 0.96, h * (0.46 - 0.05 * copper), copper, 0.90 + 0.18 * copper);
      wash(MARDI.amethyst, w * 0.84, h * 0.90, gold, 0.88 + 0.16 * gold);
      wash(MARDI.green, w * 0.16, h * 0.84, copper, 0.76 + 0.14 * amber);
    } else {
      wash(pal.accent, w * 0.04, h * (0.14 + 0.04 * amber), amber, 0.92 + 0.18 * amber);
      wash(pal.active, w * 0.96, h * (0.48 - 0.05 * copper), copper, 0.88 + 0.18 * copper);
      wash(pal.warn, w * 0.18, h * 0.94, gold, 0.82 + 0.15 * gold);
      wash(pal.active, w * 0.84, h * 0.96, amber, 0.72 + 0.14 * copper);
    }

    // Beacon glow + concentric expanding signal rings
    const bx = w * 0.88;
    const by = h * 0.22;
    const pulseRadius = minDim * 0.30;
    const accentHex = isMardi ? MARDI.gold : (isHoliday ? HOLIDAY.gold : pal.accent);
    const signal = isLight ? 0.18 : 0.28;

    const beaconGrad = ctx.createRadialGradient(bx, by, 0, bx, by, pulseRadius * 1.7);
    beaconGrad.addColorStop(0, rgba(accentHex, signal * (0.65 + 0.35 * gold)));
    beaconGrad.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = beaconGrad;
    ctx.beginPath();
    ctx.arc(bx, by, pulseRadius * 1.7, 0, TWO_PI);
    ctx.fill();

    ctx.lineWidth = 1.3;
    for (let i = 0; i < 3; i++) {
      const rt = reduceMotion ? (i + 1) / 3.5 : (wave + i / 3) % 1;
      ctx.strokeStyle = rgba(accentHex, signal * (1 - rt));
      ctx.beginPath();
      ctx.arc(bx, by, pulseRadius * (0.35 + 1.3 * rt), 0, TWO_PI);
      ctx.stroke();
    }

    const gearEdge = minDim * (0.235 + 0.012 * gold);
    const ink = rgba(accentHex, isLight ? 0.075 : 0.10);

    if (isHoliday) {
      drawSnowflake(ctx, bx, by, gearEdge * 0.50, rgba(accentHex, signal * 1.5), 2.2);
      drawSnowflake(ctx, w * 0.10, h * 0.80, minDim * 0.30, ink, 1.4);
      drawSnowfall(ctx, w, h, fall, 64);
    } else if (isMardi) {
      drawFleurDeLis(ctx, bx, by, gearEdge * 0.48, rgba(accentHex, signal * 1.55), true);
      drawFleurDeLis(ctx, w * 0.10, h * 0.80, minDim * 0.28, ink, true);
      drawCarnivalConfetti(ctx, w, h, fall, 56);
    } else {
      const gGrad = ctx.createLinearGradient(0, -gearEdge / 2, 0, gearEdge / 2);
      gGrad.addColorStop(0, rgba(pal.accentHi, signal));
      gGrad.addColorStop(0.5, rgba(pal.accent, signal * 0.8));
      gGrad.addColorStop(1, rgba(pal.accentLo, signal * 0.6));
      drawGearCutout(ctx, bx, by, gearEdge, -rotRad, gGrad);
      drawGearOutline(ctx, w * 0.04, h * 0.78, minDim * 0.58, rotRad + (15 * Math.PI) / 180, ink);
    }
  }

  function drawMardiGrasBeads(ctx, w, h, shimmer) {
    ctx.clearRect(0, 0, w, h);
    const swagWidth = 88;
    const swagCount = Math.max(1, Math.floor(w / swagWidth));
    const step = w / swagCount;
    const sag = 11;

    function yAt(x) {
      const u = (((x % step) + step) % step) / step;
      return 3.5 + sag * 4 * u * (1 - u);
    }

    ctx.strokeStyle = MARDI.cord;
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    ctx.moveTo(0, yAt(0));
    for (let x = 6; x <= w; x += 6) {
      const nx = Math.min(x, w);
      ctx.lineTo(nx, yAt(nx - 0.01));
    }
    ctx.stroke();

    const totalBeads = Math.max(6, Math.floor(w / 12.5));
    const dx = w / totalBeads;
    for (let i = 0; i <= totalBeads; i++) {
      const bx = i * dx;
      const by = yAt(bx);
      const [hi, lo] = BEAD_COLORS[i % BEAD_COLORS.length];
      const glint = 0.5 + 0.5 * ((Math.sin(shimmer * TWO_PI - i * 0.55) + 1) / 2);
      const r = i % 3 === 1 ? 4.0 : 3.4;

      if (glint > 0.65) {
        const halo = ctx.createRadialGradient(bx, by, 0, bx, by, r * 2.8);
        halo.addColorStop(0, rgba(hi, 0.42 * glint));
        halo.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(bx, by, r * 2.8, 0, TWO_PI);
        ctx.fill();
      }

      const beadGrad = ctx.createRadialGradient(bx - r * 0.32, by - r * 0.32, 0, bx - r * 0.32, by - r * 0.32, r * 1.35);
      beadGrad.addColorStop(0, hi);
      beadGrad.addColorStop(1, lo);
      ctx.fillStyle = beadGrad;
      ctx.beginPath();
      ctx.arc(bx, by, r, 0, TWO_PI);
      ctx.fill();

      ctx.fillStyle = `rgba(255,255,255,${(0.48 + 0.44 * glint).toFixed(4)})`;
      ctx.beginPath();
      ctx.arc(bx - r * 0.32, by - r * 0.34, r * 0.32, 0, TWO_PI);
      ctx.fill();
    }
  }

  function drawHolidayLights(ctx, w, h, twinkle) {
    ctx.clearRect(0, 0, w, h);
    const spacing = 44;
    const count = Math.max(1, Math.floor(w / spacing) + 1);
    const step = w / count;
    const sag = 8.5;

    function yAt(x) {
      const u = (((x % step) + step) % step) / step;
      return 1.5 + sag * 4 * u * (1 - u);
    }

    ctx.strokeStyle = HOLIDAY.wire;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(0, yAt(0));
    for (let x = 6; x <= w; x += 6) {
      const nx = Math.min(x, w);
      ctx.lineTo(nx, yAt(nx - 0.01));
    }
    ctx.stroke();

    for (let i = 0; i < count; i++) {
      const bx = (i + 0.5) * step;
      const wy = yAt(bx);
      const by = wy + 5.2;
      const hex = HOLIDAY.bulbs[i % HOLIDAY.bulbs.length];
      const glow = 0.5 + 0.5 * ((Math.sin(twinkle * TWO_PI + i * 1.45) + 1) / 2);

      const halo = ctx.createRadialGradient(bx, by, 0, bx, by, 18);
      halo.addColorStop(0, rgba(hex, 0.60 * glow));
      halo.addColorStop(0.45, rgba(hex, 0.18 * glow));
      halo.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(bx, by, 18, 0, TWO_PI);
      ctx.fill();

      ctx.fillStyle = HOLIDAY.wire;
      ctx.beginPath();
      ctx.arc(bx, wy, 2.8, 0, TWO_PI);
      ctx.fill();

      ctx.fillStyle = rgba(hex, 0.82 + 0.18 * glow);
      ctx.beginPath();
      ctx.ellipse(bx, by, 3.2, 4.5, 0, 0, TWO_PI);
      ctx.fill();

      ctx.fillStyle = `rgba(255,255,255,${(0.45 + 0.45 * glow).toFixed(4)})`;
      ctx.beginPath();
      ctx.arc(bx - 0.9, by - 1.2, 1.25, 0, TWO_PI);
      ctx.fill();
    }
  }

  function drawMardiGrasMaskEmblem(ctx, w, h, pulse) {
    ctx.clearRect(0, 0, w, h);
    const cx = w * 0.56;
    const cy = h * 0.56;

    const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, 24);
    glow.addColorStop(0, rgba(MARDI.purple, 0.28));
    glow.addColorStop(0.5, rgba(MARDI.gold, 0.10));
    glow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(cx, cy, 24, 0, TWO_PI);
    ctx.fill();

    // Carnival feather plumes
    const px = cx + 10;
    const py = cy - 5;
    const feathers = [
      [-68, 13, MARDI.green],
      [-44, 15, MARDI.gold],
      [-22, 12, MARDI.purple],
    ];
    for (const [deg, len, tint] of feathers) {
      ctx.save();
      ctx.translate(px, py);
      ctx.rotate((deg * Math.PI) / 180);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.quadraticCurveTo(len * 0.45, -3.6, len, 0);
      ctx.quadraticCurveTo(len * 0.45, 3.6, 0, 0);
      ctx.closePath();
      ctx.fillStyle = rgba(tint, 0.85);
      ctx.fill();
      ctx.restore();
    }

    // Domino masquerade mask
    const mw = 17.5;
    const mh = 7.4;
    ctx.beginPath();
    ctx.moveTo(cx, cy - mh * 0.55);
    ctx.bezierCurveTo(cx + mw * 0.38, cy - mh * 1.15, cx + mw * 0.92, cy - mh * 0.92, cx + mw, cy - mh * 0.15);
    ctx.bezierCurveTo(cx + mw * 0.92, cy + mh * 0.95, cx + mw * 0.34, cy + mh * 1.05, cx, cy + mh * 0.45);
    ctx.bezierCurveTo(cx - mw * 0.34, cy + mh * 1.05, cx - mw * 0.92, cy + mh * 0.95, cx - mw, cy - mh * 0.15);
    ctx.bezierCurveTo(cx - mw * 0.92, cy - mh * 0.92, cx - mw * 0.38, cy - mh * 1.15, cx, cy - mh * 0.55);
    ctx.closePath();

    const maskGrad = ctx.createLinearGradient(cx - mw, cy, cx + mw, cy);
    maskGrad.addColorStop(0, MARDI.purpleDeep);
    maskGrad.addColorStop(0.35, MARDI.purple);
    maskGrad.addColorStop(0.68, MARDI.greenDeep);
    maskGrad.addColorStop(1, MARDI.green);
    ctx.fillStyle = maskGrad;
    ctx.fill();
    ctx.strokeStyle = MARDI.gold;
    ctx.lineWidth = 1.45;
    ctx.lineJoin = "round";
    ctx.stroke();

    // Eye cutouts with gold rims
    for (const sign of [-1, 1]) {
      const ex = cx + sign * mw * 0.44;
      const ey = cy - mh * 0.05;
      const ew = mw * 0.27;
      const eh = mh * 0.34;
      ctx.beginPath();
      ctx.moveTo(ex - ew, ey);
      ctx.quadraticCurveTo(ex, ey - eh, ex + ew, ey);
      ctx.quadraticCurveTo(ex, ey + eh, ex - ew, ey);
      ctx.closePath();
      ctx.fillStyle = MARDI.eyeBg;
      ctx.fill();
      ctx.strokeStyle = rgba(MARDI.gold, 0.85);
      ctx.lineWidth = 0.85;
      ctx.stroke();
    }

    // Center forehead jewel
    ctx.fillStyle = MARDI.gold;
    ctx.beginPath();
    ctx.arc(cx, cy - mh * 0.28, 1.7, 0, TWO_PI);
    ctx.fill();

    // Twinkling sparkles
    const g1 = 0.55 + 0.45 * ((Math.sin(pulse * TWO_PI) + 1) / 2);
    const g2 = 0.55 + 0.45 * ((Math.sin(pulse * TWO_PI + 2.1) + 1) / 2);
    const g3 = 0.55 + 0.45 * ((Math.sin(pulse * TWO_PI + 4.2) + 1) / 2);
    drawSparkleStar(ctx, w * 0.13, h * 0.36, 4.6 + 1.3 * g1, rgba(MARDI.gold, 0.65 + 0.35 * g1));
    drawSparkleStar(ctx, w * 0.24, h * 0.76, 3.1 + 0.9 * g2, rgba(MARDI.green, 0.55 + 0.45 * g2));
    drawSparkleStar(ctx, w * 0.92, h * 0.26, 3.6 + 1.0 * g3, rgba(MARDI.purple, 0.60 + 0.40 * g3));
  }

  function drawHollyLeaf(ctx, ox, oy, len, width, angleDeg) {
    ctx.save();
    ctx.translate(ox, oy);
    ctx.rotate((angleDeg * Math.PI) / 180);
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.quadraticCurveTo(len * 0.26, -width * 0.95, len * 0.46, -width * 0.52);
    ctx.quadraticCurveTo(len * 0.62, -width * 1.00, len * 0.78, -width * 0.42);
    ctx.quadraticCurveTo(len * 0.92, -width * 0.24, len, 0);
    ctx.quadraticCurveTo(len * 0.92, width * 0.24, len * 0.78, width * 0.42);
    ctx.quadraticCurveTo(len * 0.62, width * 1.00, len * 0.46, width * 0.52);
    ctx.quadraticCurveTo(len * 0.26, width * 0.95, 0, 0);
    ctx.closePath();

    const grad = ctx.createLinearGradient(0, 0, len, 0);
    grad.addColorStop(0, "#1F6B46");
    grad.addColorStop(1, "#34A86B");
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.strokeStyle = rgba("#69F09F", 0.45);
    ctx.lineWidth = len * 0.045;
    ctx.stroke();

    ctx.strokeStyle = rgba("#A8F7C7", 0.50);
    ctx.lineWidth = len * 0.05;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(len * 0.12, 0);
    ctx.lineTo(len * 0.88, 0);
    ctx.stroke();
    ctx.restore();
  }

  function drawHolidayHeaderEmblem(ctx, w, h, pulse) {
    ctx.clearRect(0, 0, w, h);
    const ax = w * 0.62;
    const ay = h * 0.56;

    const glow = ctx.createRadialGradient(ax, ay, 0, ax, ay, 22);
    glow.addColorStop(0, rgba(HOLIDAY.red, 0.24));
    glow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(ax, ay, 22, 0, TWO_PI);
    ctx.fill();

    drawHollyLeaf(ctx, ax, ay, 22, 8.5, -152);
    drawHollyLeaf(ctx, ax, ay, 21, 8.2, -22);

    const berries = [
      [ax - 3.6, ay + 2.4],
      [ax + 3.6, ay + 2.2],
      [ax, ay - 2.6],
    ];
    const br = 3.5;
    for (const [bx, by] of berries) {
      const grad = ctx.createRadialGradient(bx - br * 0.3, by - br * 0.3, 0, bx - br * 0.3, by - br * 0.3, br * 1.4);
      grad.addColorStop(0, "#FF4054");
      grad.addColorStop(1, "#B31B2D");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(bx, by, br, 0, TWO_PI);
      ctx.fill();
      ctx.fillStyle = "rgba(255,255,255,0.75)";
      ctx.beginPath();
      ctx.arc(bx - br * 0.32, by - br * 0.34, br * 0.28, 0, TWO_PI);
      ctx.fill();
    }

    const g1 = 0.55 + 0.45 * ((Math.sin(pulse * TWO_PI) + 1) / 2);
    const g2 = 0.55 + 0.45 * ((Math.sin(pulse * TWO_PI + 2.1) + 1) / 2);
    const g3 = 0.55 + 0.45 * ((Math.sin(pulse * TWO_PI + 4.2) + 1) / 2);
    drawSparkleStar(ctx, w * 0.14, h * 0.36, 4.8 + 1.4 * g1, rgba(HOLIDAY.gold, 0.60 + 0.40 * g1));
    drawSparkleStar(ctx, w * 0.28, h * 0.76, 3.0 + 0.9 * g2, rgba(HOLIDAY.iceGlint, 0.50 + 0.45 * g2));
    drawSparkleStar(ctx, w * 0.92, h * 0.26, 3.8 + 1.1 * g3, rgba(HOLIDAY.goldGlint, 0.55 + 0.45 * g3));
  }

  function drawBrandCrest(ctx, w, h, theme, nowSec, reduceMotion) {
    ctx.clearRect(0, 0, w, h);
    if (theme === "xp") return;

    const cx = w / 2;
    const cy = h / 2;
    const dim = Math.min(w, h);

    if (theme === "mardi_gras") {
      drawFleurDeLis(ctx, cx, cy, dim * 0.45, MARDI.gold, false);
    } else if (theme === "christmas") {
      const spin = reduceMotion ? 0 : ((nowSec / 28) * TWO_PI) % TWO_PI;
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(spin);
      drawSnowflake(ctx, 0, 0, dim * 0.44, HOLIDAY.gold, Math.max(1.6, dim * 0.072));
      ctx.restore();
    } else {
      const pal = theme === "light" ? LIGHT : GRAPHITE;
      const bezelR = dim * 0.46;
      const stroke = Math.max(1.1, dim * 0.038);
      ctx.strokeStyle = rgba(pal.accent, 0.38);
      ctx.lineWidth = stroke;
      ctx.beginPath();
      ctx.arc(cx, cy, bezelR, 0, TWO_PI);
      ctx.stroke();

      const tickLen = dim * 0.08;
      ctx.strokeStyle = rgba(pal.accentHi, 0.78);
      ctx.lineCap = "round";
      for (let i = 0; i < 4; i++) {
        const rad = ((i * 90 - 90) * Math.PI) / 180;
        const ca = Math.cos(rad);
        const sa = Math.sin(rad);
        ctx.beginPath();
        ctx.moveTo(cx + ca * (bezelR - tickLen), cy + sa * (bezelR - tickLen));
        ctx.lineTo(cx + ca * bezelR, cy + sa * bezelR);
        ctx.stroke();
      }

      const angle = reduceMotion ? 0 : ((nowSec / 18) * TWO_PI) % TWO_PI;
      const gearGrad = ctx.createLinearGradient(0, -dim * 0.38, 0, dim * 0.38);
      gearGrad.addColorStop(0, pal.accentHi);
      gearGrad.addColorStop(0.55, pal.accent);
      gearGrad.addColorStop(1, pal.accentLo);
      drawGearCutout(ctx, cx, cy, dim * 0.76, angle, gearGrad);
    }
  }

  // ---- Runtime controller ----
  let currentTheme = "mardi_gras";
  let rafId = 0;
  let lastDrawMs = 0;
  let startedAt = 0;
  let ambientCanvas = null;
  let strandCanvas = null;
  let emblemCanvas = null;
  let crestCanvas = null;

  function prefersReducedMotion() {
    try {
      return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    } catch (_) {
      return false;
    }
  }

  function sizeCanvas(canvas, cssW, cssH) {
    if (!canvas) return null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(1, Math.round(cssW));
    const h = Math.max(1, Math.round(cssH));
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext && canvas.getContext("2d");
    if (!ctx) return null;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  function ensureCanvases() {
    if (typeof document === "undefined") return;
    ambientCanvas = document.getElementById("turnhub-ambient-canvas");
    strandCanvas = document.getElementById("turnhub-strand-canvas");
    emblemCanvas = document.getElementById("turnhub-header-emblem");
    crestCanvas = document.getElementById("turnhub-brand-crest");
  }

  function syncVisibility() {
    const isSeasonal = currentTheme === "mardi_gras" || currentTheme === "christmas";
    if (ambientCanvas) ambientCanvas.hidden = currentTheme === "xp";
    if (strandCanvas) strandCanvas.hidden = !isSeasonal;
    if (emblemCanvas) emblemCanvas.hidden = !isSeasonal;
    if (crestCanvas) crestCanvas.hidden = currentTheme === "xp";
  }

  function renderFrame(nowMs) {
    ensureCanvases();
    syncVisibility();
    const reduce = prefersReducedMotion();
    if (!startedAt) startedAt = nowMs;
    const nowSec = reduce ? 0 : (nowMs - startedAt) / 1000;

    if (ambientCanvas && !ambientCanvas.hidden) {
      const sized = sizeCanvas(ambientCanvas, window.innerWidth || 1280, window.innerHeight || 800);
      if (sized) drawAmbientBackdrop(sized.ctx, sized.w, sized.h, currentTheme, nowSec, reduce);
    }

    if (strandCanvas && !strandCanvas.hidden) {
      const rect = strandCanvas.getBoundingClientRect ? strandCanvas.getBoundingClientRect() : null;
      const sw = (rect && rect.width) || window.innerWidth || 1280;
      const sh = (rect && rect.height) || 22;
      const sized = sizeCanvas(strandCanvas, sw, sh);
      if (sized) {
        if (currentTheme === "mardi_gras") {
          const shimmer = reduce ? 0.22 : (nowSec % 4.0) / 4.0;
          drawMardiGrasBeads(sized.ctx, sized.w, sized.h, shimmer);
        } else if (currentTheme === "christmas") {
          const twinkle = reduce ? 0.22 : (nowSec % 3.6) / 3.6;
          drawHolidayLights(sized.ctx, sized.w, sized.h, twinkle);
        }
      }
    }

    if (emblemCanvas && !emblemCanvas.hidden) {
      const sized = sizeCanvas(emblemCanvas, 76, 34);
      if (sized) {
        const pulse = reduce ? 0.25 : (nowSec % 2.8) / 2.8;
        if (currentTheme === "mardi_gras") drawMardiGrasMaskEmblem(sized.ctx, sized.w, sized.h, pulse);
        else if (currentTheme === "christmas") drawHolidayHeaderEmblem(sized.ctx, sized.w, sized.h, pulse);
      }
    }

    if (crestCanvas && !crestCanvas.hidden) {
      const sized = sizeCanvas(crestCanvas, 28, 28);
      if (sized) drawBrandCrest(sized.ctx, sized.w, sized.h, currentTheme, nowSec, reduce);
    }
  }

  function tick(nowMs) {
    rafId = 0;
    if (document.hidden || currentTheme === "xp" || prefersReducedMotion()) return;
    if (nowMs - lastDrawMs >= 32) {
      lastDrawMs = nowMs;
      renderFrame(nowMs);
    }
    rafId = window.requestAnimationFrame(tick);
  }

  function startOrStop() {
    if (typeof window === "undefined" || typeof document === "undefined") return;
    if (rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = 0;
    }
    renderFrame(window.performance ? window.performance.now() : Date.now());
    if (!document.hidden && currentTheme !== "xp" && !prefersReducedMotion() && window.requestAnimationFrame) {
      rafId = window.requestAnimationFrame(tick);
    }
  }

  function setTheme(theme) {
    currentTheme = theme || "mardi_gras";
    startOrStop();
  }

  if (typeof window !== "undefined" && typeof document !== "undefined") {
    window.addEventListener("resize", () => {
      renderFrame(window.performance ? window.performance.now() : Date.now());
    });
    document.addEventListener("visibilitychange", () => {
      startOrStop();
    });
    window.TurnHubAmbient = { setTheme, resize: startOrStop };
  }
})();
