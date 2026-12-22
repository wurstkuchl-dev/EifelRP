/**
 * EifelRP Career Edition - "Diagnostics" row in the phone settings (not part of upstream EifelRP).
 *
 * Opens /diagnose.html in a sheet above the phone, so radio, route and overlay keep running.
 * Leaving the settings screen (back or home, also in drive mode) closes it.
 */
(() => {
  "use strict";

  window.addEventListener("DOMContentLoaded", () => {
    const screen = document.getElementById("screen-settings");
    const reset = document.getElementById("set-reset-career-btn");
    const phone = document.getElementById("phone-screen");
    if (!screen || !reset || !phone) return;

    let sheet = null;
    const close = () => {
      sheet?.remove();
      sheet = null;
    };

    const row = document.createElement("button");
    row.className = "set-row nav-item";
    row.id = "set-diagnose-btn";
    const label = document.createElement("span");
    label.textContent = "Diagnostics";
    const arrow = document.createElement("strong");
    arrow.textContent = "›";
    row.append(label, arrow);
    reset.before(row);

    row.addEventListener("click", () => {
      close();
      sheet = document.createElement("div");
      sheet.id = "diagnose-sheet";
      sheet.style.cssText = "position:absolute;inset:38px 8px 8px 8px;z-index:30;display:flex;flex-direction:column;" +
        "background:#11141a;border:1px solid #2b3240;border-radius:18px;overflow:hidden";
      const done = document.createElement("button");
      done.type = "button";
      done.textContent = "Close";
      done.style.cssText = "padding:8px;border:0;border-bottom:1px solid #2b3240;background:#1b202a;color:#f4c83a;cursor:pointer";
      done.addEventListener("click", close);
      const frame = document.createElement("iframe");
      frame.src = "/diagnose.html?embed=1";
      frame.title = "Diagnostics";
      frame.allow = "clipboard-write";
      frame.style.cssText = "flex:1;width:100%;border:0";
      sheet.append(done, frame);
      phone.append(sheet);
    });

    new MutationObserver(() => {
      if (!screen.classList.contains("active")) close();
    }).observe(screen, { attributes: true, attributeFilter: ["class"] });
  });
})();
