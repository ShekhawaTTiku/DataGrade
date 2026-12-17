import { useLayoutEffect, type RefObject } from "react";
import { flushSync } from "react-dom";

const reduced = () => window.matchMedia?.("(prefers-reduced-motion: reduce)");
export const canMove = () => !reduced()?.matches && typeof Element.prototype.animate === "function";
const seen = new Set<string>();
let currentView: ViewTransition | undefined;

function listen(finish: () => void) {
  const preference = reduced();
  const options = { capture: true, passive: true };
  window.addEventListener("pointerdown", finish, options);
  window.addEventListener("keydown", finish, options);
  window.addEventListener("resize", finish, options);
  preference?.addEventListener("change", finish);
  return () => {
    window.removeEventListener("pointerdown", finish, true);
    window.removeEventListener("keydown", finish, true);
    window.removeEventListener("resize", finish, true);
    preference?.removeEventListener("change", finish);
  };
}

/** An unsupported, skipped or interrupted transition must still apply the update exactly once. */
export async function travel(id: "m3" | "m4" | "m7", update: () => void, backwards = false) {
  currentView?.skipTransition();
  if (!canMove() || !document.startViewTransition || document.hidden) {
    update();
    return;
  }
  const root = document.documentElement;
  root.dataset.motion = id;
  root.toggleAttribute("data-back", backwards);
  const movement = document.startViewTransition(() => flushSync(update));
  currentView = movement;
  const stop = listen(() => movement.skipTransition());
  const clear = () => {
    stop();
    if (currentView === movement) {
      currentView = undefined;
      delete root.dataset.motion;
      root.removeAttribute("data-back");
    }
  };
  // Chrome rejects ready when navigation interrupts the snapshot.
  void movement.ready.catch(() => {});
  void movement.finished.then(clear, clear);
  await movement.updateCallbackDone;
}

export function motionValues() {
  const tokens = getComputedStyle(document.documentElement);
  const duration = (name: string) => parseFloat(tokens.getPropertyValue("--" + name));
  return {
    arrive: tokens.getPropertyValue("--ease-out").trim(),
    travel: tokens.getPropertyValue("--ease-in-out").trim(),
    control: duration("control"), state: duration("state"), fill: duration("fill"),
  };
}

type Sequence = ReturnType<typeof sequence>;

// Use the document animation clock. No frames, progress values or grades are calculated here.
function sequence() {
  const animations: Animation[] = [];
  const cleanup: (() => void)[] = [];
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    for (const animation of animations) animation.finish();
    cleanup.forEach(remove => remove());
  };
  cleanup.push(listen(finish));
  return {
    finish, cleanup,
    get done() { return done; },
    play(target: Element | null, frames: Keyframe[], duration: number, easing: string, delay = 0, pseudoElement?: string) {
      if (!target || done) return;
      animations.push(target.animate(frames, { duration, delay, easing, fill: "backwards", pseudoElement }));
    },
    wait() {
      if (done) return;
      void Promise.all(animations.map(a => a.finished)).then(finish, finish);
    },
  };
}

function once(element: HTMLElement | null, key: string, start: (node: HTMLElement, group: Sequence) => void) {
  if (!element || seen.has(key)) return;
  let alive = true;
  let group: Sequence | undefined;
  // The first StrictMode setup is discarded before its microtask runs.
  queueMicrotask(() => {
    if (!alive || seen.has(key)) return;
    seen.add(key);
    if (!canMove() || !element.getClientRects().length) return;
    group = sequence();
    start(element, group);
  });
  return () => { alive = false; group?.finish(); };
}

type Stop = {cell: string; message: string};

/** M1. Only fictional cells participate in the scan. The caption is never a live region. */
export function useScan(ref: RefObject<HTMLElement>, stops: readonly Stop[]) {
  useLayoutEffect(() => once(ref.current, "example", (figure, group) => {
    const target = figure.closest(".dropzone")!;
    const caption = figure.querySelector<HTMLElement>(".scan-caption")!;
    const initial = caption.textContent;
    figure.setAttribute("data-scanning", "");
    for (const event of ["pointermove", "focusin", "dragenter"]) {
      target.addEventListener(event, group.finish, true);
      group.cleanup.push(() => target.removeEventListener(event, group.finish, true));
    }
    group.cleanup.push(() => {
      figure.removeAttribute("data-scanning");
      caption.textContent = initial;
    });
    void document.fonts.ready.then(() => {
      if (group.done) return;
      const box = figure.querySelector(".scan-box rect")!;
      const grid = box.parentElement!.getBoundingClientRect();
      const { travel, arrive, control } = motionValues();
      const frames: Keyframe[] = [];
      const interval = 360 + 500;
      const duration = stops.length * interval + control;
      const cell = (key: string) => figure.querySelector('[data-cell="' + key + '"]')!;
      const point = (el: Element, time: number, opacity = 1) => {
        const rect = el.getBoundingClientRect();
        frames.push({
          transform: `translate(${rect.left - grid.left + 1}px,${rect.top - grid.top + 1}px) scale(${rect.width - 2},${rect.height - 2})`,
          offset: time / duration, easing: travel, opacity,
        });
      };
      point(cell("A2"), 0);
      stops.forEach(({ cell: key, message }, i) => {
        const td = cell(key);
        const arrival = i * interval + 360;
        point(td, arrival);
        point(td, arrival + 500);
        const timer = window.setTimeout(() => { caption.textContent = message; }, arrival);
        group.cleanup.push(() => window.clearTimeout(timer));
        group.play(td.querySelector(".flag"), [{ transform: "scale(0)" }, { transform: "scale(1)" }], 180, arrive, arrival);
      });
      point(cell(stops[stops.length - 1].cell), duration, 0);
      figure.removeAttribute("data-scanning");
      group.play(box, frames, duration, "linear"); // Each keyframe supplies its own travel curve.
      group.wait();
    });
  }), [ref, stops]);
}

/** M4. Move just the selection box. Text, the stepper and header stay in place. */
export function useStepSelection(ref: RefObject<HTMLOListElement>, step: number) {
  useLayoutEffect(() => {
    const list = ref.current;
    if (!list || !canMove() || typeof ResizeObserver === "undefined") return;
    const next = list.querySelector<HTMLElement>(".step-selection")!;
    const left = Number(list.dataset.selectionLeft);
    const width = Number(list.dataset.selectionWidth);
    const bounds = () => {
      list.dataset.selectionLeft = String(next.parentElement!.offsetLeft);
      list.dataset.selectionWidth = String(next.offsetWidth);
    };
    bounds();
    const observer = new ResizeObserver(bounds);
    observer.observe(next);
    observer.observe(list);
    const group = sequence();
    if (width && next.offsetWidth && left !== next.parentElement!.offsetLeft) {
      const { state, arrive } = motionValues();
      group.play(next, [
        { transform: `translateX(${left - next.parentElement!.offsetLeft}px) scaleX(${width / next.offsetWidth})` },
        { transform: "none" },
      ], state, arrive);
    }
    group.wait();
    return () => { group.finish(); observer.disconnect(); };
  }, [ref, step]);
}

/** M5 and M7. Play once for the server run, including after returning from a different step. */
export function useVerdict(ref: RefObject<HTMLElement>, run: string, cleaned: boolean) {
  useLayoutEffect(() => once(ref.current, run, (panel, group) => {
    const { arrive, fill, control } = motionValues();
    const first = (selector: string) => panel.querySelector(selector);
    const all = (selector: string) => Array.from(panel.querySelectorAll(selector));
    const stamp = [{ transform: "scale(0)" }, { transform: "scale(1)" }];
    if (!cleaned) {
      group.play(first(".earned"), [{clipPath:"inset(0 100% 0 0)"}, {clipPath:"inset(0)"}], fill, arrive);
      group.play(first(".unearned"), [{opacity:0}, {opacity:1}], 180, arrive, 500);
      all(".dimension-row .flag").slice(0, 6).forEach((flag, i) =>
        group.play(flag, stamp, control, arrive, 700 + i * 80));
    } else {
      group.play(first(".original-score .strike"),
        [{backgroundSize:"0% 1.5px"}, {backgroundSize:"100% 1.5px"}], 180, arrive, 220);
      all(".recovered").forEach((mask, i) =>
        group.play(mask, [
          { opacity:1, clipPath:"inset(0 0 0 0) fill-box" },
          { opacity:1, clipPath:"inset(0 0 0 100%) fill-box" },
        ], 360, arrive, 320 + Math.min(i, 5) * 40));
      all("[data-resolved]").forEach(number =>
        group.play(number, [...stamp].reverse(), control, arrive, 560, "::after"));
      for (const [i, side] of ["::after", "::before"].entries()) {
        group.play(first(".final-score"), [{transform:"scaleX(0)"},{transform:"scaleX(1)"}], 120, arrive, 880 + i * 80, side);
      }
    }
    group.wait();
  }), [ref, run, cleaned]);
}
