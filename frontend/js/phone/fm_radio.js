/**
 * EifelOS — FM Radio & GPS Local Station Discovery Controller
 */

import { apiReq, noI18n, setPlaceName } from "./formatters.js";

export function createFmRadioController({ state, isShell, showNotif, renderFocus, onGameBlur }) {
  const carplayAudio = document.getElementById("carplay-audio");
  let carplayStallTimer = null;
  let carplayVolSaveTimer = null;
  let lastPublishedPlaybackKey = "";
  let duckCurrent = 1.0;

  function isRemoteControlMode() {
    return !isShell && Boolean(state.remoteAudioHost);
  }

  function stopLocalAudioSilent() {
    clearCarPlayStallTimer();
    if (carplayAudio) {
      try {
        carplayAudio.pause();
        carplayAudio.removeAttribute("src");
        carplayAudio.load();
      } catch {}
    }
  }

  function publishPlaybackState(force = false) {
    if (!isShell) return;
    const cp = state.carplay;
    const st = cp.current
      ? {
          id: cp.current.id,
          name: cp.current.name,
          freq: cp.current.freq || "FM",
          city: cp.current.city || "",
          country: cp.current.country || "",
          genre: cp.current.genre || "",
          accent: cp.current.accent || "#38bdf8",
          stream_url: cp.current.stream_url || "",
          fallback_url: cp.current.fallback_url || "",
          distance_km: cp.current.distance_km,
        }
      : null;
    const payload = {
      status: cp.status || "idle",
      status_note: cp.statusNote || "",
      muted: Boolean(cp.muted),
      station: st,
      user_wants_play: Boolean(cp.userWantsPlay),
    };
    const key = JSON.stringify(payload);
    if (!force && key === lastPublishedPlaybackKey) return;
    lastPublishedPlaybackKey = key;
    apiReq("POST", "/api/carplay/playback", payload).catch(() => {});
  }

  function sendRemoteControl(payload) {
    stopLocalAudioSilent();
    apiReq("POST", "/api/carplay/control", payload).catch((err) => {
      showNotif("FM Radio Remote", err.message || "Could not reach PC audio", "!", 2400, "warn");
    });
  }

  function applyRemoteCarPlayPlayback(pb) {
    if (isShell || !pb || typeof pb !== "object") return;
    const cp = state.carplay;
    stopLocalAudioSilent();
    if (pb.station && typeof pb.station === "object") {
      cp.current = { ...pb.station };
    }
    if (typeof pb.status === "string") cp.status = pb.status;
    if (typeof pb.status_note === "string") cp.statusNote = pb.status_note;
    if (typeof pb.muted === "boolean") cp.muted = pb.muted;
    if (typeof pb.user_wants_play === "boolean") cp.userWantsPlay = pb.user_wants_play;
    renderCarPlay();
  }

  function handleRemoteCarPlayControl(cmd) {
    if (!isShell || !cmd || typeof cmd !== "object") return;
    const action = String(cmd.action || "").toLowerCase();
    if (action === "toggle") {
      toggleCarPlayPlayback();
    } else if (action === "play") {
      if (state.carplay.status !== "playing" && state.carplay.status !== "buffering") {
        toggleCarPlayPlayback();
      } else {
        publishPlaybackState(true);
      }
    } else if (action === "pause") {
      stopCarPlayAudio(false);
    } else if (action === "tune" && cmd.station && cmd.station.stream_url) {
      tuneCarPlayStation(cmd.station, true);
    } else if (action === "step") {
      stepCarPlayStation(Number(cmd.delta) || 1);
    } else if (action === "mute") {
      const nextMute = typeof cmd.muted === "boolean" ? cmd.muted : !state.carplay.muted;
      state.carplay.muted = nextMute;
      if (!nextMute && Number(state.carplay.config?.volume ?? 0) <= 0) {
        state.carplay.config.volume = 0.5;
        apiReq("POST", "/api/carplay/config", { volume: 0.5 }).catch(() => {});
      }
      applyCarPlayVolume();
      syncCarPlayVolumeControls();
      publishPlaybackState(true);
    }
  }
  let duckTarget = 1.0;
  let duckStart = 1.0;
  let duckStartMs = 0;
  let duckDurMs = 0;
  let duckRafId = null;

  const VOICE_DUCK_GAIN = 0.12;
  const VOICE_DUCK_DOWN_MS = 140;
  const VOICE_DUCK_UP_MS = 520;

  function clearCarPlayStallTimer() {
    if (carplayStallTimer !== null) {
      clearTimeout(carplayStallTimer);
      carplayStallTimer = null;
    }
  }

  function getAllKnownCarPlayStations() {
    const cp = state.carplay;
    return [
      ...(cp.presets || []),
      ...(cp.favorites || []),
      ...(cp.nearby || []),
      ...(cp.searchResults || []),
    ];
  }

  function findCarPlayStationById(id) {
    if (!id) return null;
    return getAllKnownCarPlayStations().find((s) => s && s.id === id) || null;
  }

  function isCarPlayFavorite(st) {
    if (!st) return false;
    const favs = state.carplay.favorites || [];
    const u = String(st.stream_url || "").toLowerCase();
    return favs.some((f) => f.id === st.id || (u && String(f.stream_url || "").toLowerCase() === u));
  }

  function getActiveCarPlayList() {
    const cp = state.carplay;
    if (cp.tab === "nearby") return cp.nearby || [];
    if (cp.tab === "search") return cp.searchResults || [];
    if (cp.tab === "saved") return cp.favorites || [];
    return cp.presets || [];
  }

  function _baseCarPlayVolume() {
    const cp = state.carplay;
    return cp.muted ? 0 : Math.max(0, Math.min(1, Number(cp.config?.volume ?? 0.55)));
  }

  function _stepDuckRamp(nowMs) {
    duckRafId = null;
    if (!carplayAudio) return;
    const elapsed = Math.max(0, nowMs - duckStartMs);
    const t = duckDurMs > 0 ? Math.min(1, elapsed / duckDurMs) : 1;
    // Smooth ease-out curve for natural automotive radio ducking
    const eased = 1 - (1 - t) * (1 - t);
    duckCurrent = duckStart + (duckTarget - duckStart) * eased;
    carplayAudio.volume = Math.max(0, Math.min(1, _baseCarPlayVolume() * duckCurrent));
    if (t < 1) {
      duckRafId = requestAnimationFrame(_stepDuckRamp);
    }
  }

  function applyCarPlayVolume(immediate = false) {
    if (!carplayAudio) return;
    const desiredDuck = state.gpsVoiceDucking ? VOICE_DUCK_GAIN : 1.0;
    const baseVol = _baseCarPlayVolume();
    if (immediate || typeof requestAnimationFrame !== "function" || Math.abs(desiredDuck - duckCurrent) < 0.005) {
      if (duckRafId !== null) {
        cancelAnimationFrame(duckRafId);
        duckRafId = null;
      }
      duckCurrent = desiredDuck;
      duckTarget = desiredDuck;
      carplayAudio.volume = Math.max(0, Math.min(1, baseVol * duckCurrent));
      return;
    }
    if (desiredDuck !== duckTarget || duckRafId === null) {
      duckStart = duckCurrent;
      duckTarget = desiredDuck;
      duckStartMs = performance.now();
      duckDurMs = desiredDuck < duckCurrent ? VOICE_DUCK_DOWN_MS : VOICE_DUCK_UP_MS;
      if (duckRafId === null) {
        duckRafId = requestAnimationFrame(_stepDuckRamp);
      }
    } else {
      // Live slider drag while already ducked/ramping
      carplayAudio.volume = Math.max(0, Math.min(1, baseVol * duckCurrent));
    }
  }

  function applyCarPlaySnapshot(snap) {
    if (!snap || typeof snap !== "object") return;
    const cp = state.carplay;
    if (typeof snap.remote_audio_host === "boolean") {
      state.remoteAudioHost = snap.remote_audio_host;
      if (isRemoteControlMode()) stopLocalAudioSilent();
    }
    if (Array.isArray(snap.presets)) cp.presets = snap.presets;
    if (Array.isArray(snap.favorites)) cp.favorites = snap.favorites;
    if (snap.config && typeof snap.config === "object") {
      cp.config = { ...cp.config, ...snap.config };
    }
    if (snap.gps && typeof snap.gps === "object") {
      cp.gps = { ...cp.gps, ...snap.gps };
    }
    if (snap.playback && typeof snap.playback === "object" && isRemoteControlMode()) {
      if (snap.playback.station) cp.current = { ...snap.playback.station };
      if (typeof snap.playback.status === "string") cp.status = snap.playback.status;
      if (typeof snap.playback.status_note === "string") cp.statusNote = snap.playback.status_note;
      if (typeof snap.playback.muted === "boolean") cp.muted = snap.playback.muted;
      if (typeof snap.playback.user_wants_play === "boolean") cp.userWantsPlay = snap.playback.user_wants_play;
    }
    if (!cp.current) {
      const saved = findCarPlayStationById(cp.config?.last_station_id);
      cp.current = saved || (cp.favorites && cp.favorites[0]) || (cp.presets && cp.presets[0]) || null;
    }
    applyCarPlayVolume();
    syncCarPlayGameFocus();
    if (isShell) publishPlaybackState(true);
  }

  function stopCarPlayAudio(markPausedByGame) {
    const cp = state.carplay;
    if (!markPausedByGame && isRemoteControlMode()) {
      cp.userWantsPlay = false;
      cp.status = "paused";
      cp.statusNote = "";
      renderCarPlay();
      sendRemoteControl({ action: "pause" });
      return;
    }
    stopLocalAudioSilent();
    if (markPausedByGame) {
      cp.pausedByGameFocus = true;
      cp.status = "auto_paused";
      cp.statusNote = "Paused while away from Eifel Free Roam";
    } else {
      cp.pausedByGameFocus = false;
      cp.userWantsPlay = false;
      cp.status = "paused";
      cp.statusNote = "";
    }
    renderCarPlay();
  }

  function startCarPlayStream(url, isFallback) {
    const cp = state.carplay;
    if (!carplayAudio || !url) return;
    clearCarPlayStallTimer();
    cp.status = "buffering";
    cp.statusNote = isFallback ? "Trying backup stream…" : "Tuning stream…";
    applyCarPlayVolume();
    try {
      carplayAudio.src = url;
    } catch {
      cp.status = "error";
      cp.statusNote = "Invalid stream URL";
      cp.userWantsPlay = false;
      renderCarPlay();
      return;
    }
    renderCarPlay();

    carplayStallTimer = setTimeout(() => {
      carplayStallTimer = null;
      if (cp.status !== "buffering" || !cp.userWantsPlay || cp.pausedByGameFocus) return;
      if (!cp.triedFallback && cp.current?.fallback_url) {
        cp.triedFallback = true;
        startCarPlayStream(cp.current.fallback_url, true);
      } else {
        cp.status = "error";
        cp.statusNote = "Stream timed out — tap Play to retry";
        cp.userWantsPlay = false;
        renderCarPlay();
      }
    }, 8500);

    const playPromise = carplayAudio.play();
    if (playPromise && typeof playPromise.catch === "function") {
      playPromise.catch((err) => {
        if (!cp.userWantsPlay || cp.pausedByGameFocus) return;
        if (err && err.name === "NotAllowedError") {
          clearCarPlayStallTimer();
          cp.status = "paused";
          cp.statusNote = isShell ? "Click ▶ once in Mouse Mode to start audio" : "Tap ▶ again to allow browser audio";
          cp.userWantsPlay = false;
          renderCarPlay();
          if (state.screen !== "carplay") showNotif("FM Radio", cp.statusNote, "♫", 2600);
        } else if (!cp.triedFallback && cp.current?.fallback_url) {
          cp.triedFallback = true;
          startCarPlayStream(cp.current.fallback_url, true);
        } else {
          clearCarPlayStallTimer();
          cp.status = "error";
          cp.statusNote = "Unable to connect — try another station";
          cp.userWantsPlay = false;
          renderCarPlay();
          if (state.screen !== "carplay") showNotif("FM Radio", cp.statusNote, "♫", 2600, "warn");
        }
      });
    }
  }

  function tuneCarPlayStation(station, autoPlay = true) {
    if (!station || !station.stream_url) return;
    const cp = state.carplay;
    cp.current = { ...station };
    cp.triedFallback = false;
    cp.statusNote = "";
    cp.config.last_station_id = station.id;
    apiReq("POST", "/api/carplay/config", { last_station_id: station.id }).catch(() => {});

    if (isRemoteControlMode()) {
      if (autoPlay) {
        cp.userWantsPlay = true;
        cp.status = "buffering";
        cp.statusNote = "Tuning on PC…";
        renderCarPlay();
        sendRemoteControl({ action: "tune", station });
      } else {
        renderCarPlay();
      }
      return;
    }

    if (autoPlay) {
      cp.userWantsPlay = true;
      cp.pausedByGameFocus = false;
      const gameOk = !isShell || state.overlayGameActive !== false;
      if (cp.config.auto_pause_outside_game && !gameOk) {
        stopCarPlayAudio(true);
        return;
      }
      startCarPlayStream(station.stream_url, false);
    } else {
      renderCarPlay();
    }
  }

  function toggleCarPlayPlayback() {
    const cp = state.carplay;
    if (isRemoteControlMode()) {
      const willStop = cp.status === "playing" || cp.status === "buffering";
      cp.status = willStop ? "paused" : "buffering";
      cp.statusNote = willStop ? "" : "Tuning on PC…";
      cp.userWantsPlay = !willStop;
      renderCarPlay();
      sendRemoteControl({ action: "toggle" });
      return;
    }
    if (cp.status === "playing" || cp.status === "buffering") {
      stopCarPlayAudio(false);
      return;
    }
    const target = cp.current || (cp.favorites && cp.favorites[0]) || (cp.presets && cp.presets[0]);
    if (!target) {
      showNotif("FM Radio", "Loading Eifel FM stations…", "♫", 2000);
      apiReq("GET", "/api/carplay")
        .then((res) => {
          applyCarPlaySnapshot(res);
          renderCarPlay();
          const st = state.carplay.current || (state.carplay.presets && state.carplay.presets[0]);
          if (st) tuneCarPlayStation(st, true);
        })
        .catch((err) => {
          showNotif("FM Radio Offline", err.message || "Could not load stations.", "!", 2600, "warn");
        });
      return;
    }
    tuneCarPlayStation(target, true);
  }

  function stepCarPlayStation(delta) {
    const cp = state.carplay;
    let list = getActiveCarPlayList();
    if (!list.length) list = cp.presets || [];
    if (!list.length) {
      if (isRemoteControlMode()) {
        sendRemoteControl({ action: "step", delta });
      }
      return;
    }
    const curId = cp.current?.id;
    let idx = list.findIndex((s) => s.id === curId);
    if (idx < 0) idx = delta > 0 ? 0 : list.length - 1;
    else idx = (idx + delta + list.length) % list.length;
    tuneCarPlayStation(list[idx], true);
  }

  function syncCarPlayGameFocus() {
    const cp = state.carplay;
    if (!isShell) return;
    const gameOk = state.overlayGameActive !== false;
    if (!gameOk && typeof onGameBlur === "function") onGameBlur();
    if (cp.config?.auto_pause_outside_game && !gameOk) {
      if (cp.userWantsPlay && !cp.pausedByGameFocus) {
        stopCarPlayAudio(true);
      }
    } else if (cp.pausedByGameFocus && cp.userWantsPlay && cp.current) {
      cp.pausedByGameFocus = false;
      startCarPlayStream(cp.current.stream_url, false);
    }
  }

  async function syncCarPlayNearby() {
    const cp = state.carplay;
    if (cp.nearbyLoading) return;
    cp.nearbyLoading = true;
    renderCarPlay();
    try {
      const res = await apiReq("GET", "/api/carplay/nearby?radius_km=65");
      cp.nearby = Array.isArray(res.stations) ? res.stations : [];
      cp.nearbyLoaded = true;
      const rad = Math.round(Number(res.radius_km || 65));
      const tag = res.live_gps ? "Near Car GPS" : "Near Nürburg";
      cp.nearbyMeta = res.error
        ? `Offline — ${cp.nearby.length} Eifel FM presets`
        : `${tag} (${rad} km) · ${cp.nearby.length} stations`;
      if (typeof res.lat === "number" && typeof res.lon === "number") {
        cp.gps = { lat: res.lat, lon: res.lon, live: Boolean(res.live_gps) };
      }
    } catch (err) {
      cp.nearbyMeta = err.message || "Nearby sync failed";
    } finally {
      cp.nearbyLoading = false;
      renderCarPlay();
    }
  }

  async function runCarPlaySearch(rawQuery) {
    const cp = state.carplay;
    const q = String(rawQuery || "").trim();
    cp.searchQuery = q;
    if (!q) {
      cp.searchResults = [];
      cp.searchPlace = null;
      cp.searchError = "";
      renderCarPlay();
      return;
    }
    cp.searchLoading = true;
    cp.searchError = "";
    renderCarPlay();
    try {
      const res = await apiReq("GET", `/api/carplay/search?q=${encodeURIComponent(q)}&geocode=1`);
      cp.searchResults = Array.isArray(res.stations) ? res.stations : [];
      cp.searchPlace = res.place || null;
      cp.searchError = res.error || "";
    } catch (err) {
      cp.searchResults = [];
      cp.searchPlace = null;
      cp.searchError = err.message || "Search failed";
    } finally {
      cp.searchLoading = false;
      renderCarPlay();
    }
  }

  async function toggleCarPlayFavorite(station) {
    if (!station || !station.stream_url) return;
    const fav = isCarPlayFavorite(station);
    try {
      if (fav) {
        const existing = (state.carplay.favorites || []).find(
          (f) => f.id === station.id || String(f.stream_url || "").toLowerCase() === String(station.stream_url || "").toLowerCase()
        );
        const delId = existing ? existing.id : station.id;
        const res = await apiReq("DELETE", `/api/carplay/favorites/${encodeURIComponent(delId)}`);
        if (res.carplay) applyCarPlaySnapshot(res.carplay);
        showNotif("FM Radio", `Removed ${station.name}`, "☆", 2200);
      } else {
        const res = await apiReq("POST", "/api/carplay/favorites", station);
        if (res.carplay) applyCarPlaySnapshot(res.carplay);
        showNotif("FM Radio Saved", `${station.name} added to Saved`, "★", 2200);
      }
      renderCarPlay();
    } catch (err) {
      showNotif("FM Radio", err.message || "Could not update favorite", "!", 2600, "warn");
    }
  }

  async function saveCustomCarPlayStation() {
    const nameIn = document.getElementById("cp-custom-name");
    const urlIn = document.getElementById("cp-custom-url");
    const name = String(nameIn?.value || "").trim();
    const url = String(urlIn?.value || "").trim();
    if (!name || (!url.startsWith("https://") && !url.startsWith("http://"))) {
      showNotif("Custom Stream", "Enter a station name and https:// stream URL.", "!", 2800, "warn");
      return;
    }
    try {
      const res = await apiReq("POST", "/api/carplay/favorites", {
        name,
        stream_url: url,
        freq: "WEB",
        city: "Custom",
        genre: "Custom Stream",
        accent: "#a855f7",
        source: "custom",
      });
      if (res.carplay) applyCarPlaySnapshot(res.carplay);
      if (nameIn) nameIn.value = "";
      if (urlIn) urlIn.value = "";
      state.carplay.customOpen = false;
      state.carplay.tab = "saved";
      if (res.station) tuneCarPlayStation(res.station, true);
      else renderCarPlay();
    } catch (err) {
      showNotif("Custom Stream", err.message || "Could not save stream", "!", 2800, "warn");
    }
  }

  function syncCarPlayVolumeControls() {
    const cp = state.carplay;
    const volPct = Math.round((cp.muted ? 0 : Number(cp.config?.volume ?? 0.55)) * 100);
    const icon = cp.muted || volPct === 0 ? "🔇" : volPct < 45 ? "🔉" : "🔊";
    for (const sid of ["cp-vol-slider", "cpm-vol-slider"]) {
      const sl = document.getElementById(sid);
      if (sl && document.activeElement !== sl) sl.value = String(volPct);
    }
    for (const pid of ["cp-vol-pct", "cpm-vol-pct"]) {
      const el = document.getElementById(pid);
      if (el) el.textContent = `${volPct}%`;
    }
    for (const mid of ["cp-mute-btn", "cpm-mute-btn"]) {
      const btn = document.getElementById(mid);
      if (btn) btn.textContent = icon;
    }
  }

  function setCarPlayVolumeFromPct(rawPct) {
    const pct = Math.max(0, Math.min(100, Number(rawPct) || 0));
    const vol = Math.round(pct) / 100;
    const wasMuted = Boolean(state.carplay.muted);
    state.carplay.muted = pct === 0;
    state.carplay.config.volume = vol;
    applyCarPlayVolume();
    syncCarPlayVolumeControls();
    if (isRemoteControlMode() && wasMuted !== state.carplay.muted) {
      sendRemoteControl({ action: "mute", muted: state.carplay.muted });
    }
    if (carplayVolSaveTimer !== null) clearTimeout(carplayVolSaveTimer);
    carplayVolSaveTimer = setTimeout(() => {
      carplayVolSaveTimer = null;
      apiReq("POST", "/api/carplay/config", { volume: vol }).catch(() => {});
    }, 260);
  }

  function toggleCarPlayMute() {
    state.carplay.muted = !state.carplay.muted;
    if (isRemoteControlMode()) {
      syncCarPlayVolumeControls();
      sendRemoteControl({ action: "mute", muted: state.carplay.muted });
      return;
    }
    if (!state.carplay.muted && Number(state.carplay.config?.volume ?? 0) <= 0) {
      state.carplay.config.volume = 0.5;
      apiReq("POST", "/api/carplay/config", { volume: 0.5 }).catch(() => {});
    }
    applyCarPlayVolume();
    syncCarPlayVolumeControls();
    if (isShell) publishPlaybackState(true);
  }

  function renderCarPlay() {
    const cp = state.carplay;
    const st = cp.current || (cp.presets && cp.presets[0]) || null;
    const isPlaying = cp.status === "playing";
    const isBuf = cp.status === "buffering";
    const isAutoPaused = cp.status === "auto_paused";
    const isErr = cp.status === "error";

    // 1. Home Screen Mini Player Bar
    const miniBar = document.getElementById("home-carplay-bar");
    const cpmTitle = document.getElementById("cpm-title");
    const cpmSub = document.getElementById("cpm-sub");
    const cpmPlay = document.getElementById("cpm-play-btn");
    if (miniBar) miniBar.classList.toggle("playing", isPlaying);
    if (cpmTitle) setPlaceName(cpmTitle, st?.name, "FM Radio");
    if (cpmSub) {
      if (isPlaying) {
        const freqPart = st?.freq ? `${st.freq} · ` : "";
        setPlaceName(cpmSub, `${freqPart}${st?.city || st?.genre || "LIVE"}`);
      } else if (isBuf) {
        cpmSub.textContent = "Tuning live stream…";
      } else if (isAutoPaused) {
        cpmSub.textContent = "Auto-paused off-game";
      } else if (isErr) {
        cpmSub.textContent = cp.statusNote || "Signal lost · Tap to retry";
      } else {
        cpmSub.textContent = st ? `${st.freq || "FM"} · Tap ▶ to listen` : "Eifel FM · Local GPS Sync";
      }
    }
    if (cpmPlay) cpmPlay.textContent = isPlaying || isBuf ? "⏸" : "▶";

    // 2. FM Radio Screen Header & Now Playing Card
    const pill = document.getElementById("cp-status-pill");
    if (pill) {
      pill.classList.remove("live", "buffering", "error");
      if (isPlaying) {
        pill.textContent = "ON AIR";
        pill.classList.add("live");
      } else if (isBuf) {
        pill.textContent = "TUNING";
        pill.classList.add("buffering");
      } else if (isAutoPaused) {
        pill.textContent = "AUTO-PAUSE";
        pill.classList.add("buffering");
      } else if (isErr) {
        pill.textContent = "NO SIGNAL";
        pill.classList.add("error");
      } else {
        pill.textContent = cp.status === "paused" ? "PAUSED" : "STANDBY";
      }
    }

    const nowCard = document.getElementById("cp-now-card");
    if (nowCard) {
      nowCard.classList.toggle("playing", isPlaying);
      const accent = st?.accent || "#0ea5e9";
      nowCard.style.setProperty("--cp-glow", `${accent}44`);
    }
    const freqEl = document.getElementById("cp-freq-badge");
    const locEl = document.getElementById("cp-loc-badge");
    const favBtn = document.getElementById("cp-fav-btn");
    const nameEl = document.getElementById("cp-now-name");
    const subEl = document.getElementById("cp-now-sub");
    const playBtn = document.getElementById("cp-play-btn");
    if (freqEl) setPlaceName(freqEl, st?.freq || "FM");
    if (locEl) {
      const locParts = [];
      if (st?.city) locParts.push(st.city);
      if (typeof st?.distance_km === "number") locParts.push(`${st.distance_km.toFixed(0)} km`);
      if (st?.city) setPlaceName(locEl, locParts.join(" · "));
      else locEl.textContent = locParts.join(" · ") || "Eifel";
    }
    if (favBtn) {
      const saved = isCarPlayFavorite(st);
      favBtn.textContent = saved ? "★" : "☆";
      favBtn.classList.toggle("saved", saved);
    }
    if (nameEl) setPlaceName(nameEl, st?.name, "Select a Station");
    if (subEl) {
      const hostTag = isRemoteControlMode() ? " · PC Audio" : "";
      subEl.textContent = cp.statusNote
        ? cp.statusNote
        : st
        ? `${st.genre || "Live Radio"}${isPlaying ? " · Streaming live" : " · Ready to tune"}${hostTag}`
        : "Pick Eifel FM, Nearby GPS, or Search";
    }
    if (playBtn) playBtn.textContent = isPlaying || isBuf ? "⏸" : "▶";

    syncCarPlayVolumeControls();

    const apBtn = document.getElementById("cp-autopause-btn");
    if (apBtn) {
      const on = Boolean(cp.config?.auto_pause_outside_game);
      apBtn.textContent = `Auto-Pause: ${on ? "ON" : "OFF"}`;
      apBtn.classList.toggle("on", on);
    }
    const gpsChip = document.getElementById("cp-gps-chip");
    if (gpsChip) {
      gpsChip.textContent = cp.gps?.live
        ? `GPS · ${Number(cp.gps.lat).toFixed(3)}N, ${Number(cp.gps.lon).toFixed(3)}E`
        : "GPS · Nürburg (Eifel)";
    }

    // 3. Tabs & Contextual Sub-Bars
    document.querySelectorAll(".cp-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.cpTab === cp.tab);
    });
    const nearBar = document.getElementById("cp-nearby-bar");
    const nearInfo = document.getElementById("cp-nearby-info");
    const nearBtn = document.getElementById("cp-nearby-sync-btn");
    if (nearBar) nearBar.classList.toggle("hidden", cp.tab !== "nearby");
    if (nearInfo) nearInfo.textContent = cp.nearbyLoading ? "Scanning nearby transmitters…" : cp.nearbyMeta || "Tap Sync GPS for local stations";
    if (nearBtn) nearBtn.disabled = cp.nearbyLoading;

    const searchBar = document.getElementById("cp-search-bar");
    const searchHint = document.getElementById("cp-search-hint");
    const customForm = document.getElementById("cp-custom-form");
    if (searchBar) searchBar.classList.toggle("hidden", cp.tab !== "search");
    if (customForm) customForm.classList.toggle("hidden", !cp.customOpen);
    if (searchHint) {
      if (cp.searchLoading) searchHint.textContent = `Searching "${cp.searchQuery}"…`;
      else if (cp.searchError) searchHint.textContent = cp.searchError;
      else if (cp.searchPlace) searchHint.textContent = `Local GPS match: ${cp.searchPlace.label}${cp.searchPlace.country_code ? `, ${cp.searchPlace.country_code}` : ""}`;
      else searchHint.textContent = "Try your city, ZIP, or a genre (e.g. Austin, Köln, Rock)";
    }

    // 4. Station List
    const listEl = document.getElementById("cp-station-list");
    if (!listEl) return;
    listEl.innerHTML = "";
    const items = getActiveCarPlayList();
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "mini-empty";
      if (cp.tab === "nearby") {
        empty.textContent = cp.nearbyLoading ? "Scanning live radio towers near your car…" : "Tap Sync GPS to discover stations around your position.";
      } else if (cp.tab === "search") {
        empty.textContent = cp.searchLoading
          ? "Searching global & local stations…"
          : cp.searchQuery
          ? `No playable HTTPS streams matched "${cp.searchQuery}". Try another city or genre.`
          : "Enter your city, ZIP code, station name, or genre above.";
      } else if (cp.tab === "saved") {
        empty.textContent = "Tap ☆ on any station to save it here for quick tuning.";
      } else {
        empty.textContent = "Loading Eifel FM stations…";
      }
      listEl.appendChild(empty);
      return;
    }

    for (const item of items) {
      const active = Boolean(cp.current && cp.current.id === item.id);
      const saved = isCarPlayFavorite(item);
      const row = document.createElement("div");
      row.className = `cp-st-row${active ? " active" : ""}`;

      const mainBtn = document.createElement("button");
      mainBtn.className = "cp-st-main nav-item";
      const freq = document.createElement("span");
      freq.className = "cp-st-freq";
      freq.style.setProperty("--st-accent", item.accent || "#38bdf8");
      freq.textContent = item.freq || "FM";

      const body = document.createElement("div");
      body.className = "cp-st-body";
      const nm = document.createElement("div");
      nm.className = "cp-st-name";
      nm.replaceChildren(noI18n(active && isPlaying ? `♫ ${item.name}` : item.name));
      const sub = document.createElement("div");
      sub.className = "cp-st-sub";
      const meta = [];
      if (typeof item.distance_km === "number") meta.push(`${item.distance_km.toFixed(0)} km`);
      if (item.city) meta.push(item.city);
      if (item.genre) meta.push(item.genre);
      if (item.city || item.genre) setPlaceName(sub, meta.join(" · "));
      else sub.textContent = meta.join(" · ") || "Live Stream";
      body.append(nm, sub);

      mainBtn.append(freq, body);
      mainBtn.addEventListener("click", () => {
        if (active && (isPlaying || isBuf)) stopCarPlayAudio(false);
        else tuneCarPlayStation(item, true);
      });

      const fBtn = document.createElement("button");
      fBtn.className = `cp-st-fav${saved ? " saved" : ""}`;
      fBtn.title = saved ? "Remove from Saved" : "Save Station";
      fBtn.textContent = saved ? "★" : "☆";
      fBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        toggleCarPlayFavorite(item);
      });

      row.append(mainBtn, fBtn);
      listEl.appendChild(row);
    }
    if (state.screen === "carplay") renderFocus();
    if (isShell) publishPlaybackState(false);
  }

  function bindCarPlayEvents() {
    if (carplayAudio) {
      carplayAudio.addEventListener("playing", () => {
        clearCarPlayStallTimer();
        const cp = state.carplay;
        if (!cp.userWantsPlay || cp.pausedByGameFocus) return;
        cp.status = "playing";
        cp.statusNote = "";
        renderCarPlay();
      });
      carplayAudio.addEventListener("waiting", () => {
        const cp = state.carplay;
        if (!cp.userWantsPlay || cp.pausedByGameFocus) return;
        cp.status = "buffering";
        cp.statusNote = "Buffering…";
        renderCarPlay();
      });
      carplayAudio.addEventListener("error", () => {
        const cp = state.carplay;
        if (!cp.userWantsPlay || cp.pausedByGameFocus) return;
        if (!cp.triedFallback && cp.current?.fallback_url) {
          cp.triedFallback = true;
          startCarPlayStream(cp.current.fallback_url, true);
          return;
        }
        clearCarPlayStallTimer();
        cp.status = "error";
        cp.statusNote = "Stream unavailable — try another station";
        cp.userWantsPlay = false;
        renderCarPlay();
      });
    }

    document.getElementById("cpm-play-btn")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      toggleCarPlayPlayback();
    });
    document.getElementById("cpm-next-btn")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      stepCarPlayStation(1);
    });
    document.getElementById("cp-play-btn")?.addEventListener("click", toggleCarPlayPlayback);
    document.getElementById("cp-prev-btn")?.addEventListener("click", () => stepCarPlayStation(-1));
    document.getElementById("cp-next-btn")?.addEventListener("click", () => stepCarPlayStation(1));
    document.getElementById("cp-fav-btn")?.addEventListener("click", () => {
      if (state.carplay.current) toggleCarPlayFavorite(state.carplay.current);
    });
    document.getElementById("cp-mute-btn")?.addEventListener("click", toggleCarPlayMute);
    document.getElementById("cpm-mute-btn")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      toggleCarPlayMute();
    });
    document.getElementById("cp-vol-slider")?.addEventListener("input", (ev) => {
      setCarPlayVolumeFromPct(ev.target.value);
    });
    document.getElementById("cpm-vol-slider")?.addEventListener("input", (ev) => {
      ev.stopPropagation();
      setCarPlayVolumeFromPct(ev.target.value);
    });
    document.getElementById("cp-autopause-btn")?.addEventListener("click", () => {
      const nextVal = !Boolean(state.carplay.config?.auto_pause_outside_game);
      state.carplay.config.auto_pause_outside_game = nextVal;
      apiReq("POST", "/api/carplay/config", { auto_pause_outside_game: nextVal }).catch(() => {});
      syncCarPlayGameFocus();
      renderCarPlay();
    });
    document.querySelectorAll(".cp-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.cpTab || "eifel";
        state.carplay.tab = tab;
        state.focusIndex = 0;
        renderCarPlay();
        if (tab === "nearby" && !state.carplay.nearbyLoaded && !state.carplay.nearbyLoading) {
          syncCarPlayNearby();
        }
      });
    });
    document.getElementById("cp-nearby-sync-btn")?.addEventListener("click", syncCarPlayNearby);
    document.getElementById("cp-search-go-btn")?.addEventListener("click", () => {
      const inp = document.getElementById("cp-search-input");
      runCarPlaySearch(inp?.value || "");
    });
    document.getElementById("cp-search-input")?.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        runCarPlaySearch(ev.target.value || "");
      }
    });
    document.getElementById("cp-custom-toggle-btn")?.addEventListener("click", () => {
      state.carplay.customOpen = !state.carplay.customOpen;
      renderCarPlay();
    });
    document.getElementById("cp-custom-save-btn")?.addEventListener("click", saveCustomCarPlayStation);
  }

  return {
    applyCarPlayVolume,
    applyCarPlaySnapshot,
    applyRemoteCarPlayPlayback,
    handleRemoteCarPlayControl,
    stopLocalAudioSilent,
    syncCarPlayGameFocus,
    syncCarPlayNearby,
    renderCarPlay,
    bindCarPlayEvents,
  };
}
