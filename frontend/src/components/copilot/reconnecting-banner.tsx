import { WifiOff } from "lucide-react";

import type { StreamState } from "@/lib/notifications/resumable-event-source";

/**
 * Said while the connection to Vera is lost and about to be tried again.
 * Nothing is missed meanwhile: the stream resumes after the last event it
 * had, so the answer carries on where it stopped.
 */
export function ReconnectingBanner({ stream }: { stream: StreamState }) {
  if (stream !== "waiting") {
    return null;
  }
  return (
    <p role="status" data-testid="reconnecting-banner" className="flex items-center gap-2 rounded-tile border border-marigold/45 bg-marigold/10 px-3 py-2 text-sm text-fg">
      <WifiOff aria-hidden className="size-4 shrink-0 text-marigold" />
      Reconnecting to Vera… Nothing is lost: the answer carries on where it stopped.
    </p>
  );
}
