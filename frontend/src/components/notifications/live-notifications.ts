import { api } from "@/lib/api/client";
import { getQueryClient } from "@/lib/query-client";
import { parseStreamNotification } from "@/lib/notifications/events";
import { RESYNC_KEYS, invalidationsFor } from "@/lib/notifications/invalidation";
import { ResumableEventSource } from "@/lib/notifications/resumable-event-source";
import { useNotificationStore } from "@/lib/notifications/unread-store";

/*
 * The live side of notifications, loaded once the page has gone quiet. It
 * keeps one stream open through this web app's /api/stream route and, for
 * each notification:
 *   - sets the bell's unread count from the event;
 *   - reads the title out to screen readers;
 *   - marks the data the notification is about as stale, so open pages
 *     (the approvals inbox, the leave balances) fetch it again.
 * After a reconnection it catches up the same way, since events may have
 * been missed while the stream was away.
 */

/** The unread count from the API, or null when it could not be read. */
async function fetchUnreadCount(): Promise<number | null> {
  try {
    const { data } = await api.GET("/notifications", { params: { query: { unread: true, limit: 1 } } });
    return data?.unread ?? null;
  } catch {
    return null;
  }
}

/** Starts the stream; returns the function that stops it. */
export function startLiveNotifications(): () => void {
  const store = useNotificationStore.getState();
  const queryClient = getQueryClient();
  let connections = 0;

  async function catchUp(): Promise<void> {
    const unread = await fetchUnreadCount();
    if (unread !== null) {
      store.setUnread(unread);
    }
  }

  const source = new ResumableEventSource({
    url: "/api/stream",
    onStateChange: (state) => store.setStream(state),
    onOpen: () => {
      connections += 1;
      void catchUp();
      // The first connection opens with the page, whose data is fresh already.
      if (connections > 1) {
        for (const queryKey of RESYNC_KEYS) {
          void queryClient.invalidateQueries({ queryKey });
        }
      }
    },
    onMessage: (message) => {
      if (message.event !== "notification") {
        return;
      }
      const notification = parseStreamNotification(message.data);
      if (notification === null) {
        // Something this version cannot read: fall back to asking for the count.
        void catchUp();
        return;
      }
      store.setUnread(notification.unread);
      store.announce(`New notification: ${notification.title}`);
      for (const queryKey of invalidationsFor(notification.kind)) {
        void queryClient.invalidateQueries({ queryKey });
      }
    },
  });
  source.start();
  return () => source.close();
}
