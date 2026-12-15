import { TriangleAlert } from "lucide-react";

import type { Notice } from "@/lib/copilot/events";

/** The notes the API sends with an answer: a partial answer (the run reached its limit), or a degraded one. */
export function PartialNotice({ notices }: { notices: readonly Notice[] }) {
  if (notices.length === 0) {
    return null;
  }
  return (
    <ul aria-label="About this answer" data-testid="answer-notices" className="flex flex-col gap-1.5">
      {notices.map((notice) => (
        <li key={`${notice.kind}-${notice.text}`} data-kind={notice.kind} className="flex items-start gap-2 text-sm text-fg">
          <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
          {notice.text}
        </li>
      ))}
    </ul>
  );
}
