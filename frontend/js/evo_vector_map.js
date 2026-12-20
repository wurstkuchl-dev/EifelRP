/**
 * EifelRP — ACE 0.10 "EVO World Map" Vector Canvas Renderer
 * ===========================================================
 * Renders cached OpenStreetMap Eifel vector geometry directly on HTML5 Canvas
 * styled to match Assetto Corsa EVO's in-game World Map:
 *   - Deep Eifel pine-green forests (#173824)
 *   - Muted olive-tan & sage farmland patchwork (#53582c / #23482f)
 *   - Dark charcoal village zones (#22252d) & crisp building footprints (#363c48)
 *   - Ochre forest tracks (#756b3d), crisp cool-gray public roads & B-highways
 *   - Bright golden-yellow Nordschleife & Nürburgring GP circuit (#f4c83a)
 *   - Screen-space upright German yellow Ortsschild village sign plates (never upside down!)
 */

import { latLonToMerc } from "./map_tiles.js";

const LAND_STYLES = [
  { key: "field_green", fill: "#264e34" },
  { key: "field_warm", fill: "#5a5f2f" },
  { key: "water", fill: "#183d57" },
  { key: "urban", fill: "#21252d" },
];

const ROAD_STYLES = [
  { key: "track", minZoom: 0.14, color: "#7c713f", widthM: 2.1, minPx: 0.85, maxPx: 2.6, casing: null },
  { key: "service", minZoom: 0.26, color: "#606a78", widthM: 3.4, minPx: 1.0, maxPx: 5.2, casing: null },
  { key: "local", minZoom: 0.12, color: "#8c97a6", widthM: 5.2, minPx: 1.25, maxPx: 8.5, casing: "#12171f" },
  { key: "secondary", minZoom: 0.03, color: "#b4beca", widthM: 7.8, minPx: 1.75, maxPx: 12.2, casing: "#10141b" },
  { key: "primary", minZoom: 0.02, color: "#e1e6ec", widthM: 10.4, minPx: 2.4, maxPx: 15.8, casing: "#0e1218" },
  { key: "raceway", minZoom: 0.02, color: "#f6cc3c", widthM: 13.5, minPx: 3.1, maxPx: 19.5, casing: "#15181e" },
];

const HERO_TOWNS = new Set(["Nürburg", "Adenau"]);

const PRIORITY_TOWNS = new Set([
  "Nürburg",
  "Meuspath",
  "Quiddelbach",
  "Drees",
  "Adenau",
  "Breidscheid",
  "Müllenbach",
  "Barweiler",
  "Wimbach",
  "Kelberg",
  "Döttingen",
  "Herschbroich",
]);

function compileList(flatArrays) {
  const out = [];
  if (!Array.isArray(flatArrays)) return out;
  for (let i = 0; i < flatArrays.length; i++) {
    const flat = flatArrays[i];
    const count = flat.length >> 1;
    if (count < 2) continue;
    const coords = new Float64Array(count * 2);
    let minMx = Infinity;
    let maxMx = -Infinity;
    let minMy = Infinity;
    let maxMy = -Infinity;
    for (let j = 0; j < count; j++) {
      const { mx, my } = latLonToMerc(flat[j * 2], flat[j * 2 + 1]);
      coords[j * 2] = mx;
      coords[j * 2 + 1] = my;
      if (mx < minMx) minMx = mx;
      if (mx > maxMx) maxMx = mx;
      if (my < minMy) minMy = my;
      if (my > maxMy) maxMy = my;
    }
    out.push({ coords, count, minMx, maxMx, minMy, maxMy, variant: i & 3 });
  }
  return out;
}

export class EvoVectorMap {
  constructor() {
    this.ready = false;
    this.fetching = false;
    this.lands = {};
    this.buildings = [];
    this.roads = {};
    this.places = [];
    this.counts = null;
  }

  loadPayload(data) {
    if (!data) return;
    if (Array.isArray(data.places)) {
      this.places = data.places.map((p) => {
        const { mx, my } = latLonToMerc(p.lat, p.lon);
        const rank = HERO_TOWNS.has(p.name)
          ? 4
          : p.kind === "town"
          ? 3
          : PRIORITY_TOWNS.has(p.name) || p.kind === "village"
          ? 2
          : 1;
        return { name: p.name, kind: p.kind, lat: p.lat, lon: p.lon, mx, my, rank };
      });
      // Draw higher-priority towns first during overlap rejection
      this.places.sort((a, b) => b.rank - a.rank || a.name.localeCompare(b.name));
    }

    if (data.ready === false) {
      this.ready = false;
      this.fetching = Boolean(data.fetching);
      return;
    }

    this.lands = {};
    for (const ls of LAND_STYLES) {
      this.lands[ls.key] = compileList(data.lands?.[ls.key]);
    }
    this.buildings = compileList(data.buildings);
    this.roads = {};
    for (const rs of ROAD_STYLES) {
      this.roads[rs.key] = compileList(data.roads?.[rs.key]);
    }
    this.counts = data.counts || null;
    this.ready = true;
    this.fetching = false;
  }

  draw(ctx, width, height, mapLayer, camX, camZ, pxPerMeter, mapNorthAngle, opts = {}) {
    if (!this.ready) return false;

    const centerX = Number.isFinite(opts.centerX) ? opts.centerX : width / 2;
    const centerY = Number.isFinite(opts.centerY) ? opts.centerY : height / 2;

    const mpm = mapLayer._mercPerMeter();
    const pxPerMerc = pxPerMeter / mpm;
    const { mx: camMx, my: camMy } = mapLayer.aceToMerc(camX, camZ);

    // Exact rotated 4-corner Mercator viewport bounds for fast culling on tall 3D canvases
    const cosA = Math.cos(mapNorthAngle);
    const sinA = Math.sin(mapNorthAngle);
    let vMinMx = Infinity;
    let vMaxMx = -Infinity;
    let vMinMy = Infinity;
    let vMaxMy = -Infinity;
    const corners = [
      [0, 0],
      [width, 0],
      [width, height],
      [0, height],
    ];
    for (let i = 0; i < 4; i++) {
      const rx = corners[i][0] - centerX;
      const ry = corners[i][1] - centerY;
      const dxPx = rx * cosA + ry * sinA;
      const dyPx = -rx * sinA + ry * cosA;
      const mx = camMx + dxPx / pxPerMerc;
      const my = camMy - dyPx / pxPerMerc;
      if (mx < vMinMx) vMinMx = mx;
      if (mx > vMaxMx) vMaxMx = mx;
      if (my < vMinMy) vMinMy = my;
      if (my > vMaxMy) vMaxMy = my;
    }

    ctx.save();
    ctx.globalAlpha = mapLayer.config.opacity ?? 1.0;

    ctx.fillStyle = "#143320";
    ctx.fillRect(0, 0, width, height);

    ctx.translate(centerX, centerY);
    ctx.rotate(mapNorthAngle);

    for (const ls of LAND_STYLES) {
      const items = this.lands[ls.key];
      if (!items || !items.length) continue;
      ctx.beginPath();
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        if (it.maxMx < vMinMx || it.minMx > vMaxMx || it.maxMy < vMinMy || it.minMy > vMaxMy) continue;
        const c = it.coords;
        ctx.moveTo((c[0] - camMx) * pxPerMerc, (camMy - c[1]) * pxPerMerc);
        for (let j = 1; j < it.count; j++) {
          ctx.lineTo((c[j * 2] - camMx) * pxPerMerc, (camMy - c[j * 2 + 1]) * pxPerMerc);
        }
        ctx.closePath();
      }
      ctx.fillStyle = ls.fill;
      ctx.fill();
    }

    if (pxPerMeter >= 0.22 && this.buildings.length) {
      ctx.beginPath();
      for (let i = 0; i < this.buildings.length; i++) {
        const it = this.buildings[i];
        if (it.maxMx < vMinMx || it.minMx > vMaxMx || it.maxMy < vMinMy || it.minMy > vMaxMy) continue;
        const c = it.coords;
        ctx.moveTo((c[0] - camMx) * pxPerMerc, (camMy - c[1]) * pxPerMerc);
        for (let j = 1; j < it.count; j++) {
          ctx.lineTo((c[j * 2] - camMx) * pxPerMerc, (camMy - c[j * 2 + 1]) * pxPerMerc);
        }
        ctx.closePath();
      }
      ctx.fillStyle = "#3d4554";
      ctx.fill();
      if (pxPerMeter >= 0.48) {
        ctx.strokeStyle = "#1c2028";
        ctx.lineWidth = 0.8;
        ctx.stroke();
      }
    }

    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    for (const rs of ROAD_STYLES) {
      if (pxPerMeter < rs.minZoom) continue;
      const items = this.roads[rs.key];
      if (!items || !items.length) continue;

      const coreW = Math.max(rs.minPx, Math.min(rs.maxPx, rs.widthM * pxPerMeter));

      ctx.beginPath();
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        if (it.maxMx < vMinMx || it.minMx > vMaxMx || it.maxMy < vMinMy || it.minMy > vMaxMy) continue;
        const c = it.coords;
        ctx.moveTo((c[0] - camMx) * pxPerMerc, (camMy - c[1]) * pxPerMerc);
        for (let j = 1; j < it.count; j++) {
          ctx.lineTo((c[j * 2] - camMx) * pxPerMerc, (camMy - c[j * 2 + 1]) * pxPerMerc);
        }
      }

      if (rs.casing && coreW >= 1.6) {
        ctx.strokeStyle = rs.casing;
        ctx.lineWidth = coreW + (rs.key === "raceway" ? 3.2 : 2.0);
        ctx.stroke();
      }
      if (rs.key === "raceway") {
        ctx.shadowColor = "rgba(244, 200, 58, 0.35)";
        ctx.shadowBlur = 6;
      }
      ctx.strokeStyle = rs.color;
      ctx.lineWidth = coreW;
      ctx.stroke();
      if (rs.key === "raceway") {
        ctx.shadowBlur = 0;
      }
    }

    ctx.restore();
    return true;
  }

  /**
   * Draw German yellow Ortsschild town/village labels HORIZONTALLY in screen
   * space so names are ALWAYS right-side-up in both North-Up and Heading-Up.
   */
  drawVillageLabels(ctx, width, height, mapLayer, camX, camZ, pxPerMeter, mapNorthAngle, isOverlay) {
    if (!this.places.length) return;

    const mpm = mapLayer._mercPerMeter();
    const pxPerMerc = pxPerMeter / mpm;
    const { mx: camMx, my: camMy } = mapLayer.aceToMerc(camX, camZ);
    const cosA = Math.cos(mapNorthAngle);
    const sinA = Math.sin(mapNorthAngle);
    const cx = width / 2;
    const cy = height / 2;

    const placedBoxes = [];
    ctx.save();
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";

    for (const p of this.places) {
      if (p.rank === 1 && (pxPerMeter < 0.38 || isOverlay)) continue;
      if (p.rank === 2 && !PRIORITY_TOWNS.has(p.name) && pxPerMeter < 0.16) continue;

      const ux = (p.mx - camMx) * pxPerMerc;
      const uy = (camMy - p.my) * pxPerMerc;
      const sx = cx + ux * cosA - uy * sinA;
      const sy = cy + ux * sinA + uy * cosA;

      if (sx < -60 || sx > width + 60 || sy < -30 || sy > height + 30) continue;

      const isMajor = p.rank >= 4 || p.kind === "town";
      const fontSize = isOverlay ? 9.5 : p.rank >= 4 ? 13 : isMajor ? 12 : p.rank === 2 ? 10.5 : 9.5;
      ctx.font = `700 ${fontSize}px "Segoe UI", system-ui, sans-serif`;
      const tw = ctx.measureText(p.name).width;
      const padX = isMajor ? 9 : 7;
      const padY = isMajor ? 4 : 3;
      const bw = tw + padX * 2;
      const bh = fontSize + padY * 2;
      const bx = sx - bw / 2;
      const by = sy - bh / 2;

      // Reject overlapping village signs to keep map clean & legible
      let overlaps = false;
      for (const box of placedBoxes) {
        if (bx < box.r + 6 && bx + bw > box.l - 6 && by < box.b + 4 && by + bh > box.t - 4) {
          overlaps = true;
          break;
        }
      }
      if (overlaps) continue;
      placedBoxes.push({ l: bx, t: by, r: bx + bw, b: by + bh });

      const radius = 4;
      ctx.globalAlpha = p.rank === 1 ? 0.72 : 0.94;
      ctx.shadowColor = "rgba(0, 0, 0, 0.45)";
      ctx.shadowBlur = 5;
      ctx.shadowOffsetY = 2;

      ctx.beginPath();
      ctx.roundRect(bx, by, bw, bh, radius);
      ctx.fillStyle = isMajor ? "#f4c42b" : p.rank === 2 ? "#e8b92a" : "#c7a334";
      ctx.fill();

      ctx.shadowBlur = 0;
      ctx.shadowOffsetY = 0;
      ctx.lineWidth = 1.2;
      ctx.strokeStyle = "#1c1b15";
      ctx.stroke();

      if (isMajor && !isOverlay) {
        ctx.beginPath();
        ctx.roundRect(bx + 1.8, by + 1.8, bw - 3.6, bh - 3.6, 2.5);
        ctx.lineWidth = 0.7;
        ctx.strokeStyle = "rgba(28, 27, 21, 0.55)";
        ctx.stroke();
      }

      ctx.fillStyle = "#161611";
      ctx.fillText(p.name, sx, sy + 0.5);
    }

    ctx.restore();
  }
}
