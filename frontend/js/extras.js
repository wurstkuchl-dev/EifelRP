/**
 * EifelRP Career Edition - extra settings and the insurance card (not part of upstream EifelRP).
 *
 * Adds language and feature switches to the Settings screen (/api/extras) and shows the insurance
 * status in EifelBank (/api/insurance) while the bank is open.
 * Texts are English, lang_de.js translates them when they are displayed.
 */
(() => {
  "use strict";
  const POLL_MS = 2000;
  const LANGUAGES = { auto: "Automatic", de: "Deutsch", en: "English" };

  async function api(path, body) {
    const res = await fetch(path, body && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`${path}: ${res.status}`);
    return res.json();
  }

  async function setupSettings() {
    const list = document.querySelector("#screen-settings .set-list");
    if (!list || document.getElementById("set-extra-language")) return;
    let current = await api("/api/extras");

    const addRow = (key, label, text, next) => {
      const row = document.createElement("button");
      row.className = "set-row nav-item";
      row.id = `set-extra-${key}`;
      const name = document.createElement("span");
      const value = document.createElement("strong");
      name.textContent = label;
      value.textContent = text(current[key]);
      row.append(name, value);
      row.addEventListener("click", async () => {
        try {
          const before = current.language_active;
          current = await api("/api/extras", { [key]: next(current[key]) });
          value.textContent = text(current[key]);
          if (current.language_active !== before) location.reload();
        } catch (err) {
          console.error(err);
        }
      });
      return row;
    };

    const onOff = (on) => (on ? "ON" : "OFF");
    const codes = Object.keys(LANGUAGES);
    const rows = [
      addRow("language", "Language", (v) => LANGUAGES[v], (v) => codes[(codes.indexOf(v) + 1) % codes.length]),
      addRow("regular_guests", "Regular Guests", onOff, (v) => !v),
      addRow("insurance", "Insurance", onOff, (v) => !v),
    ];
    if (document.getElementById("set-extra-language")) return; // a parallel attempt was faster
    const first = list.querySelector(".set-info");
    if (first) first.after(...rows);
    else list.prepend(...rows);
  }

  function setupInsuranceCard() {
    const anchor = document.getElementById("bank-card");
    if (!anchor) return;

    const card = document.createElement("div");
    card.id = "insurance-card";
    card.className = "sum-group hidden";
    card.style.cssText = "margin-top:8px;flex-shrink:0;gap:5px";
    card.innerHTML = `
      <div class="sum-row">
        <span class="sum-row-name" data-f="cls"></span>
        <span class="sum-row-val" data-f="price"></span>
      </div>
      <div style="height:4px;border-radius:2px;background:rgba(255,255,255,.1);overflow:hidden">
        <div data-f="bar" style="height:100%;width:0;border-radius:2px"></div>
      </div>
      <div class="sum-row">
        <span class="sum-row-meta" data-f="left"></span>
        <span class="sum-row-meta" data-f="state"></span>
      </div>`;
    anchor.after(card);

    const field = (name) => card.querySelector(`[data-f="${name}"]`);
    const set = (name, text) => {
      // Write only on change, otherwise lang_de.js would translate again every time
      const el = field(name);
      if (el.dataset.src === text) return;
      el.dataset.src = text;
      el.textContent = text;
    };

    async function refresh() {
      if (anchor.offsetParent === null) return;
      try {
        const s = await api("/api/insurance");
        card.classList.toggle("hidden", !s.enabled);
        if (!s.enabled) return;
        set("cls", `Insurance · ${s.class} · ${s.percent}%`);
        set("price", `€${Math.round(s.premium_eur)}`);
        set("left", `Due in ${Number(s.km_left).toFixed(1)} km`);
        set("state", s.clean ? "Accident-free" : "Accident on record");
        const bar = field("bar");
        bar.style.width = `${Math.min(100, (1 - s.km_left / s.period_km) * 100)}%`;
        bar.style.background = s.clean ? "#4ade80" : "#f87171";
      } catch {
        // Server not reachable right now, the next attempt follows
      }
    }

    setInterval(refresh, POLL_MS);
    document.addEventListener("click", () => setTimeout(refresh, 50));
    refresh();
  }

  window.addEventListener("load", () => {
    // The server may not answer yet: retry a few times, and again whenever the settings are opened
    const trySettings = () => setupSettings().catch(console.error);
    trySettings();
    for (const ms of [2000, 6000, 15000]) setTimeout(trySettings, ms);
    document.addEventListener("click", (ev) => {
      if (ev.target.closest?.('[data-open="settings"]')) trySettings();
    });
    setupInsuranceCard();
  });
})();
