/**
 * EifelRP — Modular POI Pinning & Management Panel
 */

import { CATEGORY_STYLE } from "./radar.js";

export class PoiPanelWidget {
  constructor(api) {
    this.api = api;
    this.pois = [];
    this.car = null;
    this.selectedId = null;
    this.filter = "all";
    this.quickPin = { category: "landmark", speed_limit_kmh: null };

    this.elHotkeyBadge = document.getElementById("hotkey-badge");
    this.elHotkeyInline = document.getElementById("hotkey-inline");
    this.elPresetGrid = document.getElementById("preset-grid");
    this.elPinName = document.getElementById("pin-name-input");
    this.elBtnPinNow = document.getElementById("btn-pin-now");

    this.elEditorPanel = document.getElementById("poi-editor-panel");
    this.elEditorForm = document.getElementById("poi-editor-form");
    this.elBtnCloseEditor = document.getElementById("btn-close-editor");
    this.elBtnCenterPoi = document.getElementById("btn-center-poi");
    this.elBtnDeletePoi = document.getElementById("btn-delete-poi");

    this.elEditId = document.getElementById("edit-id");
    this.elEditName = document.getElementById("edit-name");
    this.elEditCategory = document.getElementById("edit-category");
    this.elEditRadius = document.getElementById("edit-radius");
    this.elEditSpeedLimit = document.getElementById("edit-speed-limit");
    this.elEditCoords = document.getElementById("edit-coords-ro");
    this.elEditNotes = document.getElementById("edit-notes");

    this.elFilter = document.getElementById("poi-filter");
    this.elList = document.getElementById("poi-list");
    this.elCountPill = document.getElementById("poi-count-pill");

    this._bindEvents();
  }

  _bindEvents() {
    this.elPresetGrid.addEventListener("click", async (ev) => {
      const btn = ev.target.closest(".preset-btn");
      if (!btn) return;
      const cat = btn.dataset.cat;
      const rawLim = btn.dataset.limit;
      const limit = rawLim ? Number(rawLim) : null;
      this.setQuickPinUI(cat, limit);
      await this.api.setQuickPin({ category: cat, speed_limit_kmh: limit });
    });

    this.elBtnPinNow.addEventListener("click", async () => {
      const name = this.elPinName.value.trim();
      await this.api.pinCurrent({
        name: name || null,
        category: this.quickPin.category,
        speed_limit_kmh: this.quickPin.speed_limit_kmh,
      });
      this.elPinName.value = "";
    });

    this.elPinName.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        this.elBtnPinNow.click();
      }
    });

    this.elFilter.addEventListener("change", () => {
      this.filter = this.elFilter.value;
      this.renderList();
    });

    this.elBtnCloseEditor.addEventListener("click", () => {
      this.selectedId = null;
      this.elEditorPanel.classList.add("hidden");
      this.api.onSelectChange?.(null);
      this.renderList();
    });

    this.elEditorForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const id = Number(this.elEditId.value);
      if (!id) return;
      const payload = {
        name: this.elEditName.value.trim(),
        category: this.elEditCategory.value,
        radius_m: Number(this.elEditRadius.value || 35),
        speed_limit_kmh: this.elEditSpeedLimit.value.trim() === "" ? null : Number(this.elEditSpeedLimit.value),
        notes: this.elEditNotes.value.trim(),
      };
      await this.api.updatePoi(id, payload);
    });

    this.elBtnCenterPoi.addEventListener("click", () => {
      const poi = this.pois.find((p) => p.id === this.selectedId);
      if (poi) this.api.onCenterPoi?.(poi);
    });

    this.elBtnDeletePoi.addEventListener("click", async () => {
      const id = Number(this.elEditId.value);
      if (!id) return;
      await this.api.deletePoi(id);
      this.selectedId = null;
      this.elEditorPanel.classList.add("hidden");
      this.api.onSelectChange?.(null);
    });
  }

  setHotkeyLabel(keyName) {
    if (this.elHotkeyBadge) this.elHotkeyBadge.textContent = `Global: ${keyName}`;
    if (this.elHotkeyInline) this.elHotkeyInline.textContent = keyName;
  }

  setQuickPinUI(category, speedLimit) {
    this.quickPin = { category, speed_limit_kmh: speedLimit ?? null };
    for (const btn of this.elPresetGrid.querySelectorAll(".preset-btn")) {
      const bCat = btn.dataset.cat;
      const bLim = btn.dataset.limit ? Number(btn.dataset.limit) : null;
      const match = bCat === category && bLim === (speedLimit ?? null);
      btn.classList.toggle("active", match);
    }
  }

  setPois(pois) {
    this.pois = pois;
    this.elCountPill.textContent = String(pois.length);
    if (this.selectedId != null) {
      const stillExists = pois.find((p) => p.id === this.selectedId);
      if (stillExists) {
        this._populateEditor(stillExists);
      } else {
        this.selectedId = null;
        this.elEditorPanel.classList.add("hidden");
      }
    }
    this.renderList();
  }

  setCar(car) {
    this.car = car;
    this._updateDistancesInPlace();
  }

  selectPoi(poi) {
    if (!poi) return;
    this.selectedId = poi.id;
    this._populateEditor(poi);
    this.elEditorPanel.classList.remove("hidden");
    this.renderList();
  }

  _populateEditor(poi) {
    this.elEditId.value = String(poi.id);
    this.elEditName.value = poi.name;
    this.elEditCategory.value = poi.category;
    this.elEditRadius.value = String(poi.radius_m ?? 35);
    this.elEditSpeedLimit.value = poi.speed_limit_kmh != null ? String(poi.speed_limit_kmh) : "";
    this.elEditCoords.value = `${poi.x.toFixed(1)}, ${poi.y.toFixed(1)}, ${poi.z.toFixed(1)}`;
    this.elEditNotes.value = poi.notes || "";
  }

  _distanceTo(poi) {
    if (!this.car) return null;
    return Math.hypot(poi.x - this.car.x, poi.z - this.car.z);
  }

  _formatDist(d) {
    if (d == null) return "--";
    return d >= 1000 ? `${(d / 1000).toFixed(2)} km` : `${Math.round(d)} m`;
  }

  renderList() {
    const filtered =
      this.filter === "all" ? this.pois : this.pois.filter((p) => p.category === this.filter);

    if (!filtered.length) {
      this.elList.innerHTML = `
        <div class="empty-state">
          No POIs${this.filter !== "all" ? ` in "${this.filter}"` : ""} yet.<br />
          Drive in Eifel Free Roam and press <strong>${this.elHotkeyInline.textContent}</strong> to pin locations.
        </div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    for (const poi of filtered) {
      const st = CATEGORY_STYLE[poi.category] || CATEGORY_STYLE.custom;
      const item = document.createElement("div");
      item.className = `poi-item${poi.id === this.selectedId ? " selected" : ""}`;
      item.dataset.id = String(poi.id);

      const limText = poi.speed_limit_kmh ? ` · ${poi.speed_limit_kmh} km/h` : "";
      const d = this._distanceTo(poi);

      item.innerHTML = `
        <span class="poi-dot" style="background:${st.color}"></span>
        <div class="poi-info">
          <div class="poi-name" data-no-i18n></div>
          <div class="poi-meta">${poi.category.toUpperCase()}${limText} · r=${poi.radius_m}m</div>
        </div>
        <div class="poi-dist" data-dist-id="${poi.id}">${this._formatDist(d)}</div>
      `;
      item.querySelector(".poi-name").textContent = poi.name;

      item.addEventListener("click", () => {
        this.selectPoi(poi);
        this.api.onSelectChange?.(poi.id);
      });
      frag.appendChild(item);
    }
    this.elList.innerHTML = "";
    this.elList.appendChild(frag);
  }

  _updateDistancesInPlace() {
    if (!this.car) return;
    for (const poi of this.pois) {
      const el = this.elList.querySelector(`[data-dist-id="${poi.id}"]`);
      if (el) el.textContent = this._formatDist(this._distanceTo(poi));
    }
  }
}
