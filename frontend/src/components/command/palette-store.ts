import { create } from "zustand";

/*
 * Whether the ⌘K command palette is open. A tiny shared store, because the
 * shortcut, the topbar button and the palette itself all live in different
 * parts of the page.
 */

interface PaletteState {
  open: boolean;
  /** True once the palette has been opened at least once, so its code is loaded and it stays mounted. */
  used: boolean;
  /** Where focus goes back to when the palette closes: whatever had it when the palette opened. */
  returnFocus: HTMLElement | null;
  /** `opener` is the control that opened it, for browsers that do not focus a clicked button. */
  setOpen: (open: boolean, opener?: HTMLElement | null) => void;
  toggle: () => void;
}

/** The element with keyboard focus right now, if any (the page body does not count). */
function focusedElement(): HTMLElement | null {
  const active = document.activeElement;
  return active instanceof HTMLElement && active !== document.body ? active : null;
}

export const usePaletteStore = create<PaletteState>()((set) => ({
  open: false,
  used: false,
  returnFocus: null,
  setOpen: (open, opener) =>
    set((state) => ({
      open,
      used: state.used || open,
      returnFocus: open && !state.open ? (opener ?? focusedElement()) : state.returnFocus,
    })),
  toggle: () =>
    set((state) => ({
      open: !state.open,
      used: true,
      returnFocus: state.open ? state.returnFocus : focusedElement(),
    })),
}));
