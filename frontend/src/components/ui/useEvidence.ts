import { useEffect, useRef, type FocusEvent, type PointerEvent } from "react";

// One delegated handler links the chart, dimension rows and finding groups.
// Matching elements receive a mark only, so no form control has to re-render.
export function useEvidence() {
  const clear = useRef<() => void>(() => {});
  const hovered = useRef<string | undefined>();
  const focused = useRef<string | undefined>();
  const active = useRef<string | undefined>();
  const timer = useRef<number>();
  useEffect(() => () => { window.clearTimeout(timer.current); clear.current(); }, []);

  function mark(parent: HTMLElement, name?: string) {
    window.clearTimeout(timer.current);
    if (name === active.current) return;
    const change = () => {
      clear.current();
      active.current = name;
      if (!name) return;
      const elements = parent.querySelectorAll<HTMLElement>('[data-evidence="' + name + '"]');
      elements.forEach(e => e.setAttribute("data-linked", ""));
      clear.current = () => elements.forEach(e => e.removeAttribute("data-linked"));
    };
    if (name) change();
    else timer.current = window.setTimeout(change, 120);
  }
  function key(target: EventTarget | null) {
    return target instanceof Element ? target.closest<HTMLElement>("[data-evidence]")?.dataset.evidence : undefined;
  }
  return {
    "data-motion": "m8",
    onFocus(event: FocusEvent<HTMLElement>) {
      focused.current = key(event.target);
      mark(event.currentTarget, focused.current ?? hovered.current);
    },
    onBlur(event: FocusEvent<HTMLElement>) {
      focused.current = key(event.relatedTarget);
      mark(event.currentTarget, focused.current ?? hovered.current);
    },
    onPointerOver(event: PointerEvent<HTMLElement>) {
      if (event.pointerType === "touch" || !window.matchMedia?.("(hover:hover) and (pointer:fine)").matches) return;
      hovered.current = key(event.target);
      mark(event.currentTarget, hovered.current ?? focused.current);
    },
    onPointerLeave(event: PointerEvent<HTMLElement>) {
      hovered.current = undefined;
      mark(event.currentTarget, focused.current);
    },
  };
}
