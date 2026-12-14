import { api } from "@/lib/api/client";
import type { SseMessage } from "@/lib/notifications/sse-parser";
import { getQueryClient } from "@/lib/query-client";
import {
  KNOWLEDGE_PROGRESS_EVENT,
  PAYROLL_PROGRESS_EVENT,
  parseKnowledgeProgress,
  parsePayrollProgress,
  parseStreamNotification,
} from "@/lib/notifications/events";
import { RESYNC_KEYS, invalidationsFor, knowledgeProgressInvalidation, payrollProgressInvalidation } from "@/lib/notifications/invalidation";
import { ResumableEventSource } from "@/lib/notifications/resumable-event-source";
import { publish } from "@/lib/notifications/stream-bus";
import { useNotificationStore } from "@/lib/notifications/unread-store";

/*
 * The live side of notifications, loaded once the page has gone quiet. It
 * keeps one stream open through this web app's /api/stream route and, for
 * each notification:
 *   - sets the bell's unread count from the event;
 *   - reads the title out to screen readers;
 *   - marks the data the notification is about as stale, so open pages
 *     (the approvals inbox, the leave balances) fetch it again.
 * A payroll run's progress marks the run as stale, and a policy version's
 * progress the version; each goes on to the pages that follow it, through
 * the stream bus.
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

/** Refetches the run that moved on, and tells the pages that follow it. */
function payrollProgress(message: SseMessage): void {
  const progress = parsePayrollProgress(message.data);
  if (progress !== null) {
    void getQueryClient().invalidateQueries({ queryKey: payrollProgressInvalidation(progress.run_id) });
    publish(PAYROLL_PROGRESS_EVENT, progress);
  }
}

/** Refetches the policy version that moved on, and tells the pages that follow it. */
function knowledgeProgress(message: SseMessage): void {
  const progress = parseKnowledgeProgress(message.data);
  if (progress !== null) {
    void getQueryClient().invalidateQueries({ queryKey: knowledgeProgressInvalidation(progress.version_id) });
    publish(KNOWLEDGE_PROGRESS_EVENT, progress);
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
      if (message.event === PAYROLL_PROGRESS_EVENT) {
        payrollProgress(message);
        return;
      }
      if (message.event === KNOWLEDGE_PROGRESS_EVENT) {
        knowledgeProgress(message);
        return;
      }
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
