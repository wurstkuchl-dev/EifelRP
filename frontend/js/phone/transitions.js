/**
 * EifelOS — Smooth GPU-Accelerated Screen Transitions & Navigation History
 * Provides native iOS/Android spring zoom (Home <-> App) and push/pop slide
 * transitions (App <-> App) using pure CSS transform + opacity animations.
 */

const ANIM_CLASSES = [
  "screen-enter-app",
  "screen-leave-home",
  "screen-enter-home",
  "screen-leave-app",
  "screen-enter-push",
  "screen-leave-push",
  "screen-enter-pop",
  "screen-leave-pop",
  "leaving",
];

export function createScreenNavigator({ state, onScreenEnter }) {
  const history = ["home"];
  let cleanupTimer = null;
  let initialized = false;

  function clearAnimClasses(el) {
    if (!el) return;
    for (const cls of ANIM_CLASSES) {
      el.classList.remove(cls);
    }
  }

  function finishPendingTransitions(keepTarget) {
    if (cleanupTimer !== null) {
      clearTimeout(cleanupTimer);
      cleanupTimer = null;
    }
    document.querySelectorAll(".screen").forEach((s) => {
      clearAnimClasses(s);
      if (keepTarget && s !== keepTarget) {
        s.classList.remove("active");
      }
    });
  }

  function openScreen(name, opts = {}) {
    const target = document.getElementById(`screen-${name}`);
    if (!target) return;
    const prevName = state.screen;
    const prevEl = prevName ? document.getElementById(`screen-${prevName}`) : null;
    const isBack = Boolean(opts.isBack);
    const instant = Boolean(opts.instant || !initialized || !prevEl || prevEl === target);

    state.screen = name;
    state.focusIndex = 0;

    if (name === "home") {
      history.length = 0;
      history.push("home");
    } else if (!isBack) {
      if (history[history.length - 1] !== name) {
        history.push(name);
        if (history.length > 16) history.splice(1, history.length - 16);
      }
    }

    document.querySelectorAll(".dock-btn").forEach((b) =>
      b.classList.toggle("active", b.dataset.open === name)
    );

    if (instant) {
      finishPendingTransitions(target);
      target.classList.add("active");
      initialized = true;
      if (typeof onScreenEnter === "function") onScreenEnter(name);
      return;
    }

    finishPendingTransitions(prevEl);

    let enterCls = "screen-enter-push";
    let leaveCls = "screen-leave-push";
    if (prevName === "home" && name !== "home") {
      enterCls = "screen-enter-app";
      leaveCls = "screen-leave-home";
    } else if (name === "home") {
      enterCls = "screen-enter-home";
      leaveCls = "screen-leave-app";
    } else if (isBack) {
      enterCls = "screen-enter-pop";
      leaveCls = "screen-leave-pop";
    }

    prevEl.classList.remove("active");
    prevEl.classList.add("leaving", leaveCls);

    target.classList.add("active", enterCls);
    if (name !== "maps") target.scrollTop = 0;

    if (typeof onScreenEnter === "function") onScreenEnter(name);

    cleanupTimer = setTimeout(() => {
      cleanupTimer = null;
      clearAnimClasses(prevEl);
      clearAnimClasses(target);
    }, 235);
  }

  function goBack() {
    if (history.length > 1) {
      history.pop();
      const prev = history[history.length - 1] || "home";
      openScreen(prev, { isBack: true });
      return;
    }
    if (state.screen !== "home") {
      openScreen("home", { isBack: true });
    }
  }

  return { openScreen, goBack };
}
