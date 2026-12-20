/**
 * EifelOS — Web Audio Speed-Trap Sound Synthesizer (Radar Detector & Police Siren)
 */

import { ALERT_SOUND_LABELS, ALERT_SOUND_ORDER, apiReq } from "./formatters.js";

export function createAudioAlertsController({ state, isShell = false, updateSettingsUI, showNotif }) {
  let alertAudioCtx = null;
  let alertPreviewTimer = null;
  let alertVolSaveTimer = null;

  function getAlertAudioCtx() {
    const Ctor = window.AudioContext || window.webkitAudioContext;
    if (!Ctor) return null;
    if (!alertAudioCtx) {
      alertAudioCtx = new Ctor();
    }
    if (alertAudioCtx.state === "suspended") {
      alertAudioCtx.resume().catch(() => {});
    }
    return alertAudioCtx;
  }

  function getAlertGainScale() {
    const v = Number(state.overlayCfg.alert_volume ?? 0.75);
    if (!Number.isFinite(v) || v <= 0) return 0;
    // 75% matches default tuned gain (~1.0x); 100% boosts cleanly to 1.35x without clipping
    return Math.max(0, Math.min(1, v)) * 1.35;
  }

  function scheduleTone(ctx, startAt, freq0, freq1, durSec, peakGain, wave = "sine") {
    const scaledGain = peakGain * getAlertGainScale();
    if (scaledGain <= 0.0001) return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = wave;
    osc.frequency.setValueAtTime(freq0, startAt);
    if (freq1 !== freq0) {
      osc.frequency.exponentialRampToValueAtTime(Math.max(40, freq1), startAt + durSec);
    }
    const atk = Math.min(0.012, durSec * 0.25);
    gain.gain.setValueAtTime(0.0001, startAt);
    gain.gain.linearRampToValueAtTime(scaledGain, startAt + atk);
    gain.gain.exponentialRampToValueAtTime(0.0001, startAt + durSec);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(startAt);
    osc.stop(startAt + durSec + 0.02);
  }

  function scheduleShutterBurst(ctx, startAt, centerHz, durSec, peakGain) {
    const scaledGain = peakGain * getAlertGainScale();
    if (scaledGain <= 0.0001) return;
    const len = Math.max(128, Math.floor(ctx.sampleRate * durSec));
    const buf = ctx.createBuffer(1, len, ctx.sampleRate);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < len; i += 1) {
      const env = Math.pow(1 - i / len, 2.2);
      ch[i] = (Math.random() * 2 - 1) * env;
    }
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const flt = ctx.createBiquadFilter();
    flt.type = "bandpass";
    flt.frequency.setValueAtTime(centerHz, startAt);
    flt.Q.setValueAtTime(1.6, startAt);
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(scaledGain, startAt);
    src.connect(flt);
    flt.connect(gain);
    gain.connect(ctx.destination);
    src.start(startAt);
  }

  function scheduleSirenSweep(ctx, startAt, points, peakGain, cutoffHz = 2350) {
    const scaledGain = peakGain * getAlertGainScale();
    if (scaledGain <= 0.0001) return;
    const totalDur = points[points.length - 1][0];
    if (totalDur <= 0) return;
    const oscMain = ctx.createOscillator();
    const oscSub = ctx.createOscillator();
    const flt = ctx.createBiquadFilter();
    const gain = ctx.createGain();
    const subGain = ctx.createGain();

    // Filtered sawtooth + triangle blend gives classic American cruiser megaphone/bullhorn timbre
    oscMain.type = "sawtooth";
    oscSub.type = "triangle";
    flt.type = "lowpass";
    flt.frequency.setValueAtTime(cutoffHz, startAt);
    flt.Q.setValueAtTime(2.2, startAt);

    const fStart = Math.max(80, points[0][1]);
    oscMain.frequency.setValueAtTime(fStart, startAt);
    oscSub.frequency.setValueAtTime(fStart, startAt);
    for (let i = 1; i < points.length; i += 1) {
      const dt = points[i][0];
      const hz = Math.max(80, points[i][1]);
      oscMain.frequency.exponentialRampToValueAtTime(hz, startAt + dt);
      oscSub.frequency.exponentialRampToValueAtTime(hz, startAt + dt);
    }

    const atk = Math.min(0.025, totalDur * 0.15);
    const rel = Math.min(0.06, totalDur * 0.22);
    gain.gain.setValueAtTime(0.0001, startAt);
    gain.gain.linearRampToValueAtTime(scaledGain, startAt + atk);
    gain.gain.setValueAtTime(scaledGain, startAt + Math.max(atk, totalDur - rel));
    gain.gain.exponentialRampToValueAtTime(0.0001, startAt + totalDur);

    subGain.gain.setValueAtTime(0.55, startAt);
    oscMain.connect(flt);
    oscSub.connect(subGain);
    subGain.connect(flt);
    flt.connect(gain);
    gain.connect(ctx.destination);

    oscMain.start(startAt);
    oscSub.start(startAt);
    oscMain.stop(startAt + totalDur + 0.03);
    oscSub.stop(startAt + totalDur + 0.03);
  }

  function playSpeedTrapCue(cue, styleOverride = null, forcePreview = false) {
    // When PC overlay is running as the audio host, don't double-play radar sirens on a mounted companion phone
    if (!isShell && state.remoteAudioHost && !forcePreview) return;
    const style = styleOverride || (state.overlayCfg.sound_alerts === false ? "off" : state.overlayCfg.alert_sound || "radar");
    if (style === "off") return;
    if (!forcePreview && state.overlayCfg.sound_alerts === false) return;
    const ctx = getAlertAudioCtx();
    if (!ctx) return;
    const t0 = ctx.currentTime + 0.015;

    if (style === "siren") {
      if (cue === "radar_approach") {
        // Iconic US cruiser double "whoop-whoop" chirp
        scheduleSirenSweep(ctx, t0, [[0, 520], [0.15, 1380]], 0.085, 2300);
        scheduleSirenSweep(ctx, t0 + 0.21, [[0, 540], [0.16, 1440]], 0.09, 2350);
      } else if (cue === "radar_warn") {
        // Brisk American cruiser Yelp warning sweeps
        scheduleSirenSweep(
          ctx,
          t0,
          [
            [0, 620],
            [0.16, 1460],
            [0.32, 650],
            [0.48, 1480],
            [0.64, 660],
            [0.8, 1460],
            [0.98, 620],
          ],
          0.095,
          2450
        );
      } else if (cue === "radar_cleared") {
        // Soft cruiser radio squelch-confirm
        scheduleTone(ctx, t0, 660, 520, 0.12, 0.075, "sine");
        scheduleTone(ctx, t0 + 0.11, 880, 880, 0.14, 0.075, "sine");
      } else if (cue === "radar_flash") {
        // Classic US police cruiser wail arc + quick yelp tail
        scheduleSirenSweep(
          ctx,
          t0,
          [
            [0, 580],
            [0.52, 1490],
            [1.04, 620],
            [1.22, 1420],
            [1.42, 660],
          ],
          0.105,
          2500
        );
      }
      return;
    }

    // Default: "radar" — subtle Waze/Valentine double-pip + crisp mechanical camera shutter
    if (cue === "radar_approach") {
      scheduleTone(ctx, t0, 1760, 2093, 0.055, 0.085, "triangle");
      scheduleTone(ctx, t0 + 0.095, 1760, 2093, 0.055, 0.085, "triangle");
    } else if (cue === "radar_warn") {
      scheduleTone(ctx, t0, 1865, 2093, 0.05, 0.095, "triangle");
      scheduleTone(ctx, t0 + 0.085, 2093, 2349, 0.05, 0.1, "triangle");
      scheduleTone(ctx, t0 + 0.17, 2217, 2489, 0.06, 0.1, "triangle");
    } else if (cue === "radar_cleared") {
      scheduleTone(ctx, t0, 587.33, 587.33, 0.13, 0.085, "sine");
      scheduleTone(ctx, t0 + 0.11, 880.0, 880.0, 0.22, 0.095, "sine");
    } else if (cue === "radar_flash") {
      scheduleShutterBurst(ctx, t0, 2900, 0.032, 0.16);
      scheduleShutterBurst(ctx, t0 + 0.055, 2100, 0.044, 0.14);
      scheduleTone(ctx, t0 + 0.01, 190, 92, 0.095, 0.11, "sine");
    }
  }

  function bindSpeedTrapControls() {
    document.getElementById("set-alert-sound-btn")?.addEventListener("click", async () => {
      const cur = state.overlayCfg.sound_alerts === false ? "off" : String(state.overlayCfg.alert_sound || "radar");
      const idx = ALERT_SOUND_ORDER.indexOf(cur);
      const next = ALERT_SOUND_ORDER[(idx + 1) % ALERT_SOUND_ORDER.length];
      state.overlayCfg.alert_sound = next;
      state.overlayCfg.sound_alerts = next !== "off";
      updateSettingsUI();
      if (alertPreviewTimer !== null) {
        clearTimeout(alertPreviewTimer);
        alertPreviewTimer = null;
      }
      if (next === "off") {
        showNotif("Speed-Trap Sound", "Off — speed-trap alerts muted", "🔇", 2000);
      } else {
        const firstCue = next === "siren" ? "radar_approach" : "radar_warn";
        const secondDelay = next === "siren" ? 480 : 560;
        playSpeedTrapCue(firstCue, next, true);
        alertPreviewTimer = setTimeout(() => {
          alertPreviewTimer = null;
          playSpeedTrapCue("radar_flash", next, true);
        }, secondDelay);
        showNotif(
          "Speed-Trap Sound",
          next === "siren" ? "Police Siren — previewing chirp & wail" : `${ALERT_SOUND_LABELS[next]} — previewing alert & flash`,
          "🔊",
          2200
        );
      }
      await apiReq("POST", "/api/config/overlay", { alert_sound: next }).catch(() => {});
    });

    document.getElementById("set-alert-vol-slider")?.addEventListener("input", (ev) => {
      const pct = Math.max(0, Math.min(100, Number(ev.target.value) || 0));
      const next = Math.round(pct) / 100;
      state.overlayCfg.alert_volume = next;
      const valEl = document.getElementById("set-alert-vol-val");
      if (valEl) valEl.textContent = `${pct}%`;
      if (alertVolSaveTimer !== null) clearTimeout(alertVolSaveTimer);
      alertVolSaveTimer = setTimeout(() => {
        alertVolSaveTimer = null;
        apiReq("POST", "/api/config/overlay", { alert_volume: next }).catch(() => {});
      }, 150);
    });

    document.getElementById("set-alert-vol-slider")?.addEventListener("change", (ev) => {
      const pct = Math.max(0, Math.min(100, Number(ev.target.value) || 0));
      const next = Math.round(pct) / 100;
      state.overlayCfg.alert_volume = next;
      if (alertVolSaveTimer !== null) {
        clearTimeout(alertVolSaveTimer);
        alertVolSaveTimer = null;
      }
      apiReq("POST", "/api/config/overlay", { alert_volume: next }).catch(() => {});
      if (pct > 0 && state.overlayCfg.alert_sound !== "off" && state.overlayCfg.sound_alerts !== false) {
        playSpeedTrapCue("radar_approach", state.overlayCfg.alert_sound || "radar", true);
      }
    });
  }

  return { getAlertAudioCtx, playSpeedTrapCue, bindSpeedTrapControls };
}
