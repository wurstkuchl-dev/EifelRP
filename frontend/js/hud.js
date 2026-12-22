/**
 * EifelRP — Modular Live Telemetry HUD Widget
 * Updates both the full dashboard topbar and the compact overlay pill.
 */

import { noI18n } from "./phone/formatters.js";

export class HudWidget {
  constructor() {
    this.elDot = document.getElementById("status-dot");
    this.elStatusText = document.getElementById("status-text");
    this.elSpeed = document.getElementById("hud-speed");
    this.elGear = document.getElementById("hud-gear");
    this.elRpm = document.getElementById("hud-rpm");
    this.elRpmBar = document.getElementById("hud-rpm-bar");
    this.elFuel = document.getElementById("hud-fuel");
    this.elFuelPct = document.getElementById("hud-fuel-pct");
    this.elFuelBar = document.getElementById("hud-fuel-bar");
    this.elCar = document.getElementById("hud-car");
    this.elTrack = document.getElementById("hud-track");
    this.elClock = document.getElementById("hud-clock");
    this.elHb = document.getElementById("hud-hb");
    this.elCoords = document.getElementById("hud-coords");
    this.elElev = document.getElementById("hud-elev");

    // Compact overlay elements
    this.ovSpeed = document.getElementById("ov-speed");
    this.ovGear = document.getElementById("ov-gear");
    this.ovFuel = document.getElementById("ov-fuel");
    this.ovHb = document.getElementById("ov-hb");
    this.ovNearest = document.getElementById("ov-nearest");
  }

  setConnectionState(wsConnected, telemetry) {
    this.elDot.classList.remove("live", "pause", "offline");
    if (!wsConnected) {
      this.elDot.classList.add("offline");
      this.elStatusText.textContent = "Backend disconnected — retrying…";
      return;
    }
    if (!telemetry || !telemetry.connected) {
      this.elStatusText.textContent = "Backend ready — waiting for AC EVO…";
      return;
    }
    const status = telemetry.status || "OFF";
    const ver = telemetry.game?.ac_version || "0.10";
    if (status === "LIVE") {
      this.elDot.classList.add("live");
      this.elStatusText.textContent = `ACE ${ver} · LIVE (${telemetry.game?.mode || "Free Roam"})`;
    } else if (status === "PAUSE") {
      this.elDot.classList.add("pause");
      this.elStatusText.textContent = `ACE ${ver} · PAUSED`;
    } else {
      this.elStatusText.textContent = `ACE ${ver} · ${status}`;
    }
  }

  update(telemetry, nearestPoiInfo) {
    if (!telemetry || !telemetry.connected || !telemetry.car) {
      this.elSpeed.textContent = "0";
      this.elGear.textContent = "N";
      this.elRpm.textContent = "0";
      this.elRpmBar.style.width = "0%";
      this.elFuel.textContent = "-- L";
      this.elFuelPct.textContent = "--%";
      this.elFuelBar.style.width = "0%";
      this.elCar.textContent = "Waiting for AC EVO…";
      this.elCoords.textContent = "X 0.0 · Z 0.0";
      this.elElev.textContent = "ELEV 0.0 m · HDG 0°";
      this.elHb.classList.remove("active");
      this.ovSpeed.textContent = "0";
      this.ovGear.textContent = "N";
      this.ovFuel.textContent = "-- L";
      this.ovHb.classList.add("hidden");
      return;
    }

    const car = telemetry.car;
    const speed = Math.round(car.speed_kmh || 0);
    const gear = car.gear_label || "N";
    const rpms = car.rpms || 0;
    const maxRpm = car.max_rpm > 1000 ? car.max_rpm : 9500;
    const rpmPct = Math.max(0, Math.min(100, (rpms / maxRpm) * 100));

    const fuel = Number(car.fuel || 0);
    const fuelPct = Math.max(0, Math.min(100, Number(car.fuel_pct || 0) * 100));
    const hbOn = Number(car.handbrake || 0) > 0.25;
    const hdgDeg = ((Math.round((car.heading || 0) * (180 / Math.PI)) % 360) + 360) % 360;

    this.elSpeed.textContent = String(speed);
    this.elGear.textContent = gear;
    this.elRpm.textContent = rpms.toLocaleString();
    this.elRpmBar.style.width = `${rpmPct.toFixed(1)}%`;

    this.elFuel.textContent = `${fuel.toFixed(1)} L`;
    this.elFuelPct.textContent = `${Math.round(fuelPct)}%`;
    this.elFuelBar.style.width = `${fuelPct.toFixed(1)}%`;

    this.elCar.textContent = telemetry.driver?.car_model || "Unknown Car";
    this.elTrack.textContent = telemetry.game?.track || "Eifel";
    this.elClock.textContent = telemetry.clock?.formatted || "--:--:--";
    this.elHb.classList.toggle("active", hbOn);

    this.elCoords.textContent = `X ${car.x.toFixed(1)} · Z ${car.z.toFixed(1)}`;
    this.elElev.textContent = `ELEV ${car.y.toFixed(1)} m · HDG ${hdgDeg}°`;

    // Overlay pill
    this.ovSpeed.textContent = String(speed);
    this.ovGear.textContent = gear;
    this.ovFuel.textContent = `${fuel.toFixed(1)} L`;
    this.ovHb.classList.toggle("hidden", !hbOn);

    if (nearestPoiInfo) {
      const distStr = nearestPoiInfo.dist >= 1000
        ? `${(nearestPoiInfo.dist / 1000).toFixed(2)} km`
        : `${Math.round(nearestPoiInfo.dist)} m`;
      this.ovNearest.replaceChildren(noI18n(nearestPoiInfo.poi.name), ` · ${distStr}`);
    } else {
      this.ovNearest.textContent = "No POIs pinned";
    }
  }
}
