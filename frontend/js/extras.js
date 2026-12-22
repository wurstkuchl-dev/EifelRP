/**
 * EifelRP Career Edition - extra settings (not part of upstream EifelRP).
 *
 * Adds language and feature switches to the Settings screen (/api/extras).
 * Texts are English, lang_de.js translates them when they are displayed.
 */
(() => {
  "use strict";
  const LANGUAGES = { auto: "Automatic", de: "Deutsch", en: "English" };
  // How a new release is handled at start (backend/update_apply.py): never, after asking, or unasked
  const UPDATES = { off: "OFF", ask: "Ask", auto: "Automatic" };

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
    const modes = Object.keys(UPDATES);
    const rows = [
      addRow("language", "Language", (v) => LANGUAGES[v], (v) => codes[(codes.indexOf(v) + 1) % codes.length]),
      addRow("regular_guests", "Regular Guests", onOff, (v) => !v),
      addRow("rival", "Rival", onOff, (v) => !v),
    ];
    if (current.updates in UPDATES) {
      rows.push(addRow("updates", "Updates", (v) => UPDATES[v] || v, (v) => modes[(modes.indexOf(v) + 1) % modes.length]));
    }
    if (document.getElementById("set-extra-language")) return; // a parallel attempt was faster
    const first = list.querySelector(".set-info");
    if (first) first.after(...rows);
    else list.prepend(...rows);
  }

  window.addEventListener("load", () => {
    // The server may not answer yet: retry a few times, and again whenever the settings are opened
    const trySettings = () => setupSettings().catch(console.error);
    trySettings();
    for (const ms of [2000, 6000, 15000]) setTimeout(trySettings, ms);
    document.addEventListener("click", (ev) => {
      if (ev.target.closest?.('[data-open="settings"]')) trySettings();
    });
  });
})();
