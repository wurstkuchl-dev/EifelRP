/**
 * EifelRP — Main Frontend Controller & WebSocket State Bus
 */

import { setNamed } from "./phone/formatters.js";
import { HudWidget } from "./hud.js";
import { RadarWidget } from "./radar.js";
import { PoiPanelWidget } from "./poi_panel.js";

const params = new URLSearchParams(window.location.search);
if (params.get("overlay") === "1") {
  document.body.classList.add("overlay-mode");
}

const state = {
  wsConnected: false,
  telemetry: null,
  pois: [],
  trail: [],
  selectedPoiId: null,
  pinKey: "F9",
};

const toastContainer = document.getElementById("toast-container");
/** Place names in contract texts ("… · Home") that lang_de.js must leave alone. */
function placeNames(contract) {
  const stops = [contract?.pickup, contract?.dropoff, ...(contract?.stops || [])];
  return [...state.pois, ...stops].map((p) => p?.name).filter(Boolean);
}

function showToast(message, level = "info", names = placeNames()) {
  const el = document.createElement("div");
  el.className = `toast${level === "warn" ? " warn" : level === "blitzer" ? " blitzer" : ""}`;
  setNamed(el, message, names);
  toastContainer.appendChild(el);
  setTimeout(() => el.remove(), level === "blitzer" ? 4400 : 3400);
}

const elBankPill = document.getElementById("topbar-bank-pill");
function updateBankPill(economy) {
  if (!elBankPill || !economy?.wallet) return;
  const bal = Number(economy.wallet.balance ?? 5000);
  const sign = bal < 0 ? "-" : "";
  elBankPill.textContent = `${sign}€${Math.abs(bal).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
  elBankPill.classList.toggle("negative", bal < 0);
}

async function apiRequest(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

const hud = new HudWidget();

const btnHeadingUp = document.getElementById("btn-heading-up");
const btnFollow = document.getElementById("btn-follow");
const btnZoomIn = document.getElementById("btn-zoom-in");
const btnZoomOut = document.getElementById("btn-zoom-out");
const btnClearTrail = document.getElementById("btn-clear-trail");
const elMapStyle = document.getElementById("map-style-select");
const btnToggleSidebar = document.getElementById("btn-toggle-sidebar");
const elSidebar = document.getElementById("sidebar");
const elVectorLoading = document.getElementById("vector-loading");

function updatePoiDrawerLabel() {
  if (btnToggleSidebar) {
    btnToggleSidebar.textContent = `POIs (${state.pois.length})`;
  }
}

function updateAlignReadout(cfg) {
  if (!cfg) return;
  if (elMapStyle) elMapStyle.value = cfg.style || "evo";
}

async function fetchEvoVectors() {
  try {
    const data = await apiRequest("GET", "/api/map/vectors");
    radar.loadVectorPayload(data);
    if (elVectorLoading) {
      elVectorLoading.classList.toggle("hidden", data.ready !== false);
    }
  } catch {
    if (elVectorLoading) elVectorLoading.classList.add("hidden");
  }
}

async function saveMapConfig(cfg, notify = false) {
  try {
    const res = await apiRequest("POST", "/api/config/map", cfg);
    if (res.map) {
      radar.setMapConfig(res.map);
      updateAlignReadout(res.map);
    }
    if (notify) showToast("Map alignment saved to database.");
  } catch (err) {
    showToast(err.message, "warn");
  }
}

const radar = new RadarWidget(document.getElementById("radar-canvas"), {
  onFollowChange(following) {
    btnFollow.classList.toggle("active", following);
  },
  onSelectPoi(poi) {
    state.selectedPoiId = poi.id;
    poiPanel.selectPoi(poi);
    radar.setData({ selectedPoiId: poi.id });
    if (elSidebar && window.innerWidth <= 1120) {
      elSidebar.classList.add("open");
      btnToggleSidebar?.classList.add("active");
    }
  },
  onMapConfigChange(cfg, commit) {
    updateAlignReadout(cfg);
    if (commit) saveMapConfig(cfg, false);
  },
});

const poiPanel = new PoiPanelWidget({
  async setQuickPin(cfg) {
    try {
      await apiRequest("POST", "/api/config/quick-pin", cfg);
    } catch (err) {
      showToast(err.message, "warn");
    }
  },
  async pinCurrent(payload) {
    try {
      const res = await apiRequest("POST", "/api/pois/pin-current", payload);
      if (res.poi) {
        poiPanel.selectPoi(res.poi);
      }
    } catch (err) {
      showToast(err.message, "warn");
    }
  },
  async updatePoi(id, payload) {
    try {
      await apiRequest("PUT", `/api/pois/${id}`, payload);
      showToast("POI saved.");
    } catch (err) {
      showToast(err.message, "warn");
    }
  },
  async deletePoi(id) {
    try {
      await apiRequest("DELETE", `/api/pois/${id}`);
      showToast("POI deleted.");
    } catch (err) {
      showToast(err.message, "warn");
    }
  },
  onSelectChange(id) {
    state.selectedPoiId = id;
    radar.setData({ selectedPoiId: id });
  },
  onCenterPoi(poi) {
    radar.centerOn(poi.x, poi.z);
  },
});

// Radar control buttons
// Sync initial button label with default orientation (North-Up on dashboard)
btnHeadingUp.classList.toggle("active", radar.headingUp);
btnHeadingUp.textContent = radar.headingUp ? "Heading-Up" : "North-Up";

btnHeadingUp.addEventListener("click", () => {
  const next = !radar.headingUp;
  radar.setHeadingUp(next);
  btnHeadingUp.classList.toggle("active", next);
  btnHeadingUp.textContent = next ? "Heading-Up" : "North-Up";
});

btnFollow.addEventListener("click", () => {
  const ok = radar.jumpToCar();
  if (!ok) {
    showToast("Waiting for live car coordinates from AC EVO…", "warn");
  }
});

btnZoomIn.addEventListener("click", () => radar.zoomBy(1.35));
btnZoomOut.addEventListener("click", () => radar.zoomBy(1 / 1.35));

// Map style & responsive POI drawer controls
elMapStyle.addEventListener("change", () => {
  const next = { ...radar.mapLayer.getConfig(), style: elMapStyle.value };
  radar.setMapConfig(next);
  saveMapConfig(next, false);
});

if (btnToggleSidebar && elSidebar) {
  btnToggleSidebar.addEventListener("click", () => {
    const isOpen = elSidebar.classList.toggle("open");
    btnToggleSidebar.classList.toggle("active", isOpen);
  });
}

const btnSeedPois = document.getElementById("btn-seed-pois");
if (btnSeedPois) {
  btnSeedPois.addEventListener("click", async () => {
    try {
      const res = await apiRequest("POST", "/api/pois/seed-defaults");
      const added = Number(res.added || 0);
      showToast(
        added > 0
          ? `Restored ${added} preset AC EVO POI${added === 1 ? "" : "s"}.`
          : "All starter AC EVO POIs are already on the map."
      );
    } catch (err) {
      showToast(err.message, "warn");
    }
  });
}

btnClearTrail.addEventListener("click", async () => {
  if (!confirm("Clear all saved road breadcrumbs from the radar?")) return;
  try {
    await apiRequest("DELETE", "/api/trail");
    showToast("Road trail cleared.");
  } catch (err) {
    showToast(err.message, "warn");
  }
});

// Keyboard shortcut in browser: Space to re-center on car
window.addEventListener("keydown", (ev) => {
  if (ev.target && ["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName)) return;
  if (ev.code === "Space") {
    ev.preventDefault();
    radar.setFollowCar(true);
    btnFollow.classList.add("active");
  }
});

function computeNearestPoi(car) {
  if (!car || !state.pois.length) return null;
  let best = null;
  let bestDist = Infinity;
  for (const poi of state.pois) {
    const d = Math.hypot(poi.x - car.x, poi.z - car.z);
    if (d < bestDist) {
      bestDist = d;
      best = poi;
    }
  }
  return best ? { poi: best, dist: bestDist } : null;
}

function applyTelemetry(telemetry) {
  state.telemetry = telemetry;
  hud.setConnectionState(state.wsConnected, telemetry);
  const car = telemetry && telemetry.connected ? telemetry.car : null;
  const nearest = computeNearestPoi(car);
  hud.update(telemetry, nearest);
  radar.setData({ car });
  radar.updateProximityBanner(nearest, car ? car.speed_kmh || 0 : 0);
  poiPanel.setCar(car);
}

// --- WebSocket connection with automatic reconnect ---
function connectWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${window.location.host}/ws`);

  ws.addEventListener("open", () => {
    state.wsConnected = true;
    hud.setConnectionState(true, state.telemetry);
  });

  ws.addEventListener("message", (ev) => {
    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch {
      return;
    }

    switch (msg.type) {
      case "init": {
        state.pois = msg.pois || [];
        state.trail = msg.trail || [];
        if (msg.config?.pin_key) {
          state.pinKey = msg.config.pin_key;
          poiPanel.setHotkeyLabel(state.pinKey);
        }
        if (msg.config?.quick_pin) {
          poiPanel.setQuickPinUI(
            msg.config.quick_pin.category,
            msg.config.quick_pin.speed_limit_kmh
          );
        }
        if (msg.config?.map) {
          radar.setMapConfig(msg.config.map);
          updateAlignReadout(msg.config.map);
        }
        poiPanel.setPois(state.pois);
        updatePoiDrawerLabel();
        updateBankPill(msg.economy);
        radar.setData({ pois: state.pois, trail: state.trail });
        applyTelemetry(msg.telemetry);
        break;
      }
      case "telemetry": {
        applyTelemetry(msg.telemetry);
        break;
      }
      case "trail_point": {
        if (Array.isArray(msg.point)) {
          state.trail.push(msg.point);
          radar.setData({ trail: state.trail });
        }
        break;
      }
      case "trail_cleared": {
        state.trail = [];
        radar.setData({ trail: state.trail });
        break;
      }
      case "poi_created": {
        const poi = msg.poi;
        state.pois = [poi, ...state.pois.filter((p) => p.id !== poi.id)];
        poiPanel.setPois(state.pois);
        updatePoiDrawerLabel();
        radar.setData({ pois: state.pois });
        radar.addPulse(poi);
        showToast(`Pinned: ${poi.name} [${poi.category}]`);
        break;
      }
      case "poi_updated": {
        const poi = msg.poi;
        state.pois = state.pois.map((p) => (p.id === poi.id ? poi : p));
        poiPanel.setPois(state.pois);
        radar.setData({ pois: state.pois });
        break;
      }
      case "poi_deleted": {
        state.pois = state.pois.filter((p) => p.id !== msg.id);
        if (state.selectedPoiId === msg.id) state.selectedPoiId = null;
        poiPanel.setPois(state.pois);
        updatePoiDrawerLabel();
        radar.setData({ pois: state.pois, selectedPoiId: state.selectedPoiId });
        break;
      }
      case "pois_replaced": {
        state.pois = msg.pois || [];
        poiPanel.setPois(state.pois);
        updatePoiDrawerLabel();
        radar.setData({ pois: state.pois });
        break;
      }
      case "economy_event": {
        updateBankPill(msg.economy);
        if (msg.event) {
          const isBlitzer = msg.event.kind === "blitzer";
          showToast(
            `${msg.event.title} — ${msg.event.message}`,
            isBlitzer ? "blitzer" : "info"
          );
        }
        break;
      }
      case "economy_updated": {
        updateBankPill(msg.economy);
        break;
      }
      case "contract_event": {
        if (msg.economy) updateBankPill(msg.economy);
        if (msg.event && msg.event.kind !== "contract_cancelled") {
          showToast(`${msg.event.title} — ${msg.event.message}`, "info", placeNames(msg.contracts?.active));
        }
        break;
      }
      case "garage_updated": {
        if (msg.event) {
          showToast(`${msg.event.title} — ${msg.event.message}`);
        }
        break;
      }
      case "quick_pin_updated": {
        if (msg.quick_pin) {
          poiPanel.setQuickPinUI(msg.quick_pin.category, msg.quick_pin.speed_limit_kmh);
        }
        break;
      }
      case "map_config_updated": {
        if (msg.map) {
          radar.setMapConfig(msg.map);
          updateAlignReadout(msg.map);
        }
        break;
      }
      case "map_vectors_ready": {
        fetchEvoVectors();
        showToast("EVO World Map loaded & cached for offline use!");
        break;
      }
      case "toast": {
        showToast(msg.message, msg.level || "info");
        break;
      }
    }
  });

  ws.addEventListener("close", () => {
    state.wsConnected = false;
    hud.setConnectionState(false, state.telemetry);
    setTimeout(connectWebSocket, 1500);
  });

  ws.addEventListener("error", () => {
    ws.close();
  });
}

connectWebSocket();
fetchEvoVectors();
