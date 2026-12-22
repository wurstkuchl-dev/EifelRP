/**
 * EifelOS — Shared Constants, API Helper & Pure Formatters
 */

export const PHONE_POI_META = {
  fuel: { color: "#16a34a", glyph: "⛽", label: "Gas Station", short: "Gas" },
  garage: { color: "#2563eb", glyph: "🔧", label: "Garage", short: "Garage" },
  blitzer: { color: "#dc2626", glyph: "!", label: "Speed Camera", short: "Camera" },
  delivery: { color: "#9333ea", glyph: "◆", label: "Shop / Restaurant", short: "Shop" },
  landmark: { color: "#0891b2", glyph: "★", label: "Landmark", short: "Landmark" },
  village: { color: "#eab308", glyph: "V", label: "Village", short: "Village" },
  custom: { color: "#64748b", glyph: "•", label: "Custom Pin", short: "Pin" },
};

export const MAP_STYLE_ORDER = ["evo", "satellite"];
export const MAP_STYLE_LABELS = {
  evo: "World",
  satellite: "Satellite",
};
export const SCALE_OPTIONS = [0.85, 1.0, 1.15, 1.3];

export const ALERT_SOUND_ORDER = ["radar", "siren", "off"];
export const ALERT_SOUND_LABELS = {
  radar: "Radar Detector",
  siren: "Police Siren",
  off: "Off",
};

export const GPS_VOICE_CHOICES = ["female", "male"];
export const GPS_VOICE_LABELS = {
  female: "Female",
  male: "Male",
};

export const KEYBIND_CHOICES = [
  "F9", "F10", "F11", "F12",
  "F6", "F7", "F8", "PAUSE",
  "INSERT", "HOME", "END", "PGUP",
  "PGDN", "ALT+P", "ALT+M", "ALT+O",
];

export const DRIVER_RANKS = [
  { rank: 1, title: "Eifel Rookie", emblem: "★", reqText: "Starting rank", check: () => true, prog: () => 1 },
  {
    rank: 2,
    title: "Village Courier",
    emblem: "📦",
    reqText: "€3,500 earned or 3 missions",
    check: (s) => s.earned >= 3500 || s.missions >= 3,
    prog: (s) => Math.max(s.earned / 3500, s.missions / 3),
  },
  {
    rank: 3,
    title: "Nordschleife Certified",
    emblem: "🏁",
    reqText: "Earn NurbTaxi License (3 BTG laps)",
    check: (s) => s.licensed,
    prog: (s) => s.validLaps / Math.max(1, s.reqLaps),
  },
  {
    rank: 4,
    title: "Adenau Regular",
    emblem: "🛣",
    reqText: "€15,000 earned & 8 missions",
    check: (s) => s.earned >= 15000 && s.missions >= 8,
    prog: (s) => Math.min(s.earned / 15000, s.missions / 8),
  },
  {
    rank: 5,
    title: "Green Hell Pro",
    emblem: "🔥",
    reqText: "€45,000 earned & 20 missions",
    check: (s) => s.earned >= 45000 && s.missions >= 20,
    prog: (s) => Math.min(s.earned / 45000, s.missions / 20),
  },
  {
    rank: 6,
    title: "Eifel Legend",
    emblem: "👑",
    reqText: "€100,000 earned & 40 missions",
    check: (s) => s.earned >= 100000 && s.missions >= 40,
    prog: (s) => Math.min(s.earned / 100000, s.missions / 40),
  },
];

export function isBmwRepairPoi(poi) {
  return poi?.category === "garage" && String(poi.name || "").toLowerCase().includes("bmw m test");
}

export function cleanCameraName(name) {
  const txt = String(name || "").trim().replace(/^blitzer\s+/i, "");
  return txt || "Speed Camera";
}

/** Span that lang_de.js leaves alone: place, station and song names are not ours to translate. */
export function noI18n(text) {
  const span = document.createElement("span");
  span.setAttribute("data-no-i18n", "");
  span.textContent = text;
  return span;
}

export function setPlaceName(el, name, fallback = "") {
  if (name) el.replaceChildren(noI18n(name));
  else el.textContent = fallback;
}

/**
 * Sets a composite text ("Home (on time) · clean") and keeps the place names in it away from lang_de.js.
 * Only whole parts between " · " or " — " count, optionally followed by " (…)"; the rest stays translatable.
 */
export function setNamed(el, text, names) {
  const known = new Set(names);
  const parts = String(text || "").split(/( [·—] )/);
  const nodes = [];
  let plain = "";
  for (let i = 0; i < parts.length; i += 2) {
    const sep = parts[i - 1] || "";
    const head = /^(.*?) \(/.exec(parts[i])?.[1];
    const name = known.has(parts[i]) ? parts[i] : known.has(head) ? head : null;
    if (!name) {
      plain += sep + parts[i];
      continue;
    }
    if (plain + sep) nodes.push(plain + sep);
    nodes.push(noI18n(name));
    plain = parts[i].slice(name.length);
  }
  if (!nodes.length) {
    el.textContent = plain;
    return;
  }
  if (plain) nodes.push(plain);
  el.replaceChildren(...nodes);
}

export function displayPoiName(poi) {
  if (!poi) return "";
  return poi.category === "blitzer" ? cleanCameraName(poi.name) : String(poi.name || "");
}

export function poiCategoryLabel(poi) {
  if (poi?.category === "blitzer" && poi.speed_limit_kmh) return `Speed Camera · ${poi.speed_limit_kmh} km/h`;
  return (PHONE_POI_META[poi?.category] || PHONE_POI_META.custom).label;
}

export function normalizeStyle(s) {
  return s === "satellite" ? "satellite" : "evo";
}

export function normalizeGpsVoiceChoice(raw) {
  const s = String(raw || "").trim().toLowerCase();
  return s === "male" || s === "system_male" ? "male" : "female";
}

export async function apiReq(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export function formatEur(val, decimals = 2) {
  const n = Number(val) || 0;
  const sign = n < 0 ? "-" : "";
  return `${sign}€${Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`;
}

export function formatDist(meters) {
  const m = Math.max(0, Number(meters) || 0);
  return m >= 1000 ? `${(m / 1000).toFixed(2)} km` : `${Math.round(m)} m`;
}

export function formatLapTime(sec) {
  const v = Number(sec || 0);
  if (!Number.isFinite(v) || v <= 0) return "--:--.-";
  const m = Math.floor(v / 60);
  const r = v - m * 60;
  return `${m}:${r < 10 ? "0" : ""}${r.toFixed(1)}`;
}

export function formatCooldownMMSS(sec) {
  const s = Math.max(0, Math.ceil(Number(sec) || 0));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export function formatClockSec(totalSec) {
  const s = Math.max(0, Math.floor(Number(totalSec) || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

export function formatSpokenDist(meters) {
  const m = Math.max(0, Number(meters) || 0);
  if (m >= 1000) {
    const km = Math.round(m / 100) / 10;
    if (km === 1) return "1 kilometer";
    return Number.isInteger(km) ? `${km} kilometers` : `${km.toFixed(1)} kilometers`;
  }
  if (m >= 225) {
    const r = Math.round(m / 50) * 50;
    return `${r} meters`;
  }
  if (m >= 125) return "150 meters";
  return "100 meters";
}

export function capitalizeSpeech(phrase) {
  const s = String(phrase || "").trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : "";
}

export function anchorLabel(mode) {
  if (mode === "auto") return "Auto (Bottom-Left)";
  if (mode === "full_right") return "Bottom-Right";
  if (mode === "full_left") return "Bottom-Left";
  if (mode === "custom") return "Custom (Dragged)";
  if (mode.startsWith("monitor:")) return `Monitor #${Number(mode.split(":")[1]) + 1}`;
  return mode;
}
