import { Hourglass } from "lucide-react";

import type { QueuePlace } from "@/lib/copilot/reducer";
import { queueText } from "@/lib/copilot/format";

/**
 * Said while the run waits for a free slot: Vera answers a few people at a
 * time, and the rest wait their turn. "You are number 2 in line; about 20
 * seconds." Nothing shows for a run that starts at once.
 */
export function QueueNotice({ queue }: { queue: QueuePlace | null }) {
  if (queue === null || (queue.position <= 1 && queue.waitSeconds === 0)) {
    return null;
  }
  return (
    <p role="status" data-testid="queue-notice" className="flex items-center gap-2 rounded-tile border border-grout bg-surface-2 px-3 py-2 text-sm text-fg">
      <Hourglass aria-hidden className="size-4 shrink-0 text-fg-muted" />
      {queueText(queue.position, queue.waitSeconds)}
    </p>
  );
}
