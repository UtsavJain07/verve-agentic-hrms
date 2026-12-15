import { create } from "zustand";

/*
 * Vera's drawer and the conversation it shows. A tiny shared store, because
 * the topbar's launcher, the ⌘K palette, the drawer and the Vera page all
 * live in different parts of the page, and the drawer and /app/vera show one
 * conversation between them. Every page loads it, so it stays small: the
 * code that remembers the conversation across reloads loads with the drawer.
 */

interface CopilotState {
  /** Whether the drawer is open. */
  isOpen: boolean;
  /** True once the drawer has been opened on this page, or a remembered run needs watching: its code is loaded and it stays mounted. */
  used: boolean;
  /** The conversation on screen, or null for a new one. */
  threadId: string | null;
  /** The latest run started here, or null before the first one. */
  lastRunId: string | null;
  /** The latest run waits for the asker's approval: the launcher shows a dot while the drawer is closed. */
  waiting: boolean;
  /** Where focus goes back to when the drawer closes: whatever had it when the drawer opened. */
  returnFocus: HTMLElement | null;
  /** `opener` is the control that opened it, for browsers that do not focus a clicked button. */
  open: (opener?: HTMLElement | null) => void;
  close: () => void;
  toggle: () => void;
  /** Shows another conversation, or (null) a new one. */
  setThread: (id: string | null) => void;
  setLastRun: (id: string | null) => void;
  setWaiting: (waiting: boolean) => void;
}

/** The element with keyboard focus right now, if any (the page body does not count). */
function focusedElement(): HTMLElement | null {
  const active = document.activeElement;
  return active instanceof HTMLElement && active !== document.body ? active : null;
}

export const useCopilotStore = create<CopilotState>()((set) => ({
  isOpen: false,
  used: false,
  threadId: null,
  lastRunId: null,
  waiting: false,
  returnFocus: null,
  open: (opener) =>
    set((state) => ({
      isOpen: true,
      used: true,
      returnFocus: state.isOpen ? state.returnFocus : (opener ?? focusedElement()),
    })),
  close: () => set({ isOpen: false }),
  toggle: () =>
    set((state) => ({
      isOpen: !state.isOpen,
      used: true,
      returnFocus: state.isOpen ? state.returnFocus : focusedElement(),
    })),
  setThread: (threadId) => set({ threadId }),
  setLastRun: (lastRunId) => set({ lastRunId }),
  setWaiting: (waiting) => set({ waiting }),
}));
