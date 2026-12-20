/**
 * EifelOS — Original Canvas 2D Map Artwork, SVG Turn Arrows & Clip Mapping
 */

export function drawPoiVectorGlyph(ctx, category, cx, cy, badgeColor) {
  ctx.save();
  ctx.translate(cx, cy);
  if (category === "fuel") {
    // Crisp flat white gas pump with screen cutout and hose nozzle
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.roundRect(-4.6, -5.0, 6.6, 9.2, 1.2);
    ctx.fill();
    ctx.fillRect(-5.4, 3.8, 8.2, 1.5);
    ctx.fillStyle = badgeColor;
    ctx.fillRect(-3.4, -3.7, 4.2, 2.7);
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 1.3;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(2.0, -1.6);
    ctx.lineTo(3.7, -0.5);
    ctx.lineTo(3.7, 2.4);
    ctx.arc(4.5, 2.4, 0.8, Math.PI, 0, true);
    ctx.lineTo(5.3, -2.1);
    ctx.lineTo(3.9, -3.6);
    ctx.stroke();
  } else if (category === "garage") {
    // Crisp flat white angled workshop wrench
    ctx.rotate(-Math.PI / 4);
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.roundRect(-1.45, -2.2, 2.9, 7.2, 1.3);
    ctx.fill();
    ctx.beginPath();
    ctx.arc(0, -3.1, 3.0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = badgeColor;
    ctx.beginPath();
    ctx.roundRect(-1.25, -6.4, 2.5, 3.6, 0.7);
    ctx.fill();
    ctx.beginPath();
    ctx.arc(0, 3.5, 0.65, 0, Math.PI * 2);
    ctx.fill();
  } else if (category === "delivery") {
    // Crisp flat white courier cube
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.moveTo(0, -5.0);
    ctx.lineTo(4.7, -2.5);
    ctx.lineTo(4.7, 2.5);
    ctx.lineTo(0, 5.0);
    ctx.lineTo(-4.7, 2.5);
    ctx.lineTo(-4.7, -2.5);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = badgeColor;
    ctx.lineWidth = 1.05;
    ctx.beginPath();
    ctx.moveTo(-4.7, -2.5);
    ctx.lineTo(0, 0);
    ctx.lineTo(4.7, -2.5);
    ctx.moveTo(0, 0);
    ctx.lineTo(0, 5.0);
    ctx.stroke();
  } else if (category === "landmark") {
    // Crisp 5-point star
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    for (let i = 0; i < 10; i++) {
      const r = i % 2 === 0 ? 5.0 : 2.15;
      const a = -Math.PI / 2 + (i * Math.PI) / 5;
      if (i === 0) ctx.moveTo(Math.cos(a) * r, Math.sin(a) * r);
      else ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r);
    }
    ctx.closePath();
    ctx.fill();
  } else if (category === "village") {
    ctx.fillStyle = "#161611";
    ctx.font = "900 9.5px Segoe UI, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("V", 0, 0.5);
  } else {
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.arc(0, 0, 2.8, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

export function drawNavCarAvatar(ctx, cx, cy, angle, scale = 1.0) {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.scale(scale, scale);
  ctx.rotate(angle);

  // Crisp forward navigation light cone ahead of the GT coupe
  const beam = ctx.createLinearGradient(0, -14, 0, -48);
  beam.addColorStop(0, "rgba(125, 211, 252, 0.40)");
  beam.addColorStop(0.55, "rgba(125, 211, 252, 0.14)");
  beam.addColorStop(1, "rgba(125, 211, 252, 0)");
  ctx.fillStyle = beam;
  ctx.beginPath();
  ctx.moveTo(-7.5, -14);
  ctx.lineTo(-22, -48);
  ctx.lineTo(22, -48);
  ctx.lineTo(7.5, -14);
  ctx.closePath();
  ctx.fill();

  // Deep ambient ground contact shadow (gives elevated 3D floating stance)
  ctx.fillStyle = "rgba(2, 6, 14, 0.58)";
  ctx.beginPath();
  ctx.ellipse(0, 5.5, 14.5, 19.5, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "rgba(2, 6, 14, 0.42)";
  ctx.beginPath();
  ctx.ellipse(0, 2.8, 12.2, 17.2, 0, 0, Math.PI * 2);
  ctx.fill();

  // Rear diffuser & dual titanium exhaust tips peeking out the back
  ctx.fillStyle = "#0b1220";
  ctx.beginPath();
  ctx.roundRect(-8.8, 14.2, 17.6, 3.6, 1.4);
  ctx.fill();
  ctx.fillStyle = "#94a3b8";
  ctx.beginPath();
  ctx.arc(-4.8, 17.2, 1.35, 0, Math.PI * 2);
  ctx.arc(4.8, 17.2, 1.35, 0, Math.PI * 2);
  ctx.fill();

  // Sculpted wide-body GT coupe chassis (metallic titanium pearl with side shading)
  const bodyGrad = ctx.createLinearGradient(-12, -18, 12, 16);
  bodyGrad.addColorStop(0, "#ffffff");
  bodyGrad.addColorStop(0.32, "#e2e8f0");
  bodyGrad.addColorStop(0.68, "#cbd5e1");
  bodyGrad.addColorStop(1, "#64748b");
  ctx.fillStyle = bodyGrad;
  ctx.strokeStyle = "#0b1324";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(0, -19.5);
  ctx.bezierCurveTo(7.2, -19.5, 10.6, -13.5, 11.0, -5.0);
  ctx.bezierCurveTo(12.2, 1.5, 12.4, 8.0, 11.4, 13.0);
  ctx.bezierCurveTo(10.6, 15.8, 6.8, 16.5, 0, 16.5);
  ctx.bezierCurveTo(-6.8, 16.5, -10.6, 15.8, -11.4, 13.0);
  ctx.bezierCurveTo(-12.4, 8.0, -12.2, 1.5, -11.0, -5.0);
  ctx.bezierCurveTo(-10.6, -13.5, -7.2, -19.5, 0, -19.5);
  ctx.closePath();
  ctx.fill();
  ctx.stroke();

  // Subtle fender shoulder highlights & hood vents
  ctx.strokeStyle = "rgba(15, 23, 42, 0.24)";
  ctx.lineWidth = 0.95;
  ctx.beginPath();
  ctx.moveTo(-4.8, -15.8);
  ctx.lineTo(-6.2, -6.5);
  ctx.moveTo(4.8, -15.8);
  ctx.lineTo(6.2, -6.5);
  ctx.stroke();

  // Glossy tinted wrap-around cockpit & fastback rear glass
  const glassGrad = ctx.createLinearGradient(0, -10, 0, 11);
  glassGrad.addColorStop(0, "#1e293b");
  glassGrad.addColorStop(0.45, "#0f172a");
  glassGrad.addColorStop(1, "#020617");
  ctx.fillStyle = glassGrad;
  ctx.beginPath();
  ctx.moveTo(-7.2, -6.5);
  ctx.quadraticCurveTo(0, -10.4, 7.2, -6.5);
  ctx.lineTo(6.5, 9.2);
  ctx.quadraticCurveTo(0, 11.2, -6.5, 9.2);
  ctx.closePath();
  ctx.fill();

  // Elevated metallic roof panel with crisp skylight reflection
  const roofGrad = ctx.createLinearGradient(-5, -4, 5, 4);
  roofGrad.addColorStop(0, "#94a3b8");
  roofGrad.addColorStop(0.5, "#64748b");
  roofGrad.addColorStop(1, "#334155");
  ctx.fillStyle = roofGrad;
  ctx.beginPath();
  ctx.roundRect(-4.9, -3.4, 9.8, 6.8, 2.4);
  ctx.fill();
  ctx.strokeStyle = "rgba(248, 250, 252, 0.35)";
  ctx.lineWidth = 0.7;
  ctx.stroke();

  // Side mirrors
  ctx.fillStyle = "#e2e8f0";
  ctx.strokeStyle = "#0f172a";
  ctx.lineWidth = 0.9;
  ctx.beginPath();
  ctx.roundRect(-13.2, -5.6, 3.0, 2.0, 0.8);
  ctx.roundRect(10.2, -5.6, 3.0, 2.0, 0.8);
  ctx.fill();
  ctx.stroke();

  // Swan-neck carbon GT rear wing + endplates
  ctx.fillStyle = "#0f172a";
  ctx.beginPath();
  ctx.roundRect(-11.2, 11.0, 22.4, 2.9, 1.0);
  ctx.fill();
  ctx.fillStyle = "#334155";
  ctx.fillRect(-10.0, 11.5, 20.0, 0.8);
  ctx.fillStyle = "#1e293b";
  ctx.fillRect(-11.6, 10.5, 1.3, 4.0);
  ctx.fillRect(10.3, 10.5, 1.3, 4.0);

  // Glowing crimson LED taillights
  ctx.fillStyle = "#ff2e4c";
  ctx.shadowColor = "rgba(255, 46, 76, 0.92)";
  ctx.shadowBlur = 7;
  ctx.fillRect(-9.2, 14.3, 5.4, 2.0);
  ctx.fillRect(3.8, 14.3, 5.4, 2.0);
  ctx.shadowBlur = 0;

  ctx.restore();
}

export function getNavTurnSvg(type, exitNum = null) {
  const t = String(type || "straight");
  if (t === "turn_right") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 23V13a4 4 0 0 1 4-4h8"/><polyline points="16 4 21 9 16 14"/></svg>';
  }
  if (t === "turn_left") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19 23V13a4 4 0 0 0-4-4H7"/><polyline points="12 4 7 9 12 14"/></svg>';
  }
  if (t === "keep_right") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M11 23V14l-4-6" opacity="0.35"/><path d="M11 23V15l8-8"/><polyline points="13 7 19 7 19 13"/></svg>';
  }
  if (t === "keep_left") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M17 23V14l4-6" opacity="0.35"/><path d="M17 23V15L9 7"/><polyline points="15 7 9 7 9 13"/></svg>';
  }
  if (t === "sharp_right") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M8 23V10l12 9"/><polyline points="20 13 20 19 14 19"/></svg>';
  }
  if (t === "sharp_left") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 23V10L8 19"/><polyline points="8 13 8 19 14 19"/></svg>';
  }
  if (t === "uturn") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round"><path d="M19 23V11a5 5 0 0 0-10 0v9"/><polyline points="5 16 9 20 13 16"/></svg>';
  }
  if (t === "roundabout") {
    const n = Number(exitNum) || "";
    const txt = n
      ? `<text x="14" y="16.2" text-anchor="middle" fill="currentColor" stroke="none" font-size="9" font-weight="800" font-family="Segoe UI, sans-serif">${n}</text>`
      : "";
    return `<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="14" cy="13" r="6.2" opacity="0.4"/><path d="M14 24v-4.8"/><path d="M19.8 10.6A6.2 6.2 0 1 0 14 19.2"/><polyline points="16.5 5.5 21 5.5 21 10"/>${txt}</svg>`;
  }
  if (t === "arrive") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M14 23s6.5-6.2 6.5-11.2a6.5 6.5 0 1 0-13 0C7.5 16.8 14 23 14 23z"/><circle cx="14" cy="11.8" r="2.3" fill="currentColor"/></svg>';
  }
  if (t === "flag") {
    return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 23V5"/><path d="M6 6h15l-3.2 4.8L21 15.6H6"/></svg>';
  }
  return '<svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><line x1="14" y1="23" x2="14" y2="6"/><polyline points="8 12 14 6 20 12"/></svg>';
}

export function pickDistanceClip(meters) {
  const m = Math.max(0, Number(meters) || 0);
  if (m >= 2500) return "d_3km";
  if (m >= 1750) return "d_2km";
  if (m >= 1250) return "d_1_5km";
  if (m >= 900) return "d_1km";
  if (m >= 750) return "d_800m";
  if (m >= 650) return "d_700m";
  if (m >= 550) return "d_600m";
  if (m >= 450) return "d_500m";
  if (m >= 375) return "d_400m";
  if (m >= 325) return "d_350m";
  if (m >= 275) return "d_300m";
  if (m >= 225) return "d_250m";
  if (m >= 175) return "d_200m";
  if (m >= 125) return "d_150m";
  return "d_100m";
}

export function maneuverTailClip(m) {
  if (!m) return null;
  if (m.type === "roundabout") {
    const n = Math.max(1, Math.min(6, Number(m.exit_num) || 1));
    return `rb_${n}`;
  }
  const map = {
    turn_right: "m_turn_right",
    turn_left: "m_turn_left",
    keep_right: "m_keep_right",
    keep_left: "m_keep_left",
    sharp_right: "m_sharp_right",
    sharp_left: "m_sharp_left",
    uturn: "m_uturn",
  };
  return map[m.type] || null;
}

export function maneuverNearClip(m, distM) {
  if (!m) return null;
  if (m.type === "roundabout") {
    const n = Math.max(1, Math.min(6, Number(m.exit_num) || 1));
    return `rb_${n}`;
  }
  const immediate = Number(distM) <= 45;
  if (m.type === "turn_right") return immediate ? "n_turn_right" : "n_turn_right_ahead";
  if (m.type === "turn_left") return immediate ? "n_turn_left" : "n_turn_left_ahead";
  if (m.type === "keep_right") return "n_keep_right_ahead";
  if (m.type === "keep_left") return "n_keep_left_ahead";
  if (m.type === "sharp_right") return "n_sharp_right_ahead";
  if (m.type === "sharp_left") return "n_sharp_left_ahead";
  if (m.type === "uturn") return "n_uturn_ahead";
  return null;
}

export function maneuverSpatialKey(m) {
  return `${Math.round(Number(m.x || 0) / 40)}_${Math.round(Number(m.z || 0) / 40)}_${m.type || "turn"}`;
}

export function drawGForceMeterCanvas(ctx, size, g) {
  if (!ctx || size < 16) return;
  const cx = size / 2;
  const cy = size / 2;
  const outerR = size * 0.485;
  const innerR = outerR * 0.855;

  ctx.clearRect(0, 0, size, size);
  ctx.save();

  // 1. Sleek slim dark motorsport bezel ring (no cluttered outer edge numbers)
  const bezelGrad = ctx.createRadialGradient(cx, cy - outerR * 0.35, innerR * 0.7, cx, cy, outerR);
  bezelGrad.addColorStop(0, "#333c4d");
  bezelGrad.addColorStop(1, "#1b202a");
  ctx.beginPath();
  ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
  ctx.fillStyle = bezelGrad;
  ctx.fill();
  ctx.lineWidth = Math.max(1.2, size * 0.018);
  ctx.strokeStyle = "#080b10";
  ctx.stroke();

  // Subtle top specular highlight on bezel rim
  ctx.beginPath();
  ctx.arc(cx, cy, outerR - Math.max(0.8, size * 0.01), Math.PI * 1.15, Math.PI * 1.85);
  ctx.strokeStyle = "rgba(255, 255, 255, 0.16)";
  ctx.lineWidth = 1;
  ctx.stroke();

  // 2. Spacious pitch-black inner telemetry dial
  ctx.beginPath();
  ctx.arc(cx, cy, innerR, 0, Math.PI * 2);
  ctx.fillStyle = "#04060a";
  ctx.fill();
  ctx.lineWidth = 1;
  ctx.strokeStyle = "rgba(255, 255, 255, 0.12)";
  ctx.stroke();

  // 3. Auto-scaled reference rings & crosshair tick marks
  const peaks = g?.peaks || { brake: 0, accel: 0, left: 0, right: 0 };
  const lat = Number(g?.lat || 0);
  const lon = Number(g?.lon || 0);
  const peakMax = Math.max(peaks.brake || 0, peaks.accel || 0, peaks.left || 0, peaks.right || 0, Math.hypot(lat, lon));
  const maxG = Math.min(3.5, Math.max(2.0, Math.ceil(peakMax * 2) / 2));

  // Subtle 1.0 G inner guide ring
  const oneGR = innerR * Math.min(0.92, 1.0 / maxG);
  ctx.beginPath();
  ctx.arc(cx, cy, oneGR, 0, Math.PI * 2);
  ctx.strokeStyle = "rgba(148, 163, 184, 0.15)";
  ctx.lineWidth = 0.9;
  ctx.stroke();

  // Crosshair tick marks along all 4 axes
  const tickHalf = Math.max(2.5, innerR * 0.1);
  ctx.strokeStyle = "rgba(203, 213, 225, 0.52)";
  ctx.lineWidth = Math.max(1.0, size * 0.013);
  ctx.lineCap = "round";
  for (const frac of [0.36, 0.72]) {
    const off = innerR * frac;
    ctx.beginPath();
    ctx.moveTo(cx - tickHalf, cy - off);
    ctx.lineTo(cx + tickHalf, cy - off);
    ctx.moveTo(cx - tickHalf, cy + off);
    ctx.lineTo(cx + tickHalf, cy + off);
    ctx.moveTo(cx - off, cy - tickHalf);
    ctx.lineTo(cx - off, cy + tickHalf);
    ctx.moveTo(cx + off, cy - tickHalf);
    ctx.lineTo(cx + off, cy + tickHalf);
    ctx.stroke();
  }

  // 4. Fading comet wake trail & live glowing G-ball
  const dotR = Math.max(4.0, innerR * 0.155);
  const maxTravel = Math.max(6, innerR - dotR - 2.0);
  const mapPoint = (gx, gz) => {
    let nx = gx / maxG;
    let ny = gz / maxG;
    const mag = Math.hypot(nx, ny);
    if (mag > 1) {
      nx /= mag;
      ny /= mag;
    }
    return { x: cx + nx * maxTravel, y: cy + ny * maxTravel };
  };

  const trail = Array.isArray(g?.trail) ? g.trail : [];
  for (let i = 0; i < trail.length; i += 1) {
    const tp = mapPoint(trail[i][0], trail[i][1]);
    const frac = (i + 1) / (trail.length + 1);
    ctx.beginPath();
    ctx.arc(tp.x, tp.y, dotR * (0.36 + frac * 0.44), 0, Math.PI * 2);
    ctx.fillStyle = `rgba(59, 130, 246, ${(frac * 0.25).toFixed(3)})`;
    ctx.fill();
  }

  const gMag = Number.isFinite(g?.displayMag) ? Number(g.displayMag) : Math.hypot(lat, lon);
  const dotPt = mapPoint(lat, lon);
  const ballColor = gMag >= 1.6 ? "#ef4444" : gMag >= 1.1 ? "#0ea5e9" : "#2563eb";
  const haloColor = gMag >= 1.6 ? "rgba(239, 68, 68, 0.45)" : gMag >= 1.1 ? "rgba(56, 189, 248, 0.42)" : "rgba(59, 130, 246, 0.48)";

  ctx.beginPath();
  ctx.arc(dotPt.x, dotPt.y, dotR * 1.5, 0, Math.PI * 2);
  ctx.fillStyle = haloColor;
  ctx.fill();

  ctx.beginPath();
  ctx.arc(dotPt.x, dotPt.y, dotR, 0, Math.PI * 2);
  ctx.fillStyle = ballColor;
  ctx.fill();
  ctx.beginPath();
  ctx.arc(dotPt.x - dotR * 0.24, dotPt.y - dotR * 0.24, dotR * 0.34, 0, Math.PI * 2);
  ctx.fillStyle = "rgba(255, 255, 255, 0.45)";
  ctx.fill();

  // 5. Fixed upper-left red live G readout (never snaps or flips sides)
  const liveFontPx = Math.max(10.5, Math.min(18, innerR * 0.38));
  ctx.font = `800 ${liveFontPx.toFixed(1)}px Segoe UI, system-ui, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const lblX = cx - innerR * 0.36;
  const lblY = cy - innerR * 0.38;
  const lblTxt = Math.max(0, gMag).toFixed(1);
  ctx.lineWidth = Math.max(2.4, liveFontPx * 0.24);
  ctx.strokeStyle = "rgba(4, 6, 10, 0.92)";
  ctx.strokeText(lblTxt, lblX, lblY);
  ctx.fillStyle = "#f87171";
  ctx.fillText(lblTxt, lblX, lblY);

  ctx.restore();
}
