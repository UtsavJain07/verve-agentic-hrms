import { useSyncExternalStore } from "react";

/** Cards are dragged on screens at least this wide; on narrower ones the columns scroll and the "Move" menu moves cards. */
export const DRAG_QUERY = "(min-width: 768px)";

function wideEnough(): boolean {
  return window.matchMedia(DRAG_QUERY).matches;
}

function subscribe(onChange: () => void): () => void {
  const media = window.matchMedia(DRAG_QUERY);
  media.addEventListener("change", onChange);
  return () => media.removeEventListener("change", onChange);
}

/** Whether cards can be dragged here, updated live as the window is resized. The board only runs in the browser. */
export function useDragAllowed(): boolean {
  return useSyncExternalStore(subscribe, wideEnough, () => false);
}
