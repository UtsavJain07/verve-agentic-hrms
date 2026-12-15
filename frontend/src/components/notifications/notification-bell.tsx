"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { Bell } from "lucide-react";

import { afterPageIdle } from "@/lib/browser/after-load";
import { badgeText, useNotificationStore } from "@/lib/notifications/unread-store";

/*
 * The bell is part of every app page, so it is kept tiny. Everything else
 * loads later: the live connection once the page has gone quiet, and the
 * drawer when someone opens it (or points at the bell, so it is ready).
 */
const loadDrawer = () => import("./notification-drawer");
const NotificationDrawer = dynamic(loadDrawer, { ssr: false });

/** The bell in the top bar: the unread count, and the notifications drawer behind it. */
export function NotificationBell() {
  const unread = useNotificationStore((state) => state.unread);
  const announcement = useNotificationStore((state) => state.announcement);
  const stream = useNotificationStore((state) => state.stream);
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let stop: (() => void) | undefined;
    let cancelled = false;
    void afterPageIdle()
      .then(() => import("./live-notifications"))
      .then(({ startLiveNotifications }) => {
        if (!cancelled) {
          stop = startLiveNotifications();
        }
      });
    return () => {
      cancelled = true;
      stop?.();
    };
  }, []);

  const count = unread ?? 0;
  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="dialog"
        // The name holds what the badge shows ("99+" past 99), so a voice command can say it; the drawer has the exact count.
        aria-label={count > 0 ? `Notifications, ${badgeText(count)} unread` : "Notifications"}
        className="relative grid size-9 cursor-pointer place-items-center rounded-tile text-fg-muted transition-colors duration-hover hover:bg-surface-2 hover:text-fg"
        onPointerEnter={() => void loadDrawer()}
        onFocus={() => void loadDrawer()}
        onClick={() => setOpen(true)}
        data-testid="notification-bell"
        data-unread={count}
        data-stream={stream}
      >
        <Bell aria-hidden className="size-5" strokeWidth={1.75} />
        {count > 0 && (
          <span
            aria-hidden
            className="absolute -top-0.5 -right-0.5 grid h-4.5 min-w-4.5 place-items-center rounded-chip bg-terracotta px-1 text-[0.6875rem] leading-none font-semibold text-on-accent tabular-nums"
          >
            {badgeText(count)}
          </span>
        )}
      </button>
      {/* New arrivals are read out once, without moving focus. */}
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      {open && <NotificationDrawer onClose={() => setOpen(false)} returnFocus={buttonRef} />}
    </>
  );
}
