/**
 * EifelOS — Smartphone Overlay UI Controller
 * Shares live telemetry, locked 4.3 m EVO World Map vectors, and POI API
 * with the main desktop dashboard. Supports both touch/mouse input AND
 * zero-focus-steal global D-pad / Arrow-key navigation while driving.
 */

import { MAP_STYLES, MapTileLayer } from "./map_tiles.js";
import { EvoVectorMap } from "./evo_vector_map.js";
import { CATEGORY_STYLE } from "./radar.js";
import {
  PHONE_POI_META,
  MAP_STYLE_ORDER,
  MAP_STYLE_LABELS,
  SCALE_OPTIONS,
  ALERT_SOUND_ORDER,
  ALERT_SOUND_LABELS,
  GPS_VOICE_CHOICES,
  GPS_VOICE_LABELS,
  KEYBIND_CHOICES,
  DRIVER_RANKS,
  isBmwRepairPoi,
  cleanCameraName,
  displayPoiName,
  noI18n,
  setPlaceName,
  setNamed,
  poiCategoryLabel,
  normalizeStyle,
  normalizeGpsVoiceChoice,
  apiReq,
  formatEur,
  formatDist,
  formatLapTime,
  formatCooldownMMSS,
  formatClockSec,
  formatSpokenDist,
  capitalizeSpeech,
  anchorLabel,
} from "./phone/formatters.js";
import {
  drawPoiVectorGlyph,
  drawNavCarAvatar,
  drawGForceMeterCanvas,
  getNavTurnSvg,
  pickDistanceClip,
  maneuverTailClip,
  maneuverNearClip,
  maneuverSpatialKey,
} from "./phone/map_artwork.js";
import { createAudioAlertsController } from "./phone/audio_alerts.js";
import { createGpsVoiceController } from "./phone/gps_voice.js";
import { createFmRadioController } from "./phone/fm_radio.js";
import { createScreenNavigator } from "./phone/transitions.js";
import { createNearbyJobsController, setTimeBonus } from "./phone/nearby_jobs.js";

const params = new URLSearchParams(window.location.search);
const isShell = params.get("shell") === "1";
const isTouchDevice = !isShell && (navigator.maxTouchPoints > 0 || window.matchMedia?.("(pointer: coarse)")?.matches);
if (isShell) {
  document.body.classList.add("shell-mode");
}

// Polyfill CanvasRenderingContext2D.roundRect for older iOS Safari (<15.4) WebKit builds
if (typeof CanvasRenderingContext2D !== "undefined" && !CanvasRenderingContext2D.prototype.roundRect) {
  CanvasRenderingContext2D.prototype.roundRect = function (x, y, w, h, radii = 0) {
    const r = Math.max(0, Math.min(Array.isArray(radii) ? radii[0] : Number(radii) || 0, Math.abs(w) / 2, Math.abs(h) / 2));
    this.moveTo(x + r, y);
    this.arcTo(x + w, y, x + w, y + h, r);
    this.arcTo(x + w, y + h, x, y + h, r);
    this.arcTo(x, y + h, x, y, r);
    this.arcTo(x, y, x + w, y, r);
    this.closePath();
    return this;
  };
}

// Special Jobs (backend/career_jobs.py): multi-stop jobs shown in the "gigs" app.
const CAREER_TYPES = new Set(["rescue", "test_run", "transfer", "group"]);
const isCareerType = (t) => CAREER_TYPES.has(t);
// Tour: courier job with several deliveries. Lives in the Courier app, its stops work like those of a special job.
const isTourType = (t) => t === "chain";
const hasStopList = (t) => isCareerType(t) || isTourType(t);

const state = {
  wsConnected: false,
  screen: "home",
  focusIndex: 0,
  mouseActive: !isShell,
  telemetry: null,
  pois: [],
  trail: [],
  hotkeys: { phone: "F10", mouse: "ALT+M", pin: "NONE" },
  overlayCfg: {
    anchor_mode: "auto",
    scale: 1.0,
    text_scale: 1.0,
    opacity: 0.98,
    arrow_nav: false,
    phone_key: "F10",
    mouse_key: "ALT+M",
    auto_mouse_on_open: true,
    sound_alerts: true,
    alert_sound: "radar",
    alert_volume: 0.75,
    gps_voice: true,
    gps_voice_volume: 0.85,
    gps_voice_name: "female",
    lan_enabled: false,
    onboarding_dismissed: false,
    detected_mode: "Browser Mode",
    monitors: [],
  },
  keybindTarget: null,
  mapStyle: "evo",
  economy: {
    wallet: {
      balance: 5000,
      starting_balance: 5000,
      total_fines: 0,
      ticket_count: 0,
      total_fuel_cost: 0,
      total_fuel_liters: 0,
      total_repair_cost: 0,
      total_earned: 0,
      clean_km: 0,
      points: 0,
    },
    transactions: [],
    tickets: [],
    config: {
      blitzer_enabled: true,
      auto_fuel_billing: true,
      auto_repair_billing: true,
    },
  },
  economyStatus: {
    nearby_blitzer: null,
    pending_blitzer: null,
    road_limit: null,
    active_zone: null,
    fuel_pump: null,
    repair_ready: null,
    est_repair_cost: 0,
    total_damage: 0,
  },
  bankTab: "activity",
  selectedBankItem: null,
  serviceOfferFocus: 1,
  serviceOfferBusy: false,
  lastServiceOfferKey: null,
  waypoint: null, // { x, z, name, category, poiId, radius_m }
  routePoints: [],
  routeManeuvers: [],
  routeInitialUturn: false,
  routeMode: "direct",
  routeRemainingM: 0,
  lastRouteFetchMs: 0,
  wrongWaySinceMs: 0,
  routeReqId: 0,
  gpsVoiceAvailable: [],
  gpsVoiceActiveUtterance: null,
  gpsVoiceSources: [],
  gpsVoicePlayGen: 0,
  gpsClipCache: new Map(),
  gpsVoiceDuckTimer: null,
  gpsVoiceDucking: false,
  gpsVoiceSpokenFar: new Set(),
  gpsVoiceSpokenNear: new Set(),
  gpsVoiceRouteKey: "",
  gpsVoiceStartAnnounced: false,
  gpsVoiceApproachAnnounced: false,
  gpsVoiceLastSpeakMs: 0,
  gpsVoiceLastRecalcMs: 0,
  gpsVoiceLastUturnMs: 0,
  gpsVoiceNextNav: null,
  taxiGateClearedJobId: null,
  inspectedPoi: null,
  placesFilter: "all",
  placesOpen: false,
  contracts: {
    offers: [],
    career_offers: [],
    chain_offers: [],
    career_refresh_remaining_sec: 0,
    career_history: [],
    career_stats: { completed: 0, earned: 0, total_km: 0, clean_count: 0 },
    ride_offers: [],
    ride_refresh_remaining_sec: 0,
    ride_refresh_cooldown_sec: 1200,
    taxi_offers: [],
    taxi_refresh_remaining_sec: 0,
    taxi_refresh_cooldown_sec: 1200,
    active: null,
    history: [],
    stats: { completed: 0, earned: 0, total_km: 0, clean_count: 0 },
    ride_history: [],
    ride_stats: { completed: 0, earned: 0, total_km: 0, clean_count: 0 },
    taxi_history: [],
    taxi_stats: { completed: 0, earned: 0, total_km: 0, clean_count: 0 },
  },
  nordschleife: {
    license: { valid_laps: 0, required_laps: 3, laps_remaining: 3, unlocked: false, best_lap_sec: null, best_lap_car: "", total_attempts: 0 },
    laps: [],
    live: { armed: false, active: false, sector: 0, total_sectors: 21, next_gate_name: "Antoniusbuche / Bridge", elapsed_sec: 0, damage_taken: 0, max_new_damage: 100, max_total_damage: 120, invalid_reason: "" },
    rules: { required_laps: 3, max_new_damage: 100, max_total_damage: 120, max_zone_damage: 80, btg_km: 19.1, total_sectors: 21 },
    polyline: [],
  },
  contractLive: null,
  messages: {
    contacts: [],
    threads: {},
    quests: [],
    active_quest: null,
    unread_total: 0,
    quests_completed: 0,
    quests_total: 8,
  },
  selectedContactId: null,
  questBusy: false,
  jobsTab: "offers",
  gigsTab: "offers",
  gigRefreshBusy: false,
  trial: null,
  trialSummary: null,
  trialPickId: null,
  trialBusy: false,
  ridesTab: "offers",
  taxiTab: "offers",
  rideRefreshBusy: false,
  taxiRefreshBusy: false,
  jobBusy: false,
  garage: {
    owned: [],
    catalog: [],
    tiers: [],
    resale_ratio: 0.7,
    config: { enforce_garage: true },
    current: {
      raw_model: "",
      owned: false,
      owned_car_id: null,
      owned_car_name: null,
      catalog_id: null,
      catalog_price_eur: null,
      uncataloged: false,
      can_link: false,
      tier: null,
      tier_code: null,
      tier_label: null,
      payout_mult: 1.0,
      enforce_garage: true,
      needs_starter: true,
      allowed_for_jobs: false,
      reason: "Claim your free Tier 1 starter car in Garage first.",
    },
  },
  garageTab: "owned",
  garageTier: "all",
  garageBusy: false,
  garageArmedKey: null,
  garageArmedTimer: null,
  rentals: {
    active: null,
    live: {
      has_rental: false,
      status: "none",
      in_lot: false,
      on_track: false,
      off_zone_warned: false,
      off_zone_countdown_sec: 0,
      off_zone_strikes: 0,
      est_deductible_eur: 0,
      can_return_free: false,
    },
    quick_rent: null,
    last_receipt: null,
    fleet: [],
    history: [],
    rules: { grace_sec: 45, fine_first_eur: 350, fine_repeat_eur: 500, recovery_fee_eur: 150, clean_dmg_tol: 5 },
  },
  rentalBusy: false,
  rentalDismissedReceiptKey: null,
  selectedCarId: null,
  carHistoryCache: {},
  piEditorOpen: false,
  careerResetStep: 0, // 0 = closed, 1 = step 1 warning, 2 = final confirm
  careerResetBusy: false,
  hudGmeterOverride: false,
  gMeter: {
    lat: 0,
    lon: 0,
    targetLat: 0,
    targetLon: 0,
    displayMag: 0,
    peaks: { brake: 0, accel: 0, left: 0, right: 0 },
    trail: [],
    active: false,
    isUnrestricted: false,
    lastCar: "",
  },
  overlayGameActive: true,
  remoteAudioHost: false,
  carplay: {
    presets: [],
    favorites: [],
    nearby: [],
    searchResults: [],
    config: {
      volume: 0.55,
      auto_pause_outside_game: true,
      last_station_id: "eifel_nbr",
    },
    gps: { lat: 50.34648, lon: 6.96618, live: false },
    tab: "eifel",
    current: null,
    status: "idle",
    statusNote: "",
    muted: false,
    userWantsPlay: false,
    pausedByGameFocus: false,
    triedFallback: false,
    nearbyLoading: false,
    nearbyLoaded: false,
    nearbyMeta: "",
    searchLoading: false,
    searchQuery: "",
    searchPlace: null,
    searchError: "",
    customOpen: false,
  },
};

document.addEventListener("contextmenu", (ev) => ev.preventDefault());

// --- Modular Subsystem Controllers ---
let fmRadio = null;
const audioAlerts = createAudioAlertsController({
  state,
  isShell,
  updateSettingsUI: () => updateSettingsUI(),
  showNotif: (...args) => showNotif(...args),
});
const { getAlertAudioCtx, playSpeedTrapCue, bindSpeedTrapControls } = audioAlerts;

const gpsVoice = createGpsVoiceController({
  state,
  isShell,
  getAlertAudioCtx,
  applyCarPlayVolume: () => fmRadio?.applyCarPlayVolume(),
  updateSettingsUI: () => updateSettingsUI(),
  showNotif: (...args) => showNotif(...args),
});
const {
  speakGps,
  cancelGpsVoice,
  resetGpsVoiceForRoute,
  getGpsVoiceStyleLabel,
  setCarPlayVoiceDuck,
  updateGpsVoiceBtn,
  bindGpsVoiceControls,
} = gpsVoice;

fmRadio = createFmRadioController({
  state,
  isShell,
  showNotif: (...args) => showNotif(...args),
  renderFocus: () => renderFocus(),
  onGameBlur: () => cancelGpsVoice(),
});
const {
  applyCarPlayVolume,
  applyCarPlaySnapshot,
  applyRemoteCarPlayPlayback,
  handleRemoteCarPlayControl,
  stopLocalAudioSilent,
  syncCarPlayGameFocus,
  syncCarPlayNearby,
  renderCarPlay,
  bindCarPlayEvents,
} = fmRadio;

const nearbyJobs = createNearbyJobsController({
  state,
  isShell,
  openScreen: (...args) => openScreen(...args),
  openMessageThread: (...args) => openMessageThread(...args),
  acceptOffer: (...args) => acceptContractOffer(...args),
  acceptQuest: (...args) => acceptSpecialQuest(...args),
  renderFocus: () => renderFocus(),
});
const { contextRow: offerContextRow, refresh: refreshNearbyJobs, drawMarks: drawJobMarks } = nearbyJobs;

// --- Notification Banner & Blitzer Camera Flash ---
const elNotif = document.getElementById("notif-banner");
const elNotifIcon = document.getElementById("notif-icon");
const elNotifTitle = document.getElementById("notif-title");
const elNotifMsg = document.getElementById("notif-msg");
const elBlitzerFlash = document.getElementById("blitzer-flash");
let notifTimer = null;

function triggerBlitzerFlash() {
  if (!elBlitzerFlash) return;
  elBlitzerFlash.classList.remove("active");
  void elBlitzerFlash.offsetWidth;
  elBlitzerFlash.classList.add("active");
}

function showNotif(title, message, icon = "★", durationMs = 3100, variant = "default", isName = false) {
  const msgStr = String(message || "");
  elNotifTitle.textContent = title;
  if (isName) setPlaceName(elNotifMsg, msgStr);
  else setNamed(elNotifMsg, msgStr, placeNames());
  elNotifIcon.textContent = icon;
  elNotif.classList.remove("blitzer", "warn", "clear");
  if (variant === "blitzer" || variant === "warn" || variant === "clear") {
    elNotif.classList.add(variant);
  }
  elNotif.classList.remove("hidden");
  if (variant === "blitzer") {
    triggerBlitzerFlash();
  }
  const effMs = Math.max(durationMs, msgStr.length > 52 ? 5200 : msgStr.length > 32 ? 4200 : durationMs);
  clearTimeout(notifTimer);
  notifTimer = setTimeout(() => {
    elNotif.classList.add("hidden");
    elNotif.classList.remove("blitzer", "warn", "clear");
  }, effMs);
}

/** Every place name the phone currently knows; lang_de.js must not touch these. */
function placeNames() {
  const c = state.contracts || {};
  const aq = state.messages?.active_quest;
  const jobs = [c.active, ...(c.offers || []), ...(c.ride_offers || []), ...(c.taxi_offers || []), ...(c.career_offers || []), ...(c.chain_offers || [])];
  return [
    ...(state.pois || []).flatMap((p) => [p.name, displayPoiName(p)]),
    ...jobs.flatMap((j) => [j?.pickup, j?.dropoff, ...(j?.stops || [])].map((s) => s?.name)),
    ...[c.history, c.ride_history, c.career_history].flatMap((h) => (h || []).map((x) => x.dropoff_name)),
    ...(aq?.stops || []).map((s) => s.name),
    aq?.target_name,
  ].filter(Boolean);
}

function getActiveServiceOffer() {
  return state.nordschleife?.live?.pending_exam_offer || null;
}

function renderServiceModal() {
  const modal = document.getElementById("service-modal");
  const card = document.getElementById("service-modal-card");
  if (!modal || !card) return;
  const offer = getActiveServiceOffer();
  if (!offer) {
    modal.classList.add("hidden");
    state.lastServiceOfferKey = null;
    state.serviceOfferBusy = false;
    return;
  }
  const isExam = offer.kind === "exam";
  const isRepair = offer.kind === "repair";
  const key = isExam
    ? `exam:${offer.lap_number}:${offer.cost_eur}:${offer.can_afford}:${offer.car_damaged}`
    : `${offer.kind}:${offer.poi_id}:${offer.cost_eur}`;
  if (key !== state.lastServiceOfferKey) {
    state.lastServiceOfferKey = key;
    state.serviceOfferFocus = isExam && (!offer.can_afford || offer.car_damaged) ? 0 : 1;
    state.serviceOfferBusy = false;
  }
  card.classList.toggle("repair", isRepair);
  card.classList.toggle("exam", isExam);
  const acceptBtn = document.getElementById("svc-btn-accept");
  if (isExam) {
    const lapNum = Number(offer.lap_number || 1);
    const req = Number(offer.required_laps || 3);
    const fee = Number(offer.cost_eur || 40);
    const blocked = Boolean(offer.car_damaged || !offer.can_afford);
    document.getElementById("sm-icon").textContent = "🏁";
    document.getElementById("sm-kicker").textContent = `NURBTAXI EXAM · LAP ${lapNum} OF ${req}`;
    document.getElementById("sm-title").textContent = offer.title || "Touristenfahrten Gate";
    document.getElementById("sm-amount").textContent = formatEur(fee, 0);
    document.getElementById("sm-meta").textContent = `Run ${lapNum}/${req} · consecutive laps auto-bill ${formatEur(fee, 0)}`;
    if (offer.car_damaged) {
      document.getElementById("sm-note").textContent = `Car is heavily damaged (${Math.round(offer.damage_pts || 0)} dmg). Repair it before testing for your NurbTaxi license.`;
      if (acceptBtn) {
        acceptBtn.textContent = "Damaged";
        acceptBtn.disabled = true;
      }
    } else if (!offer.can_afford) {
      document.getElementById("sm-note").textContent = `Insufficient EifelBank funds (${formatEur(fee, 0)} required per exam run). Drive away to dismiss.`;
      if (acceptBtn) {
        acceptBtn.textContent = `Need ${formatEur(fee, 0)}`;
        acceptBtn.disabled = true;
      }
    } else {
      document.getElementById("sm-note").textContent = `You are about to start a NurbTaxi exam lap. Finish Bridge-to-Gantry without wrecking or resetting. Stay on track for consecutive laps (${formatEur(fee, 0)} each) until you exit or pass ${req}/${req}.`;
      if (acceptBtn) {
        acceptBtn.textContent = `Start · ${formatEur(fee, 0)}`;
        acceptBtn.disabled = false;
      }
    }
    if (blocked) state.serviceOfferFocus = 0;
  } else {
    document.getElementById("sm-icon").textContent = isRepair ? "🔧" : "⛽";
    document.getElementById("sm-kicker").textContent = isRepair
      ? "EIFELBANK · SERVICE QUOTE"
      : "EIFELBANK · FUEL AUTHORIZATION";
    setPlaceName(
      document.getElementById("sm-title"),
      isRepair ? offer.shop_name : offer.station_name,
      isRepair ? "BMW M Test Centre" : "Fuel Station"
    );
    document.getElementById("sm-amount").textContent = formatEur(offer.cost_eur, isRepair ? 0 : 2);
    document.getElementById("sm-meta").textContent = isRepair
      ? `${Math.round(offer.damage_pts || 0)} dmg · bodywork service`
      : `${Number(offer.current_fuel || 0).toFixed(1)} → ${Number(offer.target_fuel || offer.max_fuel || 0).toFixed(1)} L (+${Number(offer.liters || 0).toFixed(1)} L @ €${Number(offer.price_per_l || 1.89).toFixed(2)})`;
    document.getElementById("sm-note").textContent = isRepair
      ? "External read-only mode: this logs & pays in EifelBank. Trigger the actual repair inside ACE."
      : "External read-only mode: this logs & pays to your setup fuel. Refuel inside ACE (app cannot write game memory).";
    if (acceptBtn) {
      acceptBtn.textContent = `Pay ${formatEur(offer.cost_eur, isRepair ? 0 : 2)}`;
      acceptBtn.disabled = false;
    }
  }
  modal.classList.remove("hidden");
  renderFocus();
}

async function respondServiceOffer(accept) {
  const offer = getActiveServiceOffer();
  if (state.serviceOfferBusy || !offer) return;
  const isExam = offer.kind === "exam";
  if (isExam && accept && (offer.car_damaged || !offer.can_afford)) {
    return;
  }
  state.serviceOfferBusy = true;
  const isRepair = offer.kind === "repair";
  try {
    const base = isExam ? "/api/taxi/exam" : isRepair ? "/api/economy/repair" : "/api/economy/fuel";
    const res = await apiReq("POST", `${base}/${accept ? "accept" : "decline"}`);
    if (res.economy) {
      state.economy = res.economy;
      renderEconomy();
    }
    if (isExam) {
      if (res.nordschleife) mergeNordschleifeSnapshot(res.nordschleife);
      else if (state.nordschleife?.live) state.nordschleife.live.pending_exam_offer = null;
      renderTaxi();
    } else if (isRepair) {
      state.economyStatus.pending_repair_offer = null;
    } else {
      state.economyStatus.pending_fuel_offer = null;
    }
    renderServiceModal();
    renderFocus();
    if (!accept) {
      showNotif(
        isExam ? "Exam Declined" : isRepair ? "Repair Declined" : "Refuel Declined",
        isExam ? "Unpaid laps are practice only — won't count for NurbTaxi." : "Pull out and back in to request again.",
        isExam ? "🏁" : isRepair ? "🔧" : "⛽",
        2800
      );
    }
  } catch (err) {
    state.serviceOfferBusy = false;
    showNotif(isExam ? "Exam Error" : isRepair ? "Repair Error" : "Refuel Error", err.message, "!");
  }
}

function renderEconomyContext() {
  const st = state.economyStatus || {};
  const zoneEl = document.getElementById("bank-zone-strip");
  if (zoneEl) {
    if (st.fuel_pump) {
      const fp = st.fuel_pump;
      zoneEl.replaceChildren("⛽ ", noI18n(fp.station_name), ` · +${Number(fp.liters || 0).toFixed(1)} L (${formatEur(fp.cost_eur, 2)})`);
      zoneEl.classList.remove("hidden");
    } else {
      zoneEl.classList.add("hidden");
    }
  }
  renderServiceModal();
}

const TX_ICON_MAP = {
  blitzer: "!",
  fuel: "⛽",
  repair: "🔧",
  exam: "🏁",
  income: "+",
  purchase: "🔑",
  sale: "€",
  rental: "🔑",
  rental_refund: "↩",
  rental_damage: "🔧",
  rental_fine: "⚠",
  transfer_damage: "🔧",
};
const RE_FUEL_DETAIL = new RegExp("\\+([\\d.]+)\\s*L(?:\\s*\\((\\d+×)\\))?(?:\\s*@\\s*€([\\d.]+)/L)?", "i");
const RE_REPAIR_DETAIL = new RegExp("-?([\\d.]+)\\s*dmg(?:\\s*\\(([^)]+)\\))?", "i");
const RE_JOB_DETAIL = new RegExp("^(.+?)\\s*\\(([^)]+)\\)(?:\\s*·\\s*(.+))?$");

function splitTitleSubject(rawTitle) {
  const txt = String(rawTitle || "").trim();
  const sep = txt.indexOf("·");
  return sep >= 0 ? txt.slice(sep + 1).trim() : txt;
}

function summarizeTransaction(tx) {
  const kind = tx.kind || "other";
  const subj = splitTitleSubject(tx.title);
  const rawTitle = String(tx.title || "").trim();
  const clk = tx.game_clock ? tx.game_clock.slice(0, 5) : "";
  let label = rawTitle || "Transaction";
  let place = subj;
  let kicker = "TRANSACTION";

  if (kind === "blitzer") {
    label = "Speeding Ticket";
    place = cleanCameraName(subj);
    kicker = "SPEEDING TICKET";
  } else if (kind === "fuel") {
    label = "Fuel";
    place = subj || "Gas Station";
    kicker = "FUEL RECEIPT";
  } else if (kind === "repair") {
    label = "Vehicle Repair";
    place = subj || "Service";
    kicker = "REPAIR RECEIPT";
  } else if (kind === "exam") {
    label = "NurbTaxi Exam";
    place = subj || "Lap Entry";
    kicker = "EXAM ENTRY FEE";
  } else if (kind === "income") {
    if (rawTitle.startsWith("Job ·") || rawTitle.startsWith("Tour ·")) {
      label = "Courier Payout";
      kicker = "COURIER PAYOUT";
    } else if (rawTitle.startsWith("Ride ·")) {
      label = "Passenger Ride";
      kicker = "RIDE PAYOUT";
    } else if (rawTitle.startsWith("NurbTaxi ·") || rawTitle.startsWith("Ring-Taxi ·")) {
      label = "NurbTaxi Lap";
      kicker = "NURBTAXI PAYOUT";
    } else if (rawTitle.startsWith("Quest ·")) {
      label = "Special Quest";
      kicker = "QUEST PAYOUT";
    } else if (tx.category === "wage") {  // special jobs
      label = "Wages";
      kicker = "WAGES";
    } else {
      label = "Deposit";
      kicker = "DEPOSIT";
    }
    place = subj;
  } else if (kind === "purchase") {
    label = rawTitle.startsWith("Starter ·") ? "Starter Vehicle" : "Vehicle Purchase";
    place = subj || tx.car_model || "";
    kicker = rawTitle.startsWith("Starter ·") ? "STARTER CLAIM" : "VEHICLE PURCHASE";
  } else if (kind === "sale") {
    label = "Vehicle Sale";
    place = subj || tx.car_model || "";
    kicker = "VEHICLE SALE";
  } else if (kind === "rental") {
    label = rawTitle.includes("Overtime") ? "Rental Overtime Lap" : rawTitle.includes("+1 Lap") ? "Rental Extra Lap"
      : rawTitle.includes(" Nordschleife Lap ·") ? "Rental Lap · Nordschleife" : rawTitle.includes(" GP Lap ·") ? "Rental Lap · GP Track"
      : rawTitle.includes("Minimum Fee") ? "Rental Minimum Fee" : "Track Rental";
    place = subj || tx.car_model || "";
    kicker = "EIFELRENTALS";
  } else if (kind === "rental_refund") {
    label = "Rental Refund";
    place = subj || tx.car_model || "";
    kicker = "RENTAL REFUND";
  } else if (kind === "rental_damage") {
    label = "Rental Deductible";
    place = subj || tx.car_model || "";
    kicker = "DAMAGE DEDUCTIBLE";
  } else if (kind === "rental_fine") {
    label = rawTitle.includes("Tow") ? "Rental Tow Recovery" : "Rental Off-Route Fine";
    place = subj || tx.car_model || "";
    kicker = "EIFELRENTALS PENALTY";
  } else if (kind === "transfer_damage") {
    label = "Transfer Damage";
    place = subj || tx.car_model || "";
    kicker = "DAMAGE CHARGE";
  }
  const subParts = [];
  if (place) subParts.push(place);
  if (clk) subParts.push(clk);
  return {
    label,
    place,
    // station, repair shop and camera are places; "Speed Camera" is the stand-in for a nameless one
    placeIsName: ["blitzer", "fuel", "repair"].includes(kind) && Boolean(subj) && place !== "Speed Camera",
    sub: subParts.join(" · "),
    kicker,
    icon: TX_ICON_MAP[kind] || "€",
  };
}

function findTicketForTx(tx) {
  const tickets = state.economy?.tickets || [];
  if (!tickets.length) return null;
  if (tx.created_at) {
    const exact = tickets.find((tk) => tk.created_at && tk.created_at === tx.created_at);
    if (exact) return exact;
  }
  const fine = Math.abs(Number(tx.amount || 0));
  const loc = cleanCameraName(splitTitleSubject(tx.title)).toLowerCase();
  return (
    tickets.find(
      (tk) =>
        Math.abs(Number(tk.fine_eur || 0) - fine) < 0.01 &&
        (!tx.game_clock || tk.game_clock === tx.game_clock) &&
        cleanCameraName(tk.camera_name).toLowerCase() === loc
    ) || null
  );
}

function formatSignedEur(val, forceDecimals = null) {
  const n = Number(val) || 0;
  const dec = forceDecimals !== null ? forceDecimals : Math.abs(n) % 1 === 0 ? 0 : 2;
  return (n > 0 ? "+" : "") + formatEur(n, dec);
}

// --- Pay breakdown of a settled job (Bank and History) ---
const RE_JOB_PAYOUT = /^(Job|Tour|Ride|NurbTaxi|Ring-Taxi|Rescue|Test Run|Transfer|Group Ride) ·/;
const RECEIPT_MISSING = "No breakdown was saved for this payout, only the total.";

// [label, amount] lines of a saved receipt. A job without that part has no line.
function receiptLines(rc, jobType) {
  const works = jobType === "test" || jobType === "test_run"; // their extra comes from the works contract
  const rows = [];
  const add = (label, val) => {
    if (val != null) rows.push([label, Number(val)]);
  };
  add("Base pay", rc.base_eur);
  add(`Stop surcharge +${rc.stop_pct}%`, rc.stop_eur);
  add(`${works ? "Works contract" : "Regular guest"} +${rc.regular_pct}%`, rc.regular_eur);
  add(`Car class ${rc.class_mult}×`, rc.class_eur);
  add("Time bonus", rc.time_bonus_eur);
  add(["ride", "passenger", "taxi", "group"].includes(jobType) ? "Tip" : works ? "Performance bonus" : "Clean bonus", rc.clean_bonus_eur);
  add(`Streak +${rc.streak_pct}%`, rc.streak_eur);
  if (rc.deduction_eur != null) add("Damage deduction", -Number(rc.deduction_eur));
  return rows;
}

function receiptRow(label, value, cls = "") {
  const r = document.createElement("div");
  r.className = "gd-row";
  const s = document.createElement("span");
  s.textContent = label;
  const st = document.createElement("strong");
  if (cls) st.className = cls;
  st.textContent = value;
  r.append(s, st);
  return r;
}

function receiptNote(text) {
  const n = document.createElement("div");
  n.className = "receipt-note";
  n.textContent = text;
  return n;
}

function receiptNodes(rc, jobType, total) {
  if (!rc) return [receiptRow("Total", formatEur(total, 2), "pos"), receiptNote(RECEIPT_MISSING)];
  const works = jobType === "test" || jobType === "test_run";
  const nodes = receiptLines(rc, jobType).map(([label, val]) => receiptRow(label, formatEur(val, 2), val < 0 ? "warn" : ""));
  nodes.push(receiptRow("Total", formatEur(rc.total_eur, 2), "pos"));
  if (rc.tour_total_eur != null) {
    nodes.push(receiptNote("Bonuses and streak count for all deliveries of the tour and are paid with the last one."));
    nodes.push(receiptNote(`Whole tour ${formatEur(rc.tour_total_eur, 2)}`));
  } else if (jobType === "chain") {
    nodes.push(receiptNote("One delivery of a tour. Bonuses come with the last one."));
  } else if (rc.regular_eur || rc.class_eur || rc.streak_eur) {
    nodes.push(receiptNote(works
      ? "Works contract, then car class, then streak, each on the result so far without bonuses, rounded to €10."
      : "Regular guest, then car class, then streak, each on the result so far without bonuses, rounded to €10."));
  }
  // bonuses are booked with these extras already in them
  if ((rc.class_eur || rc.regular_eur) && (rc.time_bonus_eur || rc.clean_bonus_eur)) {
    nodes.push(receiptNote(works
      ? "Bonuses already include the car class and works contract extra."
      : "Bonuses already include the car class and regular guest extra."));
  }
  return nodes;
}

function historyJobType(h) {
  return String(h.tier || "").split(":")[0];
}

// Appends a History row that opens its pay breakdown underneath on tap.
function appendHistoryRow(feed, row, h) {
  if (!state.openReceipts) state.openReceipts = new Set();
  const panel = document.createElement("div");
  panel.className = "gd-rows receipt";
  panel.append(...receiptNodes(h.receipt, historyJobType(h), h.total_eur));
  const chev = document.createElement("span");
  chev.className = "tx-chev";
  const show = (open) => {
    panel.classList.toggle("hidden", !open);
    chev.textContent = open ? "⌄" : "›";
    row.setAttribute("aria-expanded", String(open));
  };
  show(state.openReceipts.has(h.id));
  row.classList.add("nav-item");
  row.setAttribute("role", "button");
  row.append(chev);
  row.addEventListener("click", () => {
    const open = panel.classList.contains("hidden");
    state.openReceipts[open ? "add" : "delete"](h.id);
    show(open);
  });
  feed.append(row, panel);
}
// Reached through state, so each History renderer also works on its own.
state.historyRow = appendHistoryRow;

function openBankDetail(item) {
  state.selectedBankItem = item || null;
  renderBankDetail();
}

function closeBankDetail() {
  state.selectedBankItem = null;
  document.getElementById("bank-detail-sheet")?.classList.add("hidden");
  if (state.screen === "bank") renderFocus();
}

function renderBankDetail() {
  const sheet = document.getElementById("bank-detail-sheet");
  if (!sheet) return;
  const sel = state.selectedBankItem;
  if (!sel) {
    sheet.classList.add("hidden");
    return;
  }

  const badge = document.getElementById("bd-badge");
  const kickerEl = document.getElementById("bd-kicker");
  const amtEl = document.getElementById("bd-amount");
  const titleEl = document.getElementById("bd-title");
  const rowsEl = document.getElementById("bd-rows");
  rowsEl.innerHTML = "";

  const addRow = (label, value, cls = "") => {
    if (value == null || value === "") return;
    const r = document.createElement("div");
    r.className = "gd-row";
    const s = document.createElement("span");
    s.textContent = label;
    const st = document.createElement("strong");
    if (cls) st.className = cls;
    setNamed(st, String(value), names);
    r.append(s, st);
    rowsEl.appendChild(r);
  };

  const names = placeNames();
  const tx = sel.tx;
  if (!tx) {
    sheet.classList.add("hidden");
    return;
  }
  const kind = tx.kind || "other";
  const info = summarizeTransaction(tx);
  const val = Number(tx.amount || 0);
  const detail = String(tx.detail || "").trim();
  if (info.placeIsName) names.push(info.place);

  badge.className = `tx-badge ${kind}`;
  badge.textContent = info.icon;
  kickerEl.textContent = info.kicker;
  amtEl.textContent = formatSignedEur(val, 2);
  amtEl.classList.toggle("pos", val >= 0);
  titleEl.textContent = info.label;

  if (kind === "blitzer") {
    const tk = findTicketForTx(tx);
    addRow("Location", tk ? cleanCameraName(tk.camera_name) : info.place);
    if (tk) {
      addRow("Speed Limit", `${tk.speed_limit_kmh} km/h`);
      addRow("Recorded Speed", `${Math.round(tk.speed_kmh || 0)} km/h`);
      addRow("After Tolerance", `${Math.round(tk.effective_speed_kmh || 0)} km/h`);
      addRow("Over Limit", `+${Math.round(tk.over_kmh || 0)} km/h`, "warn");
      const pts = Number(tk.points || 0);
      addRow("Penalty Points", pts > 0 ? `+${pts} ${pts === 1 ? "pt" : "pts"}` : "None", pts > 0 ? "warn" : "");
    } else if (detail) {
      addRow("Citation", detail);
    }
    if (detail.includes("TEST")) addRow("Note", "Diagnostic test ticket");
  } else if (kind === "fuel") {
    addRow("Station", info.place);
    const fm = detail.match(RE_FUEL_DETAIL);
    if (fm) {
      addRow("Fuel Added", `${fm[1]} L`);
      if (fm[2]) addRow("Pump Taps", fm[2]);
      if (fm[3]) addRow("Price per Liter", `€${fm[3]} / L`);
    } else if (detail) {
      addRow("Details", detail);
    }
  } else if (kind === "repair") {
    addRow("Location", info.place);
    const rm = detail.match(RE_REPAIR_DETAIL);
    if (rm) {
      addRow("Damage Fixed", `${rm[1]} pts`);
      if (rm[2]) addRow("Service Type", rm[2]);
    } else if (detail) {
      addRow("Details", detail);
    }
  } else if (kind === "income") {
    const srcLbl =
      info.label === "Courier Payout"
        ? "Cargo"
        : info.label === "Passenger Ride"
        ? "Passenger"
        : info.label === "NurbTaxi Lap"
        ? "Guest"
        : "Source";
    addRow(srcLbl, info.place);
    const jm = detail.match(RE_JOB_DETAIL);
    if (jm) {
      if (info.label !== "NurbTaxi Lap") names.push(jm[1].trim());
      addRow(info.label === "NurbTaxi Lap" ? "Circuit" : "Destination", jm[1].trim());
      addRow(
        info.label === "NurbTaxi Lap"
          ? "Lap Summary"
          : info.label === "Passenger Ride"
          ? "Ride Summary"
          : "Run Summary",
        jm[2].trim(),
        "pos"
      );
      if (jm[3]) addRow("Notes", jm[3].trim());
    } else if (detail) {
      addRow("Details", detail);
    }
    if (tx.receipt || RE_JOB_PAYOUT.test(String(tx.title || ""))) {
      const jobType = info.label === "Passenger Ride" ? "ride" : info.label === "NurbTaxi Lap" ? "taxi"
        : String(tx.title).startsWith("Group Ride ·") ? "group" : String(tx.title).startsWith("Test Run ·") ? "test"
        : String(tx.title).startsWith("Tour ·") ? "chain" : "courier";
      const head = document.createElement("div");
      head.className = "receipt-head";
      head.textContent = "Pay breakdown";
      rowsEl.append(head, ...receiptNodes(tx.receipt, jobType, val));
    }
  } else if (kind === "exam") {
    addRow("Entry", info.place || "Lap Entry");
    if (detail) addRow("Details", detail);
  } else if (kind === "purchase" || kind === "sale") {
    addRow("Vehicle", info.place);
    if (detail) addRow("Details", detail);
  } else if (kind === "rental" || kind === "rental_refund" || kind === "rental_damage" || kind === "rental_fine") {
    addRow("Rental Car", info.place || tx.car_model);
    if (detail) addRow("Details", detail);
  } else if (detail) {
    addRow("Details", detail);
  }

  if (kind !== "purchase" && kind !== "sale" && kind !== "rental" && kind !== "rental_refund" && kind !== "rental_damage" && kind !== "rental_fine") {
    addRow("Vehicle", tx.car_model);
  }
  addRow("Category", tx.category_label);
  addRow("Time", tx.game_clock ? tx.game_clock.slice(0, 8) : "");
  if (tx.balance_after != null) {
    addRow("Balance After", formatEur(tx.balance_after, 2));
  }
  sheet.classList.remove("hidden");
}

function renderBankSummary(feed, econ) {
  const w = econ.wallet || {};
  const s = econ.summary || {};
  const startBal = Number(s.starting_balance ?? w.starting_balance ?? 5000);
  const net = Number(s.net_eur ?? Number(w.balance ?? startBal) - startBal);
  const incTotal = Number(s.income_total ?? w.total_earned ?? 0);
  const expTotal = Number(s.expense_total ?? 0);

  const hero = document.createElement("div");
  hero.className = "sum-hero";

  const top = document.createElement("div");
  top.className = "sum-net-top";
  const lbl = document.createElement("span");
  lbl.className = "sum-net-lbl";
  lbl.textContent = "Net Gain / Loss";
  const st = document.createElement("span");
  st.className = "sum-net-start";
  st.textContent = `Start ${formatEur(startBal, 0)}`;
  top.append(lbl, st);

  const netEl = document.createElement("div");
  netEl.className = `sum-net-val${net >= 0 ? " pos" : ""}`;
  netEl.textContent = formatSignedEur(net, 2);

  const split = document.createElement("div");
  split.className = "sum-split";
  const cIn = document.createElement("div");
  cIn.className = "sum-split-cell";
  cIn.innerHTML = "<span>Total Earned</span>";
  const vIn = document.createElement("strong");
  vIn.className = "pos";
  vIn.textContent = incTotal > 0 ? formatSignedEur(incTotal, 2) : "€0.00";
  cIn.appendChild(vIn);

  const cOut = document.createElement("div");
  cOut.className = "sum-split-cell";
  cOut.innerHTML = "<span>Total Spent</span>";
  const vOut = document.createElement("strong");
  vOut.textContent = expTotal > 0 ? formatSignedEur(-expTotal, 2) : "€0.00";
  cOut.appendChild(vOut);

  split.append(cIn, cOut);
  hero.append(top, netEl, split);
  feed.appendChild(hero);

  const buildGroup = (heading, rows, isIncome) => {
    const grp = document.createElement("div");
    grp.className = "sum-group";
    const h = document.createElement("div");
    h.className = "sum-group-title";
    h.textContent = heading;
    grp.appendChild(h);
    for (const item of rows) {
      const r = document.createElement("div");
      r.className = "sum-row";
      const left = document.createElement("div");
      left.className = "sum-row-left";
      const nm = document.createElement("span");
      nm.className = "sum-row-name";
      nm.textContent = item.label;
      left.appendChild(nm);
      if (item.meta) {
        const mt = document.createElement("span");
        mt.className = "sum-row-meta";
        mt.textContent = item.meta;
        left.appendChild(mt);
      }
      const val = Number(item.amount || 0);
      const rv = document.createElement("span");
      rv.className = `sum-row-val${val === 0 ? " zero" : isIncome ? " pos" : ""}`;
      rv.textContent = val === 0 ? "€0" : formatSignedEur(isIncome ? val : -val);
      r.append(left, rv);
      grp.appendChild(r);
    }
    feed.appendChild(grp);
  };

  const incRows = (s.income_sources || []).map((src) => ({
    label: src.label,
    amount: src.amount,
    meta: `${src.count} ${src.count === 1 ? "payout" : "payouts"}`,
  }));
  buildGroup("Income by Source", incRows, true);

  const expRows = (s.expenses || []).map((exp) => {
    let meta = "";
    if (exp.key === "fine") {
      const cnt = Number(exp.count || 0);
      const pts = Number(exp.points || 0);
      meta = `${cnt} ${cnt === 1 ? "charge" : "charges"}${pts > 0 ? ` · ${pts} ${pts === 1 ? "pt" : "pts"}` : ""}`;
    } else if (exp.key === "fuel") {
      const cnt = Number(exp.count || 0);
      meta = `${Number(exp.liters || 0).toFixed(1)} L · ${cnt} ${cnt === 1 ? "stop" : "stops"}`;
    } else if (exp.count > 0) {
      meta = `${exp.count} ${exp.count === 1 ? "charge" : "charges"}`;
    }
    return { label: exp.label, amount: exp.amount, meta };
  });
  buildGroup("Expenses", expRows, false);
}

function renderVehicleRecord() {
  const kmEl = document.getElementById("veh-rec-km");
  const jobsEl = document.getElementById("veh-rec-jobs");
  const tkEl = document.getElementById("veh-rec-tickets");
  const fineEl = document.getElementById("veh-rec-fines");
  if (!kmEl || !jobsEl || !tkEl || !fineEl) return;

  const t = state.telemetry;
  const rawModel = String((t?.connected ? t.driver?.car_model : "") || "").trim();
  const gCur = state.garage?.current || {};
  const ownedCar =
    gCur.owned_car_id != null
      ? (state.garage?.owned || []).find((c) => c.id === gCur.owned_car_id) || null
      : null;

  if (!rawModel) {
    kmEl.textContent = "0.0 km";
    jobsEl.textContent = "No active car";
    tkEl.textContent = "0";
    tkEl.classList.remove("warn");
    fineEl.textContent = "—";
    return;
  }

  if (ownedCar) {
    kmEl.textContent = `${Number(ownedCar.km_driven || 0).toFixed(1)} km`;
    const jc = Number(ownedCar.jobs_completed || 0);
    jobsEl.textContent = `${jc} ${jc === 1 ? "job" : "jobs"} completed`;
  } else {
    const sessKm = Number(t?.car?.distance_km || 0);
    kmEl.textContent = `${sessKm.toFixed(1)} km`;
    jobsEl.textContent = "Session · unowned";
  }

  const matchNames = new Set([rawModel.toLowerCase()]);
  if (ownedCar) {
    if (ownedCar.name) matchNames.add(String(ownedCar.name).trim().toLowerCase());
    for (const a of ownedCar.aliases || []) {
      const norm = String(a || "").trim().toLowerCase();
      if (norm) matchNames.add(norm);
    }
  }
  const byCar = state.economy?.summary?.tickets_by_car || {};
  let cnt = 0;
  let fines = 0;
  let pts = 0;
  for (const [cm, rec] of Object.entries(byCar)) {
    if (matchNames.has(cm.trim().toLowerCase())) {
      cnt += Number(rec.count || 0);
      fines += Number(rec.fines_eur || 0);
      pts += Number(rec.points || 0);
    }
  }
  tkEl.textContent = String(cnt);
  tkEl.classList.toggle("warn", cnt > 0);
  if (cnt === 0) {
    fineEl.textContent = "Clean record";
  } else {
    fineEl.textContent = `${formatEur(fines, 0)}${pts > 0 ? ` · ${pts} ${pts === 1 ? "pt" : "pts"}` : ""}`;
  }
}

function renderEconomy() {
  const econ = state.economy || {};
  const w = econ.wallet || {};
  const bal = Number(w.balance ?? 5000);
  const isNeg = bal < 0;

  // Home screen compact balance chip
  const hcBal = document.getElementById("hc-balance");
  if (hcBal) {
    hcBal.textContent = formatEur(bal, 0);
    hcBal.classList.toggle("negative", isNeg);
  }

  const card = document.getElementById("bank-card");
  if (card) card.classList.toggle("negative", isNeg);
  const balEl = document.getElementById("bank-balance");
  if (balEl) balEl.textContent = formatEur(bal, 2);

  document.querySelectorAll(".btab[data-bank-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.bankTab === state.bankTab);
  });

  renderEconomyContext();
  syncGarageBalance();
  renderVehicleRecord();

  const feed = document.getElementById("bank-feed");
  if (!feed) return;
  feed.innerHTML = "";

  if (state.bankTab === "summary") {
    renderBankSummary(feed, econ);
    return;
  }

  const txs = econ.transactions || [];
  if (!txs.length) {
    feed.innerHTML = '<div class="mini-empty">No activity yet.</div>';
    if (state.selectedBankItem) renderBankDetail();
    return;
  }
  for (const tx of txs) {
    const info = summarizeTransaction(tx);
    const row = document.createElement("button");
    row.type = "button";
    row.className = "tx-row nav-item";

    const badge = document.createElement("div");
    badge.className = `tx-badge ${tx.kind || ""}`;
    badge.textContent = info.icon;

    const body = document.createElement("div");
    body.className = "tx-body";
    const title = document.createElement("div");
    title.className = "tx-title";
    title.textContent = info.label;
    const sub = document.createElement("div");
    sub.className = "tx-sub";
    setNamed(sub, info.sub, info.placeIsName ? [info.place] : placeNames());
    body.append(title, sub);

    const amt = document.createElement("div");
    const val = Number(tx.amount || 0);
    amt.className = `tx-amt${val >= 0 ? " pos" : ""}`;
    amt.textContent = formatSignedEur(val);

    const chev = document.createElement("span");
    chev.className = "tx-chev";
    chev.textContent = "›";

    row.append(badge, body, amt, chev);
    row.addEventListener("click", () => openBankDetail({ type: "tx", tx }));
    feed.appendChild(row);
  }
  if (state.selectedBankItem) renderBankDetail();
}

// --- Phase 4A: Virtual Garage & Dealership ---
// Halves go to the even ten like Python's round() in the backend, so the card shows what is paid.
function round10(val) {
  const tens = (Number(val) || 0) / 10;
  const up = Math.round(tens);
  return (up - tens === 0.5 && up % 2 ? up - 1 : up) * 10;
}

function mergeGarageSnapshot(snap) {
  if (!snap || typeof snap !== "object") return;
  if (snap.trial !== undefined) applyTrial(snap.trial);
  const prevCatalog = state.garage?.catalog || [];
  const prevTiers = state.garage?.tiers || [];
  state.garage = {
    ...state.garage,
    ...snap,
    catalog: Array.isArray(snap.catalog) ? snap.catalog : prevCatalog,
    tiers: Array.isArray(snap.tiers) ? snap.tiers : prevTiers,
    owned: Array.isArray(snap.owned) ? snap.owned : state.garage.owned || [],
    config: snap.config ? { ...state.garage.config, ...snap.config } : state.garage.config,
    current: snap.current ? { ...state.garage.current, ...snap.current } : state.garage.current,
  };
}

function clearGarageArm() {
  state.garageArmedKey = null;
  clearTimeout(state.garageArmedTimer);
  state.garageArmedTimer = null;
}

function armGarageAction(key) {
  if (state.garageArmedKey === key) {
    clearGarageArm();
    return true;
  }
  clearGarageArm();
  state.garageArmedKey = key;
  state.garageArmedTimer = setTimeout(() => {
    state.garageArmedKey = null;
    if (state.screen === "garage") renderGarage();
  }, 3500);
  renderGarage();
  return false;
}

function syncGarageBalance() {
  const bal = Number(state.economy?.wallet?.balance ?? 5000);
  const el = document.getElementById("gc-bal");
  if (el) {
    el.textContent = formatEur(bal, 0);
    el.classList.toggle("negative", bal < 0);
  }
  if (state.screen === "garage" && (state.garageTab === "dealer" || state.garageTab === "rentals")) {
    renderGarage();
  } else if (state.screen === "garage" && state.selectedCarId) {
    renderCarDetail();
  }
}

function renderGarageCurrent() {
  const g = state.garage || {};
  const cur = g.current || {};
  const raw = cur.raw_model || "";
  const rLive = state.rentals?.live || {};
  const isRented = Boolean(cur.rented);
  const isOffZone = Boolean(isRented && rLive.off_zone_warned);
  const lapsDone = Number(rLive.has_rental ? rLive.laps_completed : cur.rental_laps_completed ?? 0);

  const hcOwn = document.getElementById("hc-own");
  if (hcOwn) {
    if (raw) {
      if (isRented) {
        hcOwn.textContent = isOffZone
          ? `⚠ ${Math.max(0, Number(rLive.off_zone_countdown_sec || 0))}s`
          : cur.rental_status === "reserved"
          ? "RESERVED"
          : `RENTAL · ${lapsDone}L`;
        hcOwn.classList.remove("owned", "unowned");
        hcOwn.classList.add("rental");
        hcOwn.classList.toggle("offzone", isOffZone);
        hcOwn.dataset.openTab = "rentals";
      } else {
        hcOwn.textContent = cur.owned ? "OWNED" : "UNOWNED";
        hcOwn.classList.toggle("owned", Boolean(cur.owned));
        hcOwn.classList.toggle("unowned", !cur.owned);
        hcOwn.classList.remove("rental", "offzone");
        delete hcOwn.dataset.openTab;
      }
      hcOwn.classList.remove("hidden");
    } else {
      hcOwn.classList.add("hidden");
    }
  }

  const card = document.getElementById("gar-current");
  const modelEl = document.getElementById("gc-model");
  const chipEl = document.getElementById("gc-chip");
  const subEl = document.getElementById("gc-sub");
  const balEl = document.getElementById("gc-bal");
  if (!card || !modelEl || !chipEl || !subEl) return;

  const bal = Number(state.economy?.wallet?.balance ?? 5000);
  if (balEl) {
    balEl.textContent = formatEur(bal, 0);
    balEl.classList.toggle("negative", bal < 0);
  }

  card.classList.toggle("owned", Boolean(raw && cur.owned));
  card.classList.toggle("unowned", Boolean(raw && !cur.owned && !isRented));
  card.classList.toggle("rental", Boolean(raw && isRented));
  card.classList.toggle("offzone", Boolean(raw && isOffZone));
  chipEl.classList.toggle("owned", Boolean(raw && cur.owned));
  chipEl.classList.toggle("unowned", Boolean(raw && !cur.owned && !isRented));
  chipEl.classList.toggle("rental", Boolean(raw && isRented));
  chipEl.classList.toggle("offzone", Boolean(raw && isOffZone));

  if (!raw) {
    modelEl.textContent = "No Active Car";
    chipEl.textContent = "NO CAR";
    subEl.textContent = cur.needs_starter ? "Claim a free T1 starter below" : "Load Eifel Free Roam in ACE";
  } else if (cur.owned) {
    modelEl.textContent = cur.owned_car_name || raw;
    chipEl.textContent = "OWNED";
    const tTxt = cur.tier_code ? `${cur.tier_code} ${cur.tier_label || ""}`.trim() : "Owned";
    subEl.textContent = `${tTxt} · ${Number(cur.payout_mult || 1)}× job pay`;
  } else if (isRented) {
    modelEl.textContent = state.rentals?.active?.car_name || raw;
    chipEl.textContent = isOffZone
      ? `⚠ OFF-ZONE · ${Math.max(0, Number(rLive.off_zone_countdown_sec || 0))}s`
      : cur.rental_status === "reserved"
      ? "RESERVED"
      : `RENTAL · ${lapsDone}L`;
    subEl.textContent = isOffZone
      ? "Back to the track or a rental site before fine!"
      : "Track-only rental · Nordschleife & GP track";
  } else {
    modelEl.textContent = raw;
    chipEl.textContent = "UNOWNED";
    if (cur.catalog_price_eur != null) {
      const isFree = cur.needs_starter && cur.tier === "starter";
      subEl.textContent = isFree
        ? `${cur.tier_code || "T1"} · FREE starter claim`
        : `${cur.tier_code || ""} Dealer: ${formatEur(cur.catalog_price_eur, 0)}`.trim();
    } else {
      subEl.textContent = "Unlisted — link or import below";
    }
  }
  if (state.screen === "vehicle") renderVehicleRecord();
}

async function buyGarageCar(payload, label) {
  if (state.garageBusy) return;
  state.garageBusy = true;
  clearGarageArm();
  try {
    const res = await apiReq("POST", "/api/garage/buy", payload);
    if (res.economy) {
      state.economy = res.economy;
      renderEconomy();
    }
    if (res.garage) mergeGarageSnapshot(res.garage);
    if (res.rentals) mergeRentalsSnapshot(res.rentals);
    state.garageTab = "owned";
    renderGarage();
    renderContracts();
  } catch (err) {
    showNotif(label || "Purchase Failed", err.message, "!", 3200, "warn");
  } finally {
    state.garageBusy = false;
  }
}

async function sellGarageCar(carId) {
  if (state.garageBusy) return;
  state.garageBusy = true;
  clearGarageArm();
  try {
    const res = await apiReq("POST", "/api/garage/sell", { car_id: carId });
    if (res.economy) {
      state.economy = res.economy;
      renderEconomy();
    }
    if (res.garage) mergeGarageSnapshot(res.garage);
    if (res.rentals) mergeRentalsSnapshot(res.rentals);
    renderGarage();
    renderContracts();
  } catch (err) {
    showNotif("Sale Failed", err.message, "!", 3000, "warn");
  } finally {
    state.garageBusy = false;
  }
}

async function linkGarageCar(carId) {
  if (state.garageBusy) return;
  state.garageBusy = true;
  try {
    const res = await apiReq("POST", "/api/garage/link", { car_id: carId });
    if (res.garage) mergeGarageSnapshot(res.garage);
    renderGarage();
    renderContracts();
  } catch (err) {
    showNotif("Link Failed", err.message, "!", 3200, "warn");
  } finally {
    state.garageBusy = false;
  }
}

// --- EifelRentals (Nordschleife & GP Track Rentals) ---
function mergeRentalsSnapshot(snap) {
  if (!snap || typeof snap !== "object") return;
  const prevFleet = state.rentals?.fleet || [];
  const prevReceiptKey = state.rentals?.last_receipt?.id || null;
  const nextReceiptKey = snap.last_receipt?.id || null;
  if (nextReceiptKey && nextReceiptKey !== prevReceiptKey) {
    state.rentalDismissedReceiptKey = null;
  }
  state.rentals = {
    ...state.rentals,
    ...snap,
    fleet: Array.isArray(snap.fleet) ? snap.fleet : prevFleet,
    live: snap.live ? { ...state.rentals.live, ...snap.live } : state.rentals.live,
  };
}

function navigateToRentalSite() {
  const site = state.rentals?.live?.nearest_site || { name: "Touristenfahrten Garage", x: 3962.6, z: 4844.5 };
  setWaypoint(
    {
      x: Number(site.x),
      z: Number(site.z),
      name: site.name,
      category: "garage",
      poiId: 0,
      radius_m: 45,
    },
    true
  );
  openScreen("maps");
  recenterMap();
}

async function bookRental(catalogId) {
  if (state.rentalBusy) return;
  state.rentalBusy = true;
  clearGarageArm();
  try {
    const res = await apiReq("POST", "/api/rentals/book", { catalog_id: catalogId });
    if (res.economy) {
      state.economy = res.economy;
      renderEconomy();
    }
    if (res.rentals) mergeRentalsSnapshot(res.rentals);
    state.garageTab = "rentals";
    renderGarage();
    renderContractLive();
    updateDynamicIsland();
    const feed = document.getElementById("gar-feed");
    if (feed) feed.scrollTop = 0;
  } catch (err) {
    showNotif("Rental Failed", err.message, "!", 3400, "warn");
  } finally {
    state.rentalBusy = false;
  }
}

async function cancelRental() {
  if (state.rentalBusy) return;
  state.rentalBusy = true;
  clearGarageArm();
  try {
    const res = await apiReq("POST", "/api/rentals/cancel");
    if (res.economy) {
      state.economy = res.economy;
      renderEconomy();
    }
    if (res.rentals) mergeRentalsSnapshot(res.rentals);
    renderGarage();
    renderContractLive();
    updateDynamicIsland();
  } catch (err) {
    showNotif("Cancel Failed", err.message, "!", 3200, "warn");
  } finally {
    state.rentalBusy = false;
  }
}

async function returnRental(forceAway = false) {
  if (state.rentalBusy) return;
  state.rentalBusy = true;
  clearGarageArm();
  try {
    const res = await apiReq("POST", "/api/rentals/return", { force_away: Boolean(forceAway) });
    if (res.economy) {
      state.economy = res.economy;
      renderEconomy();
    }
    if (res.rentals) mergeRentalsSnapshot(res.rentals);
    renderGarage();
    renderContractLive();
    updateDynamicIsland();
  } catch (err) {
    showNotif("Return Blocked", err.message, "!", 3600, "warn");
  } finally {
    state.rentalBusy = false;
  }
}

function updateRentalLiveDom() {
  const r = state.rentals || {};
  const live = r.live || {};
  const act = r.active || null;
  renderGarageCurrent();
  const tabRent = document.getElementById("gtab-rentals");
  if (tabRent) {
    if (act && live.off_zone_warned) {
      tabRent.textContent = "⚠ Rental";
      tabRent.classList.add("rent-alert");
    } else if (act) {
      tabRent.textContent = act.status === "reserved" ? "Rentals •" : `Rental (${Number(live.laps_completed ?? act.laps_completed ?? 0)}L)`;
      tabRent.classList.remove("rent-alert");
    } else {
      tabRent.textContent = "Rentals";
      tabRent.classList.remove("rent-alert");
    }
  }
  if (state.screen !== "garage" || state.garageTab !== "rentals" || !act) return;
  const feed = document.getElementById("gar-feed");
  const card = feed?.querySelector(".rent-active-card");
  if (!card) return;
  const wasOffZone = card.dataset.offZone === "1";
  const nowOffZone = Boolean(live.off_zone_warned);
  const wasFree = card.dataset.canFree === "1";
  const nowFree = Boolean(live.can_return_free);
  const wasInLot = card.dataset.inLot === "1";
  const nowInLot = Boolean(live.in_lot);
  if (wasOffZone !== nowOffZone || wasFree !== nowFree || wasInLot !== nowInLot || card.dataset.track !== (live.track || "")
    || card.dataset.credit !== (live.affordable || "all")) {
    renderGarage();
    return;
  }
  const cdEl = card.querySelector("[data-rent-countdown]");
  if (cdEl && nowOffZone) {
    const cd = Math.max(0, Number(live.off_zone_countdown_sec || 0));
    const st = Number(live.off_zone_strikes || 0);
    const rules = r.rules || {};
    const nextFine = st === 0 ? Number(rules.fine_first_eur || 350) : Number(rules.fine_repeat_eur || 500);
    cdEl.textContent = `Back to the track or a rental site in ${cd}s or face €${nextFine} fine (Strike ${st}/3)`;
  }
  const badgeEl = card.querySelector("[data-rent-status-badge]");
  if (badgeEl && nowOffZone) {
    badgeEl.textContent = `⚠ OFF-ZONE · ${Math.max(0, Number(live.off_zone_countdown_sec || 0))}s`;
  }
  const lapsTxt = (n, best) => `${Number(n || 0)}L${best ? ` · ${formatLapTime(best)}` : ""}`;
  for (const [attr, txt] of [
    ["data-rent-nord", lapsTxt(live.laps_nord, live.best_lap_sec)],
    ["data-rent-gp", lapsTxt(live.laps_gp, live.best_gp_sec)],
    ["data-rent-fees", formatEur(live.laps_fee_eur || 0, 0)],
    ["data-rent-prepaid", `${Number(live.laps_remaining || 0)}L`],
  ]) {
    const el = card.querySelector(`[${attr}]`);
    if (el) el.textContent = txt;
  }
  const dmgEl = card.querySelector("[data-rent-dmg]");
  if (dmgEl) {
    const dmg = Number(live.cumulative_damage ?? act.cumulative_damage ?? 0);
    const ded = Number(live.est_deductible_eur ?? 0);
    dmgEl.textContent = `${dmg.toFixed(0)} pts · ${ded > 0 ? formatEur(ded, 0) : "€0"}`;
  }
  const fineEl = card.querySelector("[data-rent-fines]");
  if (fineEl) {
    const fines = Number(live.fines_eur ?? act.fines_eur ?? 0);
    fineEl.textContent = formatEur(fines, 0);
    fineEl.classList.toggle("warn", fines > 0);
  }
}

function renderRentalsTab(feed, bal) {
  const r = state.rentals || {};
  const act = r.active || null;
  const live = r.live || {};
  const rules = r.rules || { grace_sec: 45, fine_first_eur: 350, fine_repeat_eur: 500, recovery_fee_eur: 150, clean_dmg_tol: 5 };
  const quick = r.quick_rent || null;
  const receipt = r.last_receipt || null;
  const fleet = r.fleet || [];
  const history = r.history || [];

  // 0. Test drive running: the rental buttons below are locked, say why (same banner as the job apps)
  if (state.trial) {
    const lock = document.createElement("div");
    lock.className = "job-lock-banner other-active";
    lock.id = "rent-other-banner";
    const lockMsg = document.createElement("span");
    lockMsg.className = "jlb-msg";
    lockMsg.textContent = "Test drive running";
    const lockBtn = document.createElement("button");
    lockBtn.className = "jlb-btn nav-item";
    lockBtn.dataset.open = "garage";
    lockBtn.dataset.openTab = "dealer";
    lockBtn.textContent = "Dealer ›";
    lock.append(lockMsg, lockBtn);
    feed.appendChild(lock);
  }

  // 1. Active / Reserved Rental Hero Card
  if (act) {
    const isRes = act.status === "reserved";
    const isOff = Boolean(!isRes && live.off_zone_warned);
    const canFree = Boolean(!isRes && live.can_return_free);
    const inLot = Boolean(live.in_lot);
    const lapsPrepaid = Number(live.laps_remaining ?? act.laps_remaining ?? 0);
    const cumDmg = Number(live.cumulative_damage ?? act.cumulative_damage ?? 0);
    const estDed = Number(live.est_deductible_eur ?? 0);
    const finesEur = Number(live.fines_eur ?? act.fines_eur ?? 0);
    const towFee = Number(rules.recovery_fee_eur || 150);

    const card = document.createElement("div");
    card.className = `rent-active-card${isOff ? " offzone" : isRes ? " reserved" : ""}`;
    card.dataset.offZone = isOff ? "1" : "0";
    card.dataset.canFree = canFree ? "1" : "0";
    card.dataset.inLot = inLot ? "1" : "0";
    card.dataset.track = live.track || "";
    card.dataset.credit = live.affordable || "all";

    const head = document.createElement("div");
    head.className = "rent-ah-top";
    const tTag = document.createElement("span");
    tTag.className = `gar-tier-tag ${act.tier || "street"}`;
    tTag.textContent = `${act.tier_code || "T2"} ${act.tier_label || "Rental"}`;
    const stPill = document.createElement("span");
    stPill.className = `rent-status-pill${isOff ? " danger" : isRes ? " reserved" : ""}`;
    stPill.dataset.rentStatusBadge = "1";
    stPill.textContent = isOff
      ? `⚠ OFF-ZONE · ${Math.max(0, Number(live.off_zone_countdown_sec || 0))}s`
      : isRes
      ? "RESERVED"
      : inLot
      ? "AT RENTAL SITE"
      : live.track === "gp"
      ? "ON GP TRACK"
      : live.on_track
      ? "ON NORDSCHLEIFE"
      : "ACTIVE";
    head.append(tTag, stPill);

    const title = document.createElement("div");
    title.className = "rent-ah-name";
    title.textContent = act.car_name || act.catalog_id;

    card.append(head, title);

    if (isOff) {
      const alertBox = document.createElement("div");
      alertBox.className = "rent-offzone-alert";
      const st = Number(live.off_zone_strikes || 0);
      const nextFine = st === 0 ? Number(rules.fine_first_eur || 350) : Number(rules.fine_repeat_eur || 500);
      const cd = Math.max(0, Number(live.off_zone_countdown_sec || 0));
      alertBox.dataset.rentCountdown = "1";
      alertBox.textContent = `Back to the track or a rental site in ${cd}s or face €${nextFine} fine (Strike ${st}/3)`;
      card.appendChild(alertBox);
    } else if (isRes) {
      const note = document.createElement("div");
      note.className = "rent-ah-note";
      note.textContent = "Switch into this car in the in-game garage at the Touristenfahrten, in the historic paddock or in the GP pit lane — your rental starts by itself. Cancelling before pickup is free.";
      card.appendChild(note);
    }

    const prices = document.createElement("div");
    prices.className = "rent-ah-note";
    prices.textContent = `Nordschleife lap ${formatEur(act.lap_nord_eur || 0, 0)} · GP lap ${formatEur(act.lap_gp_eur || 0, 0)}`;
    card.appendChild(prices);
    if (live.affordable === "gp" || live.affordable === "none") {
      const credit = document.createElement("div");
      credit.className = "rent-ah-note warn";
      credit.textContent = live.affordable === "gp" ? "Balance still covers: GP lap" : isRes ? "Balance still covers: no lap" : "Balance still covers: no lap. Please return the car.";
      card.appendChild(credit);
    }

    const stats = document.createElement("div");
    stats.className = "rent-stat-grid";
    const mkStat = (lbl, val, attr, warn = false) => {
      const box = document.createElement("div");
      box.className = "rent-stat-cell";
      const sp = document.createElement("span");
      sp.textContent = lbl;
      const st = document.createElement("strong");
      if (attr) st.setAttribute(attr, "1");
      if (warn) st.classList.add("warn");
      st.textContent = val;
      box.append(sp, st);
      return box;
    };
    const lapsTxt = (n, best) => `${Number(n || 0)}L${best ? ` · ${formatLapTime(best)}` : ""}`;
    const dmgCell = mkStat("Damage · Ded.", `${cumDmg.toFixed(0)} pts · ${estDed > 0 ? formatEur(estDed, 0) : "€0"}`, "data-rent-dmg", estDed > 0);
    if (!lapsPrepaid) dmgCell.classList.add("wide");
    stats.append(
      mkStat("Nordschleife", lapsTxt(live.laps_nord ?? act.laps_nord, live.best_lap_sec ?? act.best_lap_sec), "data-rent-nord"),
      mkStat("GP Track", lapsTxt(live.laps_gp ?? act.laps_gp, live.best_gp_sec ?? act.best_gp_sec), "data-rent-gp"),
      mkStat("Lap Fees", formatEur(live.laps_fee_eur ?? act.rental_fee_eur ?? 0, 0), "data-rent-fees"),
      dmgCell,
      mkStat("Fines", formatEur(finesEur, 0), "data-rent-fines", finesEur > 0)
    );
    if (lapsPrepaid) stats.appendChild(mkStat("Prepaid Laps", `${lapsPrepaid}L`, "data-rent-prepaid"));
    card.appendChild(stats);

    const actions = document.createElement("div");
    actions.className = "rent-ah-actions";
    if (isRes) {
      const routeBtn = document.createElement("button");
      routeBtn.className = "gar-act-btn link nav-item";
      routeBtn.textContent = "➤ Route to Rental Site";
      routeBtn.addEventListener("click", navigateToRentalSite);

      const armKey = "rental:cancel";
      const armed = state.garageArmedKey === armKey;
      const cancelBtn = document.createElement("button");
      cancelBtn.className = `gar-act-btn nav-item ${armed ? "armed" : "sell"}`;
      cancelBtn.textContent = armed ? "Confirm Cancel?" : Number(act.rental_fee_eur || 0) > 0 ? `Cancel (+${formatEur(act.rental_fee_eur, 0)})` : "Cancel (Free)";
      cancelBtn.addEventListener("click", () => {
        if (armGarageAction(armKey)) cancelRental();
      });
      actions.append(routeBtn, cancelBtn);
    } else {
      const retBtn = document.createElement("button");
      if (canFree) {
        retBtn.className = "gar-act-btn free nav-item";
        retBtn.textContent = "Return (Free)";
        retBtn.addEventListener("click", () => returnRental(false));
      } else {
        const towKey = "rental:tow";
        const towArmed = state.garageArmedKey === towKey;
        retBtn.className = `gar-act-btn nav-item ${towArmed ? "armed" : "sell"}`;
        retBtn.textContent = towArmed ? `Pay €${towFee} Tow?` : `Tow Return (€${towFee})`;
        retBtn.addEventListener("click", () => {
          if (armGarageAction(towKey)) returnRental(true);
        });
      }
      actions.append(retBtn);
    }
    card.appendChild(actions);

    if (!isRes && !inLot) {
      const rtBtn = document.createElement("button");
      rtBtn.className = `rent-route-wide nav-item${isOff ? " urgent" : ""}`;
      rtBtn.textContent = isOff ? "➤ Route Back to a Rental Site NOW" : "➤ Route to Nearest Rental Site (Free Return)";
      rtBtn.addEventListener("click", navigateToRentalSite);
      card.appendChild(rtBtn);
    }
    feed.appendChild(card);
  }

  // 2. Last Return Receipt Card (dismissible)
  if (!act && receipt && receipt.id !== state.rentalDismissedReceiptKey) {
    const rec = document.createElement("div");
    rec.className = "rent-receipt-card";
    const rTop = document.createElement("div");
    rTop.className = "rent-rc-top";
    const rTitle = document.createElement("strong");
    const reasonLbl =
      receipt.return_reason === "repossessed"
        ? "Repossessed"
        : Number(receipt.recovery_due_eur || 0) > 0
        ? "Tow Return"
        : "Clean Return";
    rTitle.textContent = `Receipt · ${receipt.car_name} (${reasonLbl})`;
    const rClose = document.createElement("button");
    rClose.className = "rent-rc-close";
    rClose.textContent = "✕";
    rClose.addEventListener("click", () => {
      state.rentalDismissedReceiptKey = receipt.id;
      renderGarage();
    });
    rTop.append(rTitle, rClose);

    const rBody = document.createElement("div");
    rBody.className = "rent-rc-meta";
    const addLine = (txt) => {
      const line = document.createElement("div");
      line.textContent = txt;
      rBody.appendChild(line);
    };
    for (const [label, n, best] of [
      ["Nordschleife", Number(receipt.laps_nord || 0), receipt.best_lap_sec],
      ["GP track", Number(receipt.laps_gp || 0), receipt.best_gp_sec],
    ]) {
      if (n) addLine(`${label}: ${n} ${n === 1 ? "lap" : "laps"}${best ? ` · best lap ${formatLapTime(best)}` : ""}`);
    }
    const lost = Number(receipt.laps_booked || 0) - Number(receipt.laps_completed || 0);
    if (lost > 0) addLine(`Paid but not counted: ${lost} ${lost === 1 ? "lap" : "laps"}`);
    // A fee takes no more than the balance held: name what was due and what was really charged
    const fee = (txt, due, paid) =>
      `${txt}${Number(paid || 0) < Number(due || 0) ? ` · charged ${formatEur(paid || 0, 0)} (balance used up)` : ""}`;
    const minDue = Number(receipt.min_fee_due_eur || 0);
    const dedDue = Number(receipt.deductible_due_eur || 0);
    const finesDue = Number(receipt.fines_due_eur || 0);
    const towDue = Number(receipt.recovery_due_eur || 0);
    addLine(
      minDue > 0
        ? fee(`Minimum fee: ${formatEur(minDue, 0)} (no lap driven)`, minDue, receipt.min_fee_eur)
        : `Lap fees: ${formatEur(Number(receipt.rental_fee_eur || 0) + Number(receipt.overtime_fee_eur || 0), 0)}`
    );
    addLine(
      dedDue > 0
        ? fee(`Dmg ${Number(receipt.damage_pts || 0).toFixed(0)} pts (${formatEur(dedDue, 0)})`, dedDue, receipt.deductible_eur)
        : "€0 damage"
    );
    if (finesDue > 0) addLine(fee(`Fines ${formatEur(finesDue, 0)}`, finesDue, receipt.fines_eur));
    if (towDue > 0) addLine(fee(`Tow ${formatEur(towDue, 0)}`, towDue, receipt.recovery_fee_eur));
    addLine(`Total ${formatEur(receipt.total_cost_eur || 0, 0)}`);
    rec.append(rTop, rBody);
    feed.appendChild(rec);
  }

  // Both lap prices and the rent button. Booking is free, but the least a rental costs is one GP lap.
  const priceRow = (car, key) => {
    const nord = Number(car.quote.lap_nord_eur || 0);
    const gp = Number(car.quote.lap_gp_eur || 0);
    const row = document.createElement("div");
    row.className = "rent-pack-row";
    for (const [label, fee] of [["Nordschleife lap", nord], ["GP lap", gp]]) {
      const cell = document.createElement("div");
      cell.className = "rent-price-cell";
      const sp = document.createElement("span");
      sp.textContent = label;
      const st = document.createElement("strong");
      st.textContent = formatEur(fee, 0);
      cell.append(sp, st);
      row.appendChild(cell);
    }
    const canAff = bal >= gp;
    const armed = state.garageArmedKey === key;
    const btn = document.createElement("button");
    btn.className = `rent-pack-btn nav-item${armed ? " armed" : ""}${act || state.trial || !canAff ? " unaffordable" : ""}`;
    btn.disabled = Boolean(state.trial);
    const lbl = document.createElement("strong");
    lbl.textContent = armed ? "Confirm?" : "Rent";
    btn.appendChild(lbl);
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (act) {
        showNotif("Rental Active", `Return or cancel your ${act.car_name} first.`, "🔑", 2600, "warn");
        return;
      }
      if (!canAff) {
        showNotif("Insufficient Funds", `Need ${formatEur(gp - bal, 0)} more for ${car.name}.`, "€", 2600, "warn");
        return;
      }
      if (armGarageAction(key)) bookRental(car.id);
    });
    row.appendChild(btn);
    return row;
  };

  // 3. Quick-Rent Card (when already seated in an unowned T2-T5 car!)
  if (!act && quick && quick.quote) {
    const qc = document.createElement("div");
    qc.className = "rent-quick-card";
    const qk = document.createElement("div");
    qk.className = "rent-qk-kicker";
    qk.textContent = quick.in_lot ? "SEATED AT A RENTAL SITE · INSTANT START" : "YOUR CURRENT UNOWNED CAR";
    const qn = document.createElement("div");
    qn.className = "rent-qk-name";
    qn.textContent = `${quick.name} (${quick.tier_code})`;
    const qs = document.createElement("div");
    qs.className = "rent-qk-sub";
    qs.textContent = quick.in_lot
      ? `Starts immediately, every lap is billed when it starts · Max €${quick.quote.deductible_cap_eur} deductible`
      : `Reserves for free · starts when you sit in it at a rental site · Max €${quick.quote.deductible_cap_eur} ded.`;
    const qRow = priceRow(quick, `rent:quick:${quick.id}`);
    qc.append(qk, qn, qs, qRow);
    feed.appendChild(qc);
  }

  // 4. Compact Rules Strip
  const rulesBar = document.createElement("div");
  rulesBar.className = "rent-rules-strip";
  rulesBar.textContent = `EifelRentals · Nordschleife & GP track · every lap is billed when it starts, returning without a lap costs one GP lap · €0 damage if ≤${rules.clean_dmg_tol || 5} pts · ${rules.grace_sec || 45}s off-route grace (€${rules.fine_first_eur || 350}/€${rules.fine_repeat_eur || 500} fine)`;
  feed.appendChild(rulesBar);

  // 5. Rentable T2-T5 Fleet Cards
  const filt = state.garageTier === "all" || state.garageTier === "starter"
    ? fleet
    : fleet.filter((c) => c.tier === state.garageTier);
  if (!filt.length) {
    const empty = document.createElement("div");
    empty.className = "mini-empty";
    empty.textContent = fleet.length
      ? "You already own every vehicle in this tier!"
      : "Loading EifelRentals fleet…";
    feed.appendChild(empty);
  } else {
    for (const entry of filt) {
      const q = entry.quote || {};
      const minFee = Number(q.lap_gp_eur || 0);
      const card = document.createElement("div");
      card.className = `gar-card rent-fleet-card${bal < minFee && !act ? " unaffordable" : ""}`;
      card.addEventListener("click", () => openCarDetail(entry.id));

      const top = document.createElement("div");
      top.className = "gar-row-top";
      const badges = document.createElement("div");
      badges.className = "gar-badges";
      const tTag = document.createElement("span");
      tTag.className = `gar-tier-tag ${entry.tier}`;
      tTag.textContent = `${entry.tier_code} ${entry.tier_label}`;
      const piPill = formatPiBadge(entry);
      if (piPill) badges.append(tTag, piPill);
      else badges.append(tTag);
      const ded = document.createElement("span");
      ded.className = "rent-ded-cap";
      ded.textContent = `Max €${Number(q.deductible_cap_eur || 0)} ded.`;
      top.append(badges, ded);

      const name = document.createElement("div");
      name.className = "gar-name";
      name.textContent = entry.name;

      const specLine = buildSpecLine(entry);

      const packRow = priceRow({ ...entry, quote: q }, `rent:${entry.id}`);
      card.append(top, name, specLine, packRow);
      feed.appendChild(card);
    }
  }

  // 6. Recent Rental History
  if (history.length) {
    const sep = document.createElement("div");
    sep.className = "lap-log-sep";
    sep.textContent = `Past Rentals (${history.length})`;
    feed.appendChild(sep);
    for (const h of history.slice(0, 8)) {
      const row = document.createElement("div");
      row.className = "rent-hist-row";
      const left = document.createElement("div");
      left.className = "rent-hist-l";
      const nm = document.createElement("strong");
      nm.textContent = `${h.car_name} (${h.tier_code || "T2"})`;
      const meta = document.createElement("small");
      const mParts = [`${h.laps_completed || 0}/${h.laps_booked || 0}L`];
      if (h.best_lap_sec) mParts.push(`PB ${formatLapTime(h.best_lap_sec)}`);
      if (Number(h.deductible_eur || 0) > 0) mParts.push(`Ded €${Math.round(h.deductible_eur)}`);
      if (Number(h.fines_eur || 0) > 0) mParts.push(`Fines €${Math.round(h.fines_eur)}`);
      if (h.return_reason === "repossessed") mParts.push("Repo");
      meta.textContent = mParts.join(" · ");
      left.append(nm, meta);
      const cost = document.createElement("span");
      cost.className = "rent-hist-cost";
      cost.textContent = formatEur(h.total_cost_eur || 0, 0);
      row.append(left, cost);
      feed.appendChild(row);
    }
  }
}

function formatPiBadge(item) {
  if (item?.pi == null) return null;
  const pill = document.createElement("span");
  pill.className = `gar-pi-pill${item.pi_verified ? " verified" : ""}`;
  pill.textContent = item.pi_verified ? `PI ${item.pi}` : `PI ~${item.pi}`;
  pill.title = item.pi_verified ? "Verified AC EVO index" : "Estimated index (tap car to edit)";
  return pill;
}

function buildSpecLine(item) {
  const line = document.createElement("div");
  line.className = "gar-spec-line";
  const left = document.createElement("span");
  const parts = [];
  if (item?.power_hp != null) parts.push(`${item.power_hp} hp`);
  if (item?.weight_kg != null) parts.push(`${Number(item.weight_kg).toLocaleString("en-US")} kg`);
  if (item?.drivetrain) parts.push(item.drivetrain);
  left.textContent = parts.length ? parts.join(" · ") : "Custom vehicle";
  const chev = document.createElement("span");
  chev.className = "gar-spec-chev";
  chev.textContent = "Specs ›";
  line.append(left, chev);
  return line;
}

function openCarDetail(catalogId) {
  state.selectedCarId = catalogId || null;
  state.piEditorOpen = false;
  clearGarageArm();
  renderCarDetail();
  const owned = state.garage?.owned || [];
  const ownedEntry = owned.find((c) => c.catalog_id === catalogId) || null;
  if (ownedEntry) {
    loadCarHistory(ownedEntry.id, catalogId);
  }
}

async function loadCarHistory(carId, catalogId) {
  try {
    const res = await apiReq("GET", `/api/garage/${carId}/history`);
    if (res && res.history) {
      state.carHistoryCache[String(carId)] = res.history;
      if (state.selectedCarId === catalogId) renderCarDetail();
    }
  } catch {
    // non-fatal: cached live odometer/top-speed stats remain shown
  }
}

function renderCarLogbook(ownedEntry) {
  const box = document.getElementById("gd-logbook");
  if (!box) return;
  if (!ownedEntry) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  const hist = state.carHistoryCache[String(ownedEntry.id)] || null;
  const km = Number(hist ? hist.km_driven : ownedEntry.km_driven || 0);
  const cleanKm = Number(hist ? hist.clean_km : ownedEntry.clean_km ?? km);
  const cleanPct = hist
    ? Number(hist.clean_pct ?? 100)
    : km >= 0.2
    ? Math.max(0, Math.min(100, Math.round((cleanKm / km) * 100)))
    : 100;
  const topSpd = Math.round(Number(hist ? hist.max_speed_kmh : ownedEntry.max_speed_kmh || 0));

  const badge = document.getElementById("gd-lb-clean-badge");
  if (badge) {
    badge.textContent = cleanPct >= 95 ? `${cleanPct}% clean` : `${cleanPct}% clean`;
    badge.classList.toggle("warn", cleanPct < 85);
  }
  const odoEl = document.getElementById("gd-lb-odo");
  const ckmEl = document.getElementById("gd-lb-clean-km");
  const topEl = document.getElementById("gd-lb-top");
  const btgEl = document.getElementById("gd-lb-btg");
  const tktEl = document.getElementById("gd-lb-tickets");
  const finEl = document.getElementById("gd-lb-fines");
  const ernEl = document.getElementById("gd-lb-earned");
  const cstEl = document.getElementById("gd-lb-costs");

  if (odoEl) odoEl.textContent = `${km.toFixed(1)} km`;
  if (ckmEl) ckmEl.textContent = `${cleanKm.toFixed(1)} km clean`;
  if (topEl) topEl.textContent = topSpd > 0 ? `${topSpd} km/h` : "-- km/h";
  if (btgEl) {
    btgEl.textContent =
      hist && hist.best_btg_sec != null
        ? `Best BTG ${formatLapTime(hist.best_btg_sec)}`
        : "No BTG lap yet";
  }
  const tkts = hist ? Number(hist.ticket_count || 0) : 0;
  const fines = hist ? Number(hist.total_fines_eur || 0) : 0;
  if (tktEl) tktEl.textContent = tkts === 0 ? "Clean (0)" : `${tkts} ${tkts === 1 ? "ticket" : "tickets"}`;
  if (finEl) finEl.textContent = hist ? `${formatEur(fines, 0)} fines · ${hist.ticket_points || 0} pts` : "Loading…";

  const earned = hist ? Number(hist.total_earned_eur || 0) : 0;
  const jobs = hist ? Number(hist.jobs_completed || 0) : Number(ownedEntry.jobs_completed || 0);
  if (ernEl) ernEl.textContent = hist ? formatEur(earned, 0) : `${jobs} ${jobs === 1 ? "job" : "jobs"}`;
  if (cstEl) {
    cstEl.textContent = hist
      ? `${formatEur(hist.fuel_spent_eur || 0, 0)} fuel · ${formatEur(hist.repair_spent_eur || 0, 0)} fix`
      : "Loading history…";
  }

  const favEl = document.getElementById("gd-lb-fav");
  if (favEl) {
    const fav = hist?.favorite_run;
    if (fav) {
      favEl.classList.remove("hidden");
      favEl.innerHTML = "";
      const left = document.createElement("div");
      left.className = "gd-lb-fav-l";
      const sm = document.createElement("small");
      sm.textContent = `★ Top Run · ${fav.badge || "Run"}`;
      const st = document.createElement("strong");
      if (fav.kind === "btg") st.textContent = fav.title || "Favorite Run";
      else setPlaceName(st, fav.title, "Favorite Run");
      left.append(sm, st);
      const val = document.createElement("span");
      val.className = "gd-lb-fav-val";
      val.textContent = fav.value || "";
      favEl.append(left, val);
    } else {
      favEl.classList.add("hidden");
    }
  }

  const runsEl = document.getElementById("gd-lb-runs");
  if (runsEl) {
    const runs = hist?.recent_runs || [];
    if (runs.length) {
      runsEl.classList.remove("hidden");
      runsEl.innerHTML = "";
      for (const r of runs.slice(0, 4)) {
        const row = document.createElement("div");
        row.className = "gd-lb-run-row";
        const txt = document.createElement("div");
        txt.className = "gd-lb-run-txt";
        const tStrong = document.createElement("strong");
        setNamed(tStrong, r.title || "Run", placeNames());
        const tSmall = document.createElement("small");
        if (r.kind === "btg" || !r.route) tSmall.textContent = [r.route, r.meta].filter(Boolean).join(" · ");
        else tSmall.replaceChildren(noI18n(r.route), r.meta ? ` · ${r.meta}` : "");
        txt.append(tStrong, tSmall);
        const rv = document.createElement("span");
        rv.className = "gd-lb-run-val";
        rv.textContent = r.value || "";
        row.append(txt, rv);
        runsEl.appendChild(row);
      }
    } else {
      runsEl.classList.add("hidden");
    }
  }
}

function closeCarDetail() {
  state.selectedCarId = null;
  state.piEditorOpen = false;
  clearGarageArm();
  document.getElementById("gar-detail-sheet")?.classList.add("hidden");
  if (state.screen === "garage") renderFocus();
}

async function saveCarPi(catalogId, rawValue) {
  if (state.garageBusy || !catalogId) return;
  const trimmed = rawValue == null ? "" : String(rawValue).trim();
  let acePi = null;
  if (trimmed !== "") {
    const parsed = Number.parseInt(trimmed, 10);
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 9999) {
      showNotif("Invalid Index", "Enter a whole number between 1 and 9999.", "!", 2600, "warn");
      return;
    }
    acePi = parsed;
  }
  state.garageBusy = true;
  try {
    const res = await apiReq("POST", "/api/garage/pi", { catalog_id: catalogId, ace_pi: acePi });
    if (res.garage) mergeGarageSnapshot(res.garage);
    state.piEditorOpen = false;
    renderGarage();
    showNotif(
      acePi != null ? `ACE Index · ${acePi}` : "Index Reset",
      acePi != null ? "Saved verified rating." : "Reverted to estimated index.",
      "★",
      2200
    );
  } catch (err) {
    showNotif("Save Failed", err.message, "!", 2800, "warn");
  } finally {
    state.garageBusy = false;
  }
}

function renderCarDetail() {
  const sheet = document.getElementById("gar-detail-sheet");
  if (!sheet) return;
  const cid = state.selectedCarId;
  if (!cid) {
    sheet.classList.add("hidden");
    return;
  }
  const g = state.garage || {};
  const owned = g.owned || [];
  const catalog = g.catalog || [];
  const cur = g.current || {};
  const ownedEntry = owned.find((c) => c.catalog_id === cid) || null;
  const catEntry = catalog.find((c) => c.id === cid) || null;
  const item = ownedEntry || catEntry;
  if (!item) {
    sheet.classList.add("hidden");
    state.selectedCarId = null;
    return;
  }

  const tierKey = item.tier || "starter";
  const tierEl = document.getElementById("gd-tier");
  tierEl.className = `gar-tier-tag ${tierKey}`;
  tierEl.textContent = `${item.tier_code || "T1"} ${item.tier_label || "Starter"}`;

  const catParts = [];
  if (item.year) catParts.push(String(item.year));
  if (item.category) catParts.push(item.category);
  document.getElementById("gd-cat").textContent = catParts.join(" · ") || "Custom Import";

  document.getElementById("gd-make").textContent = item.make || "ACE Vehicle";
  document.getElementById("gd-name").textContent = item.name || cid;

  const isDriving = Boolean(ownedEntry && cur.owned_car_id === ownedEntry.id);
  const isRentedThis = Boolean(state.rentals?.active && state.rentals.active.catalog_id === cid);
  const stTag = document.getElementById("gd-status-tag");
  if (isDriving || ownedEntry) {
    stTag.textContent = isDriving ? "DRIVING" : "OWNED";
    stTag.classList.remove("hidden");
  } else if (isRentedThis) {
    stTag.textContent = state.rentals.active.status === "reserved" ? "RESERVED" : "RENTAL";
    stTag.classList.remove("hidden");
  } else {
    stTag.classList.add("hidden");
  }

  const piBox = document.getElementById("gd-pi-box");
  const verified = Boolean(item.pi_verified && item.pi != null);
  piBox.classList.toggle("verified", verified);
  document.getElementById("gd-pi-val").textContent =
    item.pi == null ? "--" : verified ? String(item.pi) : `~${item.pi}`;
  document.getElementById("gd-pi-lbl").textContent =
    item.pi == null ? "NO INDEX" : verified ? "ACE INDEX" : "EST. INDEX";
  document.getElementById("gd-mult-pill").textContent = `${Number(item.payout_mult || 1)}× job pay`;
  const pct = item.pi == null ? 0 : Math.max(4, Math.min(100, (Number(item.pi) / 1000) * 100));
  document.getElementById("gd-pi-fill").style.width = `${pct}%`;

  const editor = document.getElementById("gd-pi-editor");
  const clearBtn = document.getElementById("gd-pi-clear-btn");
  editor.classList.toggle("hidden", !state.piEditorOpen);
  clearBtn.classList.toggle("hidden", !verified);

  document.getElementById("gd-hp").textContent = item.power_hp != null ? `${item.power_hp} hp` : "--";
  document.getElementById("gd-tq").textContent = item.torque_nm != null ? `${item.torque_nm} Nm` : "--";
  document.getElementById("gd-wt").textContent =
    item.weight_kg != null ? `${Number(item.weight_kg).toLocaleString("en-US")} kg` : "--";
  document.getElementById("gd-pw").textContent = item.hp_per_ton != null ? `${item.hp_per_ton} hp/t` : "--";
  document.getElementById("gd-kp").textContent = item.kg_per_hp != null ? `${Number(item.kg_per_hp).toFixed(1)} kg/hp` : "";
  document.getElementById("gd-drv").textContent = item.drivetrain || "--";
  document.getElementById("gd-gbx").textContent = item.gearbox || "--";

  const needsStarter = owned.length === 0;
  const isFree = !ownedEntry && needsStarter && Boolean((catEntry || item).starter_eligible);
  const bal = Number(state.economy?.wallet?.balance ?? 5000);
  const price = isFree ? 0 : Number((catEntry || item).price_eur ?? item.purchase_price ?? 0);
  const resale = Number(item.resale_eur || 0);

  const rowsEl = document.getElementById("gd-rows");
  rowsEl.innerHTML = "";
  const addRow = (label, value, cls = "") => {
    const r = document.createElement("div");
    r.className = "gd-row";
    const s = document.createElement("span");
    s.textContent = label;
    const st = document.createElement("strong");
    if (cls) st.className = cls;
    st.textContent = value;
    r.append(s, st);
    rowsEl.appendChild(r);
  };
  if (item.engine) addRow("Engine", item.engine);
  if (ownedEntry) {
    addRow(
      "Acquired",
      ownedEntry.is_starter ? "Free starter" : formatEur(ownedEntry.purchase_price || 0, 0),
      ownedEntry.is_starter ? "pos" : ""
    );
    addRow("Trade-In (70%)", resale > 0 ? formatEur(resale, 0) : "€0 (starter)");
    const jobs = Number(ownedEntry.jobs_completed || 0);
    addRow("Career Stats", `${Number(ownedEntry.km_driven || 0).toFixed(1)} km · ${jobs} ${jobs === 1 ? "job" : "jobs"}`);
  } else {
    addRow("Dealer Price", isFree ? "FREE" : formatEur(price, 0), isFree ? "pos" : "gold");
    addRow("Trade-In (70%)", isFree ? "€0 (starter)" : formatEur(resale, 0));
    const fleetHit = (state.rentals?.fleet || []).find((f) => f.id === cid);
    if (fleetHit?.quote) {
      addRow(
        "EifelRentals",
        `Nordschleife lap ${formatEur(fleetHit.quote.lap_nord_eur, 0)} · GP lap ${formatEur(fleetHit.quote.lap_gp_eur, 0)}`
      );
    }
    if (!isFree && bal < price) {
      addRow("Shortfall", `Need ${formatEur(price - bal, 0)} more`, "warn");
    }
  }

  renderCarLogbook(ownedEntry);

  const noteEl = document.getElementById("gd-note");
  if (item.power_hp == null) {
    noteEl.textContent = "Custom-imported ACE vehicle. Tap Edit above to record its in-game index.";
  } else if (verified) {
    noteEl.textContent = "Index verified by you. Reference HP, torque & weight may vary by ACE trim or setup.";
  } else {
    noteEl.textContent =
      "Reference specs & estimated PI — ACE packs official ratings inside content.kspkg. Tap Edit above to save ACE's exact index.";
  }

  const actEl = document.getElementById("gd-actions");
  actEl.innerHTML = "";
  if (ownedEntry) {
    if (cur.can_link) {
      const lBtn = document.createElement("button");
      lBtn.className = "gar-act-btn link";
      lBtn.textContent = "Link Current";
      lBtn.addEventListener("click", () => linkGarageCar(ownedEntry.id));
      actEl.appendChild(lBtn);
    }
    if (!cur.can_link) {
      const info = document.createElement("div");
      info.className = "gd-owned-banner";
      info.textContent = isDriving ? "✓ Currently Driving" : "Owned — visit a Garage to change car";
      actEl.appendChild(info);
    }
    if (owned.length > 1) {
      const armKey = `sell:${ownedEntry.id}`;
      const armed = state.garageArmedKey === armKey;
      const sBtn = document.createElement("button");
      sBtn.className = `gar-act-btn ${armed ? "armed" : "sell"}`;
      sBtn.textContent = armed ? "Confirm?" : resale > 0 ? `Sell · +${formatEur(resale, 0)}` : "Remove Starter";
      sBtn.addEventListener("click", async () => {
        if (armGarageAction(armKey)) {
          await sellGarageCar(ownedEntry.id);
        }
      });
      actEl.appendChild(sBtn);
    }
  } else if (catEntry) {
    const canAfford = isFree || bal >= price;
    const armKey = `buy:${catEntry.id}`;
    const armed = state.garageArmedKey === armKey;
    const bBtn = document.createElement("button");
    bBtn.className = `gar-act-btn ${armed ? "armed" : isFree ? "free" : "buy"}${!canAfford ? " unaffordable" : ""}`;
    bBtn.textContent = armed
      ? "Confirm Purchase?"
      : isFree
      ? "Claim Free Starter"
      : `Buy · ${formatEur(price, 0)}`;
    bBtn.addEventListener("click", () => {
      if (!canAfford) {
        showNotif("Insufficient Funds", `Need ${formatEur(price - bal, 0)} more for ${catEntry.name}.`, "€", 2800, "warn");
        return;
      }
      if (isFree || armGarageAction(armKey)) {
        buyGarageCar({ catalog_id: catEntry.id }, isFree ? "Starter Claim Failed" : "Purchase Failed");
      }
    });
    actEl.appendChild(bBtn);
  }

  sheet.classList.remove("hidden");
}

function buildCatalogCard(entry, { isOwned, needsStarter, balance, starterMode }) {
  const isFree = needsStarter && Boolean(entry.starter_eligible);
  const price = isFree ? 0 : Number(entry.price_eur || 0);
  const canAfford = isOwned || isFree || balance >= price;

  const card = document.createElement("div");
  card.className = `gar-card${!canAfford ? " unaffordable" : ""}`;
  card.addEventListener("click", () => openCarDetail(entry.id));

  const top = document.createElement("div");
  top.className = "gar-row-top";
  const badges = document.createElement("div");
  badges.className = "gar-badges";
  const tTag = document.createElement("span");
  tTag.className = `gar-tier-tag ${entry.tier}`;
  tTag.textContent = `${entry.tier_code} ${entry.tier_label}`;
  const piPill = formatPiBadge(entry);
  const mult = document.createElement("span");
  mult.className = "gar-mult";
  mult.textContent = `${Number(entry.payout_mult || 1)}× pay`;
  if (piPill) badges.append(tTag, piPill, mult);
  else badges.append(tTag, mult);

  const pr = document.createElement("span");
  pr.className = `gar-price${isFree ? " free" : ""}`;
  pr.textContent = isFree ? "FREE" : formatEur(price, 0);
  top.append(badges, pr);

  const name = document.createElement("div");
  name.className = "gar-name";
  name.textContent = entry.name;

  const specLine = buildSpecLine(entry);

  const foot = document.createElement("div");
  foot.className = "gar-row-foot";
  const stat = document.createElement("span");
  stat.className = "gar-stat";
  stat.textContent = isFree
    ? "Free starter vehicle"
    : canAfford
    ? `${entry.category || entry.make} · Resale ${formatEur(entry.resale_eur || 0, 0)}`
    : `Need ${formatEur(price - balance, 0)} more`;

  const btns = document.createElement("div");
  btns.className = "gar-btns";
  if (isOwned) {
    const tag = document.createElement("span");
    tag.className = "gar-owned-pill";
    tag.textContent = "OWNED";
    btns.appendChild(tag);
  } else {
    const armKey = `buy:${entry.id}`;
    const armed = state.garageArmedKey === armKey;
    const btn = document.createElement("button");
    btn.className = `gar-act-btn nav-item ${armed ? "armed" : isFree ? "free" : "buy"}`;
    btn.textContent = armed ? "Confirm?" : isFree ? "Claim Free" : "Buy";
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (!canAfford) {
        showNotif("Insufficient Funds", `Need ${formatEur(price - balance, 0)} more for ${entry.name}.`, "€", 2800, "warn");
        return;
      }
      if (isFree && starterMode) {
        buyGarageCar({ catalog_id: entry.id }, "Starter Claim Failed");
        return;
      }
      if (isFree || armGarageAction(armKey)) {
        buyGarageCar({ catalog_id: entry.id }, "Purchase Failed");
      }
    });
    btns.appendChild(btn);
  }

  if (!isOwned && !starterMode) {
    const tdBtn = document.createElement("button");
    tdBtn.className = `gar-act-btn nav-item trial`;
    tdBtn.textContent = state.trialPickId === entry.id ? "✕" : "Test drive";
    tdBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (state.trial) {
        showNotif("Test Drive Active", "End your current test drive first.", "🚗", 2800, "warn");
        return;
      }
      state.trialPickId = state.trialPickId === entry.id ? null : entry.id;
      renderGarage();
    });
    btns.prepend(tdBtn);
  }

  foot.append(stat, btns);
  card.append(top, name, specLine, foot);
  if (!isOwned && !starterMode && state.trialPickId === entry.id && !state.trial) {
    const pick = document.createElement("div");
    pick.className = "trial-pick";
    pick.addEventListener("click", (ev) => ev.stopPropagation());
    const lbl = document.createElement("span");
    lbl.textContent = "Free test drive:";
    pick.appendChild(lbl);
    for (const m of [5, 10, 15]) {
      const b = document.createElement("button");
      b.className = "gar-act-btn nav-item trial";
      b.textContent = `${m} min`;
      b.addEventListener("click", (ev) => {
        ev.stopPropagation();
        startTrial(entry.id, m);
      });
      pick.appendChild(b);
    }
    card.appendChild(pick);
  }
  return card;
}

function renderGarage() {
  renderGarageCurrent();
  renderTrial();
  const g = state.garage || {};
  const owned = g.owned || [];
  const catalog = g.catalog || [];
  const tiers = g.tiers || [];
  const cur = g.current || {};
  const needsStarter = owned.length === 0;
  const bal = Number(state.economy?.wallet?.balance ?? 5000);

  const tabOwned = document.getElementById("gtab-owned");
  if (tabOwned) tabOwned.textContent = owned.length ? `My Cars (${owned.length})` : "My Cars";
  const tabRent = document.getElementById("gtab-rentals");
  if (tabRent) {
    const rAct = state.rentals?.active;
    const rLive = state.rentals?.live || {};
    if (rAct && rLive.off_zone_warned) {
      tabRent.textContent = "⚠ Rental";
      tabRent.classList.add("rent-alert");
    } else if (rAct) {
      tabRent.textContent = rAct.status === "reserved" ? "Rentals •" : `Rental (${Number(rLive.laps_completed ?? rAct.laps_completed ?? 0)}L)`;
      tabRent.classList.remove("rent-alert");
    } else {
      tabRent.textContent = "Rentals";
      tabRent.classList.remove("rent-alert");
    }
  }
  document.querySelectorAll(".btab[data-garage-tab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.garageTab === state.garageTab)
  );

  const tierBar = document.getElementById("gar-tier-bar");
  const isRentTab = state.garageTab === "rentals";
  if (tierBar) {
    tierBar.classList.toggle("hidden", state.garageTab !== "dealer" && !isRentTab);
    tierBar.classList.toggle("rentals-mode", isRentTab);
    const t1Pill = document.getElementById("gt-pill-t1");
    if (t1Pill) t1Pill.classList.toggle("hidden", isRentTab);
    tierBar.querySelectorAll(".gt-pill").forEach((p) =>
      p.classList.toggle("active", p.dataset.garTier === state.garageTier)
    );
  }

  const customCard = document.getElementById("gar-custom-card");
  if (customCard) {
    const showCustom = Boolean(cur.uncataloged) && (state.garageTab === "dealer" || needsStarter);
    customCard.classList.toggle("hidden", !showCustom);
    if (showCustom) {
      document.getElementById("gcc-name").textContent = cur.raw_model;
      document.getElementById("gcc-sub").textContent = needsStarter
        ? "Unlisted car — claim as your free T1 starter or buy at its tier:"
        : "Import your live car directly (or use Link Current on an owned car):";
      const wrap = document.getElementById("gcc-tiers");
      wrap.innerHTML = "";
      for (const t of tiers) {
        const isFree = needsStarter && t.key === "starter";
        const price = isFree ? 0 : Number(t.custom_price || 5000);
        const canAfford = isFree || bal >= price;
        const armKey = `custom:${t.key}`;
        const armed = state.garageArmedKey === armKey;
        const btn = document.createElement("button");
        btn.className = `gcc-tbtn nav-item${armed ? " armed" : isFree ? " free" : ""}${!canAfford ? " unaffordable" : ""}`;
        btn.textContent = armed ? "OK?" : `${t.code}\n${isFree ? "FREE" : `€${Math.round(price / 1000)}k`}`;
        btn.style.whiteSpace = "pre-line";
        btn.addEventListener("click", () => {
          if (!canAfford) {
            showNotif("Insufficient Funds", `Need ${formatEur(price - bal, 0)} more for ${t.code} import.`, "€", 2600, "warn");
            return;
          }
          if (isFree || armGarageAction(armKey)) {
            buyGarageCar({ tier: t.key, raw_model: cur.raw_model }, "Import Failed");
          }
        });
        wrap.appendChild(btn);
      }
    }
  }

  const feed = document.getElementById("gar-feed");
  if (!feed) return;
  feed.innerHTML = "";

  if (state.garageTab === "owned") {
    if (needsStarter) {
      const intro = document.createElement("div");
      intro.className = "gar-starter-intro";
      intro.innerHTML = "<strong>Pick Your Free Starter</strong><p>Claim 1 Tier 1 car for €0 to start career contracts and keep your €5,000 bankroll. Visit a Garage in ACE to change cars.</p>";
      feed.appendChild(intro);
      const starters = catalog.filter((c) => Boolean(c.starter_eligible));
      if (!starters.length) {
        const empty = document.createElement("div");
        empty.className = "mini-empty";
        empty.textContent = "Loading starter catalog…";
        feed.appendChild(empty);
      } else {
        for (const entry of starters) {
          feed.appendChild(
            buildCatalogCard(entry, { isOwned: false, needsStarter: true, balance: bal, starterMode: true })
          );
        }
      }
      if (state.screen === "garage") renderFocus();
      if (state.selectedCarId) renderCarDetail();
      return;
    }

    for (const car of owned) {
      const isDriving = cur.owned_car_id === car.id;
      const card = document.createElement("div");
      card.className = `gar-card${isDriving ? " driving" : ""}`;
      card.addEventListener("click", () => openCarDetail(car.catalog_id));

      const top = document.createElement("div");
      top.className = "gar-row-top";
      const badges = document.createElement("div");
      badges.className = "gar-badges";
      const tTag = document.createElement("span");
      tTag.className = `gar-tier-tag ${car.tier}`;
      tTag.textContent = `${car.tier_code} ${car.tier_label}`;
      const piPill = formatPiBadge(car);
      const mult = document.createElement("span");
      mult.className = "gar-mult";
      mult.textContent = `${Number(car.payout_mult || 1)}× pay`;
      if (piPill) badges.append(tTag, piPill, mult);
      else badges.append(tTag, mult);
      top.appendChild(badges);
      if (isDriving) {
        const drv = document.createElement("span");
        drv.className = "gar-driving-tag";
        drv.textContent = "DRIVING";
        top.appendChild(drv);
      }

      const name = document.createElement("div");
      name.className = "gar-name";
      name.textContent = car.name;

      const specLine = buildSpecLine(car);

      const foot = document.createElement("div");
      foot.className = "gar-row-foot";
      const stat = document.createElement("span");
      stat.className = "gar-stat";
      const jobs = Number(car.jobs_completed || 0);
      const topSpd = Math.round(Number(car.max_speed_kmh || 0));
      stat.textContent =
        topSpd > 0
          ? `${Number(car.km_driven || 0).toFixed(1)} km · ${topSpd} km/h max · ${jobs} ${jobs === 1 ? "job" : "jobs"}`
          : `${Number(car.km_driven || 0).toFixed(1)} km · ${jobs} ${jobs === 1 ? "job" : "jobs"}`;

      const btns = document.createElement("div");
      btns.className = "gar-btns";
      if (cur.can_link) {
        const lBtn = document.createElement("button");
        lBtn.className = "gar-act-btn link nav-item";
        lBtn.textContent = "Link Current";
        lBtn.title = `Bind live ACE string '${cur.raw_model}' to ${car.name}`;
        lBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          linkGarageCar(car.id);
        });
        btns.appendChild(lBtn);
      }
      if (owned.length > 1) {
        const armKey = `sell:${car.id}`;
        const armed = state.garageArmedKey === armKey;
        const refund = Number(car.resale_eur || 0);
        const sBtn = document.createElement("button");
        sBtn.className = `gar-act-btn nav-item ${armed ? "armed" : "sell"}`;
        sBtn.textContent = armed ? "Confirm?" : refund > 0 ? `Sell ${formatEur(refund, 0)}` : "Remove";
        sBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          if (armGarageAction(armKey)) sellGarageCar(car.id);
        });
        btns.appendChild(sBtn);
      }
      foot.append(stat, btns);
      card.append(top, name, specLine, foot);
      feed.appendChild(card);
    }
    if (state.screen === "garage") renderFocus();
    if (state.selectedCarId) renderCarDetail();
    return;
  }

  if (state.garageTab === "rentals") {
    renderRentalsTab(feed, bal);
    if (state.screen === "garage") renderFocus();
    if (state.selectedCarId) renderCarDetail();
    return;
  }

  // Dealership tab
  const ownedIds = new Set(owned.map((c) => c.catalog_id));
  const items =
    state.garageTier === "all" ? catalog : catalog.filter((c) => c.tier === state.garageTier);
  if (!items.length) {
    feed.innerHTML = '<div class="mini-empty">No dealership vehicles in this tier.</div>';
    if (state.selectedCarId) renderCarDetail();
    return;
  }
  for (const entry of items) {
    feed.appendChild(
      buildCatalogCard(entry, {
        isOwned: ownedIds.has(entry.id),
        needsStarter,
        balance: bal,
        starterMode: false,
      })
    );
  }
  if (state.screen === "garage") renderFocus();
  if (state.selectedCarId) renderCarDetail();
}

// --- Compact Embedded Top-Down Bird's-Eye Map (World & Satellite) ---
const mapStage = document.getElementById("pm-map-stage");
const mapCanvas = document.getElementById("phone-map-canvas");
const mapCtx = mapCanvas.getContext("2d");
const mapLayer = new MapTileLayer();
const vectorMap = new EvoVectorMap();
const MAP_AUTO_RECENTER_MS = 7500;

const pMap = {
  width: 300,
  height: 480,
  pxPerMeter: 0.62,
  savedDriveZoom: 0.62,
  headingUp: true,
  follow: true,
  overviewMode: false,
  camX: 4030.0,
  camZ: 4801.0,
  camHeading: Math.PI,
  hasCar: false,
  lastFrameMs: 0,
  manualPanMs: 0,
  dragging: false,
  panning: false,
  dragStartPt: { x: 0, y: 0 },
  dragMoved: 0,
  lastPt: { x: 0, y: 0 },
};

const MAP_DRAG_THRESHOLD_PX = 8;

function isNavModeActive() {
  return true;
}

function getMapViewHeading() {
  if (pMap.overviewMode) return Math.PI;
  return pMap.headingUp ? pMap.camHeading : Math.PI;
}

function getFollowCameraTarget(car, viewHeading) {
  // Subtle forward look-ahead in Car-Up mode so you see plenty of road ahead of your car
  const lookAheadM = pMap.headingUp && !pMap.overviewMode
    ? (0.14 * pMap.height) / Math.max(0.08, pMap.pxPerMeter)
    : 0;
  return {
    x: car.x - Math.sin(viewHeading) * lookAheadM,
    z: car.z + Math.cos(viewHeading) * lookAheadM,
  };
}

function resizePhoneMap() {
  const cw = mapCanvas.offsetWidth;
  const ch = mapCanvas.offsetHeight;
  if (cw < 20 || ch < 20) return;
  const dpr = window.devicePixelRatio || 1;
  const targetW = Math.round(cw * dpr);
  const targetH = Math.round(ch * dpr);
  pMap.width = cw;
  pMap.height = ch;
  if (mapCanvas.width !== targetW || mapCanvas.height !== targetH) {
    mapCanvas.width = targetW;
    mapCanvas.height = targetH;
  }
  mapCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function eventToCanvasCoords(ev) {
  const rect = mapCanvas.getBoundingClientRect();
  return {
    x: ev.clientX - rect.left,
    y: ev.clientY - rect.top,
  };
}
window.addEventListener("resize", resizePhoneMap);

mapCanvas.addEventListener(
  "wheel",
  (ev) => {
    ev.preventDefault();
    const f = ev.deltaY < 0 ? 1.2 : 1 / 1.2;
    pMap.pxPerMeter = Math.max(0.08, Math.min(4.5, pMap.pxPerMeter * f));
    if (!pMap.overviewMode && pMap.pxPerMeter >= 0.25) {
      pMap.savedDriveZoom = pMap.pxPerMeter;
    }
    if (!pMap.follow) {
      pMap.manualPanMs = performance.now();
    }
  },
  { passive: false }
);
const elPmCenter = document.getElementById("pm-center");
const elPmRecenterPill = document.getElementById("pm-recenter-pill");
const elPmAttrib = document.getElementById("pm-attrib");
function syncFollowBtn() {
  elPmCenter?.classList.toggle("following", pMap.follow);
  if (elPmCenter) elPmCenter.title = pMap.follow ? "Following car" : "Re-center on car";
  if (elPmRecenterPill) {
    elPmRecenterPill.classList.toggle("hidden", pMap.follow && !pMap.overviewMode);
    elPmRecenterPill.classList.toggle("lifted", Boolean(state.inspectedPoi));
  }
  if (elPmAttrib) {
    elPmAttrib.classList.toggle("lifted", Boolean(state.inspectedPoi));
  }
  syncMapNavMode();
  updateSpeedLimitHud();
}
syncFollowBtn();

function syncMapNavMode() {
  const sec = document.getElementById("screen-maps");
  const navOn = isNavModeActive();
  const showChrome = navOn && !state.placesOpen;
  sec?.classList.toggle("nav-active", navOn);
  document.getElementById("pm-right-rail")?.classList.toggle("hidden", !showChrome);
  document.getElementById("pm-trip-dock")?.classList.toggle("hidden", !showChrome);
  const styleBtn = document.getElementById("pm-rr-style");
  if (styleBtn) {
    const isSat = state.mapStyle === "satellite";
    styleBtn.classList.toggle("sat-on", isSat);
    styleBtn.title = isSat ? "Satellite View — tap for World Map" : "World Map — tap for Satellite";
  }
  const ovBtn = document.getElementById("pm-rr-overview");
  if (ovBtn) {
    ovBtn.classList.toggle("hidden", !state.waypoint);
    ovBtn.classList.toggle("active", Boolean(pMap.overviewMode));
    ovBtn.title = pMap.overviewMode ? "Return to Drive View" : "Show Full Route Overview";
  }
  const compBtn = document.getElementById("pm-rr-compass");
  if (compBtn) {
    compBtn.classList.toggle("active", !pMap.headingUp && !pMap.overviewMode && pMap.follow);
    compBtn.title = !pMap.follow || pMap.overviewMode
      ? "Re-center & follow my car"
      : pMap.headingUp
      ? "Car-Up — tap for North-Up"
      : "North-Up — tap for Car-Up";
  }
  updateSpeedLimitHud();
}

const activeMapPointers = new Map();
let mapPinchPrevDist = 0;
let mapPinchPrevMid = null;
let mapTouchHoldTimer = null;
let mapTouchHoldFired = false;

function clearMapTouchHold() {
  if (mapTouchHoldTimer !== null) {
    clearTimeout(mapTouchHoldTimer);
    mapTouchHoldTimer = null;
  }
}

function cancelMapDrag() {
  clearMapTouchHold();
  activeMapPointers.clear();
  mapPinchPrevDist = 0;
  mapPinchPrevMid = null;
  mapTouchHoldFired = false;
  pMap.dragging = false;
  pMap.panning = false;
  pMap.dragMoved = 0;
}

function routeAtScreenPoint(sx, sy) {
  if (state.waypoint) {
    const wsp = worldToPhoneScreen(state.waypoint.x, state.waypoint.z);
    if (Math.hypot(sx - wsp.x, sy - wsp.y) <= 26) {
      clearWaypoint(true);
      return;
    }
  }
  const hit = findPoiNearScreen(sx, sy, 28);
  if (hit) {
    setWaypointFromPoi(hit);
  } else {
    const wpt = screenToPhoneWorld(sx, sy);
    setWaypoint({
      x: wpt.x,
      z: wpt.z,
      name: "Custom Waypoint",
      category: "custom",
      poiId: null,
      radius_m: 30,
    });
  }
}

mapCanvas.addEventListener("pointerdown", (ev) => {
  if (ev.button !== 0 && ev.pointerType === "mouse") return;
  ev.preventDefault();
  activeMapPointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
  try { mapCanvas.setPointerCapture(ev.pointerId); } catch {}

  if (activeMapPointers.size >= 2) {
    clearMapTouchHold();
    const pts = Array.from(activeMapPointers.values());
    mapPinchPrevDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
    mapPinchPrevMid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
    pMap.dragging = true;
    pMap.panning = true;
    pMap.manualPanMs = performance.now();
    return;
  }

  mapPinchPrevDist = 0;
  mapPinchPrevMid = null;
  mapTouchHoldFired = false;
  pMap.dragging = true;
  pMap.panning = false;
  pMap.dragMoved = 0;
  pMap.dragStartPt = { x: ev.clientX, y: ev.clientY };
  pMap.lastPt = { x: ev.clientX, y: ev.clientY };

  if (ev.pointerType === "touch" && state.screen === "maps") {
    clearMapTouchHold();
    const holdPt = eventToCanvasCoords(ev);
    mapTouchHoldTimer = setTimeout(() => {
      mapTouchHoldTimer = null;
      if (pMap.dragging && !pMap.panning && activeMapPointers.size === 1 && state.screen === "maps") {
        mapTouchHoldFired = true;
        routeAtScreenPoint(holdPt.x, holdPt.y);
      }
    }, 550);
  }
});
mapCanvas.addEventListener("pointermove", (ev) => {
  if (!activeMapPointers.has(ev.pointerId)) return;
  activeMapPointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
  if (!pMap.dragging || state.screen !== "maps") return;

  // Two-finger touch pinch-to-zoom + midpoint pan
  if (activeMapPointers.size >= 2) {
    clearMapTouchHold();
    const pts = Array.from(activeMapPointers.values());
    const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
    const mid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
    if (mapPinchPrevDist > 12 && dist > 12) {
      const ratio = dist / mapPinchPrevDist;
      pMap.pxPerMeter = Math.max(0.08, Math.min(4.5, pMap.pxPerMeter * ratio));
      if (!pMap.overviewMode && pMap.pxPerMeter >= 0.25) {
        pMap.savedDriveZoom = pMap.pxPerMeter;
      }
    }
    if (mapPinchPrevMid) {
      const dx = mid.x - mapPinchPrevMid.x;
      const dy = mid.y - mapPinchPrevMid.y;
      if (Math.hypot(dx, dy) > 0.5) {
        if (pMap.follow) {
          pMap.follow = false;
          syncFollowBtn();
        }
        const h = getMapViewHeading();
        const rightM = -dx / pMap.pxPerMeter;
        const fwdM = dy / pMap.pxPerMeter;
        pMap.camX += rightM * -Math.cos(h) + fwdM * -Math.sin(h);
        pMap.camZ += rightM * -Math.sin(h) + fwdM * Math.cos(h);
      }
    }
    mapPinchPrevDist = dist;
    mapPinchPrevMid = mid;
    pMap.manualPanMs = performance.now();
    return;
  }

  const totalDist = Math.hypot(ev.clientX - pMap.dragStartPt.x, ev.clientY - pMap.dragStartPt.y);
  pMap.dragMoved = Math.max(pMap.dragMoved, totalDist);
  if (!pMap.panning) {
    if (totalDist < MAP_DRAG_THRESHOLD_PX) return;
    clearMapTouchHold();
    pMap.panning = true;
    pMap.lastPt = { x: ev.clientX, y: ev.clientY };
    pMap.manualPanMs = performance.now();
    if (pMap.follow) {
      pMap.follow = false;
      syncFollowBtn();
    }
    return;
  }
  pMap.manualPanMs = performance.now();
  const dx = ev.clientX - pMap.lastPt.x;
  const dy = ev.clientY - pMap.lastPt.y;
  pMap.lastPt = { x: ev.clientX, y: ev.clientY };
  const h = getMapViewHeading();
  const rightM = -dx / pMap.pxPerMeter;
  const fwdM = dy / pMap.pxPerMeter;
  pMap.camX += rightM * -Math.cos(h) + fwdM * -Math.sin(h);
  pMap.camZ += rightM * -Math.sin(h) + fwdM * Math.cos(h);
});
function endMapDrag(ev) {
  clearMapTouchHold();
  activeMapPointers.delete(ev.pointerId);
  try { mapCanvas.releasePointerCapture(ev.pointerId); } catch {}
  if (activeMapPointers.size === 1) {
    // Smoothly transition back to single-finger pan after lifting one pinch finger
    const rem = Array.from(activeMapPointers.values())[0];
    mapPinchPrevDist = 0;
    mapPinchPrevMid = null;
    pMap.lastPt = { x: rem.x, y: rem.y };
    pMap.panning = true;
    return;
  }
  if (!pMap.dragging) return;
  const wasPanning = pMap.panning;
  const wasHold = mapTouchHoldFired;
  pMap.dragging = false;
  pMap.panning = false;
  mapPinchPrevDist = 0;
  mapPinchPrevMid = null;
  mapTouchHoldFired = false;
  if (ev.type === "pointerup" && !wasPanning && !wasHold && state.screen === "maps") {
    const pt = eventToCanvasCoords(ev);
    const hit = findPoiNearScreen(pt.x, pt.y, 26);
    state.inspectedPoi = hit || null;
    renderInspectCard();
  }
}
mapCanvas.addEventListener("pointerup", endMapDrag);
mapCanvas.addEventListener("pointercancel", endMapDrag);
mapCanvas.addEventListener("lostpointercapture", cancelMapDrag);
window.addEventListener("blur", cancelMapDrag);

mapCanvas.addEventListener("contextmenu", (ev) => {
  ev.preventDefault();
  if (state.screen !== "maps") return;
  const pt = eventToCanvasCoords(ev);
  routeAtScreenPoint(pt.x, pt.y);
});

function screenToPhoneWorld(sx, sy) {
  const h = getMapViewHeading();
  const rightM = (sx - pMap.width / 2) / pMap.pxPerMeter;
  const fwdM = (pMap.height / 2 - sy) / pMap.pxPerMeter;
  return {
    x: pMap.camX + rightM * -Math.cos(h) + fwdM * -Math.sin(h),
    z: pMap.camZ + rightM * -Math.sin(h) + fwdM * Math.cos(h),
  };
}

function findPoiNearScreen(sx, sy, maxPx = 24) {
  let best = null;
  let bestD = maxPx;
  for (const poi of state.pois) {
    const sp = worldToPhoneScreen(poi.x, poi.z);
    const d = Math.min(Math.hypot(sx - sp.x, sy - sp.y), Math.hypot(sx - sp.x, sy - (sp.y - 12)));
    if (d <= bestD) {
      bestD = d;
      best = poi;
    }
  }
  return best;
}

function renderInspectCard() {
  const card = document.getElementById("pm-inspect-card");
  if (!card) return;
  const poi = state.inspectedPoi;
  if (!poi) {
    card.classList.add("hidden");
    syncFollowBtn();
    return;
  }
  syncFollowBtn();
  const meta = PHONE_POI_META[poi.category] || PHONE_POI_META.custom;
  const badge = document.getElementById("mic-badge");
  badge.style.background = meta.color;
  badge.textContent = poi.category === "blitzer" && poi.speed_limit_kmh ? String(poi.speed_limit_kmh) : meta.glyph;
  setPlaceName(document.getElementById("mic-title"), displayPoiName(poi));
  const car = state.telemetry?.connected ? state.telemetry.car : null;
  const dStr = car ? ` · ${formatDist(Math.hypot(poi.x - car.x, poi.z - car.z))}` : "";
  document.getElementById("mic-sub").textContent = `${poiCategoryLabel(poi)}${dStr}`;
  card.classList.remove("hidden");
}

function formatEtaClock(etaSec) {
  const addMin = Math.max(0, Math.round(etaSec / 60));
  const clk = state.telemetry?.clock;
  if (clk && Number.isFinite(Number(clk.hour)) && Number.isFinite(Number(clk.minute))) {
    const totalMin = ((Number(clk.hour) * 60 + Number(clk.minute) + addMin) % 1440 + 1440) % 1440;
    const hh = String(Math.floor(totalMin / 60)).padStart(2, "0");
    const mm = String(totalMin % 60).padStart(2, "0");
    return `${hh}:${mm}`;
  }
  const dt = new Date(Date.now() + addMin * 60000);
  return `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
}

function setTripDockAction(mode) {
  const btn = document.getElementById("pm-td-exit");
  if (!btn) return;
  btn.classList.remove("browse", "track");
  btn.dataset.dockAction = mode;
  if (mode === "exit") {
    btn.textContent = "Exit";
    btn.title = "Stop GPS Navigation";
  } else if (mode === "taxi") {
    btn.textContent = "Taxi";
    btn.title = "Open NurbTaxi Details";
    btn.classList.add("track");
  } else {
    btn.textContent = "Places";
    btn.title = "Places, Nearest Gas & Garages";
    btn.classList.add("browse");
  }
}

function updateTripDock(distM, car) {
  const etaEl = document.getElementById("pm-td-eta");
  const metaEl = document.getElementById("pm-td-meta");
  if (!etaEl || !metaEl) return;
  const wp = state.waypoint;
  if (!wp) return;

  setTripDockAction("exit");
  etaEl.classList.remove("warn", "danger", "cruise");
  const isJobWp = Boolean(wp.jobKey);
  const isRideWp = wp.jobType === "passenger";
  const isTaxiWp = wp.jobType === "taxi";
  const isGigWp = hasStopList(wp.jobType);
  const cl = state.contractLive;

  if (isJobWp && cl?.vehicle_locked) {
    etaEl.textContent = "Car Locked";
    etaEl.classList.add("danger");
    metaEl.textContent = isGigWp
      ? cl.lock_reason || "Switch to the right car"
      : isRideWp || isTaxiWp
      ? "Switch to owned 2+ seat car"
      : "Switch to an owned car";
    return;
  }
  if (isJobWp && cl?.in_zone) {
    etaEl.classList.add("warn");
    if (isGigWp) {
      etaEl.textContent = cl.dwell_sec > 0 ? `${gigDwellWord(cl.stop_action)} ${cl.dwell_sec.toFixed(1)}s` : "Stop";
      setPlaceName(metaEl, wp.name, "Zone reached");
    } else if (isRideWp || isTaxiWp) {
      etaEl.textContent = cl.dwell_sec > 0
        ? `${cl.stage === "to_dropoff" ? "Drop-off" : "Boarding"} ${cl.dwell_sec.toFixed(1)}s`
        : "Stop 1.5s";
      setPlaceName(metaEl, wp.name, "Zone reached");
    } else {
      etaEl.textContent = cl.dwell_sec > 0
        ? `${cl.stage === "to_dropoff" ? "Unloading" : "Loading"} ${cl.dwell_sec.toFixed(1)}s`
        : "Stop 1.5s";
      setPlaceName(metaEl, wp.name, "Zone reached");
    }
    return;
  }

  const speedMs = Math.max(0, Number(car?.speed_kmh || 0)) / 3.6;
  // Realistic Eifel cruise speed (~78 km/h) smoothly blended with live speed
  const cruiseMs = 21.7;
  const effSpeedMs = speedMs >= 8 ? speedMs * 0.45 + cruiseMs * 0.55 : cruiseMs;
  const etaSec = distM / Math.max(8, effSpeedMs);
  if (etaSec < 45) {
    etaEl.textContent = "< 1 min";
  } else {
    const mins = Math.max(1, Math.round(etaSec / 60));
    if (mins >= 60) {
      const hrs = Math.floor(mins / 60);
      const remM = mins % 60;
      etaEl.textContent = remM ? `${hrs} hr ${remM} min` : `${hrs} hr`;
    } else {
      etaEl.textContent = `${mins} min`;
    }
  }
  const arrClk = formatEtaClock(etaSec);
  const starTxt =
    ((isRideWp || isTaxiWp) && wp.jobStage === "to_dropoff" && cl?.stars != null) ||
    (wp.jobType === "group" && cl?.stars != null && Number(cl.onboard || 0) > 0)
      ? ` · ★ ${Number(cl.stars).toFixed(1)}`
      : "";
  metaEl.textContent = `${formatDist(distM)} · ${arrClk}${starTxt}`;
}

function updateTripDockTrackLap(isTaxi, clLive, nordLive) {
  const etaEl = document.getElementById("pm-td-eta");
  const metaEl = document.getElementById("pm-td-meta");
  if (!etaEl || !metaEl) return;
  etaEl.classList.remove("warn", "danger", "cruise");
  setTripDockAction("taxi");
  if (isTaxi && clLive?.vehicle_locked) {
    etaEl.textContent = "Car Locked";
    etaEl.classList.add("danger");
    metaEl.textContent = "Switch to owned 2+ seat car";
    return;
  }
  if (isTaxi) {
    if (clLive?.lap_armed || nordLive?.armed || nordLive?.active) {
      etaEl.textContent = formatClockSec(clLive?.elapsed_sec || nordLive?.elapsed_sec || 0);
      const starTxt = clLive?.stars != null ? ` · ★ ${Number(clLive.stars).toFixed(1)}` : "";
      const dmg = clLive?.damage_taken ?? nordLive?.damage_taken ?? 0;
      const maxDmg = clLive?.max_new_damage || nordLive?.max_new_damage || 100;
      metaEl.textContent = `${dmg}/${maxDmg} dmg${starTxt}`;
    } else {
      etaEl.textContent = "Enter Track";
      etaEl.classList.add("warn");
      metaEl.textContent = `${formatDist(clLive?.distance_m || 0)} to Antoniusbuche`;
    }
    return;
  }
  const elapsed = Number(nordLive?.elapsed_sec || 0);
  const dmg = Math.round(Number(nordLive?.damage_taken || 0));
  const maxDmg = Math.round(Number(nordLive?.max_new_damage || state.nordschleife?.rules?.max_new_damage || 100));
  const isExam = Boolean(nordLive?.exam_session_active || nordLive?.is_exam);
  const lic = state.nordschleife?.license || {};
  const reqLaps = Math.max(1, Number(lic.required_laps || 3));
  const curExamLap = Math.min(reqLaps, Number(lic.valid_laps || 0) + 1);
  const aq = state.messages?.active_quest;
  const lapTag =
    aq && aq.kind === "btg_lap"
      ? aq.title || "BTG Quest"
      : isExam
      ? `Exam ${curExamLap}/${reqLaps}`
      : "BTG Lap";
  if (nordLive?.armed || nordLive?.active) {
    etaEl.textContent = formatClockSec(elapsed);
    metaEl.textContent = `${lapTag} · ${dmg}/${maxDmg} dmg`;
  } else {
    etaEl.textContent = isExam ? "Exam Active" : "Nordschleife";
    etaEl.classList.add("warn");
    metaEl.textContent = "Cross Antoniusbuche Bridge to start";
  }
}

function updateTripDockFreeRoam(nearestText, subText) {
  const etaEl = document.getElementById("pm-td-eta");
  const metaEl = document.getElementById("pm-td-meta");
  if (!etaEl || !metaEl) return;
  etaEl.classList.remove("warn", "danger");
  etaEl.classList.add("cruise");
  etaEl.replaceChildren(...[].concat(nearestText || "Eifel Free Roam"));
  metaEl.textContent = subText || (isTouchDevice ? "Pinch zoom · Hold map to route" : "Right-click map to route · Tap pin");
  setTripDockAction("places");
}

function isActiveTrackMission() {
  const activeMission = state.contracts?.active;
  const nordLive = state.nordschleife?.live;
  const aq = state.messages?.active_quest;
  const onTaxiLap = Boolean(activeMission?.job_type === "taxi" && activeMission.stage === "on_lap");
  const onExam = Boolean(nordLive?.exam_session_active || nordLive?.is_exam);
  const onBtgQuest = Boolean(aq && aq.kind === "btg_lap" && (nordLive?.armed || nordLive?.active));
  return { onTaxiLap, onExam, onBtgQuest, any: onTaxiLap || onExam || onBtgQuest };
}

function updateMapBottomCard() {
  const card = document.getElementById("pm-bottom-card");
  const titleEl = document.getElementById("pm-nearest");
  const subEl = document.getElementById("pm-coords");
  const clearBtn = document.getElementById("pm-nav-clear");
  const car = state.telemetry?.connected ? state.telemetry.car : null;

  const clLive = state.contractLive;
  const nordLive = state.nordschleife?.live;
  const tm = isActiveTrackMission();
  if (!state.waypoint && tm.any) {
    card?.classList.add("navigating");
    clearBtn?.classList.add("hidden");
    updateTripDockTrackLap(tm.onTaxiLap, clLive, nordLive);
    updateGpsNavBanner();
    syncMapNavMode();
    return;
  }

  if (state.waypoint) {
    card?.classList.add("navigating");
    clearBtn?.classList.remove("hidden");
    const dist = state.routeRemainingM || (car ? Math.hypot(state.waypoint.x - car.x, state.waypoint.z - car.z) : 0);
    updateTripDock(dist, car);
    syncMapNavMode();
    const isJobWp = Boolean(state.waypoint.jobKey);
    const isQuestWp = state.waypoint.jobType === "quest";
    const isRideWp = state.waypoint.jobType === "passenger";
    const isTaxiWp = state.waypoint.jobType === "taxi";
    const isGigWp = hasStopList(state.waypoint.jobType);
    const cl = state.contractLive;
    const aq = state.messages?.active_quest;
    titleEl.textContent = isJobWp
      ? isQuestWp
        ? `★ Quest: ${state.waypoint.name}`
        : isGigWp
        ? `${state.contracts?.active?.icon || "🛠"} ${gigStopTitle(state.waypoint.stopLabel, state.waypoint.name)}`
        : isTaxiWp
        ? `🏁 ${state.waypoint.jobStage === "to_dropoff" ? "Drop off" : "Pick up"}: ${state.waypoint.name}`
        : isRideWp
        ? `🧑 ${state.waypoint.jobStage === "to_dropoff" ? "Drop off" : "Pick up"}: ${state.waypoint.name}`
        : `📦 ${state.waypoint.jobStage === "to_dropoff" ? "Deliver" : "Pick up"}: ${state.waypoint.name}`
      : `➤ ${state.waypoint.name}`;
    // "➤ Home": a place name is not a text of ours
    if (!isJobWp && state.waypoint.poiId) titleEl.replaceChildren("➤ ", noI18n(state.waypoint.name));
    else if (isGigWp && state.waypoint.stopLabel) {
      titleEl.replaceChildren(`${state.contracts?.active?.icon || "🛠"} ${state.waypoint.stopLabel} · `, noI18n(state.waypoint.name));
    }
    if (isQuestWp && aq) {
      const tag = state.waypoint.trackExitDirect
        ? "track exit"
        : state.routeMode === "road"
        ? "via road"
        : "direct bearing";
      subEl.textContent = `${formatDist(dist)} · ${tag} · ${aq.title}`;
    } else if (isJobWp && cl?.vehicle_locked) {
      subEl.textContent = isGigWp
        ? `🔒 ${cl.lock_reason || "Switch to the right car to continue"}`
        : isRideWp || isTaxiWp
        ? "🔒 Switch to an owned 2+ seat car"
        : "🔒 Switch to an owned car to continue";
    } else if (isJobWp && cl?.in_zone) {
      if (isGigWp) {
        subEl.textContent =
          cl.dwell_sec > 0
            ? `${gigDwellWord(cl.stop_action)} ${cl.dwell_sec.toFixed(1)} / ${Number(cl.dwell_required_sec || 0).toFixed(1)}s`
            : "Stop to continue";
      } else if (isRideWp || isTaxiWp) {
        subEl.textContent =
          cl.dwell_sec > 0
            ? `${cl.stage === "to_dropoff" ? "Dropping off" : "Boarding"} ${cl.dwell_sec.toFixed(1)} / ${cl.dwell_required_sec.toFixed(1)}s`
            : `Stop 1.5s to ${cl.stage === "to_dropoff" ? "drop off" : "board"}`;
      } else {
        subEl.textContent =
          cl.dwell_sec > 0
            ? `${cl.stage === "to_dropoff" ? "Unloading" : "Loading"} ${cl.dwell_sec.toFixed(1)} / ${cl.dwell_required_sec.toFixed(1)}s`
            : `Stop 1.5s to ${cl.stage === "to_dropoff" ? "deliver" : "load"}`;
      }
    } else {
      const tag = state.waypoint.trackExitDirect
        ? "track exit"
        : state.routeMode === "road"
        ? "via road"
        : "direct bearing";
      const starTxt =
        ((isRideWp || isTaxiWp) && state.waypoint.jobStage === "to_dropoff" && cl?.stars != null) ||
        (state.waypoint.jobType === "group" && cl?.stars != null && Number(cl.onboard || 0) > 0)
          ? ` · ★ ${Number(cl.stars).toFixed(1)}`
          : "";
      subEl.textContent = `${formatDist(dist)} · ${tag}${starTxt}`;
    }
    return;
  }

  card?.classList.remove("navigating");
  clearBtn?.classList.add("hidden");
  const rLive = state.rentals?.live;
  if (rLive?.off_zone_warned) {
    const cd = Math.max(0, Number(rLive.off_zone_countdown_sec || 0));
    const etaEl = document.getElementById("pm-td-eta");
    const metaEl = document.getElementById("pm-td-meta");
    titleEl.textContent = `⚠ RETURN RENTAL · ${cd}s`;
    subEl.textContent = "Track-only car · Back to the track or a rental site";
    if (etaEl && metaEl) {
      etaEl.classList.remove("warn", "cruise");
      etaEl.classList.add("danger");
      etaEl.textContent = `⚠ RETURN RENTAL · ${cd}s`;
      metaEl.textContent = "Track-only car · Back to the track or a rental site";
      setTripDockAction("places");
    }
    updateGpsNavBanner();
    syncMapNavMode();
    return;
  }
  let nearLabel = "Eifel Free Roam";
  let nearSub = isTouchDevice ? "Pinch zoom · Hold map to route" : "Right-click map to navigate";
  if (car) {
    nearSub = isTouchDevice ? "Pinch zoom · Hold map to route" : "Right-click map to route · Tap pin";
    if (state.pois.length) {
      let best = null;
      let bestD = Infinity;
      for (const p of state.pois) {
        const d = Math.hypot(p.x - car.x, p.z - car.z);
        if (d < bestD) { bestD = d; best = p; }
      }
      if (best) {
        nearLabel = [noI18n(displayPoiName(best)), ` · ${formatDist(bestD)}`];
      }
    }
  }
  titleEl.replaceChildren(...[].concat(nearLabel));
  subEl.textContent = nearSub;
  // a node can only sit in one place, the trip dock gets copies
  updateTripDockFreeRoam([].concat(nearLabel).map((n) => n.cloneNode?.(true) ?? n), nearSub);
  updateGpsNavBanner();
  syncMapNavMode();
}

async function fetchWaypointRoute(isRecalc = false) {
  const wp = state.waypoint;
  const car = state.telemetry?.connected ? state.telemetry.car : null;
  if (!wp || !car || wp.trackExitDirect) return;
  const reqId = ++state.routeReqId;
  state.lastRouteFetchMs = performance.now();
  if (isRecalc) {
    const nowMs = performance.now();
    if (nowMs - state.gpsVoiceLastRecalcMs >= 12000 && state.gpsVoiceStartAnnounced) {
      state.gpsVoiceLastRecalcMs = nowMs;
      speakGps("Recalculating.", { urgent: false, clips: ["s_recalc"] });
    }
  }
  try {
    const hdg = Number(car.heading || 0).toFixed(4);
    const spd = Math.max(0, Number(car.speed_kmh || 0)).toFixed(1);
    const qs = `sx=${car.x.toFixed(1)}&sz=${car.z.toFixed(1)}&tx=${wp.x.toFixed(1)}&tz=${wp.z.toFixed(1)}&hdg=${hdg}&spd=${spd}`;
    const res = await apiReq("GET", `/api/nav/route?${qs}`);
    if (reqId !== state.routeReqId || !state.waypoint) return;
    if (Array.isArray(res.points) && res.points.length >= 2) {
      state.routePoints = res.points;
      state.routeManeuvers = Array.isArray(res.maneuvers) ? res.maneuvers.map((m) => ({ ...m })) : [];
      state.routeInitialUturn = Boolean(res.initial_uturn);
      state.routeMode = res.mode === "road" ? "road" : "direct";
      state.routeRemainingM = Number(res.distance_m) || Math.hypot(wp.x - car.x, wp.z - car.z);
      updateMapBottomCard();
      evaluateGpsVoice(car, { onRouteFetched: true, isRecalc });
    }
  } catch {
    if (reqId !== state.routeReqId || !state.waypoint) return;
    state.routePoints = [[car.x, car.z], [wp.x, wp.z]];
    state.routeManeuvers = [];
    state.routeInitialUturn = false;
    state.routeMode = "direct";
    state.routeRemainingM = Math.hypot(wp.x - car.x, wp.z - car.z);
    updateMapBottomCard();
    updateGpsNavBanner();
  }
}

function setWaypoint(wp, notify = true) {
  state.waypoint = wp;
  state.inspectedPoi = null;
  renderInspectCard();
  setPlacesOpen(false);
  const car = state.telemetry?.connected ? state.telemetry.car : null;
  state.routePoints = car ? [[car.x, car.z], [wp.x, wp.z]] : [];
  state.routeManeuvers = [];
  state.routeInitialUturn = false;
  state.routeMode = "direct";
  state.routeRemainingM = car ? Math.hypot(wp.x - car.x, wp.z - car.z) : 0;
  state.wrongWaySinceMs = 0;
  pMap.overviewMode = false;
  pMap.follow = true;
  pMap.headingUp = true;
  if (pMap.pxPerMeter < 0.5) pMap.pxPerMeter = 0.62;
  resetGpsVoiceForRoute(wp);
  syncFollowBtn();
  updateMapBottomCard();
  updateGpsNavBanner();
  if (notify) showNotif("Route Set", wp.name, "➤", 2200, "default", true);
  if (wp.trackExitDirect) {
    evaluateGpsVoice(car, { onRouteFetched: false, isRecalc: false });
    return;
  }
  fetchWaypointRoute(false);
}

function syncJobWaypoint(force = false) {
  const active = state.contracts?.active;
  const activeQuest = state.messages?.active_quest;
  const car = state.telemetry?.connected ? state.telemetry.car : null;
  if (!active && activeQuest) {
    if (activeQuest.kind === "btg_lap" && (state.nordschleife?.live?.armed || state.nordschleife?.live?.active)) {
      if (state.waypoint) clearWaypoint(false);
      return;
    }
    const qKey = `quest:${activeQuest.quest_id}:${activeQuest.current_stop_idx || 0}`;
    if (!force && state.waypoint?.jobKey === qKey) return;
    setWaypoint(
      {
        x: activeQuest.target_x,
        z: activeQuest.target_z,
        name: activeQuest.target_name || activeQuest.title,
        category: "quest",
        poiId: null,
        radius_m: Math.max(Number(activeQuest.target_radius_m || 0), 75),
        jobKey: qKey,
        jobStage: "quest",
        jobType: "quest",
      },
      false
    );
    return;
  }
  if (active?.job_type === "taxi" && active.stage === "on_lap") {
    const armed = Boolean(state.contractLive?.lap_armed || state.nordschleife?.live?.armed || state.nordschleife?.live?.active);
    const gateX = 3979.2;
    const gateZ = 4883.8;
    const distToGate = car ? Math.hypot(gateX - car.x, gateZ - car.z) : Infinity;
    const onTrack = Boolean(state.nordschleife?.live?.on_track);
    if (armed || onTrack || distToGate <= 60) {
      state.taxiGateClearedJobId = active.id;
    } else if (force && distToGate > 85) {
      state.taxiGateClearedJobId = null;
    }
    if (armed || state.taxiGateClearedJobId === active.id) {
      if (state.waypoint) clearWaypoint(false);
      return;
    }
    const gKey = `${active.id}:to_gate`;
    if (!force && state.waypoint?.jobKey === gKey) return;
    setWaypoint(
      {
        x: gateX,
        z: gateZ,
        name: "Touristenfahrten Gate",
        category: "landmark",
        poiId: null,
        radius_m: 60,
        jobKey: gKey,
        jobStage: "to_gate",
        jobType: "taxi",
      },
      false
    );
    return;
  }
  if (!active || active.id !== state.taxiGateClearedJobId) {
    state.taxiGateClearedJobId = null;
  }
  if (!active || active.stage === "on_lap") {
    if (state.waypoint?.jobKey) clearWaypoint(false);
    return;
  }
  if (hasStopList(active.job_type)) {
    const cStop = active.current_stop || (active.stops || [])[active.stop_idx || 0];
    if (!cStop) return;
    const cKey = `${active.id}:stop${active.stop_idx || 0}`;
    if (!force && state.waypoint?.jobKey === cKey) return;
    setWaypoint(
      {
        x: cStop.x,
        z: cStop.z,
        name: cStop.name,
        category: cStop.category,
        poiId: cStop.poi_id ?? null,
        radius_m: Math.max(Number(cStop.radius_m || 0), 75),
        jobKey: cKey,
        jobStage: active.stage === "to_dropoff" ? "to_dropoff" : "to_pickup",
        jobType: active.job_type,
        stopAction: cStop.action || "",
        stopLabel: cStop.label || "",
      },
      false
    );
    return;
  }
  const stage = active.stage === "to_dropoff" ? "to_dropoff" : "to_pickup";
  const stop = stage === "to_dropoff" ? active.dropoff : active.pickup;
  if (!stop) return;
  const key = `${active.id}:${stage}`;
  if (!force && state.waypoint?.jobKey === key) return;
  const isTaxiTrackExit =
    active.job_type === "taxi" &&
    stage === "to_dropoff" &&
    (!car || Math.hypot(stop.x - car.x, stop.z - car.z) <= 1100 || Boolean(state.nordschleife?.live?.on_track));
  setWaypoint(
    {
      x: stop.x,
      z: stop.z,
      name: stop.name,
      category: stop.category,
      poiId: stop.poi_id,
      radius_m: Math.max(Number(stop.radius_m || 0), 75),
      jobKey: key,
      jobStage: stage,
      jobType: active.job_type === "taxi" ? "taxi" : active.job_type === "passenger" ? "passenger" : "courier",
      trackExitDirect: isTaxiTrackExit,
    },
    false
  );
}

function updateRideRefreshButton() {
  const btn = document.getElementById("ride-refresh-btn");
  const hint = document.getElementById("ride-refresh-hint");
  if (!btn) return;
  const rem = Math.max(0, Number(state.contracts?.ride_refresh_remaining_sec || 0));
  const hasOffers = (state.contracts?.ride_offers || []).length > 0;
  if (state.rideRefreshBusy) {
    btn.disabled = true;
    btn.textContent = "…";
    btn.classList.remove("cooldown");
    return;
  }
  if (rem > 0 && hasOffers) {
    const mmss = formatCooldownMMSS(rem);
    btn.disabled = true;
    btn.textContent = `↻ ${mmss}`;
    btn.classList.add("cooldown");
    if (hint) {
      hint.textContent = `Next manual refresh in ${mmss} in-game`;
      hint.classList.toggle("hidden", state.ridesTab === "regulars");
    }
  } else {
    btn.disabled = false;
    btn.textContent = "↻ New";
    btn.classList.remove("cooldown");
    hint?.classList.add("hidden");
  }
}

function updateTaxiRefreshButton() {
  const btn = document.getElementById("taxi-refresh-btn");
  const hint = document.getElementById("taxi-refresh-hint");
  if (!btn) return;
  const rem = Math.max(0, Number(state.contracts?.taxi_refresh_remaining_sec || 0));
  const hasOffers = (state.contracts?.taxi_offers || []).length > 0;
  if (state.taxiRefreshBusy) {
    btn.disabled = true;
    btn.textContent = "…";
    btn.classList.remove("cooldown");
    return;
  }
  if (rem > 0 && hasOffers) {
    const mmss = formatCooldownMMSS(rem);
    btn.disabled = true;
    btn.textContent = `↻ ${mmss}`;
    btn.classList.add("cooldown");
    if (hint) {
      hint.textContent = `Next client refresh in ${mmss} in-game`;
      hint.classList.remove("hidden");
    }
  } else {
    btn.disabled = false;
    btn.textContent = "↻ New";
    btn.classList.remove("cooldown");
    hint?.classList.add("hidden");
  }
}

function getTaxiLockReason() {
  const lic = state.nordschleife?.license || {};
  if (!lic.unlocked) {
    const req = Number(lic.required_laps || 3);
    const done = Number(lic.valid_laps || 0);
    const rem = Math.max(1, req - done);
    return `Complete ${rem} more non-wrecked Nordschleife ${rem === 1 ? "lap" : "laps"} to unlock (${done}/${req}).`;
  }
  const cur = state.garage?.current || {};
  if (cur.has_passenger_seat === false) {
    return "NurbTaxi requires a 2+ seat car — switch out of this single-seater in ACE.";
  }
  if (cur.allowed_for_jobs === false) {
    return cur.reason || "Switch to an owned car in ACE first.";
  }
  const dmgArr = state.telemetry?.car?.car_damage;
  const totalDmg = Array.isArray(dmgArr) && dmgArr.length >= 5 ? Number(dmgArr[4] || 0) : 0;
  const maxTot = Number(state.nordschleife?.rules?.max_total_damage || 120);
  if (state.telemetry?.connected && state.telemetry.physics_valid !== false && totalDmg >= maxTot) {
    return "Car is heavily damaged — repair it before taking a NurbTaxi guest.";
  }
  return "";
}

function navigateToTfEntrance() {
  const unlocked = Boolean(state.nordschleife?.license?.unlocked);
  if (!unlocked) {
    setWaypoint(
      { x: 3979.2, z: 4883.8, name: "Touristenfahrten Exam Gate", category: "landmark", poiId: 0, radius_m: 22 },
      true
    );
    openScreen("maps");
    recenterMap();
    return;
  }
  const tf = (state.pois || []).find((p) => {
    const n = String(p.name || "").toLowerCase();
    return n.includes("devil's diner") || n.includes("devils diner") || (n.includes("touristenfahrten") && p.category === "landmark");
  });
  setWaypoint(
    tf
      ? { x: tf.x, z: tf.z, name: displayPoiName(tf), category: tf.category, poiId: tf.id, radius_m: tf.radius_m || 45 }
      : { x: 3996.74, z: 4838.93, name: "Touristenfahrten / Devil's Diner", category: "landmark", poiId: 0, radius_m: 45 },
    true
  );
  openScreen("maps");
  recenterMap();
}

function mergeNordschleifeSnapshot(snap) {
  if (!snap || typeof snap !== "object") return;
  const prevPoly = state.nordschleife?.polyline || [];
  state.nordschleife = {
    ...state.nordschleife,
    ...snap,
    polyline: Array.isArray(snap.polyline) && snap.polyline.length ? snap.polyline : prevPoly,
  };
}

function getRideLockReason() {
  const cur = state.garage?.current || {};
  if (cur.allowed_for_jobs === false) {
    return cur.reason || "Switch to an owned car in ACE first.";
  }
  if (cur.has_passenger_seat === false && cur.enforce_garage !== false) {
    return "No passenger seat in this single-seater — switch to a 2+ seat car in ACE.";
  }
  return "";
}

function renderJobLockBanner() {
  const cur = state.garage?.current || {};
  const active = state.contracts?.active || null;
  const activeQuest = state.messages?.active_quest || null;
  const aType = active ? active.job_type || "courier" : "";
  const activeIsRide = aType === "passenger";
  const activeIsTaxi = aType === "taxi";
  const activeIsCourier = aType === "courier" || aType === "chain";
  const activeIsCareer = isCareerType(aType);

  const trialOnly = Boolean(state.trial && !active);
  const setOtherBanner = (bannerId, msgId, btnId, show, msg, screen, btnText) => {
    const b = document.getElementById(bannerId);
    if (!b) return;
    if (trialOnly) {
      show = true;
      msg = "Test drive running";
      screen = "garage";
      btnText = "Garage ›";
    }
    b.classList.toggle("hidden", !show);
    if (show) {
      const m = document.getElementById(msgId);
      const btn = document.getElementById(btnId);
      if (m) m.textContent = msg;
      if (btn) {
        btn.dataset.open = screen;
        if (trialOnly) btn.dataset.openTab = "dealer";
        else delete btn.dataset.openTab;
        btn.textContent = btnText;
      }
    }
  };

  const banner = document.getElementById("job-lock-banner");
  const msgEl = document.getElementById("job-lock-msg");
  if (banner && msgEl) {
    const lockedMid = Boolean(activeIsCourier && state.contractLive?.vehicle_locked);
    const show = lockedMid || cur.allowed_for_jobs === false;
    banner.classList.toggle("hidden", !show);
    if (show) {
      msgEl.textContent = cur.reason || "Switch to an owned car in ACE to accept or complete jobs.";
    }
  }
  setOtherBanner(
    "job-other-banner",
    "job-other-msg",
    "job-other-btn",
    activeIsRide || activeIsTaxi || activeIsCareer || (!active && Boolean(activeQuest)),
    activeIsTaxi
      ? "NurbTaxi lap currently in progress."
      : activeIsRide
      ? "Passenger ride currently in progress."
      : activeIsCareer
      ? "Special job in progress."
      : "Special quest currently in progress.",
    activeIsTaxi ? "taxi" : activeIsRide ? "rides" : activeIsCareer ? "gigs" : "messages",
    activeIsTaxi ? "NurbTaxi ›" : activeIsRide ? "Rides ›" : activeIsCareer ? "Special Jobs ›" : "Messages ›"
  );

  const rBanner = document.getElementById("ride-lock-banner");
  const rMsg = document.getElementById("ride-lock-msg");
  if (rBanner && rMsg) {
    const reason = getRideLockReason();
    const lockedMid = Boolean(activeIsRide && state.contractLive?.vehicle_locked);
    const show = lockedMid || Boolean(reason);
    rBanner.classList.toggle("hidden", !show);
    if (show) {
      rMsg.textContent = reason || "Switch to an owned 2+ seat car in ACE to pick up riders.";
    }
  }
  setOtherBanner(
    "ride-other-banner",
    "ride-other-msg",
    "ride-other-btn",
    activeIsCourier || activeIsTaxi || activeIsCareer || (!active && Boolean(activeQuest)),
    activeIsTaxi
      ? "NurbTaxi lap currently in progress."
      : activeIsCourier
      ? "Courier delivery currently in progress."
      : activeIsCareer
      ? "Special job in progress."
      : "Special quest currently in progress.",
    activeIsTaxi ? "taxi" : activeIsCourier ? "jobs" : activeIsCareer ? "gigs" : "messages",
    activeIsTaxi ? "NurbTaxi ›" : activeIsCourier ? "Courier ›" : activeIsCareer ? "Special Jobs ›" : "Messages ›"
  );

  const tBanner = document.getElementById("taxi-lock-banner");
  const tMsg = document.getElementById("taxi-lock-msg");
  if (tBanner && tMsg) {
    const licUnlocked = Boolean(state.nordschleife?.license?.unlocked);
    const tReason = licUnlocked ? getTaxiLockReason() : "";
    const lockedMid = Boolean(activeIsTaxi && state.contractLive?.vehicle_locked);
    const show = lockedMid || Boolean(tReason);
    tBanner.classList.toggle("hidden", !show);
    if (show) {
      tMsg.textContent = tReason || "Switch to an owned 2+ seat car to run NurbTaxi.";
    }
  }
  setOtherBanner(
    "taxi-other-banner",
    "taxi-other-msg",
    "taxi-other-btn",
    activeIsCourier || activeIsRide || activeIsCareer || (!active && Boolean(activeQuest)),
    activeIsRide
      ? "Passenger ride currently in progress."
      : activeIsCourier
      ? "Courier delivery currently in progress."
      : activeIsCareer
      ? "Special job in progress."
      : "Special quest currently in progress.",
    activeIsRide ? "rides" : activeIsCourier ? "jobs" : activeIsCareer ? "gigs" : "messages",
    activeIsRide ? "Rides ›" : activeIsCourier ? "Courier ›" : activeIsCareer ? "Special Jobs ›" : "Messages ›"
  );

  // Special Jobs screen: own lock banner (owned car, except transfer) + other-activity banner.
  const gBanner = document.getElementById("gigs-lock-banner");
  const gMsg = document.getElementById("gigs-lock-msg");
  if (gBanner && gMsg) {
    const lockedMid = Boolean(activeIsCareer && state.contractLive?.vehicle_locked);
    const lockMsg = lockedMid ? state.contractLive?.lock_reason || "Switch to the right car in ACE to continue." : "";
    const ownReason = !activeIsCareer && cur.allowed_for_jobs === false ? "Switch to an owned car in ACE — vehicle transfers work in any car." : "";
    const show = Boolean(lockMsg || ownReason);
    gBanner.classList.toggle("hidden", !show);
    if (show) gMsg.textContent = lockMsg || ownReason;
  }
  setOtherBanner(
    "gigs-other-banner",
    "gigs-other-msg",
    "gigs-other-btn",
    activeIsCourier || activeIsRide || activeIsTaxi || (!active && Boolean(activeQuest)),
    activeIsTaxi
      ? "NurbTaxi lap currently in progress."
      : activeIsRide
      ? "Passenger ride currently in progress."
      : activeIsCourier
      ? "Courier delivery currently in progress."
      : "Special quest currently in progress.",
    activeIsTaxi ? "taxi" : activeIsRide ? "rides" : activeIsCourier ? "jobs" : "messages",
    activeIsTaxi ? "NurbTaxi ›" : activeIsRide ? "Rides ›" : activeIsCourier ? "Courier ›" : "Messages ›"
  );
  setOtherBanner(
    "nearby-other-banner",
    "nearby-other-msg",
    "nearby-other-btn",
    Boolean(active || activeQuest),
    activeIsTaxi
      ? "NurbTaxi lap currently in progress."
      : activeIsRide
      ? "Passenger ride currently in progress."
      : activeIsCourier
      ? "Courier delivery currently in progress."
      : activeIsCareer
      ? "Special job in progress."
      : "Special quest currently in progress.",
    activeIsTaxi ? "taxi" : activeIsRide ? "rides" : activeIsCourier ? "jobs" : activeIsCareer ? "gigs" : "messages",
    activeIsTaxi ? "NurbTaxi ›" : activeIsRide ? "Rides ›" : activeIsCourier ? "Courier ›" : activeIsCareer ? "Special Jobs ›" : "Messages ›"
  );
  if (trialOnly) {
    // One banner is enough: "switch to an owned car" is no help during a test drive.
    for (const id of ["job-lock-banner", "ride-lock-banner", "taxi-lock-banner", "gigs-lock-banner"]) {
      document.getElementById(id)?.classList.add("hidden");
    }
  }
}

function renderNordschleifeLive() {
  const nl = state.nordschleife?.live || {};
  const fee = Number(state.nordschleife?.rules?.exam_fee_eur || 40);
  const examBanner = document.getElementById("taxi-exam-banner");
  const examMsg = document.getElementById("txe-msg");
  if (examBanner && examMsg) {
    const showExam = Boolean(nl.exam_session_active);
    examBanner.classList.toggle("hidden", !showExam);
    if (showExam) {
      if (nl.awaiting_consecutive) {
        examMsg.textContent = `Exam active · keep going for next lap (€${fee}) or park at Diner to exit.`;
      } else if (nl.armed) {
        examMsg.textContent = `Exam lap paid (€${fee}) · stay off the barriers to pass.`;
      } else {
        examMsg.textContent = `Exam ticket paid (€${fee}) · cross Antoniusbuche Bridge to start.`;
      }
    }
  }
  const pill = document.getElementById("taxi-lap-pill");
  if (!pill) return;
  const activeTaxiLap = Boolean(state.contracts?.active?.job_type === "taxi" && state.contracts.active.stage === "on_lap");
  if (activeTaxiLap) {
    pill.classList.add("hidden");
    return;
  }
  if (nl.invalid_reason) {
    pill.textContent = `✕ LAP INVALID · ${nl.invalid_reason}`;
    pill.classList.add("invalid");
    pill.classList.remove("hidden");
  } else if (nl.active) {
    const tag = nl.is_exam ? "EXAM" : "BTG";
    const secName = nl.current_section || "Nordschleife";
    pill.textContent = `🏁 ${tag} · ${secName} · ${nl.damage_taken}/${nl.max_new_damage} dmg`;
    pill.classList.remove("invalid");
    pill.classList.remove("hidden");
  } else {
    pill.classList.add("hidden");
  }
}

function renderTaxi() {
  const data = state.contracts || {};
  const nord = state.nordschleife || {};
  const lic = nord.license || { valid_laps: 0, required_laps: 3, unlocked: false };
  const req = Math.max(1, Number(lic.required_laps || 3));
  const valid = Math.max(0, Number(lic.valid_laps || 0));
  const unlocked = Boolean(lic.unlocked);

  const pill = document.getElementById("taxi-lic-pill");
  if (pill) {
    pill.textContent = unlocked ? "LICENSED" : `${Math.min(valid, req)}/${req} LAPS`;
    pill.classList.toggle("unlocked", unlocked);
  }
  const licCard = document.getElementById("taxi-license-card");
  if (licCard) {
    licCard.classList.toggle("unlocked", unlocked);
    const st = document.getElementById("txl-status");
    const sub = document.getElementById("txl-sub");
    const rules = document.getElementById("txl-rules");
    if (st) st.textContent = unlocked ? "NurbTaxi License Active" : "NurbTaxi License Locked";
    if (sub) {
      const pb = lic.best_lap_sec ? ` · PB ${formatLapTime(lic.best_lap_sec)}` : "";
      sub.textContent = unlocked
        ? `${valid} clean ${valid === 1 ? "lap" : "laps"} logged${pb}`
        : `${Math.min(valid, req)} of ${req} clean Nordschleife laps${pb}`;
    }
    if (rules) {
      const fee = Number(nord.rules?.exam_fee_eur || 40);
      const maxNew = Number(nord.rules?.max_new_damage || 100);
      const maxTot = Number(nord.rules?.max_total_damage || 120);
      rules.textContent = unlocked
        ? `Qualified for high-payout BTG laps. Keep lap dmg <${maxNew} (total <${maxTot}) with no reset.`
        : `Pull up to the Touristenfahrten toll gates (€${fee}/lap; consecutive laps auto-bill until exit or ${req}/${req}). Max ${maxNew} new / ${maxTot} total dmg, no reset.`;
    }
    const pips = document.getElementById("txl-pips");
    if (pips) {
      pips.querySelectorAll(".txl-pip").forEach((el, i) => el.classList.toggle("filled", i < valid));
    }
  }
  renderNordschleifeLive();

  const active = data.active && data.active.job_type === "taxi" ? data.active : null;
  const activeCard = document.getElementById("taxi-active-card");
  const boardWrap = document.getElementById("taxi-board-wrap");
  if (!activeCard || !boardWrap) return;

  if (active) {
    activeCard.classList.remove("hidden");
    boardWrap.classList.add("hidden");
    const stgKey = active.stage || "on_lap";
    const stg = document.getElementById("ta-stage");
    if (stg) {
      stg.textContent =
        stgKey === "to_dropoff"
          ? "STEP 2 · RETURN TO DINER"
          : "STEP 1 · NORDSCHLEIFE LAP";
      stg.classList.toggle("deliver", stgKey === "to_dropoff");
    }
    const aMult = Number(active.payout_mult || 1);
    document.getElementById("ta-pay").textContent =
      aMult > 1 ? `${formatEur(active.base_eur, 0)} (incl. ${aMult}×)` : formatEur(active.base_eur, 0);
    document.getElementById("ta-name").textContent = active.passenger_name || "VIP Guest";
    document.getElementById("ta-role").textContent = active.passenger_role || "NurbTaxi Co-Driver";
    const sKey = active.ride_style || "tourist";
    const sTag = document.getElementById("ta-style-tag");
    sTag.className = `taxi-style-tag ${sKey}`;
    sTag.textContent = active.style_label || "Hotlap";
    document.getElementById("ta-meter-lbl").textContent = active.meter_label || "Thrill";
    document.getElementById("ta-hint").textContent =
      stgKey === "to_dropoff"
        ? "Pull into Touristenfahrten / Devil's Diner and stop 1.5 s to collect payout."
        : "Head through the Touristenfahrten gate and cross Antoniusbuche Bridge — finish cleanly at Gantry.";
    if (state.screen === "taxi") renderFocus();
    return;
  }

  activeCard.classList.add("hidden");
  boardWrap.classList.remove("hidden");
  updateTaxiRefreshButton();
  document.querySelectorAll(".btab[data-taxi-tab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.taxiTab === state.taxiTab)
  );
  const sumEl = document.getElementById("taxi-summary");
  const feed = document.getElementById("taxi-feed");
  if (!feed) return;
  feed.innerHTML = "";

  if (state.taxiTab === "laps") {
    const tStats = data.taxi_stats || {};
    const tDone = Number(tStats.completed || 0);
    const tHist = data.taxi_history || [];
    const laps = nord.laps || [];
    if (sumEl) {
      if (tDone > 0 || valid > 0) {
        const parts = [`${valid} valid ${valid === 1 ? "lap" : "laps"}`];
        if (lic.best_lap_sec) parts.push(`PB ${formatLapTime(lic.best_lap_sec)}`);
        if (tDone > 0) parts.push(`${tDone} taxi (+${formatEur(tStats.earned, 0)})`);
        sumEl.textContent = parts.join(" · ");
        sumEl.classList.remove("hidden");
      } else {
        sumEl.classList.add("hidden");
      }
    }
    if (!laps.length && !tHist.length) {
      feed.innerHTML = '<div class="mini-empty">No Nordschleife laps logged yet. Enter past Devil\'s Diner and cross Antoniusbuche Bridge to start timing!</div>';
      return;
    }
    if (tHist.length) {
      const sep1 = document.createElement("div");
      sep1.className = "lap-log-sep";
      sep1.textContent = "NurbTaxi Payouts";
      feed.appendChild(sep1);
      for (const h of tHist) {
        const row = document.createElement("div");
        row.className = "tx-row";
        const badge = document.createElement("div");
        badge.className = "tx-badge income";
        badge.textContent = "🏁";
        const body = document.createElement("div");
        body.className = "tx-body";
        const title = document.createElement("div");
        title.className = "tx-title";
        title.textContent = h.cargo;
        const sub = document.createElement("div");
        sub.className = "tx-sub";
        sub.textContent = `${h.car_model || "Nordschleife BTG"}${h.on_time ? " · pace bonus" : ""}`;
        body.append(title, sub);
        const amt = document.createElement("div");
        amt.className = "tx-amt pos";
        amt.textContent = `+${formatEur(h.total_eur, 0)}`;
        row.append(badge, body, amt);
        state.historyRow ? state.historyRow(feed, row, h) : feed.appendChild(row);
      }
    }
    if (laps.length) {
      const sep2 = document.createElement("div");
      sep2.className = "lap-log-sep";
      sep2.textContent = "Recorded BTG Laps";
      feed.appendChild(sep2);
      for (const lp of laps) {
        const row = document.createElement("div");
        row.className = "tx-row";
        const badge = document.createElement("div");
        badge.className = `tx-badge ${lp.valid ? "income" : "lap-badge-inv"}`;
        badge.textContent = lp.valid ? "✓" : "✕";
        const body = document.createElement("div");
        body.className = "tx-body";
        const title = document.createElement("div");
        title.className = "tx-title";
        title.textContent = lp.valid
          ? `${formatLapTime(lp.lap_time_sec)} BTG${lp.is_taxi ? " · Taxi" : ""}`
          : lp.invalid_reason || "Invalid Lap";
        const sub = document.createElement("div");
        sub.className = "tx-sub";
        sub.textContent = `${lp.car_model || "Unknown"} · ${Math.round(lp.damage_taken || 0)} dmg${lp.game_clock ? ` · ${lp.game_clock}` : ""}`;
        body.append(title, sub);
        const tag = document.createElement("div");
        tag.className = `tx-amt${lp.valid ? " pos" : ""}`;
        tag.textContent = lp.valid ? "VALID" : "VOID";
        row.append(badge, body, tag);
        feed.appendChild(row);
      }
    }
    return;
  }

  sumEl?.classList.add("hidden");
  const offers = data.taxi_offers || [];
  if (!offers.length) {
    feed.innerHTML = '<div class="mini-empty">No NurbTaxi contracts available.</div>';
    return;
  }
  const lockReason = getTaxiLockReason();
  const hasOther = Boolean(state.trial || (data.active && data.active.job_type !== "taxi"));
  const allowed = !lockReason && !hasOther;
  const gCur = state.garage?.current || {};
  const pMult = Math.max(1, Number(gCur.payout_mult || 1));

  for (const o of offers) {
    const sKey = o.ride_style || "tourist";
    const btn = document.createElement("button");
    btn.className = `job-card taxi-card nav-item${!allowed ? " locked" : ""}`;
    btn.disabled = Boolean(state.trial);

    const top = document.createElement("div");
    top.className = "jc-top";
    const tag = document.createElement("span");
    tag.className = `taxi-style-tag ${sKey}`;
    tag.textContent = o.target_sec ? `${o.style_label} · <${formatClockSec(o.target_sec)}` : o.style_label || "Hotlap";

    const payWrap = document.createElement("div");
    payWrap.className = "jc-pay-wrap";
    if (pMult > 1) {
      const mTag = document.createElement("span");
      mTag.className = "jc-mult";
      mTag.textContent = `${pMult}×`;
      payWrap.appendChild(mTag);
    }
    const dispBase = pMult > 1 ? round10(Number(o.base_eur || 0) * pMult) : Number(o.base_eur || 0);
    const dispTip = pMult > 1 ? round10(Number(o.clean_bonus_eur || 0) * pMult) : Number(o.clean_bonus_eur || 0);
    const dispTime =
      Number(o.time_bonus_eur || 0) > 0
        ? pMult > 1
          ? round10(Number(o.time_bonus_eur) * pMult)
          : Number(o.time_bonus_eur)
        : 0;
    const pay = document.createElement("span");
    pay.className = "jc-pay";
    pay.textContent = formatEur(dispBase, 0);
    const bonus = document.createElement("span");
    bonus.className = "jc-bonus";
    bonus.textContent = dispTip + dispTime > 0 ? `+${formatEur(dispTip + dispTime, 0)}` : "";
    payWrap.append(pay, bonus);
    top.append(tag, payWrap);

    const rider = document.createElement("div");
    rider.className = "jc-cargo";
    rider.textContent = `${o.passenger_name || "Guest"} · ${o.passenger_role || "VIP"}`;

    const quote = document.createElement("div");
    quote.className = "rc-quote";
    quote.textContent = `“${o.passenger_quote || o.passenger_brief || ""}”`;

    const foot = document.createElement("div");
    foot.className = "jc-foot";
    const meta = document.createElement("span");
    const metaParts = ["19.1 km BTG"];
    if (o.max_new_damage && Number(o.max_new_damage) < 100) metaParts.push(`Max ${Math.round(o.max_new_damage)} dmg`);
    if (o.max_off_tracks != null) metaParts.push(`<${o.max_off_tracks} off-tracks`);
    meta.textContent = metaParts.length > 1 ? metaParts.join(" · ") : "19.1 km BTG · Devil's Diner loop";
    const cta = document.createElement("span");
    cta.className = "jc-cta";
    cta.textContent = !unlocked ? `🔒 ${Math.min(valid, req)}/${req} Laps` : hasOther ? "Busy" : lockReason ? "Locked" : "Accept ›";
    foot.append(meta, cta);

    btn.append(top, rider, quote, offerContextRow("taxi", o.id), foot);
    btn.addEventListener("click", () => acceptContractOffer(o.id, "taxi"));
    feed.appendChild(btn);
  }
  if (state.screen === "taxi") renderFocus();
}

function renderContractLive() {
  const active = state.contracts?.active;
  const cl = state.contractLive;
  renderJobLockBanner();
  refreshNearbyJobs();
  const isRide = Boolean(active && active.job_type === "passenger");
  const isTaxi = Boolean(active && active.job_type === "taxi");
  const isCareer = Boolean(active && isCareerType(active.job_type));
  const isTour = Boolean(active && isTourType(active.job_type));
  const homeStrip = document.getElementById("home-job-strip");
  if (homeStrip) {
    const rAct = state.rentals?.active;
    const rLive = state.rentals?.live || {};
    if (rAct && rLive.off_zone_warned) {
      const cd = Math.max(0, Number(rLive.off_zone_countdown_sec || 0));
      homeStrip.dataset.open = "garage";
      homeStrip.dataset.openTab = "rentals";
      homeStrip.classList.remove("ride", "taxi", "quest", "rental");
      homeStrip.classList.add("rental-warn");
      homeStrip.textContent = `⚠ RENTAL: BACK TO THE TRACK · ${cd}s`;
      homeStrip.classList.remove("hidden");
    } else if (active) {
      const stage = cl?.stage || active.stage;
      const isLap = isTaxi && stage === "on_lap";
      const isDrop = stage === "to_dropoff";
      const stop = (isDrop ? active.dropoff : active.pickup) || {};
      const dTxt = cl ? ` · ${formatDist(cl.distance_m)}` : "";
      const starTxt = (isRide || isTaxi) && (isDrop || isLap) && (cl?.stars ?? active.stars) != null
        ? ` · ★ ${Number(cl?.stars ?? active.stars).toFixed(1)}`
        : "";
      homeStrip.dataset.open = isTaxi ? "taxi" : isRide ? "rides" : isCareer ? "gigs" : "jobs";
      delete homeStrip.dataset.openTab;
      homeStrip.classList.remove("quest", "rental", "rental-warn");
      homeStrip.classList.toggle("ride", isRide);
      homeStrip.classList.toggle("taxi", isTaxi);
      const secName = cl?.current_section || state.nordschleife?.live?.current_section || "Nordschleife";
      if (isCareer || isTour) homeStrip.replaceChildren(`${active.icon || "🛠"} `, ...gigActiveStopNodes(active, cl), dTxt);
      else homeStrip.textContent = isLap
        ? cl?.lap_armed
          ? `🏁 NurbTaxi · ${secName}${starTxt}`
          : `🏁 NurbTaxi: Cross Bridge${dTxt}`
        : isTaxi
        ? `🏁 ${isDrop ? "Drop off" : "Pick up"}: ${stop.name}${dTxt}${starTxt}`
        : isRide
        ? `🧑 ${isDrop ? "Drop off" : "Pick up"}: ${stop.name}${dTxt}${starTxt}`
        : `📦 ${isDrop ? "Deliver" : "Pick up"}: ${stop.name}${dTxt}`;
      homeStrip.classList.remove("hidden");
    } else if (state.messages?.active_quest) {
      const aq = state.messages.active_quest;
      const car = state.telemetry?.connected ? state.telemetry.car : null;
      const qDist = car && aq.target_x != null ? ` · ${formatDist(Math.hypot(aq.target_x - car.x, aq.target_z - car.z))}` : "";
      homeStrip.dataset.open = "messages";
      delete homeStrip.dataset.openTab;
      homeStrip.classList.remove("ride", "taxi", "rental", "rental-warn");
      homeStrip.classList.add("quest");
      homeStrip.textContent = `★ ${aq.title}${qDist}`;
      homeStrip.classList.remove("hidden");
    } else if (rAct) {
      const laps = Number(rLive.laps_completed ?? rAct.laps_completed ?? 0);
      homeStrip.dataset.open = "garage";
      homeStrip.dataset.openTab = "rentals";
      homeStrip.classList.remove("ride", "taxi", "quest", "rental-warn");
      homeStrip.classList.add("rental");
      homeStrip.textContent =
        rAct.status === "reserved"
          ? `🔑 Rental Reserved · ${rAct.car_name}`
          : `🔑 Rental · ${rAct.car_name} (${laps}L · ${formatEur(rLive.laps_fee_eur || 0, 0)})`;
      homeStrip.classList.remove("hidden");
    } else {
      delete homeStrip.dataset.openTab;
      homeStrip.classList.remove("ride", "taxi", "quest", "rental", "rental-warn");
      homeStrip.classList.add("hidden");
    }
  }
  if (!active) return;
  if (isCareer) {
    renderGigsLive();
    return;
  }

  const stageNow = cl?.stage || active.stage;
  const isDrop = stageNow === "to_dropoff";
  if (isTaxi) {
    const isLap = stageNow === "on_lap";
    const sat = Math.max(0, Math.min(100, Number(cl?.satisfaction ?? active.satisfaction ?? 80)));
    const stars = Number(cl?.stars ?? active.stars ?? (1 + (sat / 100) * 4));
    const starsEl = document.getElementById("ta-stars-lbl");
    if (starsEl) starsEl.textContent = `★ ${stars.toFixed(1)} · ${Math.round(sat)}%`;
    const bar = document.getElementById("ta-sat-bar");
    if (bar) {
      bar.style.width = `${sat}%`;
      bar.classList.toggle("mid", sat >= 45 && sat < 75);
      bar.classList.toggle("low", sat < 45);
    }
    const maxNew = Number(cl?.max_new_damage || active.max_new_damage || state.nordschleife?.rules?.max_new_damage || 100);
    const dmgVal = Math.max(0, Number(cl?.damage_taken ?? active.damage_taken ?? 0));
    const dmgLbl = document.getElementById("ta-dmg-lbl");
    if (dmgLbl) dmgLbl.textContent = `${Math.round(dmgVal)} / ${maxNew} dmg`;
    const dmgBar = document.getElementById("ta-dmg-bar");
    if (dmgBar) {
      const dpct = Math.min(100, (dmgVal / maxNew) * 100);
      dmgBar.style.width = `${dpct}%`;
      dmgBar.classList.toggle("high", dpct >= 60);
    }
    const qEl = document.getElementById("ta-quote");
    const mood = cl?.mood_text || active.mood_text || active.passenger_quote || "";
    if (qEl && mood) qEl.textContent = `“${mood}”`;
    const secEl = document.getElementById("ta-sector-lbl");
    const clkEl = document.getElementById("ta-clock-lbl");
    const gateEl = document.getElementById("ta-gate-lbl");
    if (isLap) {
      const secName = cl?.current_section || state.nordschleife?.live?.current_section || "Nordschleife";
      if (secEl) secEl.textContent = cl?.lap_armed ? secName.toUpperCase() : "AWAITING BRIDGE START";
      if (clkEl) clkEl.textContent = cl?.lap_armed ? formatClockSec(cl.elapsed_sec || 0) : "--:--";
      if (gateEl) gateEl.textContent = `Next: ${cl?.stop_name || "Antoniusbuche / Bridge"} (${formatDist(cl?.distance_m || 0)})`;
    } else if (isDrop) {
      if (secEl) secEl.textContent = "LAP COMPLETE · BTG";
      if (clkEl) clkEl.textContent = formatLapTime(cl?.btg_sec || active.btg_sec || active.elapsed_sec);
      if (gateEl) gateEl.textContent = `Return to ${active.dropoff?.name || "Devil's Diner"}`;
    } else {
      if (secEl) secEl.textContent = "TOURISTENFAHRTEN";
      if (clkEl) clkEl.textContent = cl ? formatDist(cl.distance_m) : "—";
      if (gateEl) gateEl.textContent = `Meet ${active.passenger_name || "guest"} at Devil's Diner`;
    }
    const distEl = document.getElementById("ta-dist-chip");
    if (distEl) {
      distEl.textContent = isLap
        ? "19.1 km BTG"
        : cl?.in_zone
        ? isDrop ? "IN DROP ZONE" : "IN PICKUP ZONE"
        : cl ? formatDist(cl.distance_m) : "19.1 km BTG";
    }
    const estTip = round10(Number(active.clean_bonus_eur || 0) * (sat / 100));
    const tipEl = document.getElementById("ta-tip-chip");
    if (tipEl) {
      tipEl.classList.toggle("ok", sat >= 50);
      tipEl.classList.toggle("lost", sat < 25);
      tipEl.textContent = `Est. tip +${formatEur(estTip, 0)}`;
    }
    const timeEl = document.getElementById("ta-time-chip");
    if (timeEl) {
      if (active.target_sec) {
        const elap = isDrop ? (cl?.btg_sec || active.btg_sec || 0) : (cl?.elapsed_sec || 0);
        const expired = (isDrop || (isLap && cl?.lap_armed)) && elap > active.target_sec;
        timeEl.textContent = `Pace <${formatClockSec(active.target_sec)} (+${formatEur(active.time_bonus_eur, 0)})`;
        timeEl.classList.toggle("lost", expired);
        timeEl.classList.remove("hidden");
      } else {
        timeEl.classList.add("hidden");
      }
    }
    const faultEl = document.getElementById("ta-fault-chip");
    if (faultEl) {
      const maxOff = cl?.max_off_tracks ?? active.max_off_tracks ?? null;
      if (maxOff != null) {
        const offCnt = Math.max(0, Number(cl?.off_track_count ?? active.off_track_count ?? 0));
        faultEl.textContent = `Off-Track ${offCnt}/${maxOff}`;
        faultEl.classList.toggle("warn", offCnt > 0);
        faultEl.classList.toggle("exp", offCnt === 0);
        faultEl.classList.remove("hidden");
      } else {
        faultEl.classList.add("hidden");
      }
    }
    const dwellWrap = document.getElementById("ta-dwell-wrap");
    if (dwellWrap) {
      if (!isLap && cl?.in_zone && cl.dwell_sec > 0) {
        const pct = Math.min(100, (cl.dwell_sec / (cl.dwell_required_sec || 1.5)) * 100);
        document.getElementById("ta-dwell-lbl").textContent = `${isDrop ? "Finishing lap" : "Strapping in guest"}… ${cl.dwell_sec.toFixed(1)} / ${(cl.dwell_required_sec || 1.5).toFixed(1)}s`;
        document.getElementById("ta-dwell-bar").style.width = `${pct}%`;
        dwellWrap.classList.remove("hidden");
      } else {
        dwellWrap.classList.add("hidden");
      }
    }
    return;
  }
  if (isRide) {
    const sat = Math.max(0, Math.min(100, Number(cl?.satisfaction ?? active.satisfaction ?? 100)));
    const stars = Number(cl?.stars ?? active.stars ?? (1 + (sat / 100) * 4));
    const starsEl = document.getElementById("ra-stars-lbl");
    if (starsEl) starsEl.textContent = `★ ${stars.toFixed(1)} · ${Math.round(sat)}%`;
    const bar = document.getElementById("ra-sat-bar");
    if (bar) {
      bar.style.width = `${sat}%`;
      bar.classList.toggle("mid", sat >= 45 && sat < 75);
      bar.classList.toggle("low", sat < 45);
    }
    const qEl = document.getElementById("ra-quote");
    const mood = cl?.mood_text || active.mood_text || active.passenger_quote || "";
    if (qEl && mood) qEl.textContent = `“${mood}”`;
    const distEl = document.getElementById("ra-dist-chip");
    if (distEl) {
      distEl.textContent = cl
        ? cl.in_zone
          ? isDrop
            ? "IN DROP ZONE"
            : "IN PICKUP ZONE"
          : formatDist(cl.distance_m)
        : `${Number(active.distance_km || 0).toFixed(1)} km`;
    }
    const estTip = round10(Number(active.clean_bonus_eur || 0) * (sat / 100));
    const tipEl = document.getElementById("ra-tip-chip");
    if (tipEl) {
      tipEl.classList.toggle("ok", sat >= 50);
      tipEl.classList.toggle("lost", sat < 25);
      tipEl.textContent = `Est. tip +${formatEur(estTip, 0)}`;
    }
    const timeEl = document.getElementById("ra-time-chip");
    if (timeEl) {
      if (active.target_sec) {
        const elapsed = cl ? cl.elapsed_sec : active.elapsed_sec || 0;
        const expired = isDrop && elapsed > active.target_sec;
        timeEl.textContent = isDrop
          ? `${formatClockSec(elapsed)} / ${formatClockSec(active.target_sec)}`
          : `Target ${formatClockSec(active.target_sec)} (+${formatEur(active.time_bonus_eur, 0)})`;
        timeEl.classList.toggle("lost", expired);
        timeEl.classList.remove("hidden");
      } else {
        timeEl.classList.add("hidden");
      }
    }
    const dwellWrap = document.getElementById("ra-dwell-wrap");
    if (dwellWrap) {
      if (cl?.in_zone && cl.dwell_sec > 0) {
        const pct = Math.min(100, (cl.dwell_sec / (cl.dwell_required_sec || 1.5)) * 100);
        document.getElementById("ra-dwell-lbl").textContent = `${isDrop ? "Dropping off" : "Boarding"} passenger… ${cl.dwell_sec.toFixed(1)} / ${(cl.dwell_required_sec || 1.5).toFixed(1)}s`;
        document.getElementById("ra-dwell-bar").style.width = `${pct}%`;
        dwellWrap.classList.remove("hidden");
      } else {
        dwellWrap.classList.add("hidden");
      }
    }
    return;
  }
  const distEl = document.getElementById("ja-dist-chip");
  if (distEl) {
    distEl.textContent = cl
      ? cl.in_zone
        ? isDrop
          ? "IN DROP ZONE"
          : "IN PICKUP ZONE"
        : formatDist(cl.distance_m)
      : `${Number(active.distance_km || 0).toFixed(1)} km`;
  }
  const clean = cl ? Boolean(cl.clean) : active.clean !== false;
  const cleanEl = document.getElementById("ja-clean-chip");
  if (cleanEl) {
    cleanEl.classList.toggle("ok", clean);
    cleanEl.classList.toggle("lost", !clean);
    cleanEl.textContent = clean ? `Clean +${formatEur(active.clean_bonus_eur, 0)}` : "Clean Lost";
  }
  const timeEl = document.getElementById("ja-time-chip");
  if (timeEl) {
    if (active.target_sec) {
      const elapsed = cl ? cl.elapsed_sec : active.elapsed_sec || 0;
      const expired = isDrop && elapsed > active.target_sec;
      timeEl.textContent = isDrop
        ? `${formatClockSec(elapsed)} / ${formatClockSec(active.target_sec)}`
        : `Target ${formatClockSec(active.target_sec)} (+${formatEur(active.time_bonus_eur, 0)})`;
      timeEl.classList.toggle("lost", expired);
      timeEl.classList.remove("hidden");
    } else {
      timeEl.classList.add("hidden");
    }
  }
  const dwellWrap = document.getElementById("ja-dwell-wrap");
  if (dwellWrap) {
    if (cl?.in_zone && cl.dwell_sec > 0) {
      const pct = Math.min(100, (cl.dwell_sec / (cl.dwell_required_sec || 1.5)) * 100);
      document.getElementById("ja-dwell-lbl").textContent = `${isDrop ? "Unloading" : "Loading"} cargo… ${cl.dwell_sec.toFixed(1)} / ${(cl.dwell_required_sec || 1.5).toFixed(1)}s`;
      document.getElementById("ja-dwell-bar").style.width = `${pct}%`;
      dwellWrap.classList.remove("hidden");
    } else {
      dwellWrap.classList.add("hidden");
    }
  }
  if (isTour) renderTourLive(active, cl);
}

const tourExtra = (st) => (Number(st.extra_pct || 0) > 0 ? ` (+${st.extra_pct}%)` : "");

/** Pay of a running tour with the current car, as the server would book it. `mult` is 1 if the stops differ. */
function tourPay(active, live) {
  // Right after a delivery the live values may still belong to the stop before
  const cl = live && live.job_type === active.job_type && live.current_stop_idx === active.stop_idx ? live : null;
  const stops = active.stops || [];
  const mult = Number(cl?.pay_mult ?? active.payout_mult ?? 1);
  const pays = stops.map((st, i) => Number(cl?.stop_pay_eur?.[i] ?? st.pay_eur ?? 0));
  return {
    cl,
    pays,
    base: pays.reduce((a, b) => a + b, 0),
    clean: Number(cl?.clean_bonus_eur ?? active.clean_bonus_eur ?? 0),
    time: Number(cl?.time_bonus_eur ?? active.time_bonus_eur ?? 0),
    mult: stops.every((st) => !st.paid || st.mult === mult) ? mult : 1,
  };
}

/** Running tour: progress, what the next delivery pays and its own deadline. */
function renderTourLive(active, live) {
  const now = tourPay(active, live);
  const cl = now.cl;
  const stops = active.stops || [];
  const idx = Number(active.stop_idx || 0);
  const n = stops.length - 1;
  const next = stops[Math.max(1, idx)] || {};
  document.getElementById("ja-stage").textContent = idx < 1 ? "STEP 1 · PICK UP" : `STOP ${idx} OF ${n}`;
  const payEl = document.getElementById("ja-pay");
  payEl.textContent = formatEur(now.base, 0) + (now.mult > 1 ? ` (incl. ${now.mult}×)` : "");
  if (cl ? cl.clean : active.clean !== false) {
    document.getElementById("ja-clean-chip").textContent = `Clean +${formatEur(now.clean, 0)}`;
  }

  document.getElementById("ja-tour-stops").replaceChildren(
    ...stops.map((st, i) => {
      const row = document.createElement("div");
      row.className = `qa-stop${i < idx ? " done" : i === idx ? " cur" : ""}`;
      const txt = document.createElement("span");
      txt.className = "qa-stop-txt";
      txt.replaceChildren(`${i < idx ? "✓" : i === idx ? "➤" : "•"} `, ...gigStopNodes(st.label, st.name));
      row.append(txt);
      if (i > 0) {
        const pay = document.createElement("span");
        pay.className = "tour-pay";
        pay.textContent = formatEur(now.pays[i], 0);
        row.append(pay);
      }
      return row;
    })
  );

  const rows = [];
  const addRow = (label, value, cls = "") => {
    const r = document.createElement("div");
    r.className = `ga-live-row${cls ? ` ${cls}` : ""}`;
    const l = document.createElement("small");
    l.textContent = label;
    const v = document.createElement("strong");
    v.textContent = value;
    r.append(l, v);
    rows.push(r);
  };
  if (cl?.deadline_left_sec != null) {
    const left = Math.floor(Number(cl.deadline_left_sec));
    addRow(left < 0 ? "Overdue" : "Time left", `${left < 0 ? "-" : ""}${formatClockSec(Math.abs(left))}`, left < 0 ? "bad" : "");
  } else if (idx < 1) {
    addRow("Time for this delivery", formatClockSec(next.target_sec || 0));
  }
  addRow("Next delivery pays", `${formatEur(now.pays[Math.max(1, idx)], 0)}${tourExtra(next)}`, "good");
  if (Number(active.paid_eur || 0) > 0) addRow("Already paid", formatEur(active.paid_eur, 0));
  document.getElementById("ja-tour-live").replaceChildren(...rows);

  const timeEl = document.getElementById("ja-time-chip");
  if (timeEl) {
    const inTime = cl ? Boolean(cl.on_time) : active.on_time !== false;
    timeEl.textContent = inTime ? `Time bonus +${formatEur(now.time, 0)}` : "Time bonus lost";
    timeEl.classList.toggle("lost", !inTime);
    timeEl.classList.remove("hidden");
  }
}

function renderContracts() {
  const data = state.contracts || {};
  const active = data.active || null;
  const isTour = Boolean(active && isTourType(active.job_type));
  const activeCourier = active && (active.job_type === "courier" || isTour) ? active : null;
  const stats = data.stats || {};
  const donePill = document.getElementById("jobs-done-pill");
  if (donePill) donePill.textContent = `${Number(stats.completed || 0)} done`;
  renderStreakStrips();

  const activeCard = document.getElementById("job-active-card");
  const boardWrap = document.getElementById("job-board-wrap");
  renderJobLockBanner();
  refreshNearbyJobs();
  renderGigs();
  if (activeCourier && activeCard && boardWrap) {
    activeCard.classList.remove("hidden");
    boardWrap.classList.add("hidden");
    const isDrop = activeCourier.stage === "to_dropoff";
    const stg = document.getElementById("ja-stage");
    stg.textContent = isDrop ? "STEP 2 · DELIVER" : "STEP 1 · PICK UP";
    stg.classList.toggle("deliver", isDrop);
    const aMult = Number(activeCourier.payout_mult || 1);
    document.getElementById("ja-pay").textContent =
      aMult > 1 ? `${formatEur(activeCourier.base_eur, 0)} (incl. ${aMult}×)` : formatEur(activeCourier.base_eur, 0);
    document.getElementById("ja-cargo").textContent = activeCourier.cargo || "Courier Parcel";
    document.getElementById("ja-route").classList.toggle("hidden", isTour);
    document.getElementById("ja-tour-stops").classList.toggle("hidden", !isTour);
    document.getElementById("ja-tour-live").classList.toggle("hidden", !isTour);
    setPlaceName(document.getElementById("ja-pick-name"), activeCourier.pickup?.name, "—");
    setPlaceName(document.getElementById("ja-drop-name"), activeCourier.dropoff?.name, "—");
    document.getElementById("ja-stop-pick").classList.toggle("done", isDrop);
    document.getElementById("ja-hint").textContent = isDrop
      ? "Stop inside the drop-off zone for 1.5 s to deliver & get paid."
      : "Stop inside the pickup zone for 1.5 s to load cargo.";
    renderRides();
    renderContractLive();
    renderFocus();
    return;
  }

  activeCard?.classList.add("hidden");
  boardWrap?.classList.remove("hidden");
  document.querySelectorAll(".btab[data-jobs-tab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.jobsTab === state.jobsTab)
  );
  const sumEl = document.getElementById("jobs-summary");
  const feed = document.getElementById("jobs-feed");
  if (!feed) return;
  feed.innerHTML = "";

  if (state.jobsTab === "history") {
    const hist = data.history || [];
    if (sumEl) {
      if (stats.completed > 0) {
        sumEl.textContent = `${stats.completed} runs · ${Number(stats.total_km || 0).toFixed(1)} km · +${formatEur(stats.earned, 0)}`;
        sumEl.classList.remove("hidden");
      } else {
        sumEl.classList.add("hidden");
      }
    }
    if (!hist.length) {
      feed.innerHTML = '<div class="mini-empty">No completed deliveries yet. Accept a contract to earn cash!</div>';
      renderRides();
      renderContractLive();
      return;
    }
    for (const h of hist) {
      const row = document.createElement("div");
      row.className = "tx-row";
      const badge = document.createElement("div");
      badge.className = "tx-badge income";
      badge.textContent = "✓";
      const body = document.createElement("div");
      body.className = "tx-body";
      const title = document.createElement("div");
      title.className = "tx-title";
      title.textContent = h.cargo;
      const sub = document.createElement("div");
      sub.className = "tx-sub";
      const flags = [`${Number(h.distance_km).toFixed(1)} km`];
      if (h.clean) flags.push("clean");
      if (h.on_time) flags.push(String(h.tier).startsWith("chain") ? "on time" : "express");
      sub.replaceChildren(noI18n(h.dropoff_name), ` · ${flags.join(" · ")}`);
      body.append(title, sub);
      const amt = document.createElement("div");
      amt.className = "tx-amt pos";
      amt.textContent = `+${formatEur(h.total_eur, 0)}`;
      row.append(badge, body, amt);
      state.historyRow ? state.historyRow(feed, row, h) : feed.appendChild(row);
    }
    renderRides();
    renderContractLive();
    return;
  }

  sumEl?.classList.add("hidden");
  const offers = data.offers || [];
  const tours = data.chain_offers || [];
  if (!offers.length && !tours.length) {
    feed.innerHTML = '<div class="mini-empty">No offers loaded yet — tap ↻ New to generate routes.</div>';
    renderRides();
    renderContractLive();
    return;
  }
  const tierLabels = { short: "Short Hop", mid: "Mid Run", long: "Long Haul", express: "Express" };
  const gCur = state.garage?.current || {};
  const jobAllowed = gCur.allowed_for_jobs !== false && !state.trial;
  const pMult = Math.max(1, Number(gCur.payout_mult || 1));
  for (const o of tours) {
    feed.appendChild(buildGigCard(o, { pMult, allowed: jobAllowed, busy: Boolean(state.trial), contextRow: offerContextRow("jobs", o.id) }));
  }
  for (const o of offers) {
    const btn = document.createElement("button");
    btn.className = `job-card nav-item${o.tier === "express" ? " express" : ""}${!jobAllowed ? " locked" : ""}`;
    btn.disabled = Boolean(state.trial);

    const top = document.createElement("div");
    top.className = "jc-top";
    const tier = document.createElement("span");
    tier.className = `jc-tier ${o.tier}`;
    tier.textContent =
      o.tier === "express" && o.target_sec
        ? `Express · ${formatClockSec(o.target_sec)}`
        : tierLabels[o.tier] || "Courier";
    const payWrap = document.createElement("div");
    payWrap.className = "jc-pay-wrap";
    if (pMult > 1) {
      const mTag = document.createElement("span");
      mTag.className = "jc-mult";
      mTag.textContent = `${pMult}×`;
      payWrap.appendChild(mTag);
    }
    const dispBase = pMult > 1 ? round10(Number(o.base_eur || 0) * pMult) : Number(o.base_eur || 0);
    const dispClean = pMult > 1 ? round10(Number(o.clean_bonus_eur || 0) * pMult) : Number(o.clean_bonus_eur || 0);
    const dispTime =
      Number(o.time_bonus_eur || 0) > 0
        ? pMult > 1
          ? round10(Number(o.time_bonus_eur) * pMult)
          : Number(o.time_bonus_eur)
        : 0;
    const pay = document.createElement("span");
    pay.className = "jc-pay";
    pay.textContent = formatEur(dispBase, 0);
    const bonusSum = dispClean + dispTime;
    const bonus = document.createElement("span");
    bonus.className = "jc-bonus";
    bonus.textContent = bonusSum > 0 ? `+${formatEur(bonusSum, 0)}` : "";
    payWrap.append(pay, bonus);
    top.append(tier, payWrap);

    const cargo = document.createElement("div");
    cargo.className = "jc-cargo";
    cargo.textContent = o.cargo;

    const stops = document.createElement("div");
    stops.className = "jc-stops";
    const s1 = document.createElement("div");
    const a1 = document.createElement("span");
    a1.className = "jc-arrow-up";
    a1.textContent = "↑";
    s1.append(a1, o.pickup?.name ? noI18n(o.pickup.name) : "Pickup");
    const s2 = document.createElement("div");
    const a2 = document.createElement("span");
    a2.className = "jc-arrow-dn";
    a2.textContent = "↓";
    s2.append(a2, o.dropoff?.name ? noI18n(o.dropoff.name) : "Drop-off");
    stops.append(s1, s2);

    const foot = document.createElement("div");
    foot.className = "jc-foot";
    const meta = document.createElement("span");
    meta.textContent = `${Number(o.distance_km || 0).toFixed(1)} km road`;
    const cta = document.createElement("span");
    cta.className = "jc-cta";
    cta.textContent = state.trial ? "Busy" : jobAllowed ? "Accept ›" : "Locked";
    foot.append(meta, cta);

    btn.append(top, cargo, stops, offerContextRow("jobs", o.id), foot);
    btn.addEventListener("click", () => acceptContractOffer(o.id, "courier"));
    feed.appendChild(btn);
  }
  renderRides();
  renderTaxi();
  renderContractLive();
  if (state.screen === "jobs") renderFocus();
}

// --- Special Jobs (rescue / test run / transfer / group) ---
function gigDwellWord(action) {
  if (action === "service") return "Helping";
  if (action === "load") return "Loading";
  if (action === "deliver") return "Unloading";
  if (action === "pickup") return "Boarding";
  if (action === "dropoff") return "Dropping off";
  return "Checkpoint";
}

function gigStopTitle(label, name) {
  const l = String(label || "");
  const n = String(name || "");
  // " · " keeps the label and the place name separately translatable (lang_de.js splits on it).
  if (l && n && !l.includes(n)) return `${l} · ${n}`;
  return l || n || "Stop";
}

/** Like gigStopTitle, as nodes: the label gets translated, the place name does not. */
function gigStopNodes(label, name) {
  const text = gigStopTitle(label, name);
  const n = String(name || "");
  return n && text.endsWith(n) ? [text.slice(0, -n.length), noI18n(n)] : [text];
}

function gigCurrentStop(active) {
  return active?.current_stop || (active?.stops || [])[active?.stop_idx || 0] || null;
}

function gigActiveStopNodes(active, cl) {
  const st = gigCurrentStop(active);
  const live = cl && (cl.current_stop_idx == null || cl.current_stop_idx === (active.stop_idx || 0)) ? cl : null;
  return gigStopNodes(live?.stop_label || st?.label || st?.name, live?.stop_name || st?.name);
}

function gigIconFor(job) {
  if (job?.icon) return job.icon;
  const t = String(job?.job_type || job?.tier || "");
  if (t.startsWith("rescue")) return "🛠";
  if (t.startsWith("test")) return "🧪";
  if (t.startsWith("transfer")) return "🚚";
  if (t.startsWith("group")) return "👥";
  return "🛠";
}

function updateGigRefreshButton() {
  const btn = document.getElementById("gig-refresh-btn");
  if (!btn) return;
  const rem = Math.max(0, Number(state.contracts?.career_refresh_remaining_sec || 0));
  const cooling = rem > 0 && (state.contracts?.career_offers || []).length > 0;
  btn.disabled = Boolean(state.gigRefreshBusy) || cooling;
  btn.textContent = state.gigRefreshBusy ? "…" : cooling ? `↻ ${formatCooldownMMSS(rem)}` : "↻ New";
  btn.classList.toggle("cooldown", cooling && !state.gigRefreshBusy);
}

function buildGigCard(o, { pMult, allowed, busy, contextRow }) {
  const btn = document.createElement("button");
  const isTour = o.job_type === "chain"; // shown in the Courier app
  btn.className = `job-card${isTour ? "" : " gig-card"} nav-item${!allowed || state.trial ? " locked" : ""}`;
  btn.disabled = Boolean(state.trial);

  const top = document.createElement("div");
  top.className = "jc-top";
  const tier = document.createElement("span");
  tier.className = `jc-tier ${isTour ? "tour" : "gig"}`;
  tier.textContent = isTour ? `Tour · ${o.deliveries} stops` : `${o.icon || "🛠"} ${o.title || "Special Job"}`;
  const payWrap = document.createElement("div");
  payWrap.className = "jc-pay-wrap";
  const useMult = !o.payout_mult_fixed && pMult > 1;
  if (useMult) {
    const mTag = document.createElement("span");
    mTag.className = "jc-mult";
    mTag.textContent = `${pMult}×`;
    payWrap.appendChild(mTag);
  }
  const scale = (v) => (useMult ? round10(Number(v || 0) * pMult) : Number(v || 0));
  const pay = document.createElement("span");
  pay.className = "jc-pay";
  // Every delivery of a tour is rounded and paid on its own
  const basePay = isTour ? o.stops.slice(1).reduce((sum, st) => sum + scale(st.pay_eur), 0) : scale(o.base_eur);
  pay.textContent = formatEur(basePay, 0);
  // Roadside: the time bonus gets its own line below, so it is not part of this sum.
  const isRescue = o.job_type === "rescue";
  const bonusSum = scale(o.clean_bonus_eur) + (isRescue ? 0 : scale(o.time_bonus_eur));
  const bonus = document.createElement("span");
  bonus.className = "jc-bonus";
  bonus.textContent = bonusSum > 0 ? `+${formatEur(bonusSum, 0)}` : "";
  payWrap.append(pay, bonus);
  top.append(tier, payWrap);

  const cargo = document.createElement("div");
  cargo.className = "jc-cargo";
  cargo.textContent = o.cargo || o.title || "";

  const stopsEl = document.createElement("div");
  stopsEl.className = "jc-stops";
  const stops = o.stops || [];
  stops.forEach((st, i) => {
    const row = document.createElement("div");
    const arrow = document.createElement("span");
    const first = i === 0;
    const last = i === stops.length - 1 && stops.length > 1;
    arrow.className = first ? "jc-arrow-up" : last ? "jc-arrow-dn" : "jc-mid";
    arrow.textContent = first ? "↑" : last ? "↓" : "•";
    row.append(arrow, ...gigStopNodes(st.label, st.name));
    if (isTour && !first) {
      const stopPay = document.createElement("span");
      stopPay.className = "tour-pay";
      stopPay.textContent = `${formatEur(scale(st.pay_eur), 0)}${Number(st.extra_pct || 0) > 0 ? ` (+${st.extra_pct}%)` : ""}`;
      row.append(stopPay);
    }
    stopsEl.appendChild(row);
  });

  const req = document.createElement("div");
  req.className = "jc-req";
  const addReq = (txt) => {
    const c = document.createElement("span");
    c.className = "jc-req-chip";
    c.textContent = txt;
    req.appendChild(c);
  };
  if (o.guest_bonus_pct > 0) addReq(`${o.job_type === "test_run" ? "Works contract" : "Regular"} +${o.guest_bonus_pct}%`); // already in the pay
  const rq = o.requirements || {};
  if (rq.seats_needed) addReq(`Needs ${rq.seats_needed} seats`);
  if (rq.car_name) addReq(`Car: ${rq.car_name}${rq.car_tier_label ? ` (${rq.car_tier_label})` : ""}`);
  if (o.job_type === "rescue" && o.problem) addReq(o.problem);
  if (o.job_type === "test_run" && Array.isArray(o.tasks)) for (const t of o.tasks) addReq(t.label);
  if (o.job_type === "group" && Array.isArray(o.passengers) && o.passengers.length) {
    addReq(o.passengers.map((p) => p.name).join(" · "));
  }
  if (o.job_type === "transfer") addReq(`Max ${Number(o.max_damage || 30)} damage`);

  const brief = document.createElement("div");
  brief.className = "jc-brief";
  brief.textContent = o.brief || "";

  const foot = document.createElement("div");
  foot.className = "jc-foot";
  const meta = document.createElement("span");
  // The drive to the breakdown is the whole job: only the approach in the context line counts.
  meta.textContent = o.job_type === "rescue" && !o.tow ? "" : `${Number(o.distance_km || 0).toFixed(1)} km road`;
  const cta = document.createElement("span");
  cta.className = "jc-cta";
  cta.textContent = busy ? "Busy" : allowed ? "Accept ›" : "Locked";
  foot.append(meta, cta);

  btn.append(top, cargo, stopsEl);
  if (req.childNodes.length) btn.appendChild(req);
  if (isRescue && Number(o.time_bonus_eur || 0) > 0) {
    const tb = document.createElement("div");
    tb.className = "jc-timebonus";
    tb.dataset.eur = scale(o.time_bonus_eur);
    setTimeBonus(tb, o.time_bonus_dropped); // follows the car while the list is open, see fillContext
    btn.appendChild(tb);
  }
  if (brief.textContent) btn.appendChild(brief);
  if (contextRow) btn.appendChild(contextRow);
  btn.appendChild(foot);
  btn.addEventListener("click", () => acceptContractOffer(o.id, isTour ? "courier" : "career"));
  return btn;
}

function renderGigs() {
  const card = document.getElementById("gig-active-card");
  const board = document.getElementById("gig-board-wrap");
  if (!card || !board) return;
  const data = state.contracts || {};
  const active = data.active || null;
  const activeGig = active && isCareerType(active.job_type) ? active : null;
  const stats = data.career_stats || {};
  const donePill = document.getElementById("gigs-done-pill");
  if (donePill) donePill.textContent = `${Number(stats.completed || 0)} done`;

  if (activeGig) {
    card.classList.remove("hidden");
    board.classList.add("hidden");
    document.getElementById("ga-title").textContent = `${activeGig.icon || "🛠"} ${activeGig.title || "Special Job"}`;
    document.getElementById("ga-cargo").textContent = activeGig.cargo || "";
    // The backend stores the active job's pay with the car tier already applied.
    const mult = Number(activeGig.payout_mult || 1);
    const useMult = !activeGig.payout_mult_fixed && mult > 1;
    const base = Number(activeGig.base_eur || 0);
    document.getElementById("ga-pay").textContent = useMult ? `${formatEur(base, 0)} (incl. ${mult}×)` : formatEur(base, 0);
    const hintEl = document.getElementById("ga-hint");
    hintEl.textContent = activeGig.brief || "";
    // accepted right next to the breakdown: there is no deadline and no time bonus
    if (activeGig.job_type === "rescue" && !activeGig.target_sec && !Number(activeGig.time_bonus_eur || 0)) {
      hintEl.append(" ", "No time bonus: you were already close when you accepted.");
    }
    renderGigsLive();
    return;
  }

  card.classList.add("hidden");
  board.classList.remove("hidden");
  document.querySelectorAll(".btab[data-gigs-tab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.gigsTab === state.gigsTab)
  );
  updateGigRefreshButton();
  const sumEl = document.getElementById("gigs-summary");
  const feed = document.getElementById("gigs-feed");
  if (!feed) return;
  feed.innerHTML = "";

  if (state.gigsTab === "history") {
    const hist = data.career_history || [];
    if (sumEl) {
      if (stats.completed > 0) {
        sumEl.textContent = `${stats.completed} jobs · ${Number(stats.total_km || 0).toFixed(1)} km · +${formatEur(stats.earned, 0)}`;
        sumEl.classList.remove("hidden");
      } else {
        sumEl.classList.add("hidden");
      }
    }
    if (!hist.length) {
      feed.innerHTML = '<div class="mini-empty">No special jobs completed yet. Accept one to earn cash!</div>';
      return;
    }
    for (const h of hist) {
      const row = document.createElement("div");
      row.className = "tx-row";
      const badge = document.createElement("div");
      badge.className = "tx-badge income";
      badge.textContent = gigIconFor(h);
      const body = document.createElement("div");
      body.className = "tx-body";
      const title = document.createElement("div");
      title.className = "tx-title";
      title.textContent = h.cargo;
      const sub = document.createElement("div");
      sub.className = "tx-sub";
      const flags = [`${Number(h.distance_km || 0).toFixed(1)} km`];
      if (h.clean) flags.push("clean");
      sub.replaceChildren(noI18n(h.dropoff_name || ""), ` · ${flags.join(" · ")}`);
      body.append(title, sub);
      const amt = document.createElement("div");
      amt.className = "tx-amt pos";
      amt.textContent = `+${formatEur(h.total_eur, 0)}`;
      row.append(badge, body, amt);
      state.historyRow ? state.historyRow(feed, row, h) : feed.appendChild(row);
    }
    return;
  }

  sumEl?.classList.add("hidden");
  const offers = data.career_offers || [];
  if (!offers.length) {
    feed.innerHTML = '<div class="mini-empty">No special jobs yet — tap ↻ New to look for some.</div>';
    return;
  }
  const gCur = state.garage?.current || {};
  const pMult = Math.max(1, Number(gCur.payout_mult || 1));
  const busy = Boolean(active || state.messages?.active_quest || state.trial);
  for (const o of offers) {
    const allowed = o.job_type === "transfer" ? true : gCur.allowed_for_jobs !== false;
    feed.appendChild(buildGigCard(o, { pMult, allowed, busy, contextRow: offerContextRow("gigs", o.id) }));
  }
  if (state.screen === "gigs") renderFocus();
}

function renderGigsLive() {
  const card = document.getElementById("gig-active-card");
  const active = state.contracts?.active;
  if (!card || card.classList.contains("hidden") || !active || !isCareerType(active.job_type)) return;
  const cl = state.contractLive && state.contractLive.job_type === active.job_type ? state.contractLive : null;
  const jt = active.job_type;
  const total = Math.max(1, Number(cl?.total_stops ?? active.total_stops ?? (active.stops || []).length ?? 1));
  const idx = Number(cl?.current_stop_idx ?? active.stop_idx ?? 0);
  const stg = document.getElementById("ga-stage");
  const hdrStop = gigCurrentStop(active);
  const hdrLabel = (cl && (cl.current_stop_idx == null || cl.current_stop_idx === (active.stop_idx || 0)) ? cl.stop_label : "") || hdrStop?.label || hdrStop?.name || "";
  stg.textContent = `STEP ${Math.min(total, idx + 1)}/${total} · ${hdrLabel}`;
  stg.classList.toggle("deliver", idx >= total - 1 && total > 1);

  // Stop checklist (same pattern as quests)
  const stopsEl = document.getElementById("ga-stops");
  stopsEl.innerHTML = "";
  (active.stops || []).forEach((st, i) => {
    const row = document.createElement("div");
    row.className = `qa-stop${i < idx ? " done" : i === idx ? " cur" : ""}`;
    row.replaceChildren(`${i < idx ? "✓" : i === idx ? "➤" : "•"} `, ...gigStopNodes(st.label, st.name));
    stopsEl.appendChild(row);
  });

  // Live rows
  const liveEl = document.getElementById("ga-live");
  liveEl.innerHTML = "";
  const addRow = (label, value, cls = "", dot = "") => {
    const r = document.createElement("div");
    r.className = `ga-live-row${cls ? ` ${cls}` : ""}`;
    const l = document.createElement("small");
    if (dot) {
      const d = document.createElement("span");
      d.className = `ga-dot ${dot}`;
      r.appendChild(d);
    }
    l.textContent = label;
    const v = document.createElement("strong");
    v.textContent = value;
    r.append(l, v);
    liveEl.appendChild(r);
  };
  if (cl) {
    addRow("Distance", cl.in_zone ? "IN ZONE" : formatDist(cl.distance_m));
    if (jt === "rescue" && cl.deadline_left_sec != null) {
      const left = Math.floor(Number(cl.deadline_left_sec));
      addRow(left < 0 ? "Overdue" : "Time left", `${left < 0 ? "-" : ""}${formatClockSec(Math.abs(left))}`, left < 0 ? "bad" : "");
    }
    if (jt === "test_run" && cl.task) {
      const t = cl.task;
      addRow(t.label || "Task", t.score != null ? `${Math.round(t.score)} pts` : "—", "", t.live_ok ? "ok" : "bad");
      if (t.hint) addRow("Goal", t.hint);
    }
    if (jt === "transfer") {
      const maxD = Number(cl.max_damage || active.max_damage || 30);
      const dmg = Math.round(Number(cl.damage_taken || 0));
      addRow("Damage", `${dmg} / ${maxD}`, dmg >= maxD * 0.66 ? "bad" : "");
      if (cl.pay_now_eur != null) addRow("Pay if delivered now", formatEur(cl.pay_now_eur, 0), "good");
    }
    if (jt === "group" || (jt === "rescue" && cl.stars != null)) {
      if (cl.stars != null) {
        const sat = Math.max(0, Math.min(100, Number(cl.satisfaction ?? 100)));
        addRow("Mood", `★ ${Number(cl.stars).toFixed(1)} · ${Math.round(sat)}%`, sat < 45 ? "bad" : "");
      }
      if (cl.mood_text) addRow("Passenger", `“${cl.mood_text}”`);
    }
    if (jt === "group") {
      const n = (active.passengers || []).length;
      addRow("Onboard", `${Number(cl.onboard || 0)} / ${n || "?"}`);
    }
  }
  if (jt === "test_run" && Array.isArray(active.tasks)) {
    for (const t of active.tasks) {
      addRow(t.label, t.score != null ? `${Math.round(t.score)} pts` : t.done ? "✓" : "—", t.done ? "good" : "");
    }
  }

  // Chips
  const chipsEl = document.getElementById("ga-chips");
  chipsEl.innerHTML = "";
  const addChip = (txt, cls = "") => {
    const c = document.createElement("span");
    c.className = `ja-chip${cls ? ` ${cls}` : ""}`;
    c.textContent = txt;
    chipsEl.appendChild(c);
  };
  const clean = cl ? Boolean(cl.clean) : active.clean !== false;
  const cb = Number(active.clean_bonus_eur || 0); // already includes the car tier
  if (cb > 0 || !clean) addChip(clean ? `Clean +${formatEur(cb, 0)}` : "Clean Lost", clean ? "ok" : "lost");
  if (active.guest_bonus_pct > 0) addChip(`${jt === "test_run" ? "Works contract" : "Regular"} +${active.guest_bonus_pct}%`, "ok");
  const elapsed = Number(cl?.elapsed_sec ?? active.elapsed_sec ?? 0);
  if (elapsed > 0) addChip(formatClockSec(elapsed), "exp");

  // Dwell bar
  const dwellWrap = document.getElementById("ga-dwell-wrap");
  if (cl?.in_zone && cl.dwell_sec > 0) {
    const req = Number(cl.dwell_required_sec || 1.5);
    document.getElementById("ga-dwell-lbl").textContent = `${gigDwellWord(cl.stop_action)}… ${cl.dwell_sec.toFixed(1)} / ${req.toFixed(1)}s`;
    document.getElementById("ga-dwell-bar").style.width = `${Math.min(100, (cl.dwell_sec / req) * 100)}%`;
    dwellWrap.classList.remove("hidden");
  } else {
    dwellWrap.classList.add("hidden");
  }
}

// --- Dealer test drive ---
function applyTrial(trial) {
  const changed = Boolean(state.trial) !== Boolean(trial);
  state.trial = trial || null;
  if (state.trial && state.trialPickId) state.trialPickId = null;
  renderTrial();
  if (changed) {
    // Accept buttons and lock banners in all job apps depend on it.
    renderContracts();
    renderTaxi(); // renderContracts returns early in some states and would skip it
    renderMessages();
    if (state.screen === "garage") renderGarage();
  }
}

function trialTexts(t) {
  const name = t.car_name || "car";
  if (t.state === "overtime") {
    return `Overtime +${formatCooldownMMSS(t.overtime_sec)} · est. ${formatEur(t.est_fee_eur || 0, 0)}`;
  }
  if (t.state === "waiting") {
    return `Get into the ${name} in ACE · ${formatCooldownMMSS(t.wait_left_sec)}`;
  }
  return `Test drive ${name} · ${formatCooldownMMSS(t.remaining_sec)} left`;
}

async function startTrial(catalogId, minutes) {
  if (state.trialBusy) return;
  state.trialBusy = true;
  try {
    const res = await apiReq("POST", "/api/trial/start", { catalog_id: catalogId, minutes });
    state.trialPickId = null;
    state.trialSummary = null;
    applyTrial(res.trial || null);
    renderGarage();
  } catch (err) {
    showNotif("Test Drive Failed", err.message, "!", 3200, "warn");
  } finally {
    state.trialBusy = false;
  }
}

async function endTrial() {
  if (state.trialBusy) return;
  state.trialBusy = true;
  clearGarageArm();
  try {
    const res = await apiReq("POST", "/api/trial/end");
    if (res.summary) state.trialSummary = res.summary;
    applyTrial(res.trial || null);
    renderGarage();
  } catch (err) {
    showNotif("Test Drive Failed", err.message, "!", 3200, "warn");
  } finally {
    state.trialBusy = false;
  }
}

async function buyFromTrialSummary(sum) {
  const price = Number(sum.price_eur || 0);
  const bal = Number(state.economy?.wallet?.balance ?? 0);
  if (bal < price) {
    showNotif("Insufficient Funds", `Need ${formatEur(price - bal, 0)} more for ${sum.car_name}.`, "€", 2800, "warn");
    return;
  }
  await buyGarageCar({ catalog_id: sum.catalog_id }, "Purchase Failed");
  if ((state.garage?.owned || []).some((c) => c.catalog_id === sum.catalog_id)) {
    state.trialSummary = null;
    renderTrial();
  }
}

function renderTrial() {
  const t = state.trial;
  const strip = document.getElementById("home-trial-strip");
  if (strip) {
    if (t) {
      strip.textContent = `🚗 ${trialTexts(t)}`;
      strip.classList.toggle("over", t.state === "overtime");
      strip.classList.remove("hidden");
    } else {
      strip.classList.add("hidden");
    }
  }
  const card = document.getElementById("gar-trial-card");
  if (!card) return;
  const sum = state.trialSummary;
  if (!t && !sum) {
    card.classList.add("hidden");
    card.dataset.key = "";
    return;
  }
  card.classList.remove("hidden");
  const armEnd = state.garageArmedKey === "trial:end";
  const armBuy = sum && state.garageArmedKey === `trialbuy:${sum.catalog_id}`;
  const owned = sum && (state.garage?.owned || []).some((c) => c.catalog_id === sum.catalog_id);
  const key = [t ? `${t.state}:${t.catalog_id}` : "-", sum ? `${sum.catalog_id}:${sum.total_fee_eur}` : "-", armEnd, armBuy, owned].join("|");
  if (card.dataset.key === key) {
    // Same structure: only refresh the live values so buttons stay clickable.
    if (t) {
      const line = card.querySelector('[data-f="line"]');
      if (line) line.textContent = trialTexts(t);
      const set = (f, v) => {
        const el = card.querySelector(`[data-f="${f}"]`);
        if (el) el.textContent = v;
      };
      set("km", `${Number(t.km || 0).toFixed(1)} km`);
      set("top", `${Math.round(Number(t.max_speed_kmh || 0))} km/h`);
      set("dmg", `${Math.round(Number(t.damage_taken || 0))}`);
    }
    return;
  }
  card.dataset.key = key;
  card.innerHTML = "";
  card.classList.toggle("over", Boolean(t && t.state === "overtime"));

  const grid = (rows) => {
    const g = document.createElement("div");
    g.className = "tc-grid";
    for (const [label, val, f] of rows) {
      const a = document.createElement("span");
      a.textContent = label;
      const b = document.createElement("span");
      b.textContent = val;
      if (f) b.dataset.f = f;
      g.append(a, b);
    }
    return g;
  };
  const mkBtn = (cls, text, onClick) => {
    const b = document.createElement("button");
    b.className = `gar-act-btn nav-item ${cls}`;
    b.textContent = text;
    b.addEventListener("click", onClick);
    return b;
  };

  if (sum) {
    const kick = document.createElement("div");
    kick.className = "tc-kicker";
    kick.textContent = "Test Drive Summary";
    const nm = document.createElement("div");
    nm.className = "tc-name";
    nm.textContent = sum.car_name || "";
    card.append(
      kick,
      nm,
      grid([
        ["Driven", formatClockSec(sum.driven_sec)],
        ["Distance", `${Number(sum.km || 0).toFixed(1)} km`],
        ["Top speed", `${Math.round(Number(sum.max_speed_kmh || 0))} km/h`],
        ["Damage fee", formatEur(sum.damage_fee_eur || 0, 0)],
        ["Overtime fee", formatEur(sum.overtime_fee_eur || 0, 0)],
        ["Total fees", formatEur(sum.total_fee_eur || 0, 0)],
      ])
    );
    const btns = document.createElement("div");
    btns.className = "tc-btns";
    if (!owned) {
      btns.appendChild(
        mkBtn(armBuy ? "armed" : "buy", armBuy ? "Confirm?" : `Buy for ${formatEur(sum.price_eur || 0, 0)}`, () => {
          if (armGarageAction(`trialbuy:${sum.catalog_id}`)) buyFromTrialSummary(sum);
        })
      );
    }
    btns.appendChild(
      mkBtn("sell", "Dismiss", () => {
        state.trialSummary = null;
        renderTrial();
      })
    );
    card.appendChild(btns);
  }

  if (t) {
    const kick = document.createElement("div");
    kick.className = "tc-kicker";
    kick.textContent = t.state === "overtime" ? "Test Drive · Overtime" : "Test Drive";
    const nm = document.createElement("div");
    nm.className = "tc-name";
    nm.textContent = `${t.car_name || ""}${t.tier_label ? ` (${t.tier_label})` : ""}`;
    const line = document.createElement("div");
    line.className = `tc-line${t.state === "overtime" ? " bad" : ""}`;
    line.dataset.f = "line";
    line.textContent = trialTexts(t);
    card.append(
      kick,
      nm,
      line,
      grid([
        ["Distance", `${Number(t.km || 0).toFixed(1)} km`, "km"],
        ["Top speed", `${Math.round(Number(t.max_speed_kmh || 0))} km/h`, "top"],
        ["Damage", `${Math.round(Number(t.damage_taken || 0))}`, "dmg"],
      ])
    );
    const btns = document.createElement("div");
    btns.className = "tc-btns";
    btns.appendChild(
      mkBtn(armEnd ? "armed" : "sell", armEnd ? "Confirm?" : "End test drive", () => {
        if (armGarageAction("trial:end")) endTrial();
      })
    );
    card.appendChild(btns);
  }
}

// --- Phase 4D: NPC Messages & Special Quests ---
function updateMessageUnreadBadge() {
  const badge = document.getElementById("msg-unread-badge");
  const total = Number(state.messages?.unread_total || 0);
  if (badge) {
    badge.classList.toggle("hidden", total <= 0);
    badge.textContent = total > 9 ? "9+" : String(total);
  }
  const pill = document.getElementById("msg-quest-pill");
  if (pill) {
    const done = Number(state.messages?.quests_completed || 0);
    const tot = Number(state.messages?.quests_total || 8);
    pill.textContent = `${done}/${tot} Quests`;
  }
}

function renderQuestLive() {
  const aq = state.messages?.active_quest || null;
  const card = document.getElementById("quest-active-card");
  if (!card) return;
  if (!aq) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  const car = state.telemetry?.connected ? state.telemetry.car : null;
  const distM = car && aq.target_x != null ? Math.hypot(aq.target_x - car.x, aq.target_z - car.z) : null;
  const isBtg = aq.kind === "btg_lap";

  document.getElementById("qa-kicker").textContent = isBtg
    ? "TRACK BENCHMARK QUEST"
    : `STOP ${(Number(aq.current_stop_idx || 0) + 1)} OF ${Math.max(1, Number(aq.total_stops || 1))}`;
  document.getElementById("qa-pay").textContent = formatEur(aq.payout_eur || 0, 0);
  document.getElementById("qa-title").textContent = aq.title || "Special Quest";
  document.getElementById("qa-sub").textContent = `${aq.contact_name || "Contact"} · ${aq.subtitle || ""}`;
  document.getElementById("qa-brief").textContent = aq.brief || "";

  if (isBtg) {
    const nl = state.nordschleife?.live || {};
    document.getElementById("qa-step-lbl").textContent = nl.active
      ? (nl.current_section || "NORDSCHLEIFE").toUpperCase()
      : "TARGET BTG LAP";
    document.getElementById("qa-dist-lbl").textContent = nl.active
      ? formatClockSec(nl.elapsed_sec || 0)
      : aq.target_btg_sec
      ? `< ${formatLapTime(aq.target_btg_sec)}`
      : "--:--";
    document.getElementById("qa-target-lbl").textContent = nl.active
      ? `Target under ${formatLapTime(aq.target_btg_sec || 0)} · ${Math.round(nl.damage_taken || 0)} dmg`
      : `Drive to ${aq.target_name || "Touristenfahrten Gate"}${distM != null ? ` (${formatDist(distM)})` : ""}`;
  } else {
    document.getElementById("qa-step-lbl").textContent = "NEXT CHECKPOINT";
    document.getElementById("qa-dist-lbl").textContent = distM != null ? formatDist(distM) : "--";
    setPlaceName(document.getElementById("qa-target-lbl"), aq.target_name, "Waypoint");
  }

  const stopsEl = document.getElementById("qa-stops");
  stopsEl.innerHTML = "";
  const curIdx = Number(aq.current_stop_idx || 0);
  const stops = aq.stops || [];
  stops.forEach((st, i) => {
    const row = document.createElement("div");
    row.className = `qa-stop${i < curIdx ? " done" : i === curIdx ? " cur" : ""}`;
    row.replaceChildren(`${i < curIdx ? "✓" : i === curIdx ? "➤" : "•"} ${i + 1}. `, noI18n(st.name));
    stopsEl.appendChild(row);
  });

  const chipsEl = document.getElementById("qa-chips");
  chipsEl.innerHTML = "";
  const addChip = (txt, cls = "") => {
    const s = document.createElement("span");
    s.className = `ja-chip${cls ? ` ${cls}` : ""}`;
    s.textContent = txt;
    chipsEl.appendChild(s);
  };
  if (aq.no_tickets) addChip(`Tickets: ${Number(aq.tickets_taken || 0)} / 0`, "exp");
  if (aq.max_new_damage != null) addChip(`Dmg: ${Math.round(aq.damage_taken || 0)} / ${Math.round(aq.max_new_damage)}`, "ok");
  if (aq.target_btg_sec) addChip(`Goal < ${formatLapTime(aq.target_btg_sec)}`, "exp");
  if (aq.min_tier_label || aq.min_tier) addChip(aq.min_tier_label || String(aq.min_tier).toUpperCase());
}

function buildQuestOfferCard(q, contextRow) {
  const card = document.createElement("div");
  card.className = `msg-quest-card${q.completed ? " completed" : !q.can_accept && !q.active ? " locked" : ""}`;

  const top = document.createElement("div");
  top.className = "mqc-top";
  const title = document.createElement("span");
  title.className = "mqc-title";
  title.textContent = q.title;
  const pay = document.createElement("span");
  pay.className = "mqc-pay";
  pay.textContent = `+${formatEur(q.payout_eur || 0, 0)}`;
  top.append(title, pay);

  const brief = document.createElement("div");
  brief.className = "mqc-brief";
  brief.textContent = q.brief || q.subtitle || "";

  const chips = document.createElement("div");
  chips.className = "mqc-chips";
  const pushChip = (txt, isRule = false) => {
    const sp = document.createElement("span");
    sp.className = `mqc-chip${isRule ? " rule" : ""}`;
    sp.textContent = txt;
    chips.appendChild(sp);
  };
  if (Array.isArray(q.stops) && q.stops.length) {
    pushChip(`${q.stops.length} stops`);
  } else if (q.target_btg_formatted) {
    pushChip(`BTG < ${q.target_btg_formatted}`, true);
  }
  if (q.no_tickets) pushChip("No tickets", true);
  if (q.max_new_damage != null && q.kind !== "btg_lap") pushChip(`Max ${Math.round(q.max_new_damage)} dmg`, true);
  if (q.min_tier_label) pushChip(q.min_tier_label, true);
  if (q.require_license) pushChip("NurbTaxi License", true);

  const btn = document.createElement("button");
  btn.className = `mqc-btn nav-item${q.completed ? " done" : ""}`;
  if (q.completed) {
    btn.textContent = q.best_lap_sec ? `✓ Completed · ${formatLapTime(q.best_lap_sec)}` : "✓ Completed";
    btn.disabled = true;
  } else if (q.active) {
    btn.textContent = "★ Active Quest";
    btn.disabled = true;
  } else if (state.trial) {
    btn.textContent = "Test drive running";
    btn.disabled = true;
  } else if (!q.can_accept) {
    btn.textContent = q.blocked_reason || "Locked";
    btn.disabled = true;
  } else {
    btn.textContent = "Accept Quest ›";
    btn.addEventListener("click", () => acceptSpecialQuest(q.id));
  }

  card.append(top, brief, chips);
  if (contextRow) card.appendChild(contextRow);
  card.appendChild(btn);
  return card;
}

async function acceptSpecialQuest(questId) {
  if (state.questBusy) return;
  state.questBusy = true;
  try {
    const res = await apiReq("POST", "/api/quests/accept", { quest_id: questId });
    if (res.messages) state.messages = res.messages;
    state.selectedContactId = null;
    renderContracts();
    renderMessages();
    syncJobWaypoint(true);
    updateMapBottomCard();
    updateDynamicIsland();
    showNotif("Quest Accepted", res.quest?.title || "Special Quest", "★", 3000);
  } catch (err) {
    showNotif("Cannot Start Quest", err.message, "!", 3400, "warn");
  } finally {
    state.questBusy = false;
  }
}

async function markThreadRead(contactId) {
  try {
    const res = await apiReq("POST", "/api/messages/read", { contact_id: contactId });
    if (res.messages) {
      state.messages = res.messages;
      renderMessages();
    }
  } catch {}
}

function openMessageThread(contactId) {
  state.selectedContactId = contactId;
  const contact = (state.messages?.contacts || []).find((c) => c.id === contactId);
  renderMessages();
  const screen = document.getElementById("screen-messages");
  // The newest message is at the end. Only after lang_de.js has translated: German texts are longer.
  queueMicrotask(() => screen?.scrollTo({ top: screen.scrollHeight, behavior: "instant" }));
  if (contact && contact.unread_count > 0) {
    markThreadRead(contactId);
  }
  if (state.screen === "messages") renderFocus();
}

function closeMessageThread() {
  state.selectedContactId = null;
  nearbyJobs.syncWatch();
  renderMessages();
  document.getElementById("screen-messages")?.scrollTo({ top: 0, behavior: "instant" });
  if (state.screen === "messages") renderFocus();
}

function renderMessages() {
  updateMessageUnreadBadge();
  renderJobLockBanner();
  refreshNearbyJobs();
  renderQuestLive();

  const data = state.messages || {};
  const contacts = data.contacts || [];
  const aq = data.active_quest || null;
  const activeContract = state.contracts?.active || null;

  const otherBanner = document.getElementById("msg-other-banner");
  const otherMsg = document.getElementById("msg-other-msg");
  const otherBtn = document.getElementById("msg-other-btn");
  if (otherBanner && otherMsg && otherBtn) {
    const trialOnly = Boolean(state.trial && !activeContract);
    const showOther = Boolean(activeContract && !aq) || trialOnly;
    otherBanner.classList.toggle("hidden", !showOther);
    if (showOther) {
      const jt = activeContract?.job_type || "courier";
      otherMsg.textContent =
        jt === "taxi"
          ? "NurbTaxi lap currently in progress."
          : jt === "passenger"
          ? "Passenger ride currently in progress."
          : isCareerType(jt)
          ? "Special job in progress."
          : "Courier delivery currently in progress.";
      otherBtn.dataset.open = jt === "taxi" ? "taxi" : jt === "passenger" ? "rides" : isCareerType(jt) ? "gigs" : "jobs";
      otherBtn.textContent =
        jt === "taxi" ? "NurbTaxi ›" : jt === "passenger" ? "Rides ›" : isCareerType(jt) ? "Special Jobs ›" : "Courier ›";
      delete otherBtn.dataset.openTab;
      if (trialOnly) {
        otherMsg.textContent = "Test drive running";
        otherBtn.dataset.open = "garage";
        otherBtn.dataset.openTab = "dealer";
        otherBtn.textContent = "Garage ›";
      }
    }
  }

  const inboxEl = document.getElementById("msg-inbox-list");
  const threadEl = document.getElementById("msg-thread-view");
  if (!inboxEl || !threadEl) return;

  const selId = state.selectedContactId;
  const selContact = selId ? contacts.find((c) => c.id === selId) : null;
  if (!selContact) {
    inboxEl.classList.remove("hidden");
    threadEl.classList.add("hidden");
    inboxEl.innerHTML = "";
    if (!contacts.length) {
      inboxEl.innerHTML = '<div class="mini-empty">Loading contacts…</div>';
      return;
    }
    for (const c of contacts) {
      const row = document.createElement("button");
      row.className = `msg-contact-row nav-item${c.unread_count > 0 ? " unread" : ""}`;

      const av = document.createElement("div");
      av.className = "msg-avatar";
      av.style.background = c.accent || "rgba(56,189,248,0.16)";
      av.style.color = c.color || "#38bdf8";
      av.textContent = c.badge || "NPC";

      const body = document.createElement("div");
      body.className = "msg-row-body";
      const top = document.createElement("div");
      top.className = "msg-row-top";
      const nm = document.createElement("strong");
      nm.textContent = c.name;
      const meta = document.createElement("div");
      meta.className = "msg-row-meta";
      if (c.available_quests > 0) {
        const qp = document.createElement("span");
        qp.className = "msg-q-pill";
        qp.textContent = `${c.available_quests} quest${c.available_quests === 1 ? "" : "s"}`;
        meta.appendChild(qp);
      } else if (c.completed_quests > 0) {
        const dp = document.createElement("span");
        dp.className = "msg-q-pill done";
        dp.textContent = "✓";
        meta.appendChild(dp);
      }
      if (c.unread_count > 0) {
        const ud = document.createElement("span");
        ud.className = "msg-unread-dot";
        ud.textContent = String(c.unread_count);
        meta.appendChild(ud);
      }
      top.append(nm, meta);

      const role = document.createElement("div");
      role.className = "msg-row-role";
      role.textContent = c.role || "";

      const prev = document.createElement("div");
      prev.className = "msg-row-preview";
      prev.textContent = String(c.last_body || "No messages yet.").replaceAll("\n", " ");

      body.append(top, role, prev);
      row.append(av, body);
      row.addEventListener("click", () => openMessageThread(c.id));
      inboxEl.appendChild(row);
    }
    return;
  }

  inboxEl.classList.add("hidden");
  threadEl.classList.remove("hidden");
  const avEl = document.getElementById("mt-avatar");
  avEl.textContent = selContact.badge || "NPC";
  avEl.style.background = selContact.accent || "rgba(56,189,248,0.16)";
  avEl.style.color = selContact.color || "#38bdf8";
  document.getElementById("mt-name").textContent = selContact.name;
  document.getElementById("mt-role").textContent = selContact.role || "";

  const bubblesEl = document.getElementById("mt-bubbles");
  bubblesEl.innerHTML = "";
  const msgs = (data.threads && data.threads[selId]) || [];
  const quests = (data.quests || []).filter((q) => q.contact_id === selId && q.unlocked);
  const renderedQuestIds = new Set();
  renderDuelCard(bubblesEl, data.duel, selId);

  for (const m of msgs) {
    const bub = document.createElement("div");
    bub.className = `msg-bubble${m.read ? "" : " unread"}`;
    const p = document.createElement("div");
    p.textContent = m.body;
    const meta = document.createElement("div");
    meta.className = "msg-bubble-meta";
    meta.textContent = m.game_clock ? `${selContact.name.split(" ")[0]} · ${m.game_clock.slice(0, 5)}` : selContact.name;
    bub.append(p, meta);
    bubblesEl.appendChild(bub);

    if (m.quest_id) {
      const q = quests.find((item) => item.id === m.quest_id);
      if (q && !renderedQuestIds.has(q.id)) {
        renderedQuestIds.add(q.id);
        bubblesEl.appendChild(buildQuestOfferCard(q, offerContextRow("messages", q.id)));
      }
    }
  }
  for (const q of quests) {
    if (!renderedQuestIds.has(q.id)) {
      bubblesEl.appendChild(buildQuestOfferCard(q, offerContextRow("messages", q.id)));
    }
  }
}

// Messages > rival: both BTG bests per car class (state.messages.duel, app.rival.snapshot()).
function renderDuelCard(parent, duel, contactId) {
  if (!duel?.enabled || duel.contact_id !== contactId) return;
  const add = (to, tag, cls, text = "") => {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    to.appendChild(el);
    return el;
  };
  const card = add(parent, "div", "duel-card");
  add(card, "div", "section-lbl", "Duel · Nordschleife BTG");
  for (const c of duel.classes || []) {
    const row = add(card, "div", "tx-row");
    add(row, "div", "tx-badge purchase", c.tier_code);
    const body = add(row, "div", "tx-body");
    add(body, "div", "tx-title", c.tier_label);
    if (c.is_target) {
      add(body, "div", "tx-sub", `Target time ${c.rival_formatted}`);
      continue;
    }
    add(body, "div", "tx-sub", `You ${c.player_formatted} · Jonas ${c.rival_formatted}`);
    const sec = Number(c.gap_sec).toFixed(1); // in tenths like both times, 0.0 only for a tie
    if (c.leader === "tie") add(body, "div", "tx-sub", "Equal times");
    else if (c.leader === "player") add(body, "div", "tx-sub ahead", `You lead by ${sec} s`);
    else add(body, "div", "tx-sub behind", `Jonas leads by ${sec} s`);
  }
}

// Rides > Regulars: everyone who has rated you (state.contracts.regulars, app.guests.snapshot()).
function renderRegulars(feed, regulars) {
  const add = (parent, tag, cls, ...content) => {
    const el = document.createElement(tag);
    el.className = cls;
    el.append(...content);
    parent.appendChild(el);
    return el;
  };
  if (regulars && !regulars.enabled) {
    add(feed, "div", "mini-empty", "Regular guests are switched off in Settings.");
    return;
  }
  const guests = regulars?.guests || [];
  const works = regulars?.works || [];
  if (!guests.length && !works.length) {
    add(feed, "div", "mini-empty", "No regulars yet. Riders who rate you and makers you test for show up here.");
    return;
  }
  const row = (icon, name, entry, last, blocked) => {
    const el = add(feed, "div", "tx-row nav-item");
    add(el, "div", "tx-badge income", icon);
    const body = add(el, "div", "tx-body");
    add(body, "div", "tx-title", name);
    const sub = add(body, "div", "tx-sub");
    add(sub, "span", "", `Level ${entry.level} (+${entry.bonus_pct}%)`);
    sub.append(" · ");
    add(sub, "span", "", last[0]);
    for (const line of last.slice(1)) add(body, "div", "tx-sub", line);
    const n = Number(entry.block_left || 0);
    if (n > 0) add(body, "div", "tx-sub", `${blocked} for ${n} more ${n === 1 ? "job" : "jobs"}`);
  };
  if (guests.length) add(feed, "div", "section-lbl", "Guests");
  for (const g of guests) row("★", noI18n(g.name), g, [`Last ride ${Number(g.stars).toFixed(1)}★`], "Blocked");
  if (works.length) add(feed, "div", "section-lbl", "Manufacturers");
  for (const w of works) {
    const last = w.aborted ? ["Last run broken off"] : [`Last run ${w.points} points`, `Average ${w.avg_points} points`];
    row("🧪", w.name, w, last, "Paused");
  }
}

function renderRides() {
  const data = state.contracts || {};
  const active = data.active && data.active.job_type === "passenger" ? data.active : null;
  const stats = data.ride_stats || {};
  const doneCnt = Number(stats.completed || 0);
  const donePill = document.getElementById("rides-done-pill");
  if (donePill) donePill.textContent = `${doneCnt} ${doneCnt === 1 ? "ride" : "rides"}`;
  renderStreakStrips();

  const activeCard = document.getElementById("ride-active-card");
  const boardWrap = document.getElementById("ride-board-wrap");
  if (!activeCard || !boardWrap) return;

  if (active) {
    activeCard.classList.remove("hidden");
    boardWrap.classList.add("hidden");
    const isDrop = active.stage === "to_dropoff";
    const stg = document.getElementById("ra-stage");
    stg.textContent = isDrop ? "STEP 2 · DROP OFF" : "STEP 1 · PICK UP";
    stg.classList.toggle("deliver", isDrop);
    const aMult = Number(active.payout_mult || 1);
    document.getElementById("ra-pay").textContent =
      aMult > 1 ? `${formatEur(active.base_eur, 0)} (incl. ${aMult}×)` : formatEur(active.base_eur, 0);
    document.getElementById("ra-name").textContent = active.passenger_name || active.cargo || "Passenger";
    document.getElementById("ra-role").textContent = active.passenger_role || "EifelRide Guest";
    const stTag = document.getElementById("ra-style-tag");
    const styleKey = active.ride_style || "chill";
    stTag.className = `ride-style-tag ${styleKey}`;
    stTag.textContent = active.style_label || "Comfort";
    document.getElementById("ra-meter-lbl").textContent = active.meter_label || (styleKey === "thrill" ? "Thrill" : "Comfort");
    setPlaceName(document.getElementById("ra-pick-name"), active.pickup?.name, "—");
    setPlaceName(document.getElementById("ra-drop-name"), active.dropoff?.name, "—");
    document.getElementById("ra-stop-pick").classList.toggle("done", isDrop);
    document.getElementById("ra-hint").textContent = isDrop
      ? active.passenger_brief || "Stop inside the drop-off zone for 1.5 s to finish the ride."
      : "Stop inside the pickup zone for 1.5 s to board your rider.";
    if (state.screen === "rides") renderFocus();
    return;
  }

  activeCard.classList.add("hidden");
  boardWrap.classList.remove("hidden");
  updateRideRefreshButton();
  const onRegulars = state.ridesTab === "regulars";
  document.getElementById("ride-refresh-btn")?.classList.toggle("hidden", onRegulars);
  if (onRegulars) document.getElementById("ride-refresh-hint")?.classList.add("hidden");
  document.querySelectorAll(".btab[data-rides-tab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.ridesTab === state.ridesTab)
  );
  const sumEl = document.getElementById("rides-summary");
  const feed = document.getElementById("rides-feed");
  if (!feed) return;
  feed.innerHTML = "";

  if (onRegulars) {
    sumEl?.classList.add("hidden");
    renderRegulars(feed, data.regulars);
    if (state.screen === "rides") renderFocus();
    return;
  }

  if (state.ridesTab === "history") {
    const hist = data.ride_history || [];
    if (sumEl) {
      if (doneCnt > 0) {
        sumEl.textContent = `${doneCnt} ${doneCnt === 1 ? "ride" : "rides"} · ${Number(stats.total_km || 0).toFixed(1)} km · +${formatEur(stats.earned, 0)}`;
        sumEl.classList.remove("hidden");
      } else {
        sumEl.classList.add("hidden");
      }
    }
    if (!hist.length) {
      feed.innerHTML = '<div class="mini-empty">No completed passenger rides yet.</div>';
      return;
    }
    for (const h of hist) {
      const row = document.createElement("div");
      row.className = "tx-row";
      const badge = document.createElement("div");
      badge.className = "tx-badge income";
      badge.textContent = "★";
      const body = document.createElement("div");
      body.className = "tx-body";
      const title = document.createElement("div");
      title.className = "tx-title";
      title.textContent = h.cargo;
      const sub = document.createElement("div");
      sub.className = "tx-sub";
      sub.replaceChildren(noI18n(h.dropoff_name), ` · ${Number(h.distance_km).toFixed(1)} km`);
      body.append(title, sub);
      const amt = document.createElement("div");
      amt.className = "tx-amt pos";
      amt.textContent = `+${formatEur(h.total_eur, 0)}`;
      row.append(badge, body, amt);
      state.historyRow ? state.historyRow(feed, row, h) : feed.appendChild(row);
    }
    return;
  }

  sumEl?.classList.add("hidden");
  const offers = data.ride_offers || [];
  if (!offers.length) {
    feed.innerHTML = '<div class="mini-empty">No ride requests yet — tap ↻ New to refresh.</div>';
    return;
  }
  const lockReason = getRideLockReason();
  const hasOther = Boolean(state.trial || (data.active && data.active.job_type !== "passenger"));
  const allowed = !lockReason && !hasOther;
  const gCur = state.garage?.current || {};
  const pMult = Math.max(1, Number(gCur.payout_mult || 1));

  for (const o of offers) {
    const styleKey = o.ride_style || "chill";
    const btn = document.createElement("button");
    btn.className = `job-card ride-card nav-item${!allowed ? " locked" : ""}`;
    btn.disabled = Boolean(state.trial);

    const top = document.createElement("div");
    top.className = "jc-top";
    const tag = document.createElement("span");
    tag.className = `ride-style-tag ${styleKey}`;
    tag.textContent =
      styleKey === "vip" && o.target_sec
        ? `VIP · ${formatClockSec(o.target_sec)}`
        : o.style_label || "Comfort";

    const payWrap = document.createElement("div");
    payWrap.className = "jc-pay-wrap";
    if (pMult > 1) {
      const mTag = document.createElement("span");
      mTag.className = "jc-mult";
      mTag.textContent = `${pMult}×`;
      payWrap.appendChild(mTag);
    }
    const dispBase = pMult > 1 ? round10(Number(o.base_eur || 0) * pMult) : Number(o.base_eur || 0);
    const dispTip = pMult > 1 ? round10(Number(o.clean_bonus_eur || 0) * pMult) : Number(o.clean_bonus_eur || 0);
    const dispTime =
      Number(o.time_bonus_eur || 0) > 0
        ? pMult > 1
          ? round10(Number(o.time_bonus_eur) * pMult)
          : Number(o.time_bonus_eur)
        : 0;
    const pay = document.createElement("span");
    pay.className = "jc-pay";
    pay.textContent = formatEur(dispBase, 0);
    const bonusSum = dispTip + dispTime;
    const bonus = document.createElement("span");
    bonus.className = "jc-bonus";
    bonus.textContent = bonusSum > 0 ? `+${formatEur(bonusSum, 0)} tip` : "";
    payWrap.append(pay, bonus);
    top.append(tag, payWrap);

    const rider = document.createElement("div");
    rider.className = "jc-cargo";
    rider.textContent = `${o.passenger_name || "Rider"} · ${o.passenger_role || "Guest"}`;

    const quote = document.createElement("div");
    quote.className = "rc-quote";
    quote.textContent = `“${o.passenger_quote || o.passenger_brief || ""}”`;

    const stops = document.createElement("div");
    stops.className = "jc-stops";
    const s1 = document.createElement("div");
    const a1 = document.createElement("span");
    a1.className = "jc-arrow-up";
    a1.textContent = "↑";
    s1.append(a1, o.pickup?.name ? noI18n(o.pickup.name) : "Pickup");
    const s2 = document.createElement("div");
    const a2 = document.createElement("span");
    a2.className = "jc-arrow-dn";
    a2.textContent = "↓";
    s2.append(a2, o.dropoff?.name ? noI18n(o.dropoff.name) : "Drop-off");
    stops.append(s1, s2);

    const foot = document.createElement("div");
    foot.className = "jc-foot";
    const meta = document.createElement("span");
    meta.textContent = `${Number(o.distance_km || 0).toFixed(1)} km road`;
    const cta = document.createElement("span");
    cta.className = "jc-cta";
    cta.textContent = hasOther ? "Busy" : lockReason ? "Locked" : "Accept ›";
    foot.append(meta, cta);

    btn.append(top, rider, quote, stops, offerContextRow("rides", o.id), foot);
    btn.addEventListener("click", () => acceptContractOffer(o.id, "passenger"));
    feed.appendChild(btn);
  }
  if (state.screen === "rides") renderFocus();
}

async function acceptContractOffer(offerId, jobType = "courier") {
  if (state.jobBusy) return;
  if (jobType === "career") {
    // Transfer jobs use a dealer car, group seats are checked by the backend.
    const off = (state.contracts?.career_offers || []).find((x) => x.id === offerId);
    const gCur = state.garage?.current || {};
    if (off?.job_type !== "transfer" && gCur.allowed_for_jobs === false) {
      showNotif("Vehicle Locked", gCur.reason || "Switch to an owned car in Garage first.", "🔒", 3400, "warn");
      return;
    }
  } else if (jobType === "taxi") {
    const tLock = getTaxiLockReason();
    if (tLock) {
      showNotif("NurbTaxi Locked", tLock, "🔒", 3800, "warn");
      return;
    }
  } else if (jobType === "passenger") {
    const rLock = getRideLockReason();
    if (rLock) {
      showNotif("Cannot Accept Ride", rLock, "🔒", 3400, "warn");
      return;
    }
  } else {
    const gCur = state.garage?.current || {};
    if (gCur.allowed_for_jobs === false) {
      showNotif("Vehicle Locked", gCur.reason || "Switch to an owned car in Garage first.", "🔒", 3400, "warn");
      return;
    }
  }
  state.jobBusy = true;
  try {
    const res = await apiReq("POST", "/api/contracts/accept", { offer_id: offerId });
    if (res.contracts) state.contracts = res.contracts;
    renderContracts();
    syncJobWaypoint(true);
    openScreen("maps");
    recenterMap();
  } catch (err) {
    const errTitle =
      jobType === "taxi"
        ? "Cannot Accept NurbTaxi"
        : jobType === "passenger"
        ? "Cannot Accept Ride"
        : jobType === "career"
        ? "Cannot Accept Special Job"
        : "Cannot Accept Job";
    showNotif(errTitle, err.message, "!");
  } finally {
    state.jobBusy = false;
  }
}

function setWaypointFromPoi(poi) {
  setWaypoint({
    x: poi.x,
    z: poi.z,
    name: displayPoiName(poi),
    category: poi.category,
    poiId: poi.id,
    radius_m: poi.radius_m || 30,
  });
}

function clearWaypoint(notify = false) {
  state.waypoint = null;
  state.routePoints = [];
  state.routeManeuvers = [];
  state.routeInitialUturn = false;
  state.routeMode = "direct";
  state.routeRemainingM = 0;
  state.wrongWaySinceMs = 0;
  state.routeReqId += 1;
  state.gpsVoiceNextNav = null;
  state.gpsVoiceRouteKey = "";
  pMap.overviewMode = false;
  pMap.follow = true;
  if (pMap.pxPerMeter < 0.30) {
    pMap.pxPerMeter = Math.max(0.45, pMap.savedDriveZoom || 0.62);
  }
  cancelGpsVoice();
  syncFollowBtn();
  updateMapBottomCard();
  updateGpsNavBanner();
  if (notify) showNotif("Route Cleared", "Waypoint removed.", "➤", 1800);
}

function pointToSegDist(px, pz, ax, az, bx, bz) {
  const abx = bx - ax;
  const abz = bz - az;
  const len2 = abx * abx + abz * abz;
  const t = len2 > 1e-4 ? Math.max(0, Math.min(1, ((px - ax) * abx + (pz - az) * abz) / len2)) : 0;
  const qx = ax + abx * t;
  const qz = az + abz * t;
  return Math.hypot(px - qx, pz - qz);
}

function projectOntoPolyline(px, pz, pts, cumD, maxSegIdx = -1) {
  let bestIdx = 0;
  let bestT = 0;
  let bestDist = Infinity;
  const limit = maxSegIdx > 0 ? Math.min(pts.length - 1, maxSegIdx) : pts.length - 1;
  for (let i = 0; i < limit; i++) {
    const ax = pts[i][0];
    const az = pts[i][1];
    const abx = pts[i + 1][0] - ax;
    const abz = pts[i + 1][1] - az;
    const len2 = abx * abx + abz * abz;
    const t = len2 > 1e-4 ? Math.max(0, Math.min(1, ((px - ax) * abx + (pz - az) * abz) / len2)) : 0;
    const d = Math.hypot(px - (ax + abx * t), pz - (az + abz * t));
    if (d < bestDist) {
      bestDist = d;
      bestIdx = i;
      bestT = t;
    }
  }
  const segLen = Math.hypot(pts[bestIdx + 1][0] - pts[bestIdx][0], pts[bestIdx + 1][1] - pts[bestIdx][1]);
  return {
    segIdx: bestIdx,
    t: bestT,
    perpDist: bestDist,
    alongM: (cumD[bestIdx] || 0) + bestT * segLen,
  };
}

function updateNavigationProgress(car) {
  const wp = state.waypoint;
  if (!wp || !car) {
    if (state.gpsVoiceNextNav) {
      state.gpsVoiceNextNav = null;
      updateGpsNavBanner();
    }
    return;
  }
  const straight = Math.hypot(wp.x - car.x, wp.z - car.z);
  const arriveR = Math.max(28, Number(wp.radius_m) || 28);
  if (
    wp.jobStage === "to_gate" &&
    (straight <= 60 ||
      Boolean(state.nordschleife?.live?.on_track) ||
      Boolean(state.nordschleife?.live?.armed) ||
      Boolean(state.contractLive?.lap_armed))
  ) {
    const act = state.contracts?.active;
    if (act?.id) state.taxiGateClearedJobId = act.id;
    clearWaypoint(false);
    return;
  }
  if (!wp.jobKey && straight <= arriveR) {
    const destName = wp.name;
    clearWaypoint(false);
    showNotif("Arrived", destName, "★", 3400, "default", true);
    speakGps(destName ? `You have arrived at ${destName}.` : "You have arrived at your destination.", {
      urgent: true,
      clips: ["s_arrived"],
    });
    return;
  }

  const pts = state.routePoints;
  if (state.routeMode === "road" && pts.length >= 2) {
    let bestIdx = 0;
    let bestDist = Infinity;
    // Limit forward scan by road distance (<= 140 m) so tight cloverleaf loops /
    // roundabouts never snap across the loop prematurely.
    let scannedM = 0;
    let scanMax = 0;
    while (scanMax < pts.length - 1 && scanMax < 16) {
      scannedM += Math.hypot(pts[scanMax + 1][0] - pts[scanMax][0], pts[scanMax + 1][1] - pts[scanMax][1]);
      scanMax += 1;
      if (scanMax >= 4 && scannedM >= 140) break;
    }
    for (let i = 0; i < scanMax; i++) {
      const d = pointToSegDist(car.x, car.z, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]);
      if (d < bestDist) {
        bestDist = d;
        bestIdx = i;
      }
    }
    if (bestIdx > 0 && bestDist <= 38) {
      pts.splice(0, bestIdx);
    }
    const nowMs = performance.now();
    if (bestDist > 35 && nowMs - state.lastRouteFetchMs >= 1600) {
      state.wrongWaySinceMs = 0;
      fetchWaypointRoute(true);
    } else if ((car.speed_kmh || 0) >= 12 && pts.length >= 2) {
      // If driving steadily opposite to the current ribbon (e.g. continuing past a suggested U-turn),
      // trigger a heading-aware forward replan down the road ahead.
      let look = pts[pts.length - 1];
      for (let i = 1; i < pts.length; i++) {
        if (Math.hypot(pts[i][0] - car.x, pts[i][1] - car.z) >= 14) {
          look = pts[i];
          break;
        }
      }
      const ldx = look[0] - car.x;
      const ldz = look[1] - car.z;
      const lLen = Math.hypot(ldx, ldz);
      const h = car.heading || 0;
      const dot = lLen > 1 ? (-Math.sin(h) * ldx + Math.cos(h) * ldz) / lLen : 1;
      if (dot < -0.5) {
        if (!state.wrongWaySinceMs) state.wrongWaySinceMs = nowMs;
        else if (nowMs - state.wrongWaySinceMs >= 1400 && nowMs - state.lastRouteFetchMs >= 1800) {
          state.wrongWaySinceMs = 0;
          fetchWaypointRoute(true);
        }
      } else {
        state.wrongWaySinceMs = 0;
      }
    } else {
      state.wrongWaySinceMs = 0;
    }
    let rem = Math.hypot(pts[1] ? pts[1][0] - car.x : wp.x - car.x, pts[1] ? pts[1][1] - car.z : wp.z - car.z);
    for (let i = 1; i < pts.length - 1; i++) {
      rem += Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]);
    }
    state.routeRemainingM = rem;
  } else {
    state.routeRemainingM = straight;
    if (wp.trackExitDirect) {
      state.routePoints = [[car.x, car.z], [wp.x, wp.z]];
      if (straight > 1200 && !state.nordschleife?.live?.on_track) {
        wp.trackExitDirect = false;
        fetchWaypointRoute(false);
      }
    } else if (straight >= 40 && performance.now() - state.lastRouteFetchMs >= 4500) {
      fetchWaypointRoute(false);
    }
  }
  evaluateGpsVoice(car, { onRouteFetched: false, isRecalc: false });
}

function setPlacesOpen(open) {
  state.placesOpen = Boolean(open);
  document.getElementById("pm-places-sheet")?.classList.toggle("hidden", !state.placesOpen);
  document.getElementById("pm-places-btn")?.classList.toggle("active", state.placesOpen);
  if (state.placesOpen) {
    state.inspectedPoi = null;
    renderInspectCard();
    renderPlacesList();
  }
  syncMapNavMode();
  updateGpsNavBanner();
}

function renderPlacesList() {
  const el = document.getElementById("ps-list");
  if (!el) return;
  const car = state.telemetry?.connected ? state.telemetry.car : null;
  const f = state.placesFilter;
  const items = state.pois
    .filter((p) => f === "all" || p.category === f)
    .map((p) => ({ poi: p, d: car ? Math.hypot(p.x - car.x, p.z - car.z) : null }))
    .sort((a, b) => (a.d ?? 1e12) - (b.d ?? 1e12));

  el.innerHTML = "";
  if (!items.length) {
    el.innerHTML = '<div class="mini-empty">No matching POIs.</div>';
    return;
  }
  for (const { poi, d } of items) {
    const meta = PHONE_POI_META[poi.category] || PHONE_POI_META.custom;
    const btn = document.createElement("button");
    btn.className = "ps-row";

    const ic = document.createElement("i");
    ic.className = `leg-ic ${poi.category === "blitzer" ? "blz" : ""}`;
    if (poi.category !== "blitzer") ic.style.background = meta.color;
    ic.textContent = poi.category === "blitzer" && poi.speed_limit_kmh ? String(poi.speed_limit_kmh) : meta.glyph;

    const body = document.createElement("div");
    body.className = "ps-row-body";
    const name = document.createElement("div");
    name.className = "ps-row-name";
    setPlaceName(name, displayPoiName(poi));
    const sub = document.createElement("div");
    sub.className = "ps-row-sub";
    sub.textContent = poiCategoryLabel(poi);
    body.append(name, sub);

    const dist = document.createElement("span");
    dist.className = "ps-row-dist";
    dist.textContent = d == null ? "--" : formatDist(d);

    btn.append(ic, body, dist);
    btn.addEventListener("click", () => {
      setWaypointFromPoi(poi);
      recenterMap();
    });
    el.appendChild(btn);
  }
}

function routeToNearest(predicate, emptyMsg) {
  const car = state.telemetry?.connected ? state.telemetry.car : null;
  const matches = state.pois.filter(predicate);
  if (!matches.length) {
    showNotif("Not Found", emptyMsg, "!");
    return;
  }
  matches.sort((a, b) => {
    const da = car ? Math.hypot(a.x - car.x, a.z - car.z) : 0;
    const db = car ? Math.hypot(b.x - car.x, b.z - car.z) : 0;
    return da - db;
  });
  setWaypointFromPoi(matches[0]);
  recenterMap();
}

function worldToPhoneScreen(wx, wz) {
  const h = getMapViewHeading();
  const dx = wx - pMap.camX;
  const dz = wz - pMap.camZ;
  const rightM = dx * -Math.cos(h) + dz * -Math.sin(h);
  const fwdM = dx * -Math.sin(h) + dz * Math.cos(h);
  return {
    x: pMap.width / 2 + rightM * pMap.pxPerMeter,
    y: pMap.height / 2 - fwdM * pMap.pxPerMeter,
  };
}

function drawRouteChevrons(ctx, screenPts) {
  if (!screenPts || screenPts.length < 2) return;
  const spacing = 46;
  let carry = 22;
  ctx.save();
  ctx.strokeStyle = "rgba(255, 255, 255, 0.86)";
  ctx.lineWidth = 1.8;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (let i = 1; i < screenPts.length; i++) {
    const ax = screenPts[i - 1].x;
    const ay = screenPts[i - 1].y;
    const bx = screenPts[i].x;
    const by = screenPts[i].y;
    const dx = bx - ax;
    const dy = by - ay;
    const segLen = Math.hypot(dx, dy);
    if (segLen < 2) continue;
    const ang = Math.atan2(dy, dx);
    let d = carry;
    while (d < segLen - 8) {
      const t = d / segLen;
      const cx = ax + dx * t;
      const cy = ay + dy * t;
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(ang);
      ctx.beginPath();
      ctx.moveTo(-2.5, -2.6);
      ctx.lineTo(1.7, 0);
      ctx.lineTo(-2.5, 2.6);
      ctx.stroke();
      ctx.restore();
      d += spacing;
    }
    carry = Math.max(6, d - segLen);
  }
  ctx.restore();
}

function drawPhoneMap() {
  requestAnimationFrame(drawPhoneMap);
  if (state.screen !== "maps") return;
  const w = pMap.width;
  const hPx = pMap.height;
  if (w < 20 || hPx < 20) return;

  const nowMs = performance.now();
  const dtSec = pMap.lastFrameMs > 0 ? Math.min(0.1, Math.max(0.001, (nowMs - pMap.lastFrameMs) / 1000)) : 0.016;
  pMap.lastFrameMs = nowMs;

  const car = state.telemetry?.connected ? state.telemetry.car : null;
  const hasLivePos = Boolean(car && (Math.abs(car.x) > 0.01 || Math.abs(car.z) > 0.01));
  if (hasLivePos) {
    // Smart auto-recenter while driving if the user panned briefly and stopped touching the map
    if (
      !pMap.follow &&
      !pMap.overviewMode &&
      !pMap.dragging &&
      !state.inspectedPoi &&
      !state.placesOpen &&
      Number(car.speed_kmh || 0) >= 8 &&
      pMap.manualPanMs > 0 &&
      nowMs - pMap.manualPanMs >= MAP_AUTO_RECENTER_MS
    ) {
      recenterMap();
    }

    const targetH = car.heading || 0;
    if (!pMap.hasCar) {
      pMap.camHeading = targetH;
      const tgt = getFollowCameraTarget(car, getMapViewHeading());
      pMap.camX = tgt.x;
      pMap.camZ = tgt.z;
      pMap.hasCar = true;
    } else if (pMap.follow) {
      if (pMap.headingUp) {
        const diff = Math.atan2(Math.sin(targetH - pMap.camHeading), Math.cos(targetH - pMap.camHeading));
        if (Math.abs(diff) < 0.0005) {
          pMap.camHeading = targetH;
        } else {
          pMap.camHeading = Math.atan2(
            Math.sin(pMap.camHeading + diff * (1 - Math.exp(-10 * dtSec))),
            Math.cos(pMap.camHeading + diff * (1 - Math.exp(-10 * dtSec)))
          );
        }
      }
      const tgt = getFollowCameraTarget(car, getMapViewHeading());
      pMap.camX = tgt.x;
      pMap.camZ = tgt.z;
    }
  }

  const hdg = car ? car.heading || 0 : Math.PI;
  const viewHeading = getMapViewHeading();
  const rotRad = ((mapLayer.config.rot_deg || 0) * Math.PI) / 180;
  const northAngle = (Math.PI - viewHeading) - rotRad;
  const compassSvg = document.getElementById("pm-rr-compass-svg");
  if (compassSvg && isNavModeActive()) {
    const deg = (northAngle * 180) / Math.PI;
    compassSvg.style.transform = `rotate(${deg.toFixed(1)}deg)`;
  }
  const styleKey = mapLayer.config.style || "evo";

  mapCtx.clearRect(0, 0, w, hPx);
  let drewVec = false;
  if (styleKey === "evo" && vectorMap.ready) {
    drewVec = vectorMap.draw(mapCtx, w, hPx, mapLayer, pMap.camX, pMap.camZ, pMap.pxPerMeter, northAngle);
  }
  if (!drewVec) {
    mapLayer.draw(mapCtx, w, hPx, pMap.camX, pMap.camZ, pMap.pxPerMeter, pMap.headingUp, viewHeading, {
      zoomBias: 0.25,
    });
  }

  // Active GPS Waypoint Route Ribbon + Directional Chevrons
  if (state.waypoint) {
    const wp = state.waypoint;
    const pts = state.routePoints;
    mapCtx.save();
    mapCtx.lineCap = "round";
    mapCtx.lineJoin = "round";
    if (state.routeMode === "road" && pts.length >= 2) {
      const routePts = [];
      const first = car ? worldToPhoneScreen(car.x, car.z) : worldToPhoneScreen(pts[0][0], pts[0][1]);
      routePts.push(first);
      const startIdx = car && pts.length > 2 ? 1 : 0;
      for (let i = startIdx; i < pts.length; i++) {
        routePts.push(worldToPhoneScreen(pts[i][0], pts[i][1]));
      }
      mapCtx.beginPath();
      mapCtx.moveTo(routePts[0].x, routePts[0].y);
      for (let i = 1; i < routePts.length; i++) {
        mapCtx.lineTo(routePts[i].x, routePts[i].y);
      }
      mapCtx.strokeStyle = "rgba(15, 10, 34, 0.92)";
      mapCtx.lineWidth = 10.5;
      mapCtx.stroke();
      mapCtx.strokeStyle = "#6d4aff";
      mapCtx.lineWidth = 6.6;
      mapCtx.stroke();
      mapCtx.strokeStyle = "rgba(216, 180, 254, 0.52)";
      mapCtx.lineWidth = 2.0;
      mapCtx.stroke();
      if (!pMap.overviewMode) drawRouteChevrons(mapCtx, routePts);
    } else if (car) {
      const a = worldToPhoneScreen(car.x, car.z);
      const b = worldToPhoneScreen(wp.x, wp.z);
      mapCtx.setLineDash([7, 6]);
      mapCtx.beginPath();
      mapCtx.moveTo(a.x, a.y);
      mapCtx.lineTo(b.x, b.y);
      mapCtx.strokeStyle = "rgba(18, 8, 28, 0.72)";
      mapCtx.lineWidth = 5.5;
      mapCtx.stroke();
      mapCtx.strokeStyle = "#e879f9";
      mapCtx.lineWidth = 3;
      mapCtx.stroke();
    }
    mapCtx.restore();
  }

  // Nordschleife circuit overlay + next sector gate ONLY during an active NurbTaxi, Exam, or BTG Quest
  const showNordLoop = isActiveTrackMission().any;
  const nordPoly = state.nordschleife?.polyline || [];
  if (showNordLoop && nordPoly.length >= 2) {
    mapCtx.save();
    mapCtx.lineJoin = "round";
    mapCtx.lineCap = "round";
    mapCtx.beginPath();
    for (let i = 0; i < nordPoly.length; i++) {
      const sp = worldToPhoneScreen(nordPoly[i][0], nordPoly[i][1]);
      if (i === 0) mapCtx.moveTo(sp.x, sp.y);
      else mapCtx.lineTo(sp.x, sp.y);
    }
    mapCtx.strokeStyle = "rgba(32, 6, 8, 0.72)";
    mapCtx.lineWidth = 7.2;
    mapCtx.stroke();
    mapCtx.strokeStyle = "#ef4444";
    mapCtx.lineWidth = 3.8;
    mapCtx.stroke();
    mapCtx.strokeStyle = "#fde68a";
    mapCtx.lineWidth = 1.4;
    mapCtx.stroke();
    const gx = state.contractLive?.stage === "on_lap" ? state.contractLive.next_gate_x : state.nordschleife?.live?.next_gate_x;
    const gz = state.contractLive?.stage === "on_lap" ? state.contractLive.next_gate_z : state.nordschleife?.live?.next_gate_z;
    if (Number.isFinite(gx) && Number.isFinite(gz)) {
      const gp = worldToPhoneScreen(gx, gz);
      mapCtx.beginPath();
      mapCtx.arc(gp.x, gp.y, 11, 0, Math.PI * 2);
      mapCtx.fillStyle = "rgba(239, 68, 68, 0.28)";
      mapCtx.fill();
      mapCtx.lineWidth = 2.4;
      mapCtx.strokeStyle = "#fde047";
      mapCtx.stroke();
    }
    mapCtx.restore();
  }

  // Always-upright German yellow Ortsschild town & village labels
  vectorMap.drawVillageLabels(mapCtx, w, hPx, mapLayer, pMap.camX, pMap.camZ, pMap.pxPerMeter, northAngle, false);

  const carPt = car && pMap.hasCar ? worldToPhoneScreen(car.x, car.z) : null;
  const labelBoxes = [];
  if (carPt) {
    labelBoxes.push({ x: carPt.x - 32, y: carPt.y - 28, w: 64, h: 56 });
  }
  const labelCandidates = [];
  const mapTextScale = Math.max(0.85, Math.min(1.45, Number(state.overlayCfg.text_scale ?? 1.0) || 1.0));
  const blitzerScale = Math.min(1.24, mapTextScale);

  // Pinned & Preset POIs with crisp upright icons
  for (const poi of state.pois) {
    const meta = PHONE_POI_META[poi.category] || PHONE_POI_META.custom;
    const isWp = state.waypoint && state.waypoint.poiId === poi.id;
    const isSel = state.inspectedPoi && state.inspectedPoi.id === poi.id;
    const sp = worldToPhoneScreen(poi.x, poi.z);
    if (sp.x < -30 || sp.x > w + 30 || sp.y < -30 || sp.y > hPx + 30) continue;

    const effRadius = isWp
      ? Math.max(Number(poi.radius_m || 35), Number(state.waypoint?.radius_m || 0))
      : Number(poi.radius_m || 35);
    const rPx = effRadius * pMap.pxPerMeter;
    if ((isWp || isSel) && rPx >= 4) {
      const inZone = isWp && Boolean(state.waypoint?.jobKey && state.contractLive?.in_zone);
      const zoneColor = inZone ? "#22c55e" : isWp && state.waypoint?.jobKey ? "#d946ef" : meta.color;
      mapCtx.beginPath();
      mapCtx.arc(sp.x, sp.y, rPx, 0, Math.PI * 2);
      mapCtx.fillStyle = `${zoneColor}${inZone ? "33" : "24"}`;
      mapCtx.fill();
      mapCtx.strokeStyle = `${zoneColor}${inZone ? "ee" : "c8"}`;
      mapCtx.lineWidth = isWp ? 2.0 : 1.2;
      mapCtx.stroke();
    }

    if (poi.category === "blitzer") {
      mapCtx.beginPath();
      mapCtx.arc(sp.x, sp.y - 10, (isSel || isWp ? 11.2 : 9.4) * blitzerScale, 0, Math.PI * 2);
      mapCtx.fillStyle = "#f8fafc";
      mapCtx.fill();
      mapCtx.lineWidth = 2.7;
      mapCtx.strokeStyle = "#dc2626";
      mapCtx.stroke();
      mapCtx.fillStyle = "#0f172a";
      mapCtx.font = `900 ${(7.8 * blitzerScale).toFixed(1)}px Segoe UI, sans-serif`;
      mapCtx.textAlign = "center";
      mapCtx.textBaseline = "middle";
      mapCtx.fillText(poi.speed_limit_kmh ? String(poi.speed_limit_kmh) : "!", sp.x, sp.y - 9.8);
    } else {
      const sz = isSel || isWp ? 22 : 19;
      const half = sz / 2;
      const topY = sp.y - sz - 5;
      mapCtx.save();
      mapCtx.shadowColor = "rgba(0, 0, 0, 0.48)";
      mapCtx.shadowBlur = 4;
      mapCtx.shadowOffsetY = 1.5;
      mapCtx.beginPath();
      mapCtx.moveTo(sp.x, sp.y - 0.5);
      mapCtx.lineTo(sp.x - 4.2, topY + sz - 1);
      mapCtx.lineTo(sp.x + 4.2, topY + sz - 1);
      mapCtx.closePath();
      mapCtx.fillStyle = isWp ? "#f0abfc" : isSel ? "#ffffff" : meta.color;
      mapCtx.fill();
      mapCtx.beginPath();
      mapCtx.roundRect(sp.x - half, topY, sz, sz, 5.5);
      mapCtx.fillStyle = meta.color;
      mapCtx.fill();
      mapCtx.lineWidth = isWp || isSel ? 2.1 : 1.4;
      mapCtx.strokeStyle = isWp ? "#f0abfc" : isSel ? "#ffffff" : "#0b1018";
      mapCtx.stroke();
      mapCtx.restore();
      drawPoiVectorGlyph(mapCtx, poi.category, sp.x, topY + half, meta.color);
    }

    if (isWp || isSel || (pMap.pxPerMeter >= 0.36 && (poi.category === "fuel" || poi.category === "garage"))) {
      const prio = isWp ? 3 : isSel ? 2 : poi.category === "fuel" ? 1 : 0;
      const shortTxt = poi.name.length > 20 ? `${poi.name.slice(0, 19)}…` : poi.name;
      labelCandidates.push({
        x: sp.x,
        y: sp.y + 8,
        text: shortTxt,
        prio,
        accent: isWp ? "#f0abfc" : poi.category === "garage" ? "#60a5fa" : "#86efac",
      });
    }
  }

  drawJobMarks(mapCtx, worldToPhoneScreen, w, hPx);

  if (labelCandidates.length) {
    const lblScale = Math.max(0.85, Math.min(1.28, mapTextScale));
    labelCandidates.sort((a, b) => b.prio - a.prio);
    mapCtx.font = `700 ${(8.8 * lblScale).toFixed(1)}px Segoe UI, sans-serif`;
    mapCtx.textAlign = "center";
    mapCtx.textBaseline = "middle";
    for (const lc of labelCandidates) {
      const tw = mapCtx.measureText(lc.text).width + Math.round(8 * lblScale);
      const th = Math.round(14 * lblScale);
      const bx = lc.x - tw / 2;
      const by = lc.y - th / 2;
      if (bx < 4 || bx + tw > w - 46 || by < 72 || by + th > hPx - 68) continue;
      if (labelBoxes.some((b) => bx < b.x + b.w + 3 && bx + tw + 3 > b.x && by < b.y + b.h + 2 && by + th + 2 > b.y)) continue;
      labelBoxes.push({ x: bx, y: by, w: tw, h: th });
      mapCtx.beginPath();
      mapCtx.roundRect(bx, by, tw, th, 4);
      mapCtx.fillStyle = "rgba(8, 12, 20, 0.86)";
      mapCtx.fill();
      mapCtx.strokeStyle = lc.accent;
      mapCtx.lineWidth = 0.9;
      mapCtx.stroke();
      mapCtx.fillStyle = "#f8fafc";
      mapCtx.fillText(lc.text, lc.x, lc.y + 0.4);
    }
  }

  // Active Waypoint Marker
  if (state.waypoint) {
    const wsp = worldToPhoneScreen(state.waypoint.x, state.waypoint.z);
    const pulse = 0.5 + 0.5 * Math.sin(nowMs / 240);
    const onScreen = wsp.x >= 16 && wsp.x <= w - 16 && wsp.y >= 74 && wsp.y <= hPx - 62;
    mapCtx.save();
    if (onScreen) {
      if (state.waypoint.jobKey && !state.waypoint.poiId && state.waypoint.radius_m) {
        const wrPx = Number(state.waypoint.radius_m) * pMap.pxPerMeter;
        if (wrPx >= 4) {
          mapCtx.beginPath();
          mapCtx.arc(wsp.x, wsp.y, wrPx, 0, Math.PI * 2);
          mapCtx.fillStyle = "rgba(217, 70, 239, 0.16)";
          mapCtx.fill();
          mapCtx.strokeStyle = "rgba(232, 121, 249, 0.8)";
          mapCtx.lineWidth = 2.0;
          mapCtx.stroke();
        }
      }
      mapCtx.beginPath();
      mapCtx.arc(wsp.x, wsp.y, 11 + pulse * 8, 0, Math.PI * 2);
      mapCtx.strokeStyle = `rgba(232, 121, 249, ${0.85 - pulse * 0.55})`;
      mapCtx.lineWidth = 2.2;
      mapCtx.stroke();
      if (!state.waypoint.poiId) {
        mapCtx.beginPath();
        mapCtx.moveTo(wsp.x, wsp.y);
        mapCtx.lineTo(wsp.x - 8, wsp.y - 16);
        mapCtx.arc(wsp.x, wsp.y - 17, 8, Math.PI * 0.85, Math.PI * 0.15, false);
        mapCtx.closePath();
        mapCtx.fillStyle = "#d946ef";
        mapCtx.fill();
        mapCtx.lineWidth = 1.8;
        mapCtx.strokeStyle = "#ffffff";
        mapCtx.stroke();
        mapCtx.beginPath();
        mapCtx.arc(wsp.x, wsp.y - 17, 2.8, 0, Math.PI * 2);
        mapCtx.fillStyle = "#ffffff";
        mapCtx.fill();
      }
    } else if (state.routeMode !== "road") {
      const cx = w / 2;
      const topLim = 84;
      const botLim = hPx - 72;
      const cy = (topLim + botLim) / 2;
      const dx = wsp.x - cx;
      const dy = wsp.y - cy;
      const halfW = w / 2 - 26;
      const halfH = (botLim - topLim) / 2;
      const scale = Math.min(
        Math.abs(dx) > 1e-3 ? halfW / Math.abs(dx) : 1e9,
        Math.abs(dy) > 1e-3 ? halfH / Math.abs(dy) : 1e9
      );
      const ex = cx + dx * scale;
      const ey = cy + dy * scale;
      const lbl = formatDist(state.routeRemainingM || 0);
      mapCtx.font = "800 8.5px Cascadia Code, Consolas, monospace";
      const pw = mapCtx.measureText(lbl).width + 10;
      const ph = 15;
      mapCtx.beginPath();
      mapCtx.roundRect(ex - pw / 2, ey - ph / 2, pw, ph, 7.5);
      mapCtx.fillStyle = "rgba(134, 25, 143, 0.94)";
      mapCtx.fill();
      mapCtx.strokeStyle = "#f5d0fe";
      mapCtx.lineWidth = 1.2;
      mapCtx.stroke();
      mapCtx.fillStyle = "#ffffff";
      mapCtx.textAlign = "center";
      mapCtx.textBaseline = "middle";
      mapCtx.fillText(lbl, ex, ey + 0.4);
    }
    mapCtx.restore();
  }

  // Player Marker: crisp top-down GT coupe avatar in Drive View, ACE split chevron in Route Overview
  if (carPt) {
    const angle = hdg - viewHeading;
    if (!pMap.overviewMode) {
      drawNavCarAvatar(mapCtx, carPt.x, carPt.y, angle, 0.88);
    } else {
      mapCtx.save();
      mapCtx.translate(carPt.x, carPt.y);
      mapCtx.rotate(angle);
      mapCtx.beginPath();
      mapCtx.moveTo(0, -13);
      mapCtx.lineTo(9, 9);
      mapCtx.lineTo(0, 4.5);
      mapCtx.lineTo(-9, 9);
      mapCtx.closePath();
      mapCtx.fillStyle = "#e11d2a";
      mapCtx.fill();
      mapCtx.lineWidth = 2;
      mapCtx.strokeStyle = "#ffffff";
      mapCtx.stroke();
      mapCtx.restore();
    }
  }
  tickGForceMeter();
}

requestAnimationFrame(drawPhoneMap);

// --- Screen Switching & D-Pad Focus Management ---
function getNavItems() {
  const sec = document.getElementById(`screen-${state.screen}`);
  if (!sec) return [];
  return Array.from(sec.querySelectorAll(".nav-item")).filter(
    (el) => !el.closest(".hidden")
  );
}

function renderFocus() {
  document.querySelectorAll(".nav-focus").forEach((el) => el.classList.remove("nav-focus"));
}

function onScreenEnter(name) {
  if (name !== "garage" && state.selectedCarId) closeCarDetail();
  if (name !== "bank" && state.selectedBankItem) closeBankDetail();
  if (name !== "settings") {
    if (state.keybindTarget) closeKeybindModal();
    if (state.careerResetStep > 0) closeCareerResetModal();
    closeLanQrSheet();
  }
  if (name === "maps") {
    if (!pMap.follow || pMap.overviewMode) {
      recenterMap();
    }
    updateMapBottomCard();
    syncMapNavMode();
    resizePhoneMap();
    requestAnimationFrame(resizePhoneMap);
  } else if (name === "jobs" && !state.contracts?.active && !(state.contracts?.offers || []).length) {
    apiReq("GET", "/api/contracts")
      .then((res) => {
        if (res.contracts) state.contracts = res.contracts;
        if (res.contract_live !== undefined) state.contractLive = res.contract_live;
        renderContracts();
      })
      .catch(() => {});
  } else if (name === "gigs") {
    renderGigs();
    if (!state.contracts?.active && !(state.contracts?.career_offers || []).length) {
      apiReq("GET", "/api/contracts")
        .then((res) => {
          if (res.contracts) state.contracts = res.contracts;
          if (res.contract_live !== undefined) state.contractLive = res.contract_live;
          renderContracts();
        })
        .catch(() => {});
    }
  } else if (name === "rides") {
    renderRides();
    if (!state.contracts?.active && !(state.contracts?.ride_offers || []).length) {
      apiReq("GET", "/api/contracts")
        .then((res) => {
          if (res.contracts) state.contracts = res.contracts;
          if (res.contract_live !== undefined) state.contractLive = res.contract_live;
          renderContracts();
        })
        .catch(() => {});
    }
  } else if (name === "taxi") {
    renderTaxi();
    if (!(state.nordschleife?.polyline || []).length) {
      apiReq("GET", "/api/taxi/status")
        .then((res) => {
          if (res.nordschleife) mergeNordschleifeSnapshot(res.nordschleife);
          renderTaxi();
        })
        .catch(() => {});
    }
  } else if (name === "garage") {
    closeCarDetail();
    renderGarage();
    if (!(state.garage?.catalog || []).length) {
      apiReq("GET", "/api/garage")
        .then((res) => {
          if (res.garage) mergeGarageSnapshot(res.garage);
          if (res.trial !== undefined) applyTrial(res.trial);
          renderGarage();
        })
        .catch(() => {});
    }
    if (!(state.rentals?.fleet || []).length && !state.rentals?.active) {
      apiReq("GET", "/api/rentals")
        .then((res) => {
          if (res.rentals) mergeRentalsSnapshot(res.rentals);
          renderGarage();
        })
        .catch(() => {});
    }
  } else if (name === "messages") {
    closeMessageThread();
    renderMessages();
    if (!(state.messages?.contacts || []).length) {
      apiReq("GET", "/api/messages")
        .then((res) => {
          if (res.messages) state.messages = res.messages;
          renderMessages();
        })
        .catch(() => {});
    }
  } else if (name === "carplay") {
    renderCarPlay();
    if (!(state.carplay.presets || []).length) {
      apiReq("GET", "/api/carplay")
        .then((res) => {
          applyCarPlaySnapshot(res);
          renderCarPlay();
        })
        .catch(() => {});
    }
    if (state.carplay.tab === "nearby" && !state.carplay.nearbyLoaded && !state.carplay.nearbyLoading) {
      syncCarPlayNearby();
    }
  } else if (name === "profile") {
    renderDriverProfile();
  } else if (name === "vehicle") {
    renderVehicleRecord();
    renderDriverProfile();
  } else if (name === "bank") {
    closeBankDetail();
  } else if (name === "settings") {
    closeCareerResetModal();
    closeKeybindModal();
  }
  nearbyJobs.onScreenEnter(name);
  renderFocus();
}

const screenNav = createScreenNavigator({ state, onScreenEnter });

function openScreen(name, opts) {
  screenNav.openScreen(name, opts);
}

function goBackScreen() {
  screenNav.goBack();
}

function handlePhoneNav(action) {
  if (getActiveServiceOffer()) {
    if (action === "left" || action === "right" || action === "up" || action === "down") {
      state.serviceOfferFocus = state.serviceOfferFocus === 0 ? 1 : 0;
      renderFocus();
    } else if (action === "select") {
      respondServiceOffer(state.serviceOfferFocus === 1);
    } else if (action === "back") {
      respondServiceOffer(false);
    }
    return;
  }
  if (action === "home") {
    openScreen("home");
    return;
  }
  if (action === "back") {
    if (state.screen === "settings" && state.keybindTarget) {
      closeKeybindModal();
      return;
    }
    if (state.screen === "settings" && !document.getElementById("lan-qr-sheet")?.classList.contains("hidden")) {
      closeLanQrSheet();
      return;
    }
    if (state.screen === "settings" && state.careerResetStep > 0) {
      closeCareerResetModal();
      return;
    }
    if (state.screen === "bank" && state.selectedBankItem) {
      closeBankDetail();
      return;
    }
    if (state.screen === "maps" && state.placesOpen) {
      setPlacesOpen(false);
      return;
    }
    if (state.screen === "garage" && state.selectedCarId) {
      closeCarDetail();
      return;
    }
    if (state.screen === "messages" && state.selectedContactId) {
      closeMessageThread();
      return;
    }
    goBackScreen();
    return;
  }
  if (state.screen === "maps") {
    if (action === "up") pMap.pxPerMeter = Math.min(4.5, pMap.pxPerMeter * 1.32);
    else if (action === "down") pMap.pxPerMeter = Math.max(0.08, pMap.pxPerMeter / 1.32);
    else if (action === "left") toggleMapOrientation();
    else if (action === "right") recenterMap();
    else if (action === "select") setPlacesOpen(!state.placesOpen);
    return;
  }

  const items = getNavItems();
  if (!items.length) return;
  const cols = state.screen === "home" ? 3 : 1;
  if (action === "right") state.focusIndex += 1;
  else if (action === "left") state.focusIndex -= 1;
  else if (action === "down") state.focusIndex += cols;
  else if (action === "up") state.focusIndex -= cols;
  else if (action === "select") {
    const el = items[((state.focusIndex % items.length) + items.length) % items.length];
    el?.click();
    return;
  }
  renderFocus();
}

function toggleMapOrientation() {
  if (pMap.overviewMode || !pMap.follow) {
    // Tapping Compass while unfollowed or in Overview immediately snaps back to 3D Car-Up following
    pMap.headingUp = true;
    document.getElementById("pm-orient").textContent = "Car ↑";
    recenterMap();
    return;
  }
  pMap.headingUp = !pMap.headingUp;
  document.getElementById("pm-orient").textContent = pMap.headingUp ? "Car ↑" : "North ↑";
  if (pMap.follow && state.telemetry?.car) {
    pMap.camHeading = state.telemetry.car.heading || 0;
  }
  syncFollowBtn();
}

function toggleRouteOverview() {
  if (!state.waypoint) return;
  if (pMap.overviewMode) {
    pMap.overviewMode = false;
    pMap.headingUp = true;
    pMap.pxPerMeter = Math.max(0.42, pMap.savedDriveZoom || 0.62);
    recenterMap();
    return;
  }
  if (pMap.pxPerMeter >= 0.25) pMap.savedDriveZoom = pMap.pxPerMeter;
  pMap.overviewMode = true;
  pMap.follow = false;
  cancelMapDrag();

  const car = state.telemetry?.connected ? state.telemetry.car : null;
  const allPts = [];
  if (car && (Math.abs(car.x) > 0.01 || Math.abs(car.z) > 0.01)) allPts.push([car.x, car.z]);
  for (const pt of state.routePoints) allPts.push(pt);
  allPts.push([state.waypoint.x, state.waypoint.z]);

  let minX = Infinity;
  let maxX = -Infinity;
  let minZ = Infinity;
  let maxZ = -Infinity;
  for (const pt of allPts) {
    if (pt[0] < minX) minX = pt[0];
    if (pt[0] > maxX) maxX = pt[0];
    if (pt[1] < minZ) minZ = pt[1];
    if (pt[1] > maxZ) maxZ = pt[1];
  }
  const spanX = Math.max(180, maxX - minX);
  const spanZ = Math.max(180, maxZ - minZ);
  const stageW = (mapStage || mapCanvas).offsetWidth || pMap.width;
  const stageH = (mapStage || mapCanvas).offsetHeight || pMap.height;
  const availW = Math.max(120, stageW - 72);
  const availH = Math.max(140, stageH - 190);
  pMap.camX = (minX + maxX) / 2;
  pMap.camZ = (minZ + maxZ) / 2;
  pMap.pxPerMeter = Math.max(0.08, Math.min(1.4, Math.min(availW / spanX, availH / spanZ)));
  syncFollowBtn();
}

function recenterMap() {
  cancelMapDrag();
  pMap.manualPanMs = 0;
  if (pMap.overviewMode) {
    pMap.overviewMode = false;
    pMap.headingUp = true;
    pMap.pxPerMeter = Math.max(0.45, pMap.savedDriveZoom || 0.62);
  }
  pMap.follow = true;
  if (!Number.isFinite(pMap.pxPerMeter) || pMap.pxPerMeter < 0.15) pMap.pxPerMeter = 0.62;
  const car = state.telemetry?.car;
  if (car && (Math.abs(car.x) > 0.01 || Math.abs(car.z) > 0.01)) {
    pMap.camHeading = car.heading || 0;
    const tgt = getFollowCameraTarget(car, getMapViewHeading());
    pMap.camX = tgt.x;
    pMap.camZ = tgt.z;
    pMap.hasCar = true;
  }
  syncFollowBtn();
}

function updateModeStrip() {
  const el = document.getElementById("mode-strip");
  const hk = state.hotkeys;
  if (state.mouseActive) {
    el.textContent = `MOUSE ACTIVE · ${hk.mouse} DRIVE · ${hk.phone} HIDE`;
    el.classList.add("mouse-active");
  } else {
    el.textContent = `DRIVE MODE · ${hk.mouse} MOUSE · ${hk.phone} HIDE`;
    el.classList.remove("mouse-active");
  }
  document.getElementById("set-hk-phone").textContent = hk.phone;
  document.getElementById("hotkey-help").innerHTML = `
    <div><strong>${hk.phone}</strong> Show / hide phone</div>
    <div><strong>${hk.mouse}</strong> Toggle Mouse vs Driving mode</div>
    <div><strong>Drag Top Bar</strong> Move phone anywhere on screen</div>`;
  renderFocus();
}

function setActiveMapStyle(styleKey, persist = true) {
  state.mapStyle = styleKey;
  mapLayer.setConfig({ ...mapLayer.getConfig(), style: styleKey });
  updateSettingsUI();
  if (persist) {
    apiReq("POST", "/api/config/map", { style: styleKey }).catch(() => {});
  }
}

function applyTextScale(rawScale) {
  const ts = Math.max(0.85, Math.min(1.45, Number(rawScale ?? 1.0) || 1.0));
  const chromeTs = Math.max(0.85, Math.min(1.2, ts));
  document.documentElement.style.setProperty("--text-scale", String(ts));
  document.documentElement.style.setProperty("--chrome-text-scale", String(chromeTs));
}

function updateSettingsUI() {
  const c = state.overlayCfg;
  const hk = state.hotkeys;
  document.getElementById("set-display").textContent = c.detected_mode || "Browser Mode";
  document.getElementById("set-anchor-val").textContent = anchorLabel(c.anchor_mode || "auto");
  const scaleNum = Number(c.scale || 1);
  document.getElementById("set-scale-val").textContent = `${scaleNum.toFixed(2).replace(/\.00$/, ".0")}×`;
  const scaleSl = document.getElementById("set-scale-slider");
  if (scaleSl && document.activeElement !== scaleSl) scaleSl.value = String(Math.round(scaleNum * 100));
  const textScaleNum = Math.max(0.85, Math.min(1.45, Number(c.text_scale ?? 1.0) || 1.0));
  applyTextScale(textScaleNum);
  const textPct = Math.round(textScaleNum * 100);
  const textValEl = document.getElementById("set-text-scale-val");
  if (textValEl) textValEl.textContent = `${textPct}%`;
  const textSl = document.getElementById("set-text-scale-slider");
  if (textSl && document.activeElement !== textSl) textSl.value = String(textPct);
  const opPct = Math.round(Number(c.opacity ?? 0.98) * 100);
  document.getElementById("set-opacity-val").textContent = `${opPct}%`;
  const opSl = document.getElementById("set-opacity-slider");
  if (opSl && document.activeElement !== opSl) opSl.value = String(opPct);
  document.getElementById("set-phone-key-val").textContent = `${hk.phone || c.phone_key || "F10"} ›`;
  document.getElementById("set-mouse-key-val").textContent = `${hk.mouse || c.mouse_key || "ALT+M"} ›`;
  document.getElementById("set-automouse-val").textContent = c.auto_mouse_on_open !== false ? "ON" : "OFF";
  const effAlertStyle = c.sound_alerts === false ? "off" : c.alert_sound || "radar";
  const soundLbl = ALERT_SOUND_LABELS[effAlertStyle] || ALERT_SOUND_LABELS.radar;
  const alertEl = document.getElementById("set-alert-sound-val");
  if (alertEl) alertEl.textContent = soundLbl;
  const alertVolPct = Math.round(Number(c.alert_volume ?? 0.75) * 100);
  const alertVolVal = document.getElementById("set-alert-vol-val");
  if (alertVolVal) alertVolVal.textContent = `${alertVolPct}%`;
  const alertVolSl = document.getElementById("set-alert-vol-slider");
  if (alertVolSl && document.activeElement !== alertVolSl) alertVolSl.value = String(alertVolPct);
  const gpsOn = c.gps_voice !== false;
  const gpsValEl = document.getElementById("set-gps-voice-val");
  if (gpsValEl) gpsValEl.textContent = gpsOn ? "ON" : "OFF";
  const gpsStyleEl = document.getElementById("set-gps-voice-style-val");
  if (gpsStyleEl) gpsStyleEl.textContent = getGpsVoiceStyleLabel();
  const gpsVolPct = Math.round(Number(c.gps_voice_volume ?? 0.85) * 100);
  const gpsVolVal = document.getElementById("set-gps-voice-vol-val");
  if (gpsVolVal) gpsVolVal.textContent = `${gpsVolPct}%`;
  const gpsVolSl = document.getElementById("set-gps-voice-vol-slider");
  if (gpsVolSl && document.activeElement !== gpsVolSl) gpsVolSl.value = String(gpsVolPct);
  const lanValEl = document.getElementById("set-lan-val");
  if (lanValEl) lanValEl.textContent = c.lan_enabled ? "ON ›" : "OFF ›";
  updateGpsVoiceBtn();
  syncMapNavMode();
  document.querySelectorAll("#pm-style-bar .ms-pill").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mapStyle === state.mapStyle);
  });
  const attribEl = document.getElementById("pm-attrib");
  if (attribEl) {
    const stInfo = MAP_STYLES[state.mapStyle] || MAP_STYLES.evo;
    attribEl.textContent = stInfo.attribution || "© OpenStreetMap";
  }
  updateModeStrip();
  renderOnboardingCard();
  if (state.keybindTarget) renderKeybindModal();
}

function renderStreakStrips() {
  const st = Number(state.contracts?.clean_streak || 0);
  const maxSt = Number(state.contracts?.clean_streak_max || 5);
  const pct = Number(state.contracts?.clean_streak_bonus_pct || st * 5);
  for (const id of ["jobs-streak-bar", "rides-streak-bar"]) {
    const el = document.getElementById(id);
    if (!el) continue;
    if (st <= 0) {
      el.classList.add("hidden");
      continue;
    }
    el.classList.remove("hidden");
    el.textContent = `🔥 Clean Streak ${st}/${maxSt} · +${pct}% base pay on next clean finish`;
  }
}

function computeDriverStats() {
  const w = state.economy?.wallet || {};
  const cJobs = Number(state.contracts?.stats?.completed || 0);
  const cRides = Number(state.contracts?.ride_stats?.completed || 0);
  const cTaxi = Number(state.contracts?.taxi_stats?.completed || 0);
  const cGigs = Number(state.contracts?.career_stats?.completed || 0);
  const cQuests = Number(state.messages?.quests_completed || 0);
  const totalQuests = Number(state.messages?.quests_total || 8);
  const lic = state.nordschleife?.license || {};
  const owned = state.garage?.owned || [];
  const catalogLen = (state.garage?.catalog || []).length || 77;
  return {
    km: Number(w.clean_km || 0),
    fuelL: Number(w.total_fuel_liters || 0),
    earned: Number(w.total_earned || 0),
    balance: Number(w.balance || 0),
    tickets: Number(w.ticket_count || 0),
    points: Number(w.points || 0),
    jobs: cJobs,
    rides: cRides,
    taxi: cTaxi,
    quests: cQuests,
    totalQuests,
    gigs: cGigs,
    missions: cJobs + cRides + cTaxi + cGigs + cQuests,
    validLaps: Number(lic.valid_laps || 0),
    reqLaps: Number(lic.required_laps || 3),
    licensed: Boolean(lic.unlocked),
    bestLapSec: lic.best_lap_sec ?? null,
    bestLapCar: String(lic.best_lap_car || ""),
    ownedCount: owned.length,
    catalogLen,
  };
}

function renderOnboardingCard() {
  const card = document.getElementById("home-onboard-card");
  if (!card) return;
  const s = computeDriverStats();
  const hasCar = s.ownedCount > 0;
  const hasMission = s.missions > 0;
  const dismissed = Boolean(state.overlayCfg?.onboarding_dismissed);
  const shouldShow = !dismissed && (!hasCar || !hasMission);
  card.classList.toggle("hidden", !shouldShow);
  if (!shouldShow) return;

  const st1 = document.getElementById("ob-step-1");
  const st2 = document.getElementById("ob-step-2");
  const chk1 = document.getElementById("ob-chk-1");
  const chk2 = document.getElementById("ob-chk-2");
  if (st1) st1.classList.toggle("done", hasCar);
  if (chk1) chk1.textContent = hasCar ? "✓" : "1";
  if (st2) st2.classList.toggle("done", hasMission);
  if (chk2) chk2.textContent = hasMission ? "✓" : "2";
  const tip = document.getElementById("ob-keys-tip");
  if (tip) {
    tip.innerHTML = `<strong>${state.hotkeys.phone}</strong> show/hide · <strong>${state.hotkeys.mouse}</strong> Mouse (Settings)`;
  }
}

function renderDriverProfile() {
  const s = computeDriverStats();
  let curIdx = 0;
  for (let i = 1; i < DRIVER_RANKS.length; i += 1) {
    if (!DRIVER_RANKS[i].check(s)) break;
    curIdx = i;
  }
  const cur = DRIVER_RANKS[curIdx];
  const nxt = DRIVER_RANKS[curIdx + 1] || null;
  const pct = nxt ? Math.max(0, Math.min(100, Math.round(nxt.prog(s) * 100))) : 100;

  const homePill = document.getElementById("home-rank-pill");
  if (homePill) homePill.textContent = `${cur.emblem} ${cur.title} ›`;
  const vehRank = document.getElementById("veh-profile-rank");
  if (vehRank) vehRank.textContent = `${cur.title} ›`;

  const badge = document.getElementById("prof-rank-badge");
  if (badge) badge.textContent = `RANK ${cur.rank}`;
  const emb = document.getElementById("prof-emblem");
  if (emb) emb.textContent = cur.emblem;
  const titleEl = document.getElementById("prof-rank-title");
  if (titleEl) titleEl.textContent = cur.title;
  const subEl = document.getElementById("prof-rank-sub");
  if (subEl) subEl.textContent = nxt ? `Next: ${nxt.title} (${pct}%)` : "Maximum EifelRP Rank Achieved!";
  const barEl = document.getElementById("prof-rank-bar");
  if (barEl) barEl.style.width = `${pct}%`;
  const reqEl = document.getElementById("prof-rank-req");
  if (reqEl) reqEl.textContent = nxt ? nxt.reqText : "All career milestones reached across the Eifel.";

  const setT = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  };
  setT("prof-km", `${s.km.toFixed(1)} km`);
  setT("prof-fuel", `${s.fuelL.toFixed(1)} L fueled`);
  setT("prof-earned", formatEur(s.earned, 0));
  setT("prof-balance", `Bal ${formatEur(s.balance, 0)}`);
  setT("prof-missions", String(s.missions));
  setT("prof-missions-sub", `${s.jobs} courier · ${s.rides} rides\n${s.taxi} taxi · ${s.quests} quests`);
  setT("prof-pb", s.bestLapSec != null ? formatLapTime(s.bestLapSec) : "--:--.-");
  setT(
    "prof-pb-sub",
    s.bestLapSec != null
      ? s.bestLapCar || `${s.validLaps} valid BTG laps`
      : `${Math.min(s.validLaps, s.reqLaps)}/${s.reqLaps} exam laps`
  );
  setT("prof-garage", `${s.ownedCount} / ${s.catalogLen}`);
  setT("prof-quests", `${s.quests} / ${s.totalQuests} quests`);
  setT("prof-tickets", `${s.tickets} ${s.tickets === 1 ? "ticket" : "tickets"}`);
  const streak = Number(state.contracts?.clean_streak || 0);
  const streakPct = Number(state.contracts?.clean_streak_bonus_pct || streak * 5);
  setT(
    "prof-points",
    streak > 0
      ? `🔥 Streak ${streak}/5 (+${streakPct}%)`
      : s.points > 0
      ? `${s.points} license pts`
      : "Clean license"
  );

  const streakEl = document.getElementById("hw-streak");
  if (streakEl) {
    streakEl.textContent = streak > 0 ? `🔥 ${streak}/5 (+${streakPct}%)` : "✓ Clean";
    streakEl.classList.toggle("lit-gold", streak > 0);
  }
  const licEl = document.getElementById("hw-license");
  if (licEl) {
    const licOk = Boolean(state.nordschleife?.license?.unlocked);
    licEl.textContent = licOk ? "🏁 Licensed" : `🏁 Exam ${Math.min(s.validLaps, s.reqLaps)}/${s.reqLaps}`;
    licEl.classList.toggle("lit-green", licOk);
  }
  const garEl = document.getElementById("hw-garage");
  if (garEl) {
    garEl.textContent = `🚗 ${s.ownedCount}/${s.catalogLen}`;
    garEl.classList.toggle("lit-green", s.ownedCount > 0);
  }

  const ladder = document.getElementById("prof-ladder");
  if (ladder) {
    ladder.innerHTML = "";
    for (let i = 0; i < DRIVER_RANKS.length; i += 1) {
      const r = DRIVER_RANKS[i];
      const unlocked = i <= curIdx;
      const row = document.createElement("div");
      row.className = `prof-tier-row${i === curIdx ? " cur" : unlocked ? " done" : ""}`;
      const left = document.createElement("span");
      left.textContent = `${unlocked ? "✓" : "○"} ${r.emblem} ${r.title}`;
      const right = document.createElement("span");
      right.className = "prof-tier-req";
      right.textContent = r.reqText;
      row.append(left, right);
      ladder.appendChild(row);
    }
  }
  renderOnboardingCard();
}

// --- Bind DOM Clicks ---
document.addEventListener("click", (ev) => {
  const navBtn = ev.target.closest("[data-nav-action]");
  if (navBtn) {
    handlePhoneNav(navBtn.dataset.navAction);
    return;
  }
  const opener = ev.target.closest("[data-open]");
  if (opener) {
    if (opener.dataset.openTab) {
      state.garageTab = opener.dataset.openTab;
    }
    openScreen(opener.dataset.open);
    return;
  }
});

document.getElementById("pm-orient").addEventListener("click", toggleMapOrientation);
if (isShell) {
  const startPhoneDrag = (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    apiReq("POST", "/api/phone/command", { command: "drag_start" }).catch(() => {});
  };
  document.getElementById("phone-drag-bar")?.addEventListener("pointerdown", startPhoneDrag);
  document.getElementById("phone-chassis")?.addEventListener("pointerdown", (ev) => {
    if (ev.target === ev.currentTarget) startPhoneDrag(ev);
  });
}
document.getElementById("pm-center").addEventListener("click", recenterMap);
document.getElementById("pm-recenter-pill").addEventListener("click", recenterMap);
document.getElementById("pm-zoom-in").addEventListener("click", () => {
  pMap.pxPerMeter = Math.min(4.5, pMap.pxPerMeter * 1.35);
});
document.getElementById("pm-zoom-out").addEventListener("click", () => {
  pMap.pxPerMeter = Math.max(0.08, pMap.pxPerMeter / 1.35);
});
document.getElementById("pm-nav-clear").addEventListener("click", () => clearWaypoint(true));
document.getElementById("pm-td-exit")?.addEventListener("click", () => {
  const mode = document.getElementById("pm-td-exit")?.dataset.dockAction || (state.waypoint ? "exit" : "places");
  if (mode === "exit" && state.waypoint) {
    clearWaypoint(true);
  } else if (mode === "taxi") {
    openScreen("taxi");
  } else {
    setPlacesOpen(true);
  }
});
document.getElementById("pm-rr-compass")?.addEventListener("click", toggleMapOrientation);
document.getElementById("pm-rr-places")?.addEventListener("click", () => setPlacesOpen(true));
document.getElementById("pm-rr-style")?.addEventListener("click", () => {
  setActiveMapStyle(state.mapStyle === "satellite" ? "evo" : "satellite", true);
});
document.getElementById("pm-rr-overview")?.addEventListener("click", toggleRouteOverview);
document.getElementById("pm-speed-sign")?.addEventListener("click", (ev) => {
  ev.stopPropagation();
  if (state.gMeter.isUnrestricted) return;
  state.hudGmeterOverride = !state.hudGmeterOverride;
  updateSpeedLimitHud();
});
document.getElementById("mic-go-btn").addEventListener("click", () => {
  if (state.inspectedPoi) setWaypointFromPoi(state.inspectedPoi);
});
document.getElementById("mic-close-btn").addEventListener("click", () => {
  state.inspectedPoi = null;
  renderInspectCard();
});
document.getElementById("pm-places-btn").addEventListener("click", () => setPlacesOpen(!state.placesOpen));
document.getElementById("pm-places-close").addEventListener("click", () => setPlacesOpen(false));
document.getElementById("ps-nearest-gas").addEventListener("click", () =>
  routeToNearest((p) => p.category === "fuel", "No gas station POIs loaded.")
);
document.getElementById("ps-nearest-garage").addEventListener("click", () =>
  routeToNearest((p) => p.category === "garage", "No garage POIs loaded.")
);
document.getElementById("ps-filters").addEventListener("click", (ev) => {
  const btn = ev.target.closest(".ps-filt");
  if (!btn || !btn.dataset.pfilter) return;
  state.placesFilter = btn.dataset.pfilter;
  document.querySelectorAll(".ps-filt").forEach((b) => b.classList.toggle("active", b === btn));
  renderPlacesList();
});
document.getElementById("pm-style-bar").addEventListener("click", (ev) => {
  const pill = ev.target.closest(".ms-pill");
  if (!pill || !pill.dataset.mapStyle) return;
  setActiveMapStyle(pill.dataset.mapStyle, true);
});

let lanInfoState = null;
let lanToggleBusy = false;

function renderLanQrSheet() {
  const sheet = document.getElementById("lan-qr-sheet");
  if (!sheet || sheet.classList.contains("hidden")) return;
  const info = lanInfoState;
  const pill = document.getElementById("lan-status-pill");
  const qrBox = document.getElementById("lan-qr-box");
  const qrLock = document.getElementById("lan-qr-lock");
  const urlEl = document.getElementById("lan-url-txt");
  const btn = document.getElementById("lan-toggle-btn");
  if (!info) {
    if (pill) {
      pill.textContent = "CHECKING…";
      pill.classList.remove("live");
    }
    if (urlEl) urlEl.textContent = "Detecting local Wi-Fi address…";
    return;
  }
  const on = Boolean(info.lan_enabled);
  if (pill) {
    pill.textContent = on ? `WI-FI LIVE · :${info.port}` : "LOCALHOST ONLY";
    pill.classList.toggle("live", on);
  }
  if (qrBox) {
    qrBox.innerHTML = info.qr_svg || "";
    qrBox.classList.toggle("dimmed", !on || !info.qr_svg);
  }
  if (qrLock) {
    const showLock = !on || !info.qr_svg;
    qrLock.classList.toggle("hidden", !showLock);
    if (showLock) {
      qrLock.innerHTML = !info.qr_svg
        ? `<strong>No LAN IP Found</strong><span>${info.qr_error || "Connect PC to your home router."}</span>`
        : "<strong>Wi-Fi Access is OFF</strong><span>Tap Enable below to open EifelOS to your home Wi-Fi, then scan.</span>";
    }
  }
  if (urlEl) urlEl.textContent = info.phone_url || `http://${info.lan_ip || "127.0.0.1"}:${info.port || 8765}/phone.html`;
  if (btn) {
    btn.disabled = lanToggleBusy;
    btn.className = `gar-act-btn ${on ? "sell" : "free"} lan-toggle-btn`;
    btn.textContent = lanToggleBusy
      ? "Switching…"
      : on
      ? "Disable Wi-Fi Access (PC Only)"
      : "Enable Wi-Fi Access & Unlock QR";
  }
}

async function openLanQrSheet() {
  const sheet = document.getElementById("lan-qr-sheet");
  if (!sheet) return;
  sheet.classList.remove("hidden");
  renderLanQrSheet();
  try {
    const res = await apiReq("GET", "/api/lan/info");
    if (res && res.lan) {
      lanInfoState = res.lan;
      state.overlayCfg.lan_enabled = Boolean(res.lan.lan_enabled);
      updateSettingsUI();
      renderLanQrSheet();
    }
  } catch (err) {
    showNotif("Wi-Fi Info Error", err.message, "!", 2600, "warn");
  }
}

function closeLanQrSheet() {
  document.getElementById("lan-qr-sheet")?.classList.add("hidden");
}

document.getElementById("set-lan-btn")?.addEventListener("click", openLanQrSheet);
document.getElementById("lan-close-btn")?.addEventListener("click", closeLanQrSheet);
document.getElementById("lan-copy-btn")?.addEventListener("click", async () => {
  const txt = document.getElementById("lan-url-txt")?.textContent || "";
  if (!txt) return;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(txt);
    }
    showNotif("URL Copied", txt, "⌖", 2200);
  } catch {
    showNotif("Copy URL", txt, "⌖", 3000);
  }
});
document.getElementById("lan-toggle-btn")?.addEventListener("click", async () => {
  if (lanToggleBusy) return;
  const want = !Boolean(lanInfoState?.lan_enabled ?? state.overlayCfg.lan_enabled);
  lanToggleBusy = true;
  renderLanQrSheet();
  try {
    const res = await apiReq("POST", "/api/lan/toggle", { enabled: want });
    if (res && res.lan) {
      lanInfoState = res.lan;
      state.overlayCfg.lan_enabled = Boolean(res.lan.lan_enabled);
      updateSettingsUI();
      showNotif(
        want ? "Wi-Fi QR Live" : "Localhost Only",
        want ? `Scan QR or open ${res.lan.phone_url}` : "Closed LAN access — PC overlay only.",
        "⌖",
        3000
      );
    }
  } catch (err) {
    showNotif("Wi-Fi Toggle Failed", err.message, "!", 3400, "warn");
  } finally {
    lanToggleBusy = false;
    renderLanQrSheet();
  }
});

document.getElementById("set-anchor-btn").addEventListener("click", async () => {
  const opts = ["auto", "full_right", "full_left"];
  const mons = state.overlayCfg.monitors || [];
  for (let i = 0; i < mons.length; i++) opts.push(`monitor:${i}`);
  const cur = opts.indexOf(state.overlayCfg.anchor_mode || "auto");
  const next = opts[(cur + 1) % opts.length];
  state.overlayCfg.anchor_mode = next;
  updateSettingsUI();
  await apiReq("POST", "/api/config/overlay", { anchor_mode: next }).catch(() => {});
});

let scaleSaveTimer = null;
document.getElementById("set-scale-slider").addEventListener("input", (ev) => {
  const pct = Math.max(70, Math.min(130, Number(ev.target.value) || 100));
  const next = Math.round(pct) / 100;
  state.overlayCfg.scale = next;
  document.getElementById("set-scale-val").textContent = `${next.toFixed(2).replace(/\.00$/, ".0")}×`;
  if (scaleSaveTimer !== null) clearTimeout(scaleSaveTimer);
  scaleSaveTimer = setTimeout(() => {
    scaleSaveTimer = null;
    apiReq("POST", "/api/config/overlay", { scale: next }).catch(() => {});
  }, 180);
});

let textScaleSaveTimer = null;
document.getElementById("set-text-scale-slider")?.addEventListener("input", (ev) => {
  const pct = Math.max(85, Math.min(145, Number(ev.target.value) || 100));
  const next = Math.round(pct) / 100;
  state.overlayCfg.text_scale = next;
  applyTextScale(next);
  const valEl = document.getElementById("set-text-scale-val");
  if (valEl) valEl.textContent = `${Math.round(pct)}%`;
  if (textScaleSaveTimer !== null) clearTimeout(textScaleSaveTimer);
  textScaleSaveTimer = setTimeout(() => {
    textScaleSaveTimer = null;
    apiReq("POST", "/api/config/overlay", { text_scale: next }).catch(() => {});
  }, 120);
});

let opacitySaveTimer = null;
document.getElementById("set-opacity-slider").addEventListener("input", (ev) => {
  const pct = Math.max(50, Math.min(100, Number(ev.target.value) || 98));
  const next = Math.round(pct) / 100;
  state.overlayCfg.opacity = next;
  document.getElementById("set-opacity-val").textContent = `${Math.round(pct)}%`;
  if (opacitySaveTimer !== null) clearTimeout(opacitySaveTimer);
  opacitySaveTimer = setTimeout(() => {
    opacitySaveTimer = null;
    apiReq("POST", "/api/config/overlay", { opacity: next }).catch(() => {});
  }, 60);
});

function openKeybindModal(target) {
  state.keybindTarget = target === "mouse" ? "mouse" : "phone";
  renderKeybindModal();
}

function closeKeybindModal() {
  state.keybindTarget = null;
  document.getElementById("keybind-modal")?.classList.add("hidden");
  renderFocus();
}

function renderKeybindModal() {
  const modal = document.getElementById("keybind-modal");
  const grid = document.getElementById("kbm-grid");
  if (!modal || !grid) return;
  if (!state.keybindTarget) {
    modal.classList.add("hidden");
    return;
  }
  const isPhone = state.keybindTarget === "phone";
  const curKey = isPhone ? state.hotkeys.phone : state.hotkeys.mouse;
  const otherKey = isPhone ? state.hotkeys.mouse : state.hotkeys.phone;
  document.getElementById("kbm-kicker").textContent = isPhone ? "SHOW / HIDE PHONE KEY" : "MOUSE ↔ DRIVE TOGGLE KEY";
  document.getElementById("kbm-title").textContent = isPhone ? "Choose Phone Key" : "Choose Mouse Key";
  grid.innerHTML = "";
  for (const key of KEYBIND_CHOICES) {
    const btn = document.createElement("button");
    btn.className = "kb-key";
    if (key === curKey) btn.classList.add("current");
    else if (key === otherKey) btn.classList.add("other");
    const lbl = document.createElement("span");
    lbl.textContent = key;
    btn.appendChild(lbl);
    if (key === curKey || key === otherKey) {
      const sub = document.createElement("span");
      sub.className = "kb-sub";
      sub.textContent = key === curKey ? "ACTIVE" : isPhone ? "MOUSE" : "PHONE";
      btn.appendChild(sub);
    }
    btn.addEventListener("click", () => applyKeybindChoice(key));
    grid.appendChild(btn);
  }
  modal.classList.remove("hidden");
}

async function applyKeybindChoice(chosenKey) {
  const target = state.keybindTarget;
  if (!target) return;
  const payload = target === "phone" ? { phone_key: chosenKey } : { mouse_key: chosenKey };
  try {
    const res = await apiReq("POST", "/api/config/overlay", payload);
    if (res.overlay) state.overlayCfg = { ...state.overlayCfg, ...res.overlay };
    if (res.hotkeys) state.hotkeys = { ...state.hotkeys, ...res.hotkeys };
    else if (res.overlay) {
      if (res.overlay.phone_key) state.hotkeys.phone = res.overlay.phone_key;
      if (res.overlay.mouse_key) state.hotkeys.mouse = res.overlay.mouse_key;
    }
    closeKeybindModal();
    updateSettingsUI();
    showNotif(
      "Keybind Updated",
      `Phone: ${state.hotkeys.phone} · Mouse: ${state.hotkeys.mouse}`,
      "⌨",
      2600
    );
  } catch (err) {
    showNotif("Keybind Error", err.message || "Could not save keybind", "!", 2800, "warn");
  }
}

document.getElementById("set-phone-key-btn").addEventListener("click", () => openKeybindModal("phone"));
document.getElementById("set-mouse-key-btn").addEventListener("click", () => openKeybindModal("mouse"));
document.getElementById("kbm-cancel-btn").addEventListener("click", closeKeybindModal);
document.getElementById("set-automouse-btn").addEventListener("click", async () => {
  const next = !Boolean(state.overlayCfg.auto_mouse_on_open);
  state.overlayCfg.auto_mouse_on_open = next;
  updateSettingsUI();
  await apiReq("POST", "/api/config/overlay", { auto_mouse_on_open: next }).catch(() => {});
  showNotif(
    "Auto-Mouse on Open",
    next ? `Opening phone with ${state.hotkeys.phone} now enables Mouse Mode automatically.` : "Phone opens in Driving Mode (click-through).",
    "🖱",
    2800
  );
});

document.getElementById("ob-dismiss-btn").addEventListener("click", async (ev) => {
  ev.stopPropagation();
  state.overlayCfg.onboarding_dismissed = true;
  renderOnboardingCard();
  await apiReq("POST", "/api/config/overlay", { onboarding_dismissed: true }).catch(() => {});
});

function updateGpsNavBanner() {
  const hdr = document.getElementById("pm-nav-header");
  const banner = document.getElementById("pm-nav-banner");
  if (!hdr) return;

  const activeMission = state.contracts?.active;
  const clLive = state.contractLive;
  const nordLive = state.nordschleife?.live;
  const tm = isActiveTrackMission();
  const onTaxiLap = tm.onTaxiLap && !state.waypoint;

  if (!state.waypoint && tm.any && !state.placesOpen) {
    hdr.classList.remove("hidden", "has-then");
    banner?.classList.add("track-lap");
    document.getElementById("pm-nav-then")?.classList.add("hidden");
    const gEl = document.getElementById("pm-nb-glyph");
    const dEl = document.getElementById("pm-nb-dist");
    const tEl = document.getElementById("pm-nb-text");
    const sEl = document.getElementById("pm-nb-sub");
    const secName = clLive?.current_section || nordLive?.current_section || "Nordschleife";
    const isArmed = onTaxiLap
      ? Boolean(clLive?.lap_armed || nordLive?.armed || nordLive?.active)
      : Boolean(nordLive?.armed || nordLive?.active);
    const lic = state.nordschleife?.license || {};
    const reqLaps = Math.max(1, Number(lic.required_laps || 3));
    const curExamLap = Math.min(reqLaps, Number(lic.valid_laps || 0) + 1);
    const aq = state.messages?.active_quest;
    if (gEl) gEl.innerHTML = getNavTurnSvg("flag");
    if (dEl) dEl.textContent = isArmed ? secName : "Touristenfahrten";
    if (tEl) {
      tEl.textContent = onTaxiLap
        ? activeMission.passenger_name || "NurbTaxi"
        : aq && aq.kind === "btg_lap"
        ? aq.title || "BTG Quest"
        : nordLive?.exam_session_active || nordLive?.is_exam
        ? `Exam ${curExamLap}/${reqLaps}`
        : "BTG Lap";
    }
    if (sEl) {
      sEl.textContent = isArmed
        ? "Gantry finish · Döttinger Höhe"
        : "Cross Antoniusbuche Bridge to start timing";
    }
    updateGpsVoiceBtn();
    return;
  }

  banner?.classList.remove("track-lap");
  const nav = state.gpsVoiceNextNav;
  const show = Boolean(state.waypoint && nav && !state.placesOpen);
  hdr.classList.toggle("hidden", !show);
  if (!show) return;
  const gEl = document.getElementById("pm-nb-glyph");
  const dEl = document.getElementById("pm-nb-dist");
  const tEl = document.getElementById("pm-nb-text");
  const sEl = document.getElementById("pm-nb-sub");
  if (gEl) gEl.innerHTML = getNavTurnSvg(nav.type, nav.exitNum);
  if (dEl) dEl.textContent = nav.distText || "--";
  if (tEl) {
    if (nav.primaryIsName) setPlaceName(tEl, nav.primary);
    else tEl.textContent = nav.primary || "Continue straight";
  }
  if (sEl) sEl.textContent = nav.secondary || "";

  const thenEl = document.getElementById("pm-nav-then");
  const thenIc = document.getElementById("pm-nb-then-icon");
  const thenTx = document.getElementById("pm-nb-then-text");
  const hasThen = Boolean(nav.thenType && nav.thenText);
  hdr.classList.toggle("has-then", hasThen);
  if (thenEl) thenEl.classList.toggle("hidden", !hasThen);
  if (hasThen) {
    if (thenIc) thenIc.innerHTML = getNavTurnSvg(nav.thenType, nav.thenExitNum);
    if (thenTx) thenTx.textContent = nav.thenText;
  }
  updateGpsVoiceBtn();
}

function evaluateGpsVoice(car, opts = {}) {
  const wp = state.waypoint;
  if (!wp || !car) {
    state.gpsVoiceNextNav = null;
    updateGpsNavBanner();
    return;
  }

  const pts = state.routePoints;
  const remainingM = Math.max(0, Number(state.routeRemainingM) || Math.hypot(wp.x - car.x, wp.z - car.z));
  const speedMs = Math.max(0, Number(car.speed_kmh || 0)) / 3.6;
  const nowMs = performance.now();

  if (wp.trackExitDirect) {
    state.gpsVoiceNextNav = {
      type: "flag",
      exitNum: null,
      distText: formatDist(remainingM),
      primary: "Pull into Devil's Diner",
      secondary: "Exit track · Drop off guest",
      thenType: null,
      thenExitNum: null,
      thenText: "",
    };
    updateGpsNavBanner();
    return;
  }

  if (state.routeMode !== "road" || !Array.isArray(pts) || pts.length < 2) {
    state.gpsVoiceNextNav = {
      type: "straight",
      exitNum: null,
      distText: formatDist(remainingM),
      primary: `toward ${wp.name || "Destination"}`,
      secondary: "Direct bearing",
      thenType: null,
      thenExitNum: null,
      thenText: "",
    };
    updateGpsNavBanner();
    return;
  }

  // Build cumulative distances along remaining purple route ribbon
  const cumD = [0];
  for (let i = 1; i < pts.length; i++) {
    cumD.push(cumD[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  }
  const carProj = projectOntoPolyline(car.x, car.z, pts, cumD, 8);
  const carAlongM = carProj.alongM;

  // Project each maneuver onto the active ribbon and drop turns already passed (> 14 m behind)
  const ahead = [];
  const kept = [];
  for (const m of state.routeManeuvers) {
    const mp = projectOntoPolyline(m.x, m.z, pts, cumD, -1);
    const distAhead = mp.alongM - carAlongM;
    if (distAhead >= -14 && mp.perpDist <= 65) {
      kept.push(m);
      ahead.push({ m, distM: Math.max(0, distAhead), alongM: mp.alongM });
    }
  }
  state.routeManeuvers = kept;
  ahead.sort((a, b) => a.distM - b.distM);

  const next1 = ahead[0] || null;
  const next2 = ahead[1] || null;
  const chainGapM = next1 && next2 ? next2.alongM - next1.alongM : Infinity;
  const hasChained = Boolean(next1 && next2 && chainGapM <= 95);

  // Check live alignment with the initial route direction so an initial U-turn banner clears
  // automatically once the car turns around, and still displays cleanly even at 0 km/h or
  // when further turns exist downstream.
  let facingOppositeRoute = false;
  if (state.routeInitialUturn && Number.isFinite(car.heading)) {
    const fx = -Math.sin(car.heading);
    const fz = Math.cos(car.heading);
    let rdx = 0;
    let rdz = 0;
    const i0 = Math.min(pts.length - 2, Math.max(0, carProj.segIdx || 0));
    for (let k = i0 + 1; k < pts.length; k++) {
      const dx = pts[k][0] - pts[i0][0];
      const dz = pts[k][1] - pts[i0][1];
      const len = Math.hypot(dx, dz);
      if (len >= 18 || k === pts.length - 1) {
        if (len > 1) {
          rdx = dx / len;
          rdz = dz / len;
        }
        break;
      }
    }
    const dot = fx * rdx + fz * rdz;
    if (dot >= 0.15) {
      state.routeInitialUturn = false;
    } else if (dot < -0.35 && remainingM > 45) {
      facingOppositeRoute = true;
    }
  }

  // Update visual Turn-by-Turn card + attached "Then" pill on Maps screen
  if (facingOppositeRoute) {
    const showThen = Boolean(next1 && next1.distM <= 420);
    const thenLabel = showThen
      ? next1.m.type === "roundabout"
        ? next1.m.label.replace("Roundabout · ", "")
        : next1.m.label
      : "";
    state.gpsVoiceNextNav = {
      type: "uturn",
      exitNum: null,
      distText: "Now",
      primary: "Make a U-turn",
      secondary: `toward ${wp.name}`,
      thenType: showThen ? next1.m.type : null,
      thenExitNum: showThen ? next1.m.exit_num || null : null,
      thenText: thenLabel,
    };
  } else if (next1) {
    const showThen = Boolean(next2 && chainGapM <= 420);
    const primLabel =
      next1.m.type === "roundabout"
        ? `Take ${next1.m.label.replace("Roundabout · ", "")}`
        : next1.m.label || "Turn ahead";
    const thenLabel = showThen
      ? next2.m.type === "roundabout"
        ? next2.m.label.replace("Roundabout · ", "")
        : next2.m.label
      : "";
    state.gpsVoiceNextNav = {
      type: next1.m.type || "straight",
      exitNum: next1.m.exit_num || null,
      distText: formatDist(next1.distM),
      primary: primLabel,
      secondary: `toward ${wp.name}`,
      thenType: showThen ? next2.m.type : null,
      thenExitNum: showThen ? next2.m.exit_num || null : null,
      thenText: thenLabel,
    };
  } else {
    state.gpsVoiceNextNav = {
      type: "arrive",
      exitNum: null,
      distText: formatDist(remainingM),
      primary: wp.name || "Destination",
      primaryIsName: Boolean(wp.poiId || wp.jobKey),
      secondary: remainingM <= 120 ? "Destination right ahead" : "Continue straight on road",
      thenType: null,
      thenExitNum: null,
      thenText: "",
    };
  }
  updateGpsNavBanner();

  // Speed-scaled prompt distances so high-speed B-roads warn earlier than 40 km/h villages
  const farMax = Math.max(360, Math.min(720, speedMs * 14.5));
  const nearMax = Math.max(60, Math.min(155, speedMs * 3.4));
  const arriveR = Math.max(28, Number(wp.radius_m) || 28);

  const buildChainClips = (baseClips) => {
    if (!hasChained || !next2) return baseClips;
    const c2 = maneuverTailClip(next2.m);
    return c2 ? [...baseClips, "c_then", c2] : baseClips;
  };

  // 1) Initial route start callout (fires once when the road route first arrives)
  if (!state.gpsVoiceStartAnnounced && opts.onRouteFetched) {
    state.gpsVoiceStartAnnounced = true;
    if (state.routeInitialUturn) {
      state.gpsVoiceLastUturnMs = nowMs;
      speakGps("Make a U-turn when safe.", { urgent: true, clips: ["s_uturn_safe"] });
      return;
    }
    if (next1) {
      const k1 = maneuverSpatialKey(next1.m);
      const chainTail = hasChained ? `, then ${next2.m.speech}` : "";
      if (next1.distM <= nearMax) {
        state.gpsVoiceSpokenFar.add(k1);
        state.gpsVoiceSpokenNear.add(k1);
        const c1 = maneuverNearClip(next1.m, next1.distM);
        speakGps(`${capitalizeSpeech(next1.m.speech)} ahead${chainTail}.`, {
          urgent: true,
          clips: buildChainClips(c1 ? [c1] : []),
        });
      } else if (next1.distM <= farMax) {
        state.gpsVoiceSpokenFar.add(k1);
        const c1 = maneuverTailClip(next1.m);
        speakGps(`In ${formatSpokenDist(next1.distM)}, ${next1.m.speech}${chainTail}.`, {
          urgent: true,
          clips: buildChainClips(c1 ? [pickDistanceClip(next1.distM), c1] : []),
        });
      } else {
        const c1 = maneuverTailClip(next1.m);
        speakGps(`In ${formatSpokenDist(next1.distM)}, ${next1.m.speech}.`, {
          urgent: false,
          clips: c1 ? [pickDistanceClip(next1.distM), c1] : ["c_continue"],
        });
      }
      return;
    }
    if (remainingM > arriveR + 25) {
      speakGps(`Continue straight for ${formatSpokenDist(remainingM)}.`, {
        urgent: false,
        clips: ["c_continue"],
      });
    }
    return;
  }

  // 2) Ongoing U-turn callout on recalculation if car is facing backwards
  if (state.routeInitialUturn && opts.onRouteFetched && opts.isRecalc && nowMs - state.gpsVoiceLastUturnMs >= 14000) {
    state.gpsVoiceLastUturnMs = nowMs;
    speakGps("Make a U-turn when safe.", { urgent: true, clips: ["s_uturn_safe"] });
    return;
  }

  // 3) Two-stage distance prompts for the next upcoming maneuver
  if (next1) {
    const k1 = maneuverSpatialKey(next1.m);
    const chainTail = hasChained ? `, then ${next2.m.speech}` : "";
    if (next1.distM <= nearMax && !state.gpsVoiceSpokenNear.has(k1)) {
      state.gpsVoiceSpokenFar.add(k1);
      state.gpsVoiceSpokenNear.add(k1);
      const c1 = maneuverNearClip(next1.m, next1.distM);
      const action =
        next1.m.type === "roundabout"
          ? `${capitalizeSpeech(next1.m.speech)}${chainTail}.`
          : `${capitalizeSpeech(next1.m.speech)} ${next1.distM <= 45 ? "now" : "ahead"}${chainTail}.`;
      speakGps(action, { urgent: true, clips: buildChainClips(c1 ? [c1] : []) });
      return;
    }
    if (next1.distM <= farMax && next1.distM > nearMax + 35 && !state.gpsVoiceSpokenFar.has(k1)) {
      state.gpsVoiceSpokenFar.add(k1);
      const c1 = maneuverTailClip(next1.m);
      speakGps(`In ${formatSpokenDist(next1.distM)}, ${next1.m.speech}${chainTail}.`, {
        urgent: false,
        clips: buildChainClips(c1 ? [pickDistanceClip(next1.distM), c1] : []),
      });
      return;
    }
  } else if (
    !state.gpsVoiceApproachAnnounced &&
    remainingM <= Math.max(95, speedMs * 3.2) &&
    remainingM > arriveR + 8
  ) {
    state.gpsVoiceApproachAnnounced = true;
    speakGps("Your destination is ahead.", { urgent: false, clips: ["s_dest_ahead"] });
  }
}

document.getElementById("set-seed-pois-btn").addEventListener("click", async () => {
  try {
    const res = await apiReq("POST", "/api/pois/seed-defaults");
    const added = Number(res.added || 0);
    showNotif(
      "ACE Starter POIs",
      added > 0 ? `Restored ${added} preset POI${added === 1 ? "" : "s"}.` : "All starter POIs already present.",
      "⌖"
    );
  } catch (err) {
    showNotif("Restore Failed", err.message, "!");
  }
});

document.getElementById("set-hide-btn").addEventListener("click", async () => {
  await apiReq("POST", "/api/phone/command", { command: "hide" }).catch(() => {});
});

function renderCareerResetModal() {
  const modal = document.getElementById("career-reset-modal");
  if (!modal) return;
  if (state.careerResetStep <= 0) {
    modal.classList.add("hidden");
    return;
  }
  const kicker = document.getElementById("crm-kicker");
  const title = document.getElementById("crm-title");
  const note = document.getElementById("crm-note");
  const btn = document.getElementById("crm-confirm-btn");
  if (state.careerResetStep === 1) {
    kicker.textContent = "STEP 1 OF 2 · CAREER RESET";
    title.textContent = "Reset Entire Career?";
    note.textContent =
      "This resets your balance to €5,000 and clears ledger activity, speeding tickets & points, active/past contracts, and owned garage cars. Your POIs, phone settings, and saved ACE PI ratings stay untouched.";
    btn.textContent = "Continue ›";
    btn.classList.remove("final");
    btn.disabled = false;
  } else {
    kicker.textContent = "STEP 2 OF 2 · FINAL CONFIRMATION";
    title.textContent = "Reset Career Now?";
    note.textContent =
      "Your save is backed up to data/backups first. Then you start over and pick a free Tier 1 starter car in Garage.";
    btn.textContent = state.careerResetBusy ? "Resetting…" : "Wipe Career";
    btn.classList.add("final");
    btn.disabled = state.careerResetBusy;
  }
  modal.classList.remove("hidden");
}

function closeCareerResetModal() {
  if (state.careerResetBusy) return;
  state.careerResetStep = 0;
  renderCareerResetModal();
}

async function performFullCareerReset() {
  const res = await apiReq("POST", "/api/economy/reset");
  if (res.economy) {
    state.economy = res.economy;
    closeBankDetail();
    renderEconomy();
  }
  if (res.contracts) {
    state.contracts = res.contracts;
  }
  if (res.nordschleife) {
    mergeNordschleifeSnapshot(res.nordschleife);
    renderServiceModal();
  }
  state.contractLive = null;
  state.trialSummary = null;
  applyTrial(null);
  if (res.garage) {
    mergeGarageSnapshot(res.garage);
    state.garageTab = "owned";
    closeCarDetail();
    renderGarage();
  }
  if (res.rentals) {
    mergeRentalsSnapshot(res.rentals);
    state.rentalDismissedReceiptKey = null;
    renderGarage();
  }
  if (res.messages) {
    state.messages = res.messages;
    state.selectedContactId = null;
    renderMessages();
  }
  syncJobWaypoint(false);
  renderContracts();
  renderMessages();
  updateMapBottomCard();
  updateDynamicIsland();
}

document.getElementById("set-reset-career-btn").addEventListener("click", () => {
  state.careerResetStep = 1;
  renderCareerResetModal();
});
document.getElementById("crm-cancel-btn").addEventListener("click", closeCareerResetModal);
document.getElementById("crm-confirm-btn").addEventListener("click", async () => {
  if (state.careerResetBusy) return;
  if (state.careerResetStep === 1) {
    state.careerResetStep = 2;
    renderCareerResetModal();
    return;
  }
  if (state.careerResetStep === 2) {
    state.careerResetBusy = true;
    renderCareerResetModal();
    try {
      await performFullCareerReset();
      state.careerResetBusy = false;
      state.careerResetStep = 0;
      renderCareerResetModal();
      openScreen("home");
      showNotif("Career Reset", "Fresh start ready — pick a starter in Garage.", "€", 3600);
    } catch (err) {
      state.careerResetBusy = false;
      renderCareerResetModal();
      // the dialog stays open with the reason until the player closes it
      document.getElementById("crm-title").textContent = "Reset Failed";
      document.getElementById("crm-note").textContent = err.message;
    }
  }
});

// EifelBank controls
document.getElementById("bd-close-btn").addEventListener("click", closeBankDetail);
document.querySelectorAll(".btab[data-bank-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.bankTab = btn.dataset.bankTab;
    closeBankDetail();
    renderEconomy();
  });
});

document.querySelectorAll(".btab[data-jobs-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.jobsTab = btn.dataset.jobsTab;
    renderContracts();
  });
});

// Virtual Garage & Dealership controls
document.querySelectorAll(".btab[data-garage-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    clearGarageArm();
    state.garageTab = btn.dataset.garageTab;
    if (state.garageTab === "rentals" && state.garageTier === "starter") {
      state.garageTier = "all";
    }
    renderGarage();
  });
});

document.getElementById("gar-tier-bar").addEventListener("click", (ev) => {
  const pill = ev.target.closest(".gt-pill");
  if (!pill || !pill.dataset.garTier) return;
  clearGarageArm();
  state.garageTier = pill.dataset.garTier;
  renderGarage();
});

document.getElementById("gd-close-btn").addEventListener("click", closeCarDetail);
document.getElementById("gd-pi-edit-btn").addEventListener("click", () => {
  state.piEditorOpen = !state.piEditorOpen;
  renderCarDetail();
  if (state.piEditorOpen) {
    const inp = document.getElementById("gd-pi-input");
    const cid = state.selectedCarId;
    const item =
      (state.garage?.owned || []).find((c) => c.catalog_id === cid) ||
      (state.garage?.catalog || []).find((c) => c.id === cid);
    inp.value = item?.ace_pi != null ? String(item.ace_pi) : item?.pi != null ? String(item.pi) : "";
    inp.focus();
    inp.select();
  }
});
document.getElementById("gd-pi-save-btn").addEventListener("click", () => {
  const inp = document.getElementById("gd-pi-input");
  saveCarPi(state.selectedCarId, inp.value);
});
document.getElementById("gd-pi-clear-btn").addEventListener("click", () => {
  saveCarPi(state.selectedCarId, null);
});
document.getElementById("gd-pi-input").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    saveCarPi(state.selectedCarId, ev.target.value);
  } else if (ev.key === "Escape") {
    ev.preventDefault();
    state.piEditorOpen = false;
    renderCarDetail();
  }
});
document.getElementById("gar-current").addEventListener("click", () => {
  const cid = state.garage?.current?.catalog_id;
  if (cid) openCarDetail(cid);
});

document.getElementById("job-refresh-btn").addEventListener("click", async () => {
  const btn = document.getElementById("job-refresh-btn");
  btn.disabled = true;
  btn.textContent = "…";
  try {
    const res = await apiReq("POST", "/api/contracts/refresh");
    if (res.contracts) state.contracts = res.contracts;
    state.jobsTab = "offers";
    renderContracts();
  } catch (err) {
    showNotif("Refresh Failed", err.message, "!");
  } finally {
    btn.disabled = false;
    btn.textContent = "↻ New";
  }
});

document.getElementById("job-route-btn").addEventListener("click", () => {
  syncJobWaypoint(true);
  openScreen("maps");
  recenterMap();
});

// Special Jobs controls
document.querySelectorAll(".btab[data-gigs-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.gigsTab = btn.dataset.gigsTab;
    renderGigs();
  });
});

document.getElementById("gig-refresh-btn").addEventListener("click", async () => {
  if (state.gigRefreshBusy) return;
  state.gigRefreshBusy = true;
  updateGigRefreshButton();
  try {
    const res = await apiReq("POST", "/api/career/refresh");
    if (res.contracts) state.contracts = res.contracts;
    state.gigsTab = "offers";
    renderGigs();
  } catch (err) {
    showNotif("Refresh Locked", err.message, "⏳", 3000);
  } finally {
    state.gigRefreshBusy = false;
    updateGigRefreshButton();
  }
});

document.getElementById("gig-route-btn").addEventListener("click", () => {
  syncJobWaypoint(true);
  openScreen("maps");
  recenterMap();
});

/** Second tap on "Cancel": once something is on board, say what giving up costs (see cancel_counts_as_failure). */
function cancelConfirmText() {
  const active = state.contracts?.active;
  const cl = state.contractLive?.job_type === active?.job_type ? state.contractLive : null;
  if (!active || (cl?.stage || active.stage) !== "to_dropoff" || active.job_type === "taxi") return "Confirm?";
  // A running test run costs nothing, but the client counts it as a bad one
  if (active.job_type === "test_run") return state.contracts?.regulars?.enabled ? "Confirm? Works contract starts again" : "Confirm?";
  const parts = ["Confirm? Streak lost"];
  if (["passenger", "group", "rescue"].includes(active.job_type)) parts.push("1.0★ rating");
  if (isTourType(active.job_type)) {
    const open = tourPay(active, state.contractLive).pays.slice(Math.max(1, Number(active.stop_idx || 0)));
    const sum = open.reduce((a, b) => a + b, 0);
    parts.push(`${open.length} open: ${formatEur(sum, 0)} lost`, "no tour bonus");
  }
  if (active.job_type === "transfer" && Number(cl?.damage_taken ?? active.damage_taken ?? 0) > 0) {
    const fee = Number(cl?.damage_fee_eur ?? 0);
    parts.push(fee > 0 ? `Damage charged: ${formatEur(fee, 0)}` : "damage will be charged");
  }
  return parts.join(" · ");
}

let gigCancelArmed = false;
let gigCancelTimer = null;
const elGigCancel = document.getElementById("gig-cancel-btn");
elGigCancel.addEventListener("click", async () => {
  if (!gigCancelArmed) {
    gigCancelArmed = true;
    elGigCancel.textContent = cancelConfirmText();
    elGigCancel.classList.add("armed");
    clearTimeout(gigCancelTimer);
    gigCancelTimer = setTimeout(() => {
      gigCancelArmed = false;
      elGigCancel.textContent = "Cancel";
      elGigCancel.classList.remove("armed");
    }, 3500);
    return;
  }
  gigCancelArmed = false;
  clearTimeout(gigCancelTimer);
  elGigCancel.textContent = "Cancel";
  elGigCancel.classList.remove("armed");
  try {
    const res = await apiReq("POST", "/api/contracts/cancel");
    if (res.contracts) state.contracts = res.contracts;
    state.contractLive = null;
    syncJobWaypoint(false);
    renderContracts();
    updateDynamicIsland();
  } catch (err) {
    showNotif("Cancel Failed", err.message, "!");
  }
});

// Passenger Rides (EifelRide) controls
document.querySelectorAll(".btab[data-rides-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.ridesTab = btn.dataset.ridesTab;
    renderRides();
  });
});

document.getElementById("ride-refresh-btn").addEventListener("click", async () => {
  const rem = Number(state.contracts?.ride_refresh_remaining_sec || 0);
  if (rem > 0 && (state.contracts?.ride_offers || []).length > 0) {
    showNotif("Cooldown Active", `New ride requests unlock in ${formatCooldownMMSS(rem)} in-game.`, "⏳", 2800);
    return;
  }
  state.rideRefreshBusy = true;
  updateRideRefreshButton();
  try {
    const res = await apiReq("POST", "/api/rides/refresh");
    if (res.contracts) state.contracts = res.contracts;
    state.ridesTab = "offers";
    renderRides();
  } catch (err) {
    showNotif("Refresh Locked", err.message, "⏳", 3000);
  } finally {
    state.rideRefreshBusy = false;
    updateRideRefreshButton();
  }
});

// NurbTaxi controls (Phase 4C)
document.querySelectorAll(".btab[data-taxi-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.taxiTab = btn.dataset.taxiTab;
    renderTaxi();
  });
});

document.getElementById("taxi-refresh-btn").addEventListener("click", async () => {
  const rem = Number(state.contracts?.taxi_refresh_remaining_sec || 0);
  if (rem > 0 && (state.contracts?.taxi_offers || []).length > 0) {
    showNotif("Cooldown Active", `New NurbTaxi clients unlock in ${formatCooldownMMSS(rem)} in-game.`, "⏳", 2800);
    return;
  }
  state.taxiRefreshBusy = true;
  updateTaxiRefreshButton();
  try {
    const res = await apiReq("POST", "/api/taxi/refresh");
    if (res.contracts) state.contracts = res.contracts;
    state.taxiTab = "offers";
    renderTaxi();
  } catch (err) {
    showNotif("Refresh Locked", err.message, "⏳", 3000);
  } finally {
    state.taxiRefreshBusy = false;
    updateTaxiRefreshButton();
  }
});

document.getElementById("txl-route-btn").addEventListener("click", navigateToTfEntrance);
document.getElementById("txe-end-btn").addEventListener("click", async () => {
  try {
    const res = await apiReq("POST", "/api/taxi/exam/end");
    if (res.nordschleife) mergeNordschleifeSnapshot(res.nordschleife);
    renderTaxi();
    renderServiceModal();
  } catch (err) {
    showNotif("Exam Error", err.message, "!");
  }
});

document.getElementById("taxi-route-btn").addEventListener("click", () => {
  syncJobWaypoint(true);
  openScreen("maps");
  recenterMap();
});

let taxiCancelArmed = false;
let taxiCancelTimer = null;
const elTaxiCancel = document.getElementById("taxi-cancel-btn");
elTaxiCancel.addEventListener("click", async () => {
  if (!taxiCancelArmed) {
    taxiCancelArmed = true;
    elTaxiCancel.textContent = cancelConfirmText();
    elTaxiCancel.classList.add("armed");
    clearTimeout(taxiCancelTimer);
    taxiCancelTimer = setTimeout(() => {
      taxiCancelArmed = false;
      elTaxiCancel.textContent = "Cancel";
      elTaxiCancel.classList.remove("armed");
    }, 3500);
    return;
  }
  taxiCancelArmed = false;
  clearTimeout(taxiCancelTimer);
  elTaxiCancel.textContent = "Cancel";
  elTaxiCancel.classList.remove("armed");
  try {
    const res = await apiReq("POST", "/api/contracts/cancel");
    if (res.contracts) state.contracts = res.contracts;
    state.contractLive = null;
    renderContracts();
    syncJobWaypoint(false);
    updateMapBottomCard();
    updateDynamicIsland();
  } catch (err) {
    showNotif("Cancel Failed", err.message, "!");
  }
});

document.getElementById("ride-route-btn").addEventListener("click", () => {
  syncJobWaypoint(true);
  openScreen("maps");
  recenterMap();
});

document.getElementById("msg-thread-back").addEventListener("click", closeMessageThread);
document.getElementById("quest-route-btn").addEventListener("click", () => {
  syncJobWaypoint(true);
  openScreen("maps");
  recenterMap();
});

let questCancelArmed = false;
let questCancelTimer = null;
const elQuestCancel = document.getElementById("quest-cancel-btn");
elQuestCancel.addEventListener("click", async () => {
  if (!questCancelArmed) {
    questCancelArmed = true;
    elQuestCancel.textContent = "Confirm?";
    elQuestCancel.classList.add("armed");
    clearTimeout(questCancelTimer);
    questCancelTimer = setTimeout(() => {
      questCancelArmed = false;
      elQuestCancel.textContent = "Cancel";
      elQuestCancel.classList.remove("armed");
    }, 3500);
    return;
  }
  questCancelArmed = false;
  clearTimeout(questCancelTimer);
  elQuestCancel.textContent = "Cancel";
  elQuestCancel.classList.remove("armed");
  try {
    const res = await apiReq("POST", "/api/quests/cancel");
    if (res.messages) state.messages = res.messages;
    renderContracts();
    renderMessages();
    syncJobWaypoint(false);
    updateMapBottomCard();
    updateDynamicIsland();
  } catch (err) {
    showNotif("Cancel Failed", err.message, "!");
  }
});

let rideCancelArmed = false;
let rideCancelTimer = null;
const elRideCancel = document.getElementById("ride-cancel-btn");
elRideCancel.addEventListener("click", async () => {
  if (!rideCancelArmed) {
    rideCancelArmed = true;
    elRideCancel.textContent = cancelConfirmText();
    elRideCancel.classList.add("armed");
    clearTimeout(rideCancelTimer);
    rideCancelTimer = setTimeout(() => {
      rideCancelArmed = false;
      elRideCancel.textContent = "Cancel";
      elRideCancel.classList.remove("armed");
    }, 3500);
    return;
  }
  rideCancelArmed = false;
  clearTimeout(rideCancelTimer);
  elRideCancel.textContent = "Cancel";
  elRideCancel.classList.remove("armed");
  try {
    const res = await apiReq("POST", "/api/contracts/cancel");
    if (res.contracts) state.contracts = res.contracts;
    state.contractLive = null;
    syncJobWaypoint(false);
    renderContracts();
    updateDynamicIsland();
  } catch (err) {
    showNotif("Cancel Failed", err.message, "!");
  }
});

let jobCancelArmed = false;
let jobCancelTimer = null;
const elJobCancel = document.getElementById("job-cancel-btn");
elJobCancel.addEventListener("click", async () => {
  if (!jobCancelArmed) {
    jobCancelArmed = true;
    elJobCancel.textContent = cancelConfirmText();
    elJobCancel.classList.add("armed");
    clearTimeout(jobCancelTimer);
    jobCancelTimer = setTimeout(() => {
      jobCancelArmed = false;
      elJobCancel.textContent = "Cancel";
      elJobCancel.classList.remove("armed");
    }, 3500);
    return;
  }
  jobCancelArmed = false;
  clearTimeout(jobCancelTimer);
  elJobCancel.textContent = "Cancel";
  elJobCancel.classList.remove("armed");
  try {
    const res = await apiReq("POST", "/api/contracts/cancel");
    if (res.contracts) state.contracts = res.contracts;
    state.contractLive = null;
    syncJobWaypoint(false);
    renderContracts();
    updateDynamicIsland();
  } catch (err) {
    showNotif("Cancel Failed", err.message, "!");
  }
});

document.getElementById("svc-btn-decline").addEventListener("click", () => respondServiceOffer(false));
document.getElementById("svc-btn-accept").addEventListener("click", () => respondServiceOffer(true));

// Keyboard support when viewed standalone in a desktop browser
if (!isShell) {
  window.addEventListener("keydown", (ev) => {
    if (ev.target && (ev.target.tagName === "INPUT" || ev.target.tagName === "TEXTAREA")) return;
    const map = {
      ArrowUp: "up",
      ArrowDown: "down",
      ArrowLeft: "left",
      ArrowRight: "right",
      Enter: "select",
      Backspace: "back",
      Escape: "back",
    };
    if (map[ev.key]) {
      state.mouseActive = false;
      ev.preventDefault();
      handlePhoneNav(map[ev.key]);
    }
  });
  window.addEventListener("mousemove", () => {
    if (!state.mouseActive) {
      state.mouseActive = true;
      renderFocus();
    }
  });
}

// --- Telemetry & POI Rendering ---
function renderNearestPoiList() {
  if (state.placesOpen) renderPlacesList();
}

function updateDynamicIsland() {
  const island = document.getElementById("dynamic-island");
  const diText = document.getElementById("di-text");
  const t = state.telemetry;
  if (!island || !diText || !state.wsConnected || !t || !t.connected || !t.car) {
    island?.classList.remove("warn-amber", "warn-red", "fuel-hold", "repair-hold", "job-hold");
    return;
  }
  const pb = state.economyStatus?.pending_blitzer;
  if (t.status === "LIVE" && pb) {
    island.classList.remove("warn-amber", "fuel-hold", "repair-hold", "job-hold");
    island.classList.add("warn-red");
    diText.textContent = `⚠ ${pb.speed_limit_kmh} · ${Number(pb.remaining_sec || 0).toFixed(1)}s`;
    return;
  }
  const rLive = state.rentals?.live;
  if (rLive?.off_zone_warned) {
    island.classList.remove("warn-amber", "fuel-hold", "repair-hold", "job-hold");
    island.classList.add("warn-red");
    diText.textContent = `⚠ RETURN RENTAL · ${Math.max(0, Number(rLive.off_zone_countdown_sec || 0))}s`;
    return;
  }
  const cl = state.contractLive;
  if (t.status === "LIVE" && cl?.vehicle_locked && cl?.in_zone) {
    island.classList.remove("warn-red", "fuel-hold", "repair-hold", "job-hold");
    island.classList.add("warn-amber");
    diText.textContent = isCareerType(cl.job_type) ? "🔒 Switch car" : "🔒 Owned car req.";
    return;
  }
  if (t.status === "LIVE" && cl?.in_zone && cl.dwell_sec > 0) {
    island.classList.remove("warn-amber", "warn-red", "fuel-hold", "repair-hold");
    island.classList.add("job-hold");
    const ico =
      cl.job_type === "taxi"
        ? "🏁"
        : cl.job_type === "passenger"
        ? "🧑"
        : hasStopList(cl.job_type)
        ? state.contracts?.active?.icon || "🛠"
        : "📦";
    diText.textContent = `${ico} ${cl.dwell_sec.toFixed(1)} / ${(cl.dwell_required_sec || 1.5).toFixed(1)}s`;
    return;
  }
  const nl = state.nordschleife?.live;
  const sectionName =
    cl?.stage === "on_lap"
      ? cl.current_section || nl?.current_section || ""
      : nl?.current_section || "";
  if (t.status === "LIVE" && cl?.job_type === "taxi" && cl.stage === "on_lap" && cl.lap_armed) {
    island.classList.remove("warn-amber", "warn-red", "fuel-hold", "repair-hold");
    island.classList.add("job-hold");
    diText.textContent = `🏁 ${sectionName || cl.stop_name || "Nordschleife"}`;
    return;
  }
  if (t.status === "LIVE" && sectionName && (nl?.on_track || nl?.armed || nl?.active)) {
    island.classList.remove("warn-amber", "warn-red", "fuel-hold", "repair-hold");
    island.classList.add("job-hold");
    diText.textContent = `🏁 ${sectionName}`;
    return;
  }
  const aq = state.messages?.active_quest;
  if (t.status === "LIVE" && aq && aq.kind !== "btg_lap") {
    island.classList.remove("warn-amber", "warn-red", "fuel-hold", "repair-hold");
    island.classList.add("job-hold");
    if (aq.target_name) diText.replaceChildren("★ ", noI18n(aq.target_name));
    else diText.textContent = `★ ${aq.title}`;
    return;
  }
  const fp = state.economyStatus?.fuel_pump;
  if (t.status === "LIVE" && fp) {
    island.classList.remove("warn-amber", "warn-red", "repair-hold", "job-hold");
    island.classList.add("fuel-hold");
    diText.textContent = `⛽ +${Number(fp.liters || 0).toFixed(1)} L · ${formatEur(fp.cost_eur, 2)}`;
    return;
  }
  const nb = state.economyStatus?.nearby_blitzer;
  if (t.status === "LIVE" && nb && !nb.on_cooldown) {
    island.classList.remove("fuel-hold", "repair-hold", "job-hold");
    island.classList.toggle("warn-red", Boolean(nb.over_limit));
    island.classList.toggle("warn-amber", !nb.over_limit);
    diText.textContent = `⚡ ${nb.speed_limit_kmh} · ${nb.distance_m}m`;
    return;
  }
  island.classList.remove("warn-amber", "warn-red", "fuel-hold", "repair-hold", "job-hold");
  const spd = Math.round(t.car.speed_kmh || 0);
  const isLive = t.status === "LIVE";
  diText.textContent = state.screen === "home" ? (isLive ? "AC EVO" : "PAUSED") : `${spd} km/h · ${t.car.gear_label}`;
}

function stripCameraPrefix(name) {
  const txt = String(name || "").trim();
  if (txt.toLowerCase().startsWith("blitzer ")) {
    return txt.slice(8).trim() || "Speed Camera";
  }
  return txt || "Speed Camera";
}

function resetGForcePeaks(notify = false) {
  state.gMeter.peaks = { brake: 0, accel: 0, left: 0, right: 0 };
  state.gMeter.trail = [];
  if (notify) {
    showNotif("G-Force Meter", "Peak G values cleared for this run.", "⌖", 1800);
  }
}

function tickGForceMeter() {
  const gm = state.gMeter;
  if (!gm || !gm.active) return;
  const cvs = document.getElementById("pm-gmeter-canvas");
  if (!cvs || cvs.classList.contains("hidden")) return;

  // Fluid damped IMU smoothing from 20 Hz ACE physics up to 60 fps canvas frames
  const alpha = 0.13;
  gm.lat += (gm.targetLat - gm.lat) * alpha;
  gm.lon += (gm.targetLon - gm.lon) * alpha;
  if (Math.abs(gm.lat) < 0.004 && Math.abs(gm.targetLat) < 0.004) gm.lat = 0;
  if (Math.abs(gm.lon) < 0.004 && Math.abs(gm.targetLon) < 0.004) gm.lon = 0;
  const curMag = Math.hypot(gm.lat, gm.lon);
  gm.displayMag = (gm.displayMag || 0) + (curMag - (gm.displayMag || 0)) * 0.15;
  if (gm.displayMag < 0.02 && curMag < 0.02) gm.displayMag = 0;

  const last = gm.trail[gm.trail.length - 1];
  if (!last || Math.hypot(gm.lat - last[0], gm.lon - last[1]) > 0.015) {
    gm.trail.push([gm.lat, gm.lon]);
    if (gm.trail.length > 9) gm.trail.shift();
  } else if (gm.trail.length > 1 && Math.hypot(gm.lat, gm.lon) < 0.03) {
    gm.trail.shift();
  }

  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const cssSize = Math.max(70, Math.round(cvs.clientWidth || 86));
  const targetPx = Math.round(cssSize * dpr);
  if (cvs.width !== targetPx || cvs.height !== targetPx) {
    cvs.width = targetPx;
    cvs.height = targetPx;
  }
  const gCtx = cvs.getContext("2d");
  if (!gCtx) return;
  gCtx.save();
  gCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
  drawGForceMeterCanvas(gCtx, cssSize, gm);
  gCtx.restore();
}

function updateSpeedLimitHud() {
  const hud = document.getElementById("pm-speed-hud");
  if (!hud) return;

  const t = state.telemetry;
  const st = state.economyStatus || {};
  const pb = st.pending_blitzer;
  const nb = st.nearby_blitzer;
  const rl = st.road_limit;
  const camActive = Boolean(pb || (nb && !nb.on_cooldown));
  const show =
    isNavModeActive() &&
    !state.placesOpen &&
    Boolean(state.wsConnected && t && t.connected && t.car) &&
    Boolean(rl || camActive);

  hud.classList.toggle("hidden", !show);
  if (elPmAttrib) {
    elPmAttrib.classList.toggle("cam-active", show && camActive);
  }
  if (!show) {
    state.gMeter.active = false;
    return;
  }

  const recenterShown = !(pMap.follow && !pMap.overviewMode);
  const inspectShown = Boolean(state.inspectedPoi);
  hud.classList.toggle("above-recenter", recenterShown);
  hud.classList.toggle("above-inspect", inspectShown);

  const rawSpd = Math.max(0, Number(t.car.speed_kmh || 0));
  const dispSpd = Math.round(rawSpd);
  const isUnrestricted = !pb && !(nb && !nb.on_cooldown) && Boolean(rl?.unrestricted);
  const showGmeter = isUnrestricted || state.hudGmeterOverride;
  state.gMeter.active = showGmeter;
  state.gMeter.isUnrestricted = isUnrestricted;

  const limitKmh = pb
    ? Number(pb.speed_limit_kmh)
    : nb && !nb.on_cooldown
    ? Number(nb.speed_limit_kmh)
    : rl?.limit_kmh != null
    ? Number(rl.limit_kmh)
    : null;

  const tol = rawSpd < 100 ? 3 : Math.ceil(rawSpd * 0.03);
  const effSpd = Math.max(0, rawSpd - tol);
  const isOver = !isUnrestricted && limitKmh != null && Math.floor(effSpd - limitKmh) >= 1;

  const signEl = document.getElementById("pm-speed-sign");
  const valEl = document.getElementById("pm-sl-val");
  const unrestEl = document.getElementById("pm-sl-unrest");
  const gmEl = document.getElementById("pm-gmeter-canvas");
  const spdBox = document.getElementById("pm-sl-speed");
  const curEl = document.getElementById("pm-sl-cur");

  if (signEl) {
    signEl.classList.toggle("unrestricted", isUnrestricted);
    signEl.classList.toggle("gmeter", showGmeter);
    signEl.classList.toggle("over-limit", isOver && !showGmeter);
    signEl.classList.toggle("cam-danger", !showGmeter && Boolean(pb || (nb && !nb.on_cooldown && (isOver || nb.over_limit))));
    signEl.title = isUnrestricted
      ? "Live Nordschleife G-Force Meter"
      : showGmeter
      ? "Tap to switch back to Speed Limit sign"
      : "Tap to swap to live G-Force Meter";
  }
  if (valEl) {
    valEl.classList.toggle("hidden", showGmeter || isUnrestricted);
    if (!showGmeter && !isUnrestricted && limitKmh != null) {
      const txt = String(Math.round(limitKmh));
      valEl.textContent = txt;
      valEl.classList.toggle("three-digit", txt.length >= 3);
    }
  }
  if (unrestEl) {
    unrestEl.classList.add("hidden");
  }
  if (gmEl) {
    gmEl.classList.toggle("hidden", !showGmeter);
  }
  if (showGmeter) tickGForceMeter();
  if (curEl) curEl.textContent = String(dispSpd);
  if (spdBox) {
    spdBox.classList.toggle("over-limit", isOver);
    spdBox.classList.toggle("unrestricted", isUnrestricted);
  }

  const alertEl = document.getElementById("pm-cam-alert");
  const headEl = document.getElementById("pm-cam-head");
  const subEl = document.getElementById("pm-cam-sub");
  const barEl = document.getElementById("pm-cam-bar");
  const fillEl = document.getElementById("pm-cam-bar-fill");
  if (!alertEl) return;

  if (pb) {
    alertEl.classList.remove("hidden");
    alertEl.classList.add("danger");
    const rem = Math.max(0, Number(pb.remaining_sec || 0));
    const tot = Math.max(0.1, Number(pb.total_sec || 4));
    if (headEl) headEl.textContent = `BRAKE TO ${pb.speed_limit_kmh} · ${rem.toFixed(1)}s`;
    if (subEl) subEl.textContent = pb.clean_name || stripCameraPrefix(pb.camera_name);
    if (barEl) barEl.classList.remove("hidden");
    if (fillEl) fillEl.style.width = `${Math.max(0, Math.min(100, (rem / tot) * 100)).toFixed(1)}%`;
  } else if (nb && !nb.on_cooldown) {
    const danger = Boolean(isOver || nb.over_limit);
    alertEl.classList.remove("hidden");
    alertEl.classList.toggle("danger", danger);
    const dm = Math.max(0, Math.round(Number(nb.distance_m || 0)));
    if (headEl) headEl.textContent = `${danger ? "SLOW DOWN" : "CAMERA"} · ${dm} m`;
    if (subEl) subEl.textContent = nb.clean_name || stripCameraPrefix(nb.name);
    if (barEl) barEl.classList.add("hidden");
  } else {
    alertEl.classList.add("hidden");
    alertEl.classList.remove("danger");
    if (barEl) barEl.classList.add("hidden");
  }
}

function applyTelemetry(t) {
  state.telemetry = t;
  const dot = document.getElementById("di-dot");
  const diText = document.getElementById("di-text");
  dot.classList.remove("live", "pause", "off");

  if (!state.wsConnected || !t || !t.connected || !t.car) {
    dot.classList.add("off");
    document.getElementById("dynamic-island")?.classList.remove("warn-amber", "warn-red");
    diText.textContent = state.wsConnected ? "Waiting" : "Offline";
    document.getElementById("hero-sub").textContent = "EIFEL · WAITING FOR AC EVO";
    updateSpeedLimitHud();
    return;
  }

  const car = t.car;
  const isLive = t.status === "LIVE";
  dot.classList.add(isLive ? "live" : "pause");

  // Feed live 20 Hz G-forces (lateral X, longitudinal Z) into the circular G-Force Meter
  const modelKey = String(t.driver?.car_model || "");
  if (modelKey && state.gMeter.lastCar && modelKey !== state.gMeter.lastCar) {
    resetGForcePeaks(false);
  }
  if (modelKey) state.gMeter.lastCar = modelKey;
  const accG = Array.isArray(car.acc_g) ? car.acc_g : null;
  if (isLive && t.physics_valid !== false && accG && accG.length >= 3) {
    const rawLat = Number(accG[0]) || 0;
    const rawLon = Number(accG[2]) || 0;
    const gLat = Math.max(-3.6, Math.min(3.6, rawLat));
    const gLon = Math.max(-3.6, Math.min(3.6, rawLon));
    state.gMeter.targetLat = gLat;
    state.gMeter.targetLon = gLon;
    // Record genuine driving Peak G only when moving (>= 8 km/h) and ignoring wall-impact spikes
    if (Number(car.speed_kmh || 0) >= 8 && Math.hypot(rawLat, rawLon) <= 3.8) {
      const pk = state.gMeter.peaks;
      if (-gLon > pk.brake) pk.brake = -gLon;
      if (gLon > pk.accel) pk.accel = gLon;
      if (-gLat > pk.left) pk.left = -gLat;
      if (gLat > pk.right) pk.right = gLat;
    }
  } else {
    state.gMeter.targetLat = 0;
    state.gMeter.targetLon = 0;
  }

  const spd = Math.round(car.speed_kmh || 0);
  updateDynamicIsland();
  updateSpeedLimitHud();

  const hhmm = t.clock?.formatted ? t.clock.formatted.slice(0, 5) : "--:--";
  document.getElementById("sb-clock").textContent = hhmm;
  document.getElementById("hero-clock").textContent = hhmm;
  document.getElementById("hero-sub").textContent = `${(t.game?.track || "Eifel").toUpperCase()} · ${t.status}`;

  const fuelPct = Math.max(0, Math.min(100, Math.round((car.fuel_pct || 0) * 100)));
  const batt = document.getElementById("sb-batt-fill");
  batt.style.width = `${fuelPct}%`;
  batt.style.background = fuelPct < 15 ? "var(--red)" : fuelPct < 30 ? "var(--amber)" : "var(--green)";

  const dmgArr = Array.isArray(car.car_damage) ? car.car_damage : [0, 0, 0, 0, 0];
  const totalDmg = Math.min(100, Math.round(dmgArr[4] || 0));
  const hbOn = (car.handbrake || 0) > 0.25;
  const model = t.driver?.car_model || "Unknown Car";

  // Home widget card
  document.getElementById("hc-model").textContent = model;
  document.getElementById("hc-hb").classList.toggle("hidden", !hbOn);
  document.getElementById("hc-speed").textContent = String(spd);
  document.getElementById("hc-gear").textContent = car.gear_label || "N";
  document.getElementById("hc-fuel").textContent = `Fuel ${fuelPct}%`;
  document.getElementById("hc-dmg").textContent = `Dmg ${totalDmg}%`;
  document.getElementById("hc-fuel-bar").style.width = `${fuelPct}%`;

  // Map screen readout & live GPS waypoint trimming
  updateNavigationProgress(car);
  updateMapBottomCard();
  if (state.messages?.active_quest && (state.screen === "home" || state.screen === "messages")) {
    renderContractLive();
    renderQuestLive();
  }
  if (state.inspectedPoi) renderInspectCard();

  // Vehicle screen readout
  if (state.screen === "vehicle") {
    document.getElementById("veh-mode").textContent = t.driver?.drive_mode || "--";
    document.getElementById("veh-name").textContent = model;
    document.getElementById("veh-speed").textContent = String(spd);
    document.getElementById("veh-gear").textContent = car.gear_label || "N";
    const maxRpm = car.max_rpm > 1000 ? car.max_rpm : 9500;
    document.getElementById("veh-rpm").textContent = `${(car.rpms || 0).toLocaleString()} rpm`;
    document.getElementById("veh-rpm-bar").style.width = `${Math.min(100, ((car.rpms || 0) / maxRpm) * 100)}%`;
    document.getElementById("veh-fuel").textContent = `${(car.fuel || 0).toFixed(1)} / ${(car.max_fuel || 0).toFixed(0)} L`;
    document.getElementById("veh-fuel-bar").style.width = `${fuelPct}%`;
    document.getElementById("vf-ign").classList.toggle("on", Boolean(car.ignition_on));
    document.getElementById("vf-eng").classList.toggle("on", Boolean(car.engine_running));
    document.getElementById("vf-hb").classList.toggle("warn", hbOn);
    document.getElementById("veh-odo").textContent = `${(car.distance_km || 0).toFixed(1)} km`;
    for (let i = 0; i < 5; i++) {
      const pct = Math.max(0, Math.min(100, Math.round(dmgArr[i] || 0)));
      document.getElementById(`dmg-${i}`).style.width = `${pct}%`;
      document.getElementById(`dmg-v${i}`).textContent = `${pct}%`;
    }
    document.getElementById("veh-coords").textContent = `X ${car.x.toFixed(1)} · Y ${car.y.toFixed(1)} m · Z ${car.z.toFixed(1)}`;
    renderVehicleRecord();
  }
}

async function fetchVectors() {
  try {
    const data = await apiReq("GET", "/api/map/vectors");
    vectorMap.loadPayload(data);
  } catch {}
}

let httpFallbackTimer = null;
let httpFallbackActive = false;
let wsSocketOpen = false;
const WS_SILENCE_MS = 5000; // the server sends telemetry at least twice a second, also in menus and pause
let initSnapshotLoaded = false;
const HTTP_POLL_MS = 350;
const UNPAIRED_RETRY_MS = 10000; // old or missing pairing token: only a new QR scan helps
let unpaired = false;

function applyInitSnapshot(msg) {
  if (!msg || typeof msg !== "object") return;
  initSnapshotLoaded = true;
  setUnpaired(false); // the server talks to us again
  state.pois = msg.pois || [];
  if (msg.config?.pin_key) state.hotkeys.pin = msg.config.pin_key;
  if (msg.config?.map) {
    const norm = normalizeStyle(msg.config.map.style);
    mapLayer.setConfig({ ...msg.config.map, style: norm });
    state.mapStyle = norm;
  }
  if (msg.config?.overlay) {
    state.overlayCfg = { ...state.overlayCfg, ...msg.config.overlay };
    if (msg.config.overlay.phone_key) state.hotkeys.phone = msg.config.overlay.phone_key;
    if (msg.config.overlay.mouse_key) state.hotkeys.mouse = msg.config.overlay.mouse_key;
  }
  if (msg.economy) state.economy = msg.economy;
  if (msg.economy_status) state.economyStatus = msg.economy_status;
  if (msg.contracts) state.contracts = msg.contracts;
  state.contractLive = msg.contract_live || null;
  if (msg.nordschleife) mergeNordschleifeSnapshot(msg.nordschleife);
  if (msg.garage) mergeGarageSnapshot(msg.garage);
  if (msg.rentals) mergeRentalsSnapshot(msg.rentals);
  if (msg.trial !== undefined) applyTrial(msg.trial);
  if (msg.messages) state.messages = msg.messages;
  if (msg.carplay) applyCarPlaySnapshot(msg.carplay);
  renderNearestPoiList();
  renderEconomy();
  renderGarage();
  renderContracts();
  renderMessages();
  renderCarPlay();
  renderDriverProfile();
  renderServiceModal();
  updateSettingsUI();
  applyTelemetry(msg.telemetry);
  syncJobWaypoint(false);
}

function setUnpaired(on) {
  if (unpaired === on) return;
  unpaired = on;
  state.wsRetryMs = on ? UNPAIRED_RETRY_MS : 0; // read by connectWS
  document.getElementById("pair-hint")?.classList.toggle("hidden", !on);
  if (httpFallbackActive) {
    clearInterval(httpFallbackTimer);
    httpFallbackTimer = setInterval(pollHttpTelemetryOnce, on ? UNPAIRED_RETRY_MS : HTTP_POLL_MS);
  }
}

function stopHttpFallback() {
  httpFallbackActive = false;
  if (httpFallbackTimer !== null) {
    clearInterval(httpFallbackTimer);
    httpFallbackTimer = null;
  }
}

async function pollHttpTelemetryOnce() {
  if (wsSocketOpen && initSnapshotLoaded) {
    stopHttpFallback();
    return;
  }
  try {
    if (!initSnapshotLoaded) {
      const snap = await apiReq("GET", "/api/phone/sync");
      if (snap && snap.type === "init") {
        state.wsConnected = true;
        applyInitSnapshot(snap);
        return;
      }
    }
    const t = await apiReq("GET", "/api/telemetry");
    setUnpaired(false);
    if (t && typeof t === "object") {
      if (t.economy_status) state.economyStatus = t.economy_status;
      if (t.contract_live !== undefined) state.contractLive = t.contract_live;
      if (t.nordschleife_live) state.nordschleife.live = t.nordschleife_live;
      if (t.rental_live) {
        state.rentals.live = { ...state.rentals.live, ...t.rental_live };
        updateRentalLiveDom();
        renderContractLive();
      }
      state.wsConnected = true;
      applyTelemetry(t);
    }
  } catch (err) {
    // 403 is also used for a foreign origin or host name, only the pairing reason means "scan again"
    if (err?.status === 403 && /not paired/i.test(err.message)) setUnpaired(true);
    if (!wsSocketOpen) {
      state.wsConnected = false;
      applyTelemetry(null);
    }
  }
}

function startHttpFallback() {
  if (httpFallbackActive) return;
  httpFallbackActive = true;
  pollHttpTelemetryOnce();
  httpFallbackTimer = setInterval(pollHttpTelemetryOnce, unpaired ? UNPAIRED_RETRY_MS : HTTP_POLL_MS);
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws?client=phone${isShell ? "&shell=1" : ""}`);
  let opened = false;
  let lastMessageAt = 0;
  let lastCheckAt = 0;
  let watchdog = null;
  const fallbackGuard = setTimeout(() => {
    if (!opened && !initSnapshotLoaded) startHttpFallback();
  }, 1800);
  ws.addEventListener("open", () => {
    opened = true;
    wsSocketOpen = true;
    state.wsSend = (obj) => ws.readyState === WebSocket.OPEN && ws.send(JSON.stringify(obj));
    clearTimeout(fallbackGuard);
    state.wsConnected = true;
    stopHttpFallback();
    lastMessageAt = lastCheckAt = Date.now();
    watchdog = setInterval(() => {
      const now = Date.now();
      // Timer was asleep (phone locked, tab in background): give waiting messages time to arrive.
      if (now - lastCheckAt > 3000) lastMessageAt = now;
      lastCheckAt = now;
      if (now - lastMessageAt > WS_SILENCE_MS) {
        ws.close();
        onDropped(); // do not wait for the close event, a dead connection can delay it for long
      }
    }, 1000);
  });
  ws.addEventListener("message", (ev) => {
    lastMessageAt = Date.now();
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    switch (msg.type) {
      case "init":
        applyInitSnapshot(msg);
        nearbyJobs.onConnected();
        break;
      case "jobs_nearby":
        nearbyJobs.apply(msg.nearby);
        break;
      case "trial_live":
        if (msg.reset) state.trialSummary = null;
        applyTrial(msg.trial || null);
        break;
      case "trial_event":
        if (msg.summary) state.trialSummary = msg.summary;
        applyTrial(msg.trial || null);
        if (msg.event) {
          showNotif(
            msg.event.title || "Test Drive",
            msg.event.message || "",
            msg.event.icon || "🚗",
            3600,
            msg.event.variant === "danger" ? "blitzer" : msg.event.variant === "warn" ? "warn" : "default"
          );
        }
        break;
      case "telemetry":
        applyTelemetry(msg.telemetry);
        break;
      case "poi_created":
        state.pois = [msg.poi, ...state.pois.filter((p) => p.id !== msg.poi.id)];
        renderNearestPoiList();
        showNotif("POI Pinned", `${msg.poi.name} [${msg.poi.category}]`, "⌖", 3100, "default", true);
        break;
      case "poi_updated":
        state.pois = state.pois.map((p) => (p.id === msg.poi.id ? msg.poi : p));
        renderNearestPoiList();
        break;
      case "poi_deleted":
        state.pois = state.pois.filter((p) => p.id !== msg.id);
        renderNearestPoiList();
        break;
      case "pois_replaced":
        state.pois = msg.pois || [];
        renderNearestPoiList();
        break;
      case "economy_event":
        if (msg.economy) state.economy = msg.economy;
        renderEconomy();
        renderDriverProfile();
        if (msg.event) {
          const isBlitzer = msg.event.variant === "blitzer" || msg.event.kind === "blitzer";
          showNotif(
            msg.event.title || "EifelBank",
            msg.event.message || "",
            msg.event.icon || "€",
            isBlitzer ? 4200 : 3400,
            isBlitzer ? "blitzer" : "default"
          );
        }
        break;
      case "economy_updated":
        if (msg.economy) {
          state.economy = msg.economy;
          renderEconomy();
        }
        break;
      case "economy_status":
        if (msg.economy_status) {
          state.economyStatus = msg.economy_status;
          renderEconomyContext();
          updateDynamicIsland();
          updateSpeedLimitHud();
        }
        break;
      case "contracts_updated":
        if (msg.contracts) state.contracts = msg.contracts;
        if (msg.contract_live !== undefined) state.contractLive = msg.contract_live;
        renderContracts();
        syncJobWaypoint(false);
        break;
      case "rides_cooldown":
        if (state.contracts && msg.remaining_sec != null) {
          state.contracts.ride_refresh_remaining_sec = Math.max(0, Number(msg.remaining_sec) || 0);
          updateRideRefreshButton();
        }
        break;
      case "career_cooldown":
        if (state.contracts && msg.remaining_sec != null) {
          state.contracts.career_refresh_remaining_sec = Math.max(0, Number(msg.remaining_sec) || 0);
          updateGigRefreshButton();
        }
        break;
      case "taxi_cooldown":
        if (state.contracts && msg.remaining_sec != null) {
          state.contracts.taxi_refresh_remaining_sec = Math.max(0, Number(msg.remaining_sec) || 0);
          updateTaxiRefreshButton();
        }
        break;
      case "nordschleife_updated":
        if (msg.nordschleife) {
          mergeNordschleifeSnapshot(msg.nordschleife);
          renderTaxi();
          renderDriverProfile();
          renderServiceModal();
          updateMapBottomCard();
          updateDynamicIsland();
        }
        break;
      case "nordschleife_live":
        if (msg.live) {
          state.nordschleife.live = msg.live;
          renderNordschleifeLive();
          renderServiceModal();
          if (state.contracts?.active?.job_type === "taxi" || state.messages?.active_quest?.kind === "btg_lap") {
            syncJobWaypoint(false);
          }
          updateMapBottomCard();
          updateDynamicIsland();
        }
        break;
      case "nordschleife_event":
        if (msg.economy) {
          state.economy = msg.economy;
          renderEconomy();
        }
        if (msg.nordschleife) mergeNordschleifeSnapshot(msg.nordschleife);
        if ((msg.event?.kind === "exam_started" || msg.event?.kind === "lap_started") && state.waypoint && !state.waypoint.trackExitDirect) {
          clearWaypoint(false);
        }
        renderTaxi();
        renderDriverProfile();
        renderServiceModal();
        updateMapBottomCard();
        updateDynamicIsland();
        if (msg.event) {
          const isTaxiLap = Boolean(state.contracts?.active?.job_type === "taxi" && state.contracts.active.stage === "on_lap");
          if (!(isTaxiLap && (msg.event.kind === "lap_completed" || msg.event.kind === "lap_invalidated"))) {
            showNotif(
              msg.event.title || "Nordschleife",
              msg.event.message || "",
              msg.event.icon || "🏁",
              msg.event.just_unlocked ? 5000 : 3400,
              msg.event.variant === "danger" ? "blitzer" : "default"
            );
          }
        }
        break;
      case "contract_live":
        state.contractLive = msg.contract_live || null;
        renderContractLive();
        if (state.contracts?.active?.job_type === "taxi" || hasStopList(state.contracts?.active?.job_type)) {
          syncJobWaypoint(false);
        }
        updateMapBottomCard();
        updateDynamicIsland();
        break;
      case "contract_event":
        if (msg.economy) {
          state.economy = msg.economy;
          renderEconomy();
        }
        if (msg.contracts) state.contracts = msg.contracts;
        state.contractLive = msg.contract_live || null;
        if (msg.garage) {
          mergeGarageSnapshot(msg.garage);
          renderGarage();
        }
        renderContracts();
        renderDriverProfile();
        syncJobWaypoint(
          msg.event?.kind === "contract_picked_up" ||
            msg.event?.kind === "contract_lap_done" ||
            msg.event?.kind === "contract_stop_done"
        );
        updateMapBottomCard();
        updateDynamicIsland();
        if (msg.event) {
          showNotif(
            msg.event.title || "Contracts",
            msg.event.message || "",
            msg.event.icon || "📦",
            msg.event.kind === "contract_completed" ? 4200 : 3200,
            msg.event.variant === "danger" ? "blitzer" : "default"
          );
        }
        break;
      case "garage_updated":
        if (msg.garage) {
          mergeGarageSnapshot(msg.garage);
          renderGarage();
          renderContracts();
          renderDriverProfile();
          updateMapBottomCard();
          updateDynamicIsland();
        }
        if (msg.event) {
          showNotif(
            msg.event.title || "Garage",
            msg.event.message || "",
            msg.event.icon || "🔑",
            3200
          );
        }
        break;
      case "garage_status":
        if (msg.current) {
          state.garage.current = { ...state.garage.current, ...msg.current };
          renderGarageCurrent();
          if (state.screen === "garage") renderGarage();
          renderContracts();
          updateMapBottomCard();
          updateDynamicIsland();
        }
        break;
      case "rentals_updated":
        if (msg.economy) {
          state.economy = msg.economy;
          renderEconomy();
        }
        if (msg.rentals) {
          mergeRentalsSnapshot(msg.rentals);
          renderGarage();
          renderContractLive();
          updateMapBottomCard();
          updateDynamicIsland();
        }
        if (msg.event) {
          showNotif(
            msg.event.title || "EifelRentals",
            msg.event.message || "",
            msg.event.icon || "🔑",
            msg.event.variant === "blitzer" ? 4500 : 3400,
            msg.event.variant === "blitzer" ? "blitzer" : "default"
          );
        }
        break;
      case "rental_live":
        if (msg.live) {
          state.rentals.live = { ...state.rentals.live, ...msg.live };
          updateRentalLiveDom();
          renderContractLive();
          updateMapBottomCard();
          updateDynamicIsland();
        }
        break;
      case "map_config_updated":
        if (msg.map) {
          const norm = normalizeStyle(msg.map.style);
          mapLayer.setConfig({ ...msg.map, style: norm });
          state.mapStyle = norm;
          updateSettingsUI();
        }
        break;
      case "map_vectors_ready":
        fetchVectors();
        break;
      case "overlay_state":
        if (typeof msg.mouse_active === "boolean") {
          state.mouseActive = msg.mouse_active;
          if (!msg.mouse_active) cancelMapDrag();
        }
        if (typeof msg.game_active === "boolean") {
          state.overlayGameActive = msg.game_active;
          syncCarPlayGameFocus();
        }
        if (msg.hotkeys) state.hotkeys = { ...state.hotkeys, ...msg.hotkeys };
        if (msg.overlay) state.overlayCfg = { ...state.overlayCfg, ...msg.overlay };
        updateSettingsUI();
        nearbyJobs.onOverlayMode(msg.mode);
        break;
      case "carplay_updated":
        if (msg.carplay) {
          applyCarPlaySnapshot(msg.carplay);
          renderCarPlay();
        }
        break;
      case "carplay_control":
        if (isShell) handleRemoteCarPlayControl(msg);
        break;
      case "carplay_playback":
        if (!isShell && msg.playback) applyRemoteCarPlayPlayback(msg.playback);
        break;
      case "audio_host_state":
        state.remoteAudioHost = Boolean(msg.has_shell);
        if (!isShell && state.remoteAudioHost) stopLocalAudioSilent();
        renderCarPlay();
        break;
      case "phone_nav":
        if (msg.action) handlePhoneNav(msg.action);
        break;
      case "sound_cue":
        if (msg.cue) playSpeedTrapCue(msg.cue);
        break;
      case "phone_notif":
        showNotif(
          msg.title || "EifelOS",
          msg.message || "",
          msg.icon || "★",
          msg.duration_ms || 3200,
          msg.variant || "default"
        );
        break;
      case "messages_updated":
        if (msg.messages) state.messages = msg.messages;
        renderMessages();
        if (Array.isArray(msg.new_events) && msg.new_events.length) {
          const lastEv = msg.new_events[msg.new_events.length - 1];
          const cid = lastEv?.message?.contact_id;
          if (state.screen === "messages" && cid && state.selectedContactId === cid) {
            markThreadRead(cid);
          } else if (lastEv?.message?.body) {
            showNotif(
              `Message · ${lastEv.contact?.name || "Inbox"}`,
              lastEv.message.body.slice(0, 96),
              "💬",
              3600
            );
          }
        }
        break;
      case "quest_event":
        if (msg.messages) state.messages = msg.messages;
        if (msg.economy) {
          state.economy = msg.economy;
          renderEconomy();
        }
        renderContracts();
        renderMessages();
        renderDriverProfile();
        syncJobWaypoint(msg.event?.type === "quest_accepted" || msg.event?.type === "quest_progress");
        updateMapBottomCard();
        updateDynamicIsland();
        if (msg.event) {
          const qt = msg.event.type;
          const qObj = msg.event.quest || {};
          if (qt === "quest_completed") {
            showNotif(
              "Quest Complete!",
              `${qObj.title || "Special Quest"} (+${formatEur(msg.event.payout_eur || 0, 0)})`,
              "€",
              4200
            );
          } else if (qt === "quest_failed") {
            showNotif(
              "Quest Failed",
              msg.event.reason || qObj.title || "",
              "!",
              3800,
              "blitzer"
            );
          } else if (qt === "quest_progress") {
            showNotif(
              "Checkpoint Reached",
              `${msg.event.reached_stop} -> ${msg.event.next_stop}`,
              "★",
              3000
            );
          } else if (qt === "quest_notice" && msg.event.message) {
            showNotif(qObj.title || "Special Quest", msg.event.message, "★", 3400);
          }
        }
        break;
    }
  });
  let dropped = false;
  function onDropped() {
    if (dropped) return;
    dropped = true;
    clearTimeout(fallbackGuard);
    clearInterval(watchdog);
    wsSocketOpen = false;
    state.wsSend = null;
    state.wsConnected = false;
    startHttpFallback();
    setTimeout(connectWS, state.wsRetryMs || 1500);
  }
  ws.addEventListener("close", onDropped);
  ws.addEventListener("error", () => ws.close());
}

bindSpeedTrapControls();
bindGpsVoiceControls();
bindCarPlayEvents();
nearbyJobs.bind();
openScreen("home", { instant: true });
renderEconomy();
renderGarage();
renderContracts();
renderCarPlay();
renderDriverProfile();
updateModeStrip();
fetchVectors();
connectWS();
