/**
 * EifelRP — Live Canvas Radar Widget (with Real-World Eifel Map Underlay)
 * =========================================================================
 * Verified ACE 0.10 coordinate geometry (proven from Phase 0 tire patches):
 *   World forward vector = (-sin(heading), +cos(heading)) in (X, Z)
 *   World right vector   = (-cos(heading), -sin(heading)) in (X, Z)
 *   Geographic North     = -Z (heading = PI), Geographic East = +X
 *
 * Projection:
 *   - Heading-Up: rightM = dx*(-cos h) + dz*(-sin h), fwdM = dx*(-sin h) + dz*(+cos h)
 *   - North-Up  : rightM = +dx (+X = East right),     fwdM = -dz (-Z = North up)
 */

import { MapTileLayer, MAP_STYLES } from "./map_tiles.js";
import { EvoVectorMap } from "./evo_vector_map.js";
import { noI18n } from "./phone/formatters.js";

export const CATEGORY_STYLE = {
  blitzer: { color: "#dc3545", glyph: "!", short: "BLZ" },
  village: { color: "#e8b92a", glyph: "V", short: "VLG" },
  fuel: { color: "#2ea05a", glyph: "F", short: "GAS" },
  garage: { color: "#3b6fd8", glyph: "G", short: "GAR" },
  delivery: { color: "#9b59b6", glyph: "D", short: "DLV" },
  landmark: { color: "#2aa8b8", glyph: "★", short: "POI" },
  custom: { color: "#7f8c9a", glyph: "•", short: "PIN" },
};

export class RadarWidget {
  constructor(canvas, callbacks) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.callbacks = callbacks || {};

    // Default North-Up on dashboard so map & city labels are always right-side-up;
    // overlay defaults to Heading-Up (with screen-space upright village signs!).
    this.headingUp = document.body.classList.contains("overlay-mode");
    this.followCar = true;
    this.alignMode = false;
    this.pxPerMeter = 0.5;
    this.minZoom = 0.08;
    this.maxZoom = 6.0;

    // Camera center in ACE world (X, Z) — defaults near Nürburg / Döttinger Höhe
    this.camX = 3600.0;
    this.camZ = 5100.0;
    this.hasCarPos = false;

    this.car = null;
    this.pois = [];
    this.trail = [];
    this.selectedPoiId = null;
    this.pulseEvents = [];

    // Real-world raster fallback + EVO vector map renderer
    this.mapLayer = new MapTileLayer();
    this.vectorMap = new EvoVectorMap();

    // Pan / Align drag state
    this._dragging = false;
    this._dragMoved = false;
    this._lastMouse = { x: 0, y: 0 };

    // UI elements
    this.elScaleBar = document.getElementById("scale-bar");
    this.elScaleLabel = document.getElementById("scale-label");
    this.elMapAttrib = document.getElementById("map-attrib");
    this.elTrailStat = document.getElementById("trail-stat");
    this.elProxBanner = document.getElementById("proximity-banner");
    this.elProxDot = document.getElementById("prox-dot");
    this.elProxName = document.getElementById("prox-name");
    this.elProxDist = document.getElementById("prox-dist");

    this._bindEvents();
    this._resize();
    window.addEventListener("resize", () => this._resize());
    requestAnimationFrame((ts) => this._loop(ts));
  }

  _resize() {
    const rect = this.canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.width = Math.max(100, rect.width);
    this.height = Math.max(100, rect.height);
    this.canvas.width = Math.round(this.width * dpr);
    this.canvas.height = Math.round(this.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this._updateScaleBar();
  }

  _effectiveCamHeading() {
    // North-Up corresponds to facing geographic North (-Z), which is heading = Math.PI
    return this.headingUp && this.car ? this.car.heading || 0 : Math.PI;
  }

  _mapNorthAngleRad() {
    const rotRad = ((this.mapLayer.config.rot_deg || 0) * Math.PI) / 180;
    const h = this.headingUp && this.car ? this.car.heading || 0 : Math.PI;
    return Math.PI - h - rotRad;
  }

  _bindEvents() {
    this.canvas.addEventListener(
      "wheel",
      (ev) => {
        ev.preventDefault();
        const factor = ev.deltaY < 0 ? 1.18 : 1 / 1.18;
        this.zoomBy(factor);
      },
      { passive: false }
    );

    this.canvas.addEventListener("mousedown", (ev) => {
      if (ev.button !== 0) return;
      this._dragging = true;
      this._dragMoved = false;
      this._lastMouse = { x: ev.clientX, y: ev.clientY };
    });

    window.addEventListener("mousemove", (ev) => {
      if (!this._dragging) return;
      const dxPx = ev.clientX - this._lastMouse.x;
      const dyPx = ev.clientY - this._lastMouse.y;
      if (Math.hypot(dxPx, dyPx) > 3) {
        this._dragMoved = true;
      }
      this._lastMouse = { x: ev.clientX, y: ev.clientY };

      if (this.alignMode) {
        // Slide the real-world map underneath the fixed driven road trail & car!
        const nextCfg = this.mapLayer.nudgeByScreenPixels(
          dxPx,
          dyPx,
          this.pxPerMeter,
          this._mapNorthAngleRad()
        );
        this.callbacks.onMapConfigChange?.(nextCfg, false);
        return;
      }

      if (this.followCar) {
        this.followCar = false;
        this.callbacks.onFollowChange?.(false);
      }
      const rightM = -dxPx / this.pxPerMeter;
      const fwdM = dyPx / this.pxPerMeter;
      const h = this._effectiveCamHeading();
      const cosH = Math.cos(h);
      const sinH = Math.sin(h);
      this.camX += rightM * -cosH + fwdM * -sinH;
      this.camZ += rightM * -sinH + fwdM * cosH;
    });

    window.addEventListener("mouseup", () => {
      if (this._dragging && this.alignMode && this._dragMoved) {
        this.callbacks.onMapConfigChange?.(this.mapLayer.getConfig(), true);
      }
      this._dragging = false;
    });

    this.canvas.addEventListener("click", (ev) => {
      if (this._dragMoved || this.alignMode) return;
      const rect = this.canvas.getBoundingClientRect();
      const mx = ev.clientX - rect.left;
      const my = ev.clientY - rect.top;

      let best = null;
      let bestDist = 20;
      for (const poi of this.pois) {
        const pt = this.worldToScreen(poi.x, poi.z);
        const d = Math.hypot(pt.x - mx, pt.y - 12 - my);
        if (d < bestDist) {
          bestDist = d;
          best = poi;
        }
      }
      if (best) {
        this.selectedPoiId = best.id;
        this.callbacks.onSelectPoi?.(best);
      }
    });
  }

  zoomBy(factor) {
    this.pxPerMeter = Math.max(this.minZoom, Math.min(this.maxZoom, this.pxPerMeter * factor));
    this._updateScaleBar();
  }

  setHeadingUp(val) {
    this.headingUp = Boolean(val);
  }

  setFollowCar(val) {
    this.followCar = Boolean(val);
    if (this.followCar && this.car) {
      this.camX = this.car.x;
      this.camZ = this.car.z;
    }
  }

  setAlignMode(val) {
    this.alignMode = Boolean(val);
    this.canvas.classList.toggle("align-cursor", this.alignMode);
  }

  setMapConfig(cfg) {
    this.mapLayer.setConfig(cfg);
    if (this.elMapAttrib) {
      const st = MAP_STYLES[this.mapLayer.config.style] || MAP_STYLES.evo;
      this.elMapAttrib.textContent = st.attribution || "";
    }
  }

  loadVectorPayload(data) {
    this.vectorMap.loadPayload(data);
  }

  jumpToCar() {
    if (!this.car || !this.hasCarPos) {
      return false;
    }
    this.followCar = true;
    this.camX = this.car.x;
    this.camZ = this.car.z;
    if (this.pxPerMeter < 0.28 || this.pxPerMeter > 2.8) {
      this.pxPerMeter = 0.5;
      this._updateScaleBar();
    }
    this.callbacks.onFollowChange?.(true);
    return true;
  }

  snapCarToLandmark(lat, lon) {
    const refX = this.car && this.hasCarPos ? this.car.x : this.camX;
    const refZ = this.car && this.hasCarPos ? this.car.z : this.camZ;
    return this.mapLayer.snapAcePointToLatLon(refX, refZ, lat, lon);
  }

  centerOn(x, z) {
    this.followCar = false;
    this.camX = x;
    this.camZ = z;
    this.callbacks.onFollowChange?.(false);
  }

  setData({ car, pois, trail, selectedPoiId }) {
    if (car !== undefined) {
      this.car = car;
      if (car && (Math.abs(car.x) > 0.01 || Math.abs(car.z) > 0.01)) {
        if (!this.hasCarPos || this.followCar) {
          this.camX = car.x;
          this.camZ = car.z;
        }
        this.hasCarPos = true;
      }
    }
    if (pois !== undefined) this.pois = pois;
    if (trail !== undefined) this.trail = trail;
    if (selectedPoiId !== undefined) this.selectedPoiId = selectedPoiId;
    this._updateStats();
  }

  addPulse(poi) {
    const st = CATEGORY_STYLE[poi.category] || CATEGORY_STYLE.custom;
    this.pulseEvents.push({
      x: poi.x,
      z: poi.z,
      color: st.color,
      startMs: performance.now(),
    });
  }

  worldToScreen(wx, wz) {
    const cx = this.width / 2;
    const cy = this.height / 2;
    const dx = wx - this.camX;
    const dz = wz - this.camZ;
    const h = this._effectiveCamHeading();
    const cosH = Math.cos(h);
    const sinH = Math.sin(h);

    const rightM = dx * -cosH + dz * -sinH;
    const fwdM = dx * -sinH + dz * cosH;
    return {
      x: cx + rightM * this.pxPerMeter,
      y: cy - fwdM * this.pxPerMeter,
    };
  }

  _updateScaleBar() {
    if (!this.elScaleBar || !this.elScaleLabel) return;
    const niceSteps = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000];
    let chosen = 200;
    for (const m of niceSteps) {
      const px = m * this.pxPerMeter;
      if (px >= 55 && px <= 145) {
        chosen = m;
        break;
      }
      if (px < 55) chosen = m;
    }
    const barPx = Math.max(36, Math.min(160, Math.round(chosen * this.pxPerMeter)));
    this.elScaleBar.style.width = `${barPx}px`;
    this.elScaleLabel.textContent = chosen >= 1000 ? `${chosen / 1000} km` : `${chosen} m`;
  }

  _updateStats() {
    if (this.elTrailStat) {
      this.elTrailStat.textContent = `${this.trail.length.toLocaleString()} trail pts · ${this.pois.length} POIs`;
    }
  }

  updateProximityBanner(nearestInfo, speedKmh) {
    if (!this.elProxBanner) return;
    if (!nearestInfo) {
      this.elProxBanner.classList.add("hidden");
      return;
    }
    const { poi, dist } = nearestInfo;
    const st = CATEGORY_STYLE[poi.category] || CATEGORY_STYLE.custom;
    const inside = dist <= (poi.radius_m || 35);
    const blitzerWarn =
      poi.category === "blitzer" &&
      poi.speed_limit_kmh &&
      dist <= Math.max(120, poi.radius_m * 3) &&
      speedKmh > poi.speed_limit_kmh + 3;

    this.elProxBanner.classList.remove("hidden", "inside", "blitzer-warn");
    if (blitzerWarn) this.elProxBanner.classList.add("blitzer-warn");
    else if (inside) this.elProxBanner.classList.add("inside");

    this.elProxDot.style.background = st.color;
    const limitTag = poi.speed_limit_kmh ? ` [${poi.speed_limit_kmh} km/h]` : "";
    this.elProxName.replaceChildren(inside ? "IN ZONE: " : "", noI18n(poi.name), limitTag);
    this.elProxDist.textContent =
      dist >= 1000 ? `${(dist / 1000).toFixed(2)} km` : `${Math.round(dist)} m`;
  }

  _loop(nowMs) {
    this._draw(nowMs);
    requestAnimationFrame((ts) => this._loop(ts));
  }

  _draw(nowMs) {
    const ctx = this.ctx;
    const w = this.width;
    const h = this.height;
    ctx.clearRect(0, 0, w, h);

    const styleKey = this.mapLayer.config.style || "evo";
    const northAngle = this._mapNorthAngleRad();
    const isOverlay = document.body.classList.contains("overlay-mode");

    // 1. Map background layer
    let drewVectors = false;
    if (styleKey === "evo" && this.vectorMap.ready) {
      drewVectors = this.vectorMap.draw(
        ctx,
        w,
        h,
        this.mapLayer,
        this.camX,
        this.camZ,
        this.pxPerMeter,
        northAngle
      );
    }
    if (!drewVectors) {
      this.mapLayer.draw(
        ctx,
        w,
        h,
        this.camX,
        this.camZ,
        this.pxPerMeter,
        this.headingUp,
        this.car ? this.car.heading || 0 : Math.PI
      );
    }

    // 2. Subtle grid only on non-EVO or Grid Only view
    const hasMap = styleKey !== "none" && (this.mapLayer.config.opacity ?? 0) > 0.05;
    if (!drewVectors) {
      this._drawGrid(ctx, w, h, hasMap);
    }
    this._drawTrail(ctx);

    // 3. Always-upright German yellow Ortsschild town/village labels
    this.vectorMap.drawVillageLabels(
      ctx,
      w,
      h,
      this.mapLayer,
      this.camX,
      this.camZ,
      this.pxPerMeter,
      northAngle,
      isOverlay
    );

    this._drawPois(ctx);
    this._drawPulses(ctx, nowMs);
    this._drawCar(ctx);
    this._drawCompass(ctx, w);
  }

  _drawGrid(ctx, w, h, subtle) {
    let stepM = 100;
    if (this.pxPerMeter < 0.15) stepM = 1000;
    else if (this.pxPerMeter < 0.35) stepM = 500;
    else if (this.pxPerMeter < 0.9) stepM = 200;
    else if (this.pxPerMeter > 2.4) stepM = 50;

    const spanM = Math.ceil(Math.hypot(w, h) / (2 * this.pxPerMeter) / stepM) * stepM + stepM;
    const baseX = Math.floor(this.camX / stepM) * stepM;
    const baseZ = Math.floor(this.camZ / stepM) * stepM;

    ctx.save();
    ctx.strokeStyle = subtle ? "rgba(56, 189, 248, 0.045)" : "rgba(56, 189, 248, 0.085)";
    ctx.lineWidth = 1;
    ctx.beginPath();

    for (let x = baseX - spanM; x <= baseX + spanM; x += stepM) {
      const p1 = this.worldToScreen(x, baseZ - spanM);
      const p2 = this.worldToScreen(x, baseZ + spanM);
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
    }
    for (let z = baseZ - spanM; z <= baseZ + spanM; z += stepM) {
      const p1 = this.worldToScreen(baseX - spanM, z);
      const p2 = this.worldToScreen(baseX + spanM, z);
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
    }
    ctx.stroke();

    if (this.car && this.hasCarPos) {
      const cp = this.worldToScreen(this.car.x, this.car.z);
      ctx.strokeStyle = "rgba(148, 163, 184, 0.12)";
      ctx.setLineDash([4, 6]);
      for (const rM of [stepM, stepM * 2]) {
        const rPx = rM * this.pxPerMeter;
        if (rPx > 25 && rPx < Math.max(w, h)) {
          ctx.beginPath();
          ctx.arc(cp.x, cp.y, rPx, 0, Math.PI * 2);
          ctx.stroke();
        }
      }
      ctx.setLineDash([]);
    }
    ctx.restore();
  }

  _drawTrail(ctx) {
    if (!this.trail || this.trail.length < 2) return;
    ctx.save();
    ctx.strokeStyle = this.alignMode ? "rgba(56, 189, 248, 0.92)" : "rgba(56, 189, 248, 0.65)";
    ctx.lineWidth = Math.max(2.2, Math.min(4.5, this.pxPerMeter * 3.8));
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    ctx.beginPath();
    let prev = null;
    for (let i = 0; i < this.trail.length; i++) {
      const pt = this.trail[i];
      const sp = this.worldToScreen(pt[0], pt[2]);
      if (prev && Math.hypot(pt[0] - prev[0], pt[2] - prev[2]) <= 120) {
        ctx.lineTo(sp.x, sp.y);
      } else {
        ctx.moveTo(sp.x, sp.y);
      }
      prev = pt;
    }
    ctx.stroke();
    ctx.restore();
  }

  _drawPois(ctx) {
    if (!this.pois.length) return;
    const isOverlay = document.body.classList.contains("overlay-mode");

    for (const poi of this.pois) {
      const st = CATEGORY_STYLE[poi.category] || CATEGORY_STYLE.custom;
      const sp = this.worldToScreen(poi.x, poi.z);
      if (sp.x < -80 || sp.x > this.width + 80 || sp.y < -80 || sp.y > this.height + 80) {
        continue;
      }

      const isSelected = poi.id === this.selectedPoiId;
      const radPx = (poi.radius_m || 35) * this.pxPerMeter;

      ctx.save();

      if (radPx >= 4) {
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, radPx, 0, Math.PI * 2);
        ctx.fillStyle = `${st.color}24`;
        ctx.fill();
        ctx.strokeStyle = isSelected ? "#ffffff" : `${st.color}aa`;
        ctx.lineWidth = isSelected ? 1.8 : 1.2;
        ctx.stroke();
      }

      if (isSelected && this.car && this.hasCarPos && !isOverlay) {
        const cp = this.worldToScreen(this.car.x, this.car.z);
        ctx.beginPath();
        ctx.setLineDash([5, 5]);
        ctx.moveTo(cp.x, cp.y);
        ctx.lineTo(sp.x, sp.y);
        ctx.strokeStyle = "rgba(255, 255, 255, 0.55)";
        ctx.lineWidth = 1.2;
        ctx.stroke();
        ctx.setLineDash([]);
      }

      // ACE-style rounded-square map marker badge with bottom pointer tip
      const sz = isSelected ? 22 : 18;
      const half = sz / 2;
      const tipY = sp.y;
      const boxTop = tipY - sz - 5;

      ctx.shadowColor = "rgba(0, 0, 0, 0.5)";
      ctx.shadowBlur = 5;
      ctx.shadowOffsetY = 2;

      ctx.beginPath();
      ctx.moveTo(sp.x, tipY);
      ctx.lineTo(sp.x - 4.5, boxTop + sz - 1);
      ctx.lineTo(sp.x + 4.5, boxTop + sz - 1);
      ctx.closePath();
      ctx.fillStyle = isSelected ? "#ffffff" : st.color;
      ctx.fill();

      ctx.beginPath();
      ctx.roundRect(sp.x - half, boxTop, sz, sz, 4);
      ctx.fillStyle = st.color;
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.shadowOffsetY = 0;
      ctx.lineWidth = isSelected ? 2 : 1.2;
      ctx.strokeStyle = isSelected ? "#ffffff" : "rgba(15, 20, 26, 0.85)";
      ctx.stroke();

      // Badge symbol or Blitzer speed number
      const badgeText =
        poi.category === "blitzer" && poi.speed_limit_kmh
          ? String(poi.speed_limit_kmh)
          : st.glyph;
      ctx.fillStyle = poi.category === "village" ? "#161611" : "#ffffff";
      ctx.font = `800 ${badgeText.length >= 3 ? 8 : 10}px "Segoe UI", sans-serif`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(badgeText, sp.x, boxTop + half + 0.5);

      if (!isOverlay || isSelected || radPx > 12) {
        const label =
          poi.category === "blitzer" && poi.speed_limit_kmh
            ? `${poi.name} (${poi.speed_limit_kmh})`
            : poi.name;
        ctx.font = `${isSelected ? "700" : "600"} 11px "Segoe UI", sans-serif`;
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        const tx = sp.x + half + 6;
        const ty = boxTop + half;
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = "rgba(12, 16, 22, 0.86)";
        ctx.beginPath();
        ctx.roundRect(tx - 4, ty - 8.5, tw + 8, 17, 4);
        ctx.fill();
        ctx.fillStyle = isSelected ? "#ffffff" : "#f1f5f9";
        ctx.fillText(label, tx, ty);
      }

      ctx.restore();
    }
  }

  _drawPulses(ctx, nowMs) {
    const duration = 1200;
    this.pulseEvents = this.pulseEvents.filter((p) => nowMs - p.startMs < duration);
    for (const p of this.pulseEvents) {
      const t = (nowMs - p.startMs) / duration;
      const sp = this.worldToScreen(p.x, p.z);
      ctx.save();
      ctx.beginPath();
      ctx.arc(sp.x, sp.y, 8 + t * 44, 0, Math.PI * 2);
      ctx.strokeStyle = p.color;
      ctx.globalAlpha = Math.max(0, 1 - t);
      ctx.lineWidth = 2.5 * (1 - t * 0.5);
      ctx.stroke();
      ctx.restore();
    }
  }

  _drawCar(ctx) {
    if (!this.car || !this.hasCarPos) return;
    const sp = this.worldToScreen(this.car.x, this.car.z);
    // Heading-Up: car always points straight UP (0).
    // North-Up: forward = (-sin h, +cos h) -> canvas angle = Math.PI + h.
    const angle = this.headingUp ? 0 : Math.PI + (this.car.heading || 0);

    ctx.save();
    ctx.translate(sp.x, sp.y);
    ctx.rotate(angle);

    // Subtle soft contrast ring
    ctx.beginPath();
    ctx.arc(0, 0, 17, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0, 0, 0, 0.25)";
    ctx.fill();

    ctx.shadowColor = "rgba(0, 0, 0, 0.65)";
    ctx.shadowBlur = 6;

    // Iconic ACE 0.10 red-and-white split player chevron arrow
    ctx.beginPath();
    ctx.moveTo(0, -15);
    ctx.lineTo(10.5, 11);
    ctx.lineTo(0, 5.5);
    ctx.lineTo(-10.5, 11);
    ctx.closePath();
    ctx.fillStyle = "#e11d2a";
    ctx.fill();

    // Right-half highlight for crisp directional read
    ctx.beginPath();
    ctx.moveTo(0, -15);
    ctx.lineTo(10.5, 11);
    ctx.lineTo(0, 5.5);
    ctx.closePath();
    ctx.fillStyle = "#ff2e3d";
    ctx.fill();

    ctx.shadowBlur = 0;
    ctx.lineWidth = 2.2;
    ctx.strokeStyle = "#ffffff";
    ctx.lineJoin = "miter";
    ctx.beginPath();
    ctx.moveTo(0, -15);
    ctx.lineTo(10.5, 11);
    ctx.lineTo(0, 5.5);
    ctx.lineTo(-10.5, 11);
    ctx.closePath();
    ctx.stroke();

    ctx.restore();
  }

  _drawCompass(ctx, w) {
    const isOverlay = document.body.classList.contains("overlay-mode");
    const cx = w - (isOverlay ? 24 : 34);
    const cy = isOverlay ? 24 : 34;
    const r = isOverlay ? 14 : 18;
    const northAngle = this._mapNorthAngleRad();

    ctx.save();
    ctx.translate(cx, cy);
    ctx.beginPath();
    ctx.arc(0, 0, r, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(11, 15, 22, 0.82)";
    ctx.fill();
    ctx.strokeStyle = "rgba(148, 163, 184, 0.4)";
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.rotate(northAngle);
    ctx.beginPath();
    ctx.moveTo(0, -(r - 4));
    ctx.lineTo(3.5, 2);
    ctx.lineTo(-3.5, 2);
    ctx.closePath();
    ctx.fillStyle = "#ef4444";
    ctx.fill();

    ctx.fillStyle = "#f1f5f9";
    ctx.font = "700 9px monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("N", 0, -(r - 10));
    ctx.restore();
  }
}
