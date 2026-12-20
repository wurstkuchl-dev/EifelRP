/**
 * EifelOS — Turn-by-Turn GPS Voice Guidance Engine (Offline Neural OGG Packs + FM Radio Ducking)
 */

import {
  GPS_VOICE_CHOICES,
  GPS_VOICE_LABELS,
  apiReq,
  normalizeGpsVoiceChoice,
} from "./formatters.js";

export function createGpsVoiceController({
  state,
  isShell,
  getAlertAudioCtx,
  applyCarPlayVolume,
  updateSettingsUI,
  showNotif,
}) {
  let gpsVolSaveTimer = null;
  let gpsDuckReleaseTimer = null;

  function loadGpsVoices() {
    if (typeof window === "undefined" || !window.speechSynthesis) {
      state.gpsVoiceAvailable = [];
      return;
    }
    const all = window.speechSynthesis.getVoices() || [];
    if (all.length) state.gpsVoiceAvailable = all;
  }

  if (typeof window !== "undefined" && window.speechSynthesis) {
    loadGpsVoices();
    if (typeof window.speechSynthesis.addEventListener === "function") {
      window.speechSynthesis.addEventListener("voiceschanged", loadGpsVoices);
    }
  }

  function pickSystemGpsVoice(wantFemale) {
    if (!state.gpsVoiceAvailable.length) loadGpsVoices();
    const list = state.gpsVoiceAvailable;
    if (!list.length) return null;
    const femaleHints = ["zira", "hazel", "aria", "jenny", "sonia", "susan", "eva", "katja", "female"];
    const maleHints = ["david", "mark", "george", "guy", "ryan", "christopher", "stefan", "male"];
    const hints = wantFemale ? femaleHints : maleHints;
    const eng = list.filter((v) => String(v.lang || "").toLowerCase().startsWith("en"));
    const pool = eng.length ? eng : list;
    for (const h of hints) {
      const hit = pool.find((v) => String(v.name || "").toLowerCase().includes(h));
      if (hit) return hit;
    }
    return pool[0];
  }

  function getGpsVoiceStyleLabel() {
    const key = normalizeGpsVoiceChoice(state.overlayCfg.gps_voice_name);
    return GPS_VOICE_LABELS[key] || GPS_VOICE_LABELS.female;
  }

  function setCarPlayVoiceDuck(ducked, immediate = false) {
    const next = Boolean(ducked);
    if (state.gpsVoiceDuckTimer !== null) {
      clearTimeout(state.gpsVoiceDuckTimer);
      state.gpsVoiceDuckTimer = null;
    }
    if (gpsDuckReleaseTimer !== null) {
      clearTimeout(gpsDuckReleaseTimer);
      gpsDuckReleaseTimer = null;
    }
    if (next) {
      if (!state.gpsVoiceDucking) {
        state.gpsVoiceDucking = true;
        applyCarPlayVolume();
      }
      return;
    }
    if (immediate) {
      if (state.gpsVoiceDucking) {
        state.gpsVoiceDucking = false;
        applyCarPlayVolume();
      }
      return;
    }
    // Brief 180 ms release tail prevents awkward volume pumping across chained callouts
    if (state.gpsVoiceDucking) {
      gpsDuckReleaseTimer = setTimeout(() => {
        gpsDuckReleaseTimer = null;
        if (!state.gpsVoiceSources.length && !state.gpsVoiceActiveUtterance) {
          state.gpsVoiceDucking = false;
          applyCarPlayVolume();
        }
      }, 180);
    }
  }

  function stopNeuralGpsSources() {
    for (const src of state.gpsVoiceSources) {
      try {
        src.onended = null;
        src.stop();
        src.disconnect();
      } catch {
        // ignore already-stopped nodes
      }
    }
    state.gpsVoiceSources = [];
  }

  function cancelGpsVoice() {
    state.gpsVoicePlayGen += 1;
    stopNeuralGpsSources();
    state.gpsVoiceActiveUtterance = null;
    setCarPlayVoiceDuck(false, true);
    try {
      if (typeof window !== "undefined" && window.speechSynthesis) {
        window.speechSynthesis.cancel();
      }
    } catch {
      // ignore speechSynthesis errors on unsupported hosts
    }
  }

  function isOnActiveNordschleifeLap() {
    if (state.nordschleife?.live?.armed || state.nordschleife?.live?.active) return true;
    if (state.waypoint?.trackExitDirect) return true;
    const act = state.contracts?.active;
    if (act?.job_type === "taxi" && act.stage === "on_lap") {
      return Boolean(state.contractLive?.lap_armed || state.taxiGateClearedJobId === act.id);
    }
    return false;
  }

  async function fetchDecodedGpsClip(ctx, pack, clipKey) {
    const cacheKey = `${pack}/${clipKey}`;
    if (state.gpsClipCache.has(cacheKey)) {
      return state.gpsClipCache.get(cacheKey);
    }
    const resp = await fetch(`/audio/gps/${pack}/${clipKey}.ogg`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const arr = await resp.arrayBuffer();
    const decoded = await ctx.decodeAudioData(arr);
    state.gpsClipCache.set(cacheKey, decoded);
    return decoded;
  }

  function speakGpsSystem(msg, vol, wantFemale, gen) {
    if (typeof window === "undefined" || !window.speechSynthesis || typeof SpeechSynthesisUtterance === "undefined") {
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(msg);
      const voice = pickSystemGpsVoice(wantFemale);
      if (voice) {
        utt.voice = voice;
        utt.lang = voice.lang || "en-US";
      } else {
        utt.lang = "en-US";
      }
      utt.volume = vol;
      utt.rate = 1.04;
      utt.pitch = 1.0;

      state.gpsVoiceActiveUtterance = utt;
      setCarPlayVoiceDuck(true);
      const safetyMs = Math.max(4200, Math.min(12000, msg.length * 105 + 2200));
      state.gpsVoiceDuckTimer = setTimeout(() => {
        state.gpsVoiceDuckTimer = null;
        if (state.gpsVoicePlayGen === gen) {
          state.gpsVoiceActiveUtterance = null;
          setCarPlayVoiceDuck(false);
        }
      }, safetyMs);

      const finish = () => {
        if (state.gpsVoiceActiveUtterance === utt) {
          state.gpsVoiceActiveUtterance = null;
          setCarPlayVoiceDuck(false);
        }
      };
      utt.onend = finish;
      utt.onerror = finish;
      window.speechSynthesis.speak(utt);
    } catch {
      setCarPlayVoiceDuck(false);
    }
  }

  async function playGpsNeuralClips(pack, clipKeys, fallbackText, vol, gen) {
    const ctx = getAlertAudioCtx();
    if (!ctx) {
      speakGpsSystem(fallbackText, vol, pack !== "male", gen);
      return;
    }
    try {
      setCarPlayVoiceDuck(true);
      if (ctx.state === "suspended") await ctx.resume();
      const buffers = await Promise.all(clipKeys.map((k) => fetchDecodedGpsClip(ctx, pack, k)));
      if (gen !== state.gpsVoicePlayGen) return;

      stopNeuralGpsSources();
      const gain = ctx.createGain();
      const targetGain = Math.max(0, Math.min(1.18, vol * 1.15));
      const startAt = ctx.currentTime + 0.085;
      gain.gain.setValueAtTime(0.001, Math.max(ctx.currentTime, startAt - 0.01));
      gain.gain.linearRampToValueAtTime(targetGain, startAt + 0.008);
      gain.connect(ctx.destination);

      let t = startAt;
      const sources = [];
      for (let i = 0; i < buffers.length; i++) {
        const buf = buffers[i];
        const key = clipKeys[i];
        const nextKey = clipKeys[i + 1] || "";
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(gain);
        src.start(t);
        sources.push(src);
        let gap = 0.028;
        if (key.startsWith("d_")) gap = 0.018;
        else if (key === "c_then") gap = 0.015;
        else if (nextKey === "c_then") gap = 0.055;
        t += buf.duration + gap;
      }
      gain.gain.setValueAtTime(targetGain, Math.max(startAt + 0.01, t - 0.012));
      gain.gain.linearRampToValueAtTime(0.001, t + 0.015);
      state.gpsVoiceSources = sources;
      setCarPlayVoiceDuck(true);

      const totalMs = Math.max(800, Math.round((t - ctx.currentTime) * 1000) + 320);
      state.gpsVoiceDuckTimer = setTimeout(() => {
        state.gpsVoiceDuckTimer = null;
        if (state.gpsVoicePlayGen === gen) {
          stopNeuralGpsSources();
          setCarPlayVoiceDuck(false);
        }
      }, totalMs);

      const lastSrc = sources[sources.length - 1];
      if (lastSrc) {
        lastSrc.onended = () => {
          if (state.gpsVoicePlayGen === gen) {
            state.gpsVoiceSources = [];
            setCarPlayVoiceDuck(false);
          }
        };
      }
    } catch {
      if (gen === state.gpsVoicePlayGen) {
        speakGpsSystem(fallbackText, vol, pack !== "male", gen);
      }
    }
  }

  function speakGps(text, opts = {}) {
    const msg = String(text || "").trim();
    const clips = Array.isArray(opts.clips) ? opts.clips.filter(Boolean) : [];
    if (!msg && !clips.length) return;

    const forcePreview = Boolean(opts.forcePreview);
    // Avoid double-echoing GPS voice on a mounted companion phone while the PC overlay audio host is active
    if (!isShell && state.remoteAudioHost && !forcePreview) return;
    if (!forcePreview) {
      if (state.overlayCfg.gps_voice === false) return;
      if (isShell && state.overlayGameActive === false) return;
      if (isOnActiveNordschleifeLap()) return;
      const stCode = Number(state.telemetry?.status_code ?? 2);
      if (state.telemetry?.connected && stCode !== 2 && stCode !== 3) return;
    }
    const vol = Math.max(0, Math.min(1, Number(state.overlayCfg.gps_voice_volume ?? 0.85)));
    if (vol <= 0.01) return;

    const nowMs = performance.now();
    if (!forcePreview && !opts.urgent && nowMs - state.gpsVoiceLastSpeakMs < 1400) return;
    state.gpsVoiceLastSpeakMs = nowMs;

    const choice = normalizeGpsVoiceChoice(opts.voiceNameOverride || state.overlayCfg.gps_voice_name);
    const gen = ++state.gpsVoicePlayGen;
    stopNeuralGpsSources();
    state.gpsVoiceActiveUtterance = null;
    try {
      window.speechSynthesis?.cancel?.();
    } catch {
      // ignore
    }

    if ((choice === "female" || choice === "male") && clips.length) {
      playGpsNeuralClips(choice, clips, msg, vol, gen);
    } else {
      speakGpsSystem(msg, vol, choice !== "system_male" && choice !== "male", gen);
    }
  }

  function resetGpsVoiceForRoute(wp) {
    const key = wp
      ? `${wp.jobKey || "wp"}:${Math.round(Number(wp.x || 0) / 10)}:${Math.round(Number(wp.z || 0) / 10)}`
      : "";
    state.gpsVoiceRouteKey = key;
    state.gpsVoiceSpokenFar = new Set();
    state.gpsVoiceSpokenNear = new Set();
    state.gpsVoiceStartAnnounced = false;
    state.gpsVoiceApproachAnnounced = false;
    state.gpsVoiceLastUturnMs = 0;
    state.gpsVoiceNextNav = null;
  }

  function updateGpsVoiceBtn() {
    const btn = document.getElementById("pm-voice-btn");
    if (!btn) return;
    const on = state.overlayCfg.gps_voice !== false;
    document.getElementById("pm-voice-svg-on")?.classList.toggle("hidden", !on);
    document.getElementById("pm-voice-svg-off")?.classList.toggle("hidden", on);
    btn.classList.toggle("muted", !on);
    btn.title = on ? "GPS Voice ON — tap to mute" : "GPS Voice Muted — tap to enable";
  }

  async function toggleGpsVoiceSetting(fromMapBanner = false) {
    const next = state.overlayCfg.gps_voice === false;
    state.overlayCfg.gps_voice = next;
    updateSettingsUI();
    if (!next) {
      cancelGpsVoice();
      showNotif("GPS Voice", "Muted", "🔇", 1700);
    } else {
      speakGps("GPS voice guidance enabled.", { forcePreview: true, clips: ["s_enabled"] });
      if (fromMapBanner) showNotif("GPS Voice", "Voice guidance ON", "🔊", 1700);
    }
    await apiReq("POST", "/api/config/overlay", { gps_voice: next }).catch(() => {});
  }

  function bindGpsVoiceControls() {
    document.getElementById("pm-voice-btn")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      toggleGpsVoiceSetting(true);
    });
    document.getElementById("set-gps-voice-btn")?.addEventListener("click", () => {
      toggleGpsVoiceSetting(false);
    });
    document.getElementById("set-gps-voice-style-btn")?.addEventListener("click", async () => {
      const cur = normalizeGpsVoiceChoice(state.overlayCfg.gps_voice_name);
      const idx = GPS_VOICE_CHOICES.indexOf(cur);
      const next = GPS_VOICE_CHOICES[(idx + 1) % GPS_VOICE_CHOICES.length];
      state.overlayCfg.gps_voice_name = next;
      updateSettingsUI();
      speakGps("In 200 meters, turn right.", {
        forcePreview: true,
        voiceNameOverride: next,
        clips: ["s_preview"],
      });
      showNotif("GPS Voice", getGpsVoiceStyleLabel(), "🔊", 2000);
      await apiReq("POST", "/api/config/overlay", { gps_voice_name: next }).catch(() => {});
    });

    document.getElementById("set-gps-voice-vol-slider")?.addEventListener("input", (ev) => {
      const pct = Math.max(0, Math.min(100, Number(ev.target.value) || 0));
      const next = Math.round(pct) / 100;
      state.overlayCfg.gps_voice_volume = next;
      const valEl = document.getElementById("set-gps-voice-vol-val");
      if (valEl) valEl.textContent = `${pct}%`;
      if (gpsVolSaveTimer !== null) clearTimeout(gpsVolSaveTimer);
      gpsVolSaveTimer = setTimeout(() => {
        gpsVolSaveTimer = null;
        apiReq("POST", "/api/config/overlay", { gps_voice_volume: next }).catch(() => {});
      }, 150);
    });
    document.getElementById("set-gps-voice-vol-slider")?.addEventListener("change", (ev) => {
      const pct = Math.max(0, Math.min(100, Number(ev.target.value) || 0));
      const next = Math.round(pct) / 100;
      state.overlayCfg.gps_voice_volume = next;
      if (gpsVolSaveTimer !== null) {
        clearTimeout(gpsVolSaveTimer);
        gpsVolSaveTimer = null;
      }
      apiReq("POST", "/api/config/overlay", { gps_voice_volume: next }).catch(() => {});
      if (pct > 0) {
        speakGps("In 200 meters, turn right.", { forcePreview: true, clips: ["s_preview"] });
      }
    });
  }

  return {
    speakGps,
    cancelGpsVoice,
    resetGpsVoiceForRoute,
    getGpsVoiceStyleLabel,
    setCarPlayVoiceDuck,
    updateGpsVoiceBtn,
    bindGpsVoiceControls,
  };
}
