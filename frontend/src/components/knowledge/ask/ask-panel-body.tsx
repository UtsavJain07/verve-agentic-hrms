"use client";

import { AiModeNote } from "./ai-mode-note";
import { AskComposer } from "./ask-composer";
import { AskTurnView } from "./ask-turn";
import { announcementOf } from "./conversation";
import { useAsk } from "./use-ask";

/** Where to start, about every policy the person may read. */
const LIBRARY_SUGGESTIONS = [
  "How many days of earned leave do I get each year?",
  "What can I claim when I travel for work?",
  "Can I work remotely from another city?",
] as const;

/** Where to start, about one policy. */
const POLICY_SUGGESTIONS = ["What does this policy cover?", "Who does this policy apply to?", "What do I need to do under this policy?"] as const;

export interface AskPanelBodyProps {
  documentId?: string;
  compact: boolean;
}

/**
 * The conversation itself: the question box, the note about demo or
 * replayed models, and the turns, newest first, right under the box. One
 * polite announcement per finished answer, never one per sentence.
 */
export default function AskPanelBody({ documentId, compact }: AskPanelBodyProps) {
  const { turns, streaming, ask, stop } = useAsk(documentId);
  const latest = turns[0];
  return (
    <div data-testid="ask-panel" className="flex flex-col gap-6">
      <AskComposer
        aboutOnePolicy={documentId !== undefined}
        streaming={streaming}
        onAsk={ask}
        onStop={stop}
        suggestions={turns.length === 0 ? (documentId === undefined ? LIBRARY_SUGGESTIONS : POLICY_SUGGESTIONS) : null}
        compact={compact}
      />
      <AiModeNote />
      <p role="status" aria-live="polite" className="sr-only" data-testid="ask-announcement">
        {announcementOf(latest)}
      </p>
      {turns.length > 0 && (
        <div className="flex flex-col gap-10">
          {turns.map((turn) => (
            <AskTurnView key={turn.id} turn={turn} headingLevel={compact ? "h3" : "h2"} onRetry={streaming || turn !== latest ? undefined : ask} />
          ))}
        </div>
      )}
    </div>
  );
}
