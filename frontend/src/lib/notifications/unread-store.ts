import { create } from "zustand";

import type { StreamState } from "./resumable-event-source";

/*
 * The notification badge's state, shared by the bell in the top bar (which
 * every app page loads) and the live connection and drawer (which load
 * later). It is tiny on purpose: zustand is already part of the shell.
 */

interface NotificationState {
  /** Unread notifications, or null until the first count arrives. */
  unread: number | null;
  /** The latest arrival, read out by screen readers. */
  announcement: string;
  /** The live connection, "idle" until it starts: shown on the bell as data, for tests and debugging. */
  stream: StreamState | "idle";
  setUnread: (unread: number) => void;
  announce: (text: string) => void;
  setStream: (stream: StreamState) => void;
}

export const useNotificationStore = create<NotificationState>()((set) => ({
  unread: null,
  announcement: "",
  stream: "idle",
  setUnread: (unread) => set({ unread: Math.max(0, unread) }),
  announce: (announcement) => set({ announcement }),
  setStream: (stream) => set({ stream }),
}));

/** "99+" past 99, so the badge keeps its size. */
export function badgeText(unread: number): string {
  return unread > 99 ? "99+" : String(unread);
}
