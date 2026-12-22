/**
 * EifelRP Career Edition — "Nearby" app, context line on every offer card, job marks on the map
 * (backend/nearby.py, not part of upstream EifelRP).
 *
 * Everything shown here comes from state.contracts.nearby. The server refreshes it while an offer
 * list is on screen; syncWatch() tells it when that is the case.
 */

import { apiReq, formatEur, setPlaceName } from "./formatters.js";

const MARKS_KEY = "eifelrp.jobMarks";
const APP_COLORS = { jobs: "#a855f7", rides: "#f59e0b", taxi: "#ef4444", gigs: "#14b8a6", messages: "#2563eb" };
const ACCEPT_TYPE = { jobs: "courier", rides: "passenger", taxi: "taxi", gigs: "career" };
const HOLD_MS = 8000; // rows keep their place this long after a touch or a scroll
const TAB_KEY = { jobs: "jobsTab", rides: "ridesTab", taxi: "taxiTab", gigs: "gigsTab" };

const perKm = (v) => `${formatEur(v, 2)}/km`;
const keyOf = (job) => `${job.app}:${job.id}`;

/**
 * "€4.10/km (€2.30 with approach) · Approach 1.2 km", only the parts that are known.
 * With a running streak "€4.10/km incl. streak": the amount on the card is without it.
 */
export function contextText(job) {
  const parts = [];
  if (job?.eur_per_km != null) {
    const far = job.approach_km != null && job.distance_km != null && job.approach_km > job.distance_km / 2;
    const total = far && job.eur_per_km_total != null ? ` (${formatEur(job.eur_per_km_total, 2)} with approach)` : "";
    parts.push(perKm(job.eur_per_km) + total + (job.streak_pct > 0 ? " incl. streak" : ""));
  }
  if (job?.approach_km != null) parts.push(`Approach ${job.approach_km.toFixed(1)} km`);
  return parts.join(" · ");
}

export function followUpText(job) {
  const f = job?.follow_up;
  return f ? `Follow-up: ${f.kind_label} ${f.distance_m} m` : "";
}

/** Time bonus line of a roadside offer: what accepting at the current position would give. */
export function setTimeBonus(line, dropped) {
  line.classList.toggle("dropped", Boolean(dropped));
  const text = dropped
    ? "No time bonus from here: too close to the breakdown."
    : `From here: time bonus +${formatEur(Number(line.dataset.eur), 0)} if you arrive in time`;
  if (line.dataset.shown === text) return; // on screen it may be translated
  line.dataset.shown = text;
  line.textContent = text;
}

/** Without a position there is no approach, then the best paid comes first. Unknown values go last. */
export function sortJobs(jobs, sort, hasPosition) {
  const by = {
    approach: (j) => (j.approach_km == null ? Infinity : j.approach_km),
    pay: (j) => -j.pay_eur,
    per_km: (j) => (j.eur_per_km == null ? Infinity : -j.eur_per_km),
  };
  const key = by[sort === "approach" && !hasPosition ? "pay" : sort] || by.pay;
  const cmp = (a, b) => (a === b ? 0 : a < b ? -1 : 1);
  return [...jobs].sort((a, b) => cmp(key(a), key(b)) || b.pay_eur - a.pay_eur);
}

/** Current values in the order on screen: jobs that are gone keep their place, new ones go to the end. */
export function keepOrder(before, jobs) {
  const left = new Map(jobs.map((j) => [keyOf(j), j]));
  const rows = before.map((old) => {
    const job = left.get(keyOf(old));
    left.delete(keyOf(old));
    return job || { ...old, gone: true, blocked: true };
  });
  return [...rows, ...left.values()];
}

export function createNearbyJobsController({ state, isShell, openScreen, openMessageThread, acceptOffer, acceptQuest, renderFocus }) {
  let sort = "approach";
  let kind = "all";
  let overlayOpen = !isShell; // the PC overlay reports when the phone is pulled up
  let watching = false;
  let marksOn = true;
  try {
    marksOn = localStorage.getItem(MARKS_KEY) !== "off";
  } catch {}

  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    e.className = cls;
    if (text) e.textContent = text;
    return e;
  };
  const board = () => state.contracts?.nearby || { has_position: false, jobs: [] };
  const findJob = (key) => board().jobs.find((j) => keyOf(j) === key);
  const isBusy = () => Boolean(state.trial || state.contracts?.active || state.messages?.active_quest);

  // --- Context line on the offer cards ---
  function fillContext(row) {
    const job = findJob(row.dataset.jobCtx);
    const bonus = row.parentElement?.querySelector(".jc-timebonus");
    if (bonus && job) setTimeBonus(bonus, job.time_bonus_dropped);
    const text = contextText(job);
    const next = followUpText(job);
    if (row.dataset.shown === `${text}|${next}`) return;
    row.dataset.shown = `${text}|${next}`;
    row.replaceChildren(...[text && el("span", "jc-ctx-txt", text), next && el("span", "jc-ctx-next", next)].filter(Boolean));
  }

  function contextRow(app, id) {
    const row = el("div", "jc-ctx");
    row.dataset.jobCtx = `${app}:${id}`;
    fillContext(row);
    if (row.dataset.jobCtx === foundKey) setTimeout(() => showFound(row)); // rebuilt meanwhile, e.g. a thread marked as read
    return row;
  }

  let foundKey = "";
  function showFound(row) {
    const card = row?.parentElement;
    if (!card) return;
    card.scrollIntoView({ block: "center" });
    card.classList.add("jc-found");
    setTimeout(() => card.classList.remove("jc-found"), 1800);
  }

  // --- App "Nearby" ---
  function openJob(job) {
    if (TAB_KEY[job.app]) state[TAB_KEY[job.app]] = "offers";
    openScreen(job.app);
    if (job.app === "messages") openMessageThread(job.contact_id);
    else document.querySelector(`.btab[data-${job.app}-tab="offers"]`)?.click();
    foundKey = keyOf(job);
    setTimeout(() => (foundKey = ""), 1500);
    showFound(document.querySelector(`#screen-${job.app} [data-job-ctx="${CSS.escape(foundKey)}"]`));
  }

  function accept(job) {
    if (job.app === "messages") acceptQuest(job.id);
    else acceptOffer(job.id, ACCEPT_TYPE[job.app]);
  }

  function buildRow(job) {
    const row = el("div", `nb-row${job.blocked ? " locked" : ""}`);
    const main = el("button", "nb-main nav-item");
    const icon = el("span", "nb-icon", job.icon);
    icon.style.borderColor = APP_COLORS[job.app] || "";
    const body = el("span", "nb-body");
    const place = el("span", "nb-place");
    setPlaceName(place, job.start_name, "—");
    const facts = [job.kind_label, job.distance_km != null ? `${job.distance_km.toFixed(1)} km` : "", job.hint].filter(Boolean);
    body.append(el("span", "nb-title", job.title), place, el("span", "nb-facts", facts.join(" · ")));
    const ctx = [contextText(job), followUpText(job)].filter(Boolean).join(" · ");
    if (ctx) body.append(el("span", "nb-ctx", ctx));
    // One reason for all jobs stands in the banner, only the special ones belong into the row
    if (job.blocked && !job.gone && !isBusy() && job.blocked_reason !== state.garage?.current?.reason) {
      body.append(el("span", "nb-reason", job.blocked_reason));
    }
    main.append(icon, body);
    main.addEventListener("click", () => job.gone || openJob(job));

    const side = el("div", "nb-side");
    const go = el("button", "nb-accept nav-item", job.gone ? "Gone" : isBusy() ? "Busy" : job.blocked ? "Locked" : "Accept ›");
    go.disabled = job.blocked;
    go.addEventListener("pointerdown", () => (pressed = job));
    go.addEventListener("click", () => accept(pressed || job)); // the job that stood there when the finger came down
    const pay = el("span", "nb-pay");
    pay.append(el("span", "jc-pay", formatEur(job.pay_eur, 0)));
    if (job.streak_pct > 0) pay.append(el("span", "nb-streak", "incl. streak"));
    side.append(pay, go);
    row.append(main, side);
    return row;
  }

  let shown = "";
  let shownKinds = "";
  let shownList = [];
  let shownTop = 0;
  let pressing = false;
  let pressed = null;
  let releaseTimer = 0;
  let holdTimer = 0; // set: the order of the rows stays as it is

  function letGo() {
    clearTimeout(holdTimer);
    holdTimer = 0;
  }

  function hold() {
    letGo();
    holdTimer = setTimeout(() => {
      holdTimer = 0;
      renderNearby();
    }, HOLD_MS);
  }

  function renderKinds(kinds) {
    const now = JSON.stringify(kinds.map(([k, j]) => [k, j.icon, j.kind_label]));
    const box = $("nearby-kinds");
    if (now !== shownKinds) {
      shownKinds = now;
      box.replaceChildren(
        ...[["all", "All", "All"], ...kinds.map(([k, j]) => [k, j.icon, j.kind_label])].map(([k, text, title]) => {
          const b = el("button", "nb-kind nav-item", text);
          b.title = title;
          b.dataset.kind = k;
          b.addEventListener("click", () => {
            kind = k;
            letGo();
            renderNearby();
          });
          return b;
        })
      );
    }
    for (const b of box.children) b.classList.toggle("active", b.dataset.kind === kind);
  }

  function renderNearby() {
    if (state.screen !== "nearby" || pressing) return;
    const cur = state.garage?.current || {};
    const lock = $("nearby-lock-banner");
    const needsCar = !isBusy() && cur.allowed_for_jobs === false;
    lock?.classList.toggle("hidden", !needsCar);
    if (needsCar) $("nearby-lock-msg").textContent = cur.reason || "Switch to an owned car in ACE first.";

    const { has_position: hasPosition, jobs } = board();
    const kinds = new Map(jobs.map((j) => [j.kind, j]));
    if (!kinds.has(kind)) kind = "all";
    const sorted = sortJobs(kind === "all" ? jobs : jobs.filter((j) => j.kind === kind), sort, hasPosition);
    const list = holdTimer ? keepOrder(shownList, sorted) : sorted;
    // Fixed order: the jobs come nearest first, the filters must not move while driving
    const apps = Object.keys(APP_COLORS);
    const kindList = [...kinds].sort(([a, x], [b, y]) => apps.indexOf(x.app) - apps.indexOf(y.app) || (a < b ? -1 : 1));
    // Rebuild only on changes and never under a finger, a replaced button swallows the tap
    const now = JSON.stringify([list, sort, kind, kindList.map(([k]) => k), jobs.length, hasPosition, isBusy(), cur.reason]);
    const feed = $("nearby-feed");
    if (!feed || (now === shown && feed.childElementCount)) return;
    shown = now;
    shownList = list;

    $("nearby-count-pill").textContent = `${jobs.length} open`;
    $("nearby-nopos").classList.toggle("hidden", hasPosition);
    document.querySelectorAll("[data-nearby-sort]").forEach((b) => {
      b.disabled = b.dataset.nearbySort === "approach" && !hasPosition;
      b.classList.toggle("active", b.dataset.nearbySort === (sort === "approach" && !hasPosition ? "pay" : sort));
    });
    renderKinds(kindList);
    const top = feed.scrollTop;
    feed.replaceChildren(...(list.length ? list.map(buildRow) : [el("div", "mini-empty", "No open jobs right now.")]));
    feed.scrollTop = top;
    shownTop = feed.scrollTop;
    renderFocus();
  }

  function refresh() {
    document.querySelectorAll("[data-job-ctx]").forEach(fillContext);
    renderNearby();
  }

  function apply(nearby) {
    if (!nearby || !state.contracts) return;
    state.contracts.nearby = nearby;
    // A card built again from its offer must not fall back to the state from loading the list
    for (const o of state.contracts.career_offers || []) {
      const job = findJob(`gigs:${o.id}`);
      if (job) o.time_bonus_dropped = job.time_bonus_dropped;
    }
    refresh();
  }

  // --- Updates: only while an offer list is on screen ---
  const phoneOpen = () => overlayOpen && document.visibilityState !== "hidden";

  function listOpen() {
    if (!phoneOpen()) return false;
    if (state.screen === "nearby") return true;
    if (state.screen === "messages") return Boolean(state.selectedContactId);
    const tab = TAB_KEY[state.screen];
    return Boolean(tab) && state[tab] === "offers";
  }

  function syncWatch() {
    const on = listOpen();
    if (on === watching || !state.wsSend) return;
    watching = on;
    state.wsSend({ type: "jobs_watch", on });
  }

  function load() {
    return apiReq("GET", "/api/jobs/nearby").then(apply).catch(() => {});
  }

  function onScreenEnter(name) {
    syncWatch();
    if (name === "nearby") {
      letGo();
      renderNearby();
      const c = state.contracts || {};
      const missing = ["offers", "ride_offers", "career_offers"].some((k) => !(c[k] || []).length);
      if (!c.active && missing) {
        // Like the job apps: this also fills empty lists
        apiReq("GET", "/api/contracts")
          .then((res) => {
            if (res.contracts) state.contracts = res.contracts;
            refresh();
          })
          .catch(() => {});
      } else if (!state.wsSend) load();
    } else if (name === "maps" && marksOn && phoneOpen()) load();
  }

  /** A new connection knows nothing about us yet. */
  function onConnected() {
    watching = false;
    syncWatch();
  }

  function onOverlayMode(mode) {
    if (!isShell || !mode) return;
    overlayOpen = mode === "open";
    syncWatch();
  }

  // --- Marks on the map ---
  function drawMarks(ctx, toScreen, w, h) {
    if (!marksOn) return;
    // The list is not refreshed while driving with the map: leave out quests taken or done since
    const openQuests = new Set((state.messages?.quests || []).filter((q) => !q.completed && !q.active).map((q) => q.id));
    const stacked = new Map();
    for (const job of board().jobs) {
      if (!job.start || (job.app === "messages" && !openQuests.has(job.id))) continue;
      const p = toScreen(job.start.x, job.start.z);
      const spot = `${job.start.x}:${job.start.z}`;
      const n = stacked.get(spot) || 0;
      stacked.set(spot, n + 1);
      if (p.x < -20 || p.x > w + 20 || p.y < -20 || p.y > h + 30) continue;
      // Beside the pin of the place, several jobs next to each other
      const x = p.x + (job.start.poi_id ? 14 : 0) + n * 9;
      const y = p.y - (job.start.poi_id ? 20 : 0);
      ctx.beginPath();
      ctx.arc(x, y, 4.6, 0, Math.PI * 2);
      ctx.fillStyle = APP_COLORS[job.app] || "#94a3b8";
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
    }
  }

  function syncMarksBtn() {
    const b = $("ps-job-marks");
    if (!b) return;
    b.classList.toggle("active", marksOn);
    b.textContent = marksOn ? "● Open jobs: shown" : "○ Open jobs: hidden";
  }

  function bind() {
    syncMarksBtn();
    $("ps-job-marks")?.addEventListener("click", () => {
      marksOn = !marksOn;
      try {
        localStorage.setItem(MARKS_KEY, marksOn ? "on" : "off");
      } catch {}
      syncMarksBtn();
      if (marksOn) load();
    });
    document.querySelectorAll("[data-nearby-sort]").forEach((b) =>
      b.addEventListener("click", () => {
        sort = b.dataset.nearbySort;
        letGo();
        renderNearby();
      })
    );
    const feed = $("nearby-feed");
    feed?.addEventListener("pointerdown", () => {
      clearTimeout(releaseTimer);
      pressing = true;
      hold();
    });
    feed?.addEventListener("scroll", () => {
      if (Math.abs(feed.scrollTop - shownTop) < 1) return; // set by renderNearby itself
      shownTop = feed.scrollTop;
      hold();
    });
    for (const ev of ["pointerup", "pointercancel"]) {
      window.addEventListener(ev, () => {
        if (!pressing) return;
        clearTimeout(releaseTimer);
        releaseTimer = setTimeout(() => {
          pressing = false;
          pressed = null;
          renderNearby();
        }, 60); // the click comes first
      });
    }
    document.addEventListener("click", syncWatch); // tabs and message threads, after their own handlers
    document.addEventListener("visibilitychange", syncWatch);
  }

  return { contextRow, renderNearby, refresh, apply, syncWatch, onScreenEnter, onConnected, onOverlayMode, drawMarks, bind };
}
