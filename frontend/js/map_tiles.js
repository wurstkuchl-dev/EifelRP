/**
 * EifelRP — Real-World Web Mercator Map Tile Engine
 * ===================================================
 * Renders real-world Eifel / Nürburgring roads, villages, buildings, and
 * satellite imagery directly under the live radar canvas with full 60 FPS
 * Heading-Up rotation support.
 *
 * Coordinate Convention (verified from ACE 0.10 Phase 0 tire patches):
 *   When rot_deg == 0:  ACE +X = East,  ACE -Z = North,  scale = 1.0 m/m
 */

const EARTH_RADIUS = 6378137.0;
const WORLD_MERC = 2 * Math.PI * EARTH_RADIUS;
const EIFEL_REF_LAT = 50.346;
const DEG2RAD = Math.PI / 180;
const RAD2DEG = 180 / Math.PI;

// Official Open Data 20 cm aerial orthophotos for Rheinland-Pfalz (Nürburgring / Eifel)
// Provider: LVermGeo Rheinland-Pfalz — Data Licence Germany – Attribution 2.0 (dl-de/by-2-0)
const RLP_DOP20_WMS =
  "https://geo4.service24.rlp.de/wms/rp_dop20.fcgi?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=rp_dop20&STYLES=&CRS=EPSG:3857&WIDTH=256&HEIGHT=256&FORMAT=image/jpeg&BBOX=";

function rlpDop20TileUrl(z, x, y) {
  const span = WORLD_MERC / (1 << z);
  const minX = -WORLD_MERC / 2 + x * span;
  const maxX = minX + span;
  const maxY = WORLD_MERC / 2 - y * span;
  const minY = maxY - span;
  return `${RLP_DOP20_WMS}${minX.toFixed(3)},${minY.toFixed(3)},${maxX.toFixed(3)},${maxY.toFixed(3)}`;
}

export const MAP_STYLES = {
  evo: {
    label: "EVO World Map",
    maxZoom: 18,
    filter: "brightness(58%) contrast(112%) saturate(90%) hue-rotate(8deg)",
    url: rlpDop20TileUrl,
    attribution: "© OpenStreetMap · OpenFreeMap",
  },
  satellite: {
    label: "Satellite Imagery",
    maxZoom: 18,
    filter: "none",
    url: rlpDop20TileUrl,
    attribution: "© GeoBasis-DE / LVermGeoRP (dl-de/by-2-0)",
  },
};

export const EIFEL_LANDMARKS = [
  { id: "zufahrt_b258", label: "Zufahrt Nordschleife / Devil's Diner", lat: 50.3456, lon: 6.9634 },
  { id: "doettinger_hoehe", label: "ED Tankstelle / Döttinger Höhe", lat: 50.3513, lon: 6.9816 },
  { id: "nuerburgring_gp", label: "Nürburgring GP Start", lat: 50.3356, lon: 6.9475 },
  { id: "nuerburg", label: "Nürburg Village", lat: 50.3419, lon: 6.9520 },
  { id: "meuspath", label: "Meuspath", lat: 50.3450, lon: 6.9740 },
  { id: "quiddelbach", label: "Quiddelbach", lat: 50.3556, lon: 6.9242 },
  { id: "drees", label: "Drees", lat: 50.3403, lon: 6.9954 },
  { id: "adenau", label: "Adenau Center", lat: 50.3822, lon: 6.9317 },
  { id: "breidscheid", label: "Breidscheid / Ex-Mühle", lat: 50.3712, lon: 6.9518 },
  { id: "muellenbach", label: "Müllenbach", lat: 50.3237, lon: 6.9125 },
  { id: "barweiler", label: "Barweiler", lat: 50.3575, lon: 6.8653 },
];

export function latLonToMerc(lat, lon) {
  const clampedLat = Math.max(-85.0511, Math.min(85.0511, lat));
  const mx = EARTH_RADIUS * lon * DEG2RAD;
  const my = EARTH_RADIUS * Math.log(Math.tan(Math.PI / 4 + (clampedLat * DEG2RAD) / 2));
  return { mx, my };
}

export function mercToLatLon(mx, my) {
  const lon = (mx / EARTH_RADIUS) * RAD2DEG;
  const lat = (2 * Math.atan(Math.exp(my / EARTH_RADIUS)) - Math.PI / 2) * RAD2DEG;
  return { lat, lon };
}

export class MapTileLayer {
  constructor(onTileLoaded) {
    this.onTileLoaded = onTileLoaded;
    this.config = {
      style: "evo",
      opacity: 1.0,
      origin_lat: 50.3899285,
      origin_lon: 6.9099184,
      rot_deg: 0.0,
      scale: 1.0,
    };
    this.cache = new Map(); // key -> { img, loaded, failed, lastUsed }
    this.maxCache = 360;
  }

  setConfig(cfg) {
    if (!cfg) return;
    if ((cfg.calibration_version || 1) < 2) {
      // Ignore stale pre-v2 coordinates; keep locked ACE 0.10 Eifel origin
      this.config = { ...this.config, style: cfg.style || this.config.style };
      return;
    }
    this.config = { ...this.config, ...cfg };
  }

  getConfig() {
    return { ...this.config };
  }

  _mercPerMeter() {
    const cosLat = Math.cos(EIFEL_REF_LAT * DEG2RAD);
    return (this.config.scale || 1.0) / Math.max(0.1, cosLat);
  }

  aceToMerc(x, z) {
    const origin = latLonToMerc(this.config.origin_lat, this.config.origin_lon);
    const mpm = this._mercPerMeter();
    const rot = (this.config.rot_deg || 0) * DEG2RAD;
    const cosR = Math.cos(rot);
    const sinR = Math.sin(rot);
    const e0 = x;
    const n0 = -z;
    const eastM = e0 * cosR + n0 * sinR;
    const northM = -e0 * sinR + n0 * cosR;
    return {
      mx: origin.mx + eastM * mpm,
      my: origin.my + northM * mpm,
    };
  }

  aceToLatLon(x, z) {
    const { mx, my } = this.aceToMerc(x, z);
    return mercToLatLon(mx, my);
  }

  /**
   * Shift map origin so that ACE (aceX, aceZ) aligns exactly to (targetLat, targetLon).
   */
  snapAcePointToLatLon(aceX, aceZ, targetLat, targetLon) {
    const target = latLonToMerc(targetLat, targetLon);
    const cosLat = Math.cos(targetLat * DEG2RAD);
    const mpm = (this.config.scale || 1.0) / Math.max(0.1, cosLat);
    const rot = (this.config.rot_deg || 0) * DEG2RAD;
    const cosR = Math.cos(rot);
    const sinR = Math.sin(rot);
    const e0 = aceX;
    const n0 = -aceZ;
    const eastM = e0 * cosR + n0 * sinR;
    const northM = -e0 * sinR + n0 * cosR;

    const newOrigin = mercToLatLon(target.mx - eastM * mpm, target.my - northM * mpm);
    this.config.origin_lat = Number(newOrigin.lat.toFixed(7));
    this.config.origin_lon = Number(newOrigin.lon.toFixed(7));
    return this.getConfig();
  }

  /**
   * Drag the real-world map underneath a fixed radar view by (dxPx, dyPx) screen pixels.
   */
  nudgeByScreenPixels(dxPx, dyPx, pxPerMeter, mapNorthAngleRad) {
    const mpm = this._mercPerMeter();
    const pxPerMerc = pxPerMeter / mpm;
    // Un-rotate screen delta into Map East (+x) / Map South (+y)
    const cosA = Math.cos(-mapNorthAngleRad);
    const sinA = Math.sin(-mapNorthAngleRad);
    const mapDxPx = dxPx * cosA - dyPx * sinA;
    const mapDyPx = dxPx * sinA + dyPx * cosA;

    const dMx = -mapDxPx / pxPerMerc;
    const dMy = mapDyPx / pxPerMerc;

    const origin = latLonToMerc(this.config.origin_lat, this.config.origin_lon);
    const next = mercToLatLon(origin.mx + dMx, origin.my + dMy);
    this.config.origin_lat = Number(next.lat.toFixed(7));
    this.config.origin_lon = Number(next.lon.toFixed(7));
    return this.getConfig();
  }

  /**
   * Solve exact origin, rotation, and optional scale from 2 known point pairs:
   *   p1 = { aceX, aceZ, lat, lon }, p2 = { aceX, aceZ, lat, lon }
   */
  solveFromTwoPoints(p1, p2, keepScaleUnity = false) {
    const m1 = latLonToMerc(p1.lat, p1.lon);
    const m2 = latLonToMerc(p2.lat, p2.lon);
    const de = p2.aceX - p1.aceX;
    const dn = -(p2.aceZ - p1.aceZ);
    const dmx = m2.mx - m1.mx;
    const dmy = m2.my - m1.my;

    const distAce = Math.hypot(de, dn);
    const distMerc = Math.hypot(dmx, dmy);
    if (distAce < 50 || distMerc < 50) {
      throw new Error("Pick two points at least 100 m apart for accurate alignment.");
    }

    const angleAce = Math.atan2(de, dn);
    const angleMerc = Math.atan2(dmx, dmy);
    let rotDeg = (angleMerc - angleAce) * RAD2DEG;
    while (rotDeg > 180) rotDeg -= 360;
    while (rotDeg < -180) rotDeg += 360;

    const midLat = (p1.lat + p2.lat) * 0.5;
    const distGround = distMerc * Math.cos(midLat * DEG2RAD);
    const scale = keepScaleUnity ? 1.0 : distGround / distAce;

    this.config.rot_deg = Number(rotDeg.toFixed(4));
    this.config.scale = Number(Math.max(0.5, Math.min(2.0, scale)).toFixed(5));
    return this.snapAcePointToLatLon(p1.aceX, p1.aceZ, p1.lat, p1.lon);
  }

  _getTile(styleKey, z, tx, ty) {
    const style = MAP_STYLES[styleKey];
    if (!style || !style.url) return null;

    const maxTiles = 1 << z;
    if (ty < 0 || ty >= maxTiles) return null;
    const wrappedX = ((tx % maxTiles) + maxTiles) % maxTiles;

    const key = `${styleKey}:${z}:${wrappedX}:${ty}`;
    const existing = this.cache.get(key);
    if (existing) {
      existing.lastUsed = performance.now();
      return existing;
    }

    // Evict oldest tiles if cache is full
    if (this.cache.size >= this.maxCache) {
      let oldestKey = null;
      let oldestTime = Infinity;
      for (const [k, v] of this.cache.entries()) {
        if (v.lastUsed < oldestTime) {
          oldestTime = v.lastUsed;
          oldestKey = k;
        }
      }
      if (oldestKey) this.cache.delete(oldestKey);
    }

    const entry = {
      img: new Image(),
      loaded: false,
      failed: false,
      lastUsed: performance.now(),
    };
    entry.img.referrerPolicy = "origin";
    entry.img.onload = () => {
      entry.loaded = true;
      this.onTileLoaded?.();
    };
    entry.img.onerror = () => {
      entry.failed = true;
    };
    entry.img.src = style.url(z, wrappedX, ty);
    this.cache.set(key, entry);
    return entry;
  }

  draw(ctx, width, height, camX, camZ, pxPerMeter, headingUp, carHeading, opts = {}) {
    const styleKey = this.config.style || "dark";
    const style = MAP_STYLES[styleKey];
    if (!style || !style.url || (this.config.opacity ?? 0) <= 0.01) {
      return;
    }

    const centerX = Number.isFinite(opts.centerX) ? opts.centerX : width / 2;
    const centerY = Number.isFinite(opts.centerY) ? opts.centerY : height / 2;
    const zoomBias = Number(opts.zoomBias || 0);

    const mpm = this._mercPerMeter();
    const pxPerMerc = pxPerMeter / mpm;

    // Pick crisp zoom level; optional positive zoomBias sharpens 3D tilted satellite imagery
    const rawZ = Math.log2((WORLD_MERC * pxPerMerc) / 256) + zoomBias;
    const z = Math.max(10, Math.min(style.maxZoom, Math.round(rawZ)));
    const numTiles = 1 << z;
    const tileMerc = WORLD_MERC / numTiles;
    const tilePx = tileMerc * pxPerMerc;

    const { mx: camMx, my: camMy } = this.aceToMerc(camX, camZ);
    const rotRad = (this.config.rot_deg || 0) * DEG2RAD;
    // Canvas angle of Map North relative to straight UP:
    //   North-Up: -rotRad
    //   Heading-Up: (Math.PI - carHeading) - rotRad
    const mapNorthAngle = (headingUp ? Math.PI - (carHeading || 0) : 0) - rotRad;

    // Exact Mercator bounding box of the 4 rotated canvas corners (keeps tile count lean even on tall 3D canvases)
    const cosA = Math.cos(mapNorthAngle);
    const sinA = Math.sin(mapNorthAngle);
    let minMx = Infinity;
    let maxMx = -Infinity;
    let minMy = Infinity;
    let maxMy = -Infinity;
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
      if (mx < minMx) minMx = mx;
      if (mx > maxMx) maxMx = mx;
      if (my < minMy) minMy = my;
      if (my > maxMy) maxMy = my;
    }
    const padMerc = tileMerc * 0.25;
    const minTx = Math.floor(((minMx - padMerc) + WORLD_MERC / 2) / tileMerc);
    const maxTx = Math.floor(((maxMx + padMerc) + WORLD_MERC / 2) / tileMerc);
    const minTy = Math.floor((WORLD_MERC / 2 - (maxMy + padMerc)) / tileMerc);
    const maxTy = Math.floor((WORLD_MERC / 2 - (minMy - padMerc)) / tileMerc);

    ctx.save();
    ctx.globalAlpha = this.config.opacity;
    ctx.imageSmoothingEnabled = true;
    if ("imageSmoothingQuality" in ctx) ctx.imageSmoothingQuality = "high";
    if (style.filter && style.filter !== "none") {
      ctx.filter = style.filter;
    }
    ctx.translate(centerX, centerY);
    ctx.rotate(mapNorthAngle);

    for (let tx = minTx; tx <= maxTx; tx++) {
      const tileLeftMx = -WORLD_MERC / 2 + tx * tileMerc;
      const drawX = (tileLeftMx - camMx) * pxPerMerc;
      for (let ty = minTy; ty <= maxTy; ty++) {
        const entry = this._getTile(styleKey, z, tx, ty);
        const tileTopMy = WORLD_MERC / 2 - ty * tileMerc;
        const drawY = (camMy - tileTopMy) * pxPerMerc;
        if (entry && entry.loaded) {
          ctx.drawImage(entry.img, drawX, drawY, tilePx + 0.75, tilePx + 0.75);
          continue;
        }
        // Instant cached parent-tile fallback while sharp higher-zoom tiles load
        if (z > 10) {
          const pz = z - 1;
          const pMax = 1 << pz;
          const ptx = ((Math.floor(tx / 2) % pMax) + pMax) % pMax;
          const pty = Math.floor(ty / 2);
          const pKey = `${styleKey}:${pz}:${ptx}:${pty}`;
          const parent = this.cache.get(pKey);
          if (parent && parent.loaded && parent.img.naturalWidth > 0) {
            const subX = (tx & 1) * (parent.img.naturalWidth / 2);
            const subY = (ty & 1) * (parent.img.naturalHeight / 2);
            ctx.drawImage(
              parent.img,
              subX,
              subY,
              parent.img.naturalWidth / 2,
              parent.img.naturalHeight / 2,
              drawX,
              drawY,
              tilePx + 0.75,
              tilePx + 0.75
            );
          }
        }
      }
    }

    ctx.restore();
  }
}
