"use client";

import { useId } from "react";
import { Hand, TriangleAlert } from "lucide-react";

import { SourceList } from "@/components/knowledge/citations/source-list";
import { sendFeedback } from "@/lib/knowledge/ask";

import { AnswerFeedback } from "./answer-feedback";
import { AnswerText } from "./answer-text";
import { AbstentionCard, DegradedBanner, FailureNote, NoModelBanner, WithheldNote } from "./answer-notes";
import { ABSTENTION_FALLBACK, isKeywordOnly, isModelless, isUnranked, withheldCount, withheldNote, type Turn } from "./conversation";

/** Said under the released sentences when the model failed partway through and the API sent no words of its own. */
const PARTIAL_FALLBACK = "The rest of the answer could not be written.";

/** The question as the search read it, when it was rewritten to stand on its own. */
function rewrittenOf(turn: Turn): string | null {
  const rewritten = turn.retrieval?.rewritten;
  return typeof rewritten === "string" && rewritten.trim() !== "" && rewritten.trim() !== turn.question ? rewritten.trim() : null;
}

interface AskTurnViewProps {
  turn: Turn;
  /** The question's heading level: below the page's title, or below a drawer's. */
  headingLevel: "h2" | "h3";
  /** Asks the question again; left out while another answer is arriving. */
  onRetry?: (question: string) => void;
}

/**
 * One question and its answer: the sentences with their chips as they are
 * released, then the notes about what was held back or worked around, the
 * sources, and the feedback once the answer is complete. The answer region
 * is busy while it streams.
 */
export function AskTurnView({ turn, headingLevel: Heading, onRetry }: AskTurnViewProps) {
  const questionId = useId();
  const streaming = turn.status === "streaming";
  const completed = turn.completed;
  const abstained = completed?.abstained === true;
  const modelless = isModelless(turn);
  const rewritten = rewrittenOf(turn);
  const withheld = withheldNote(withheldCount(turn));
  const keywordOnly = isKeywordOnly(turn);
  const unranked = isUnranked(turn);
  const answerId = completed?.answer_id;

  return (
    <article
      data-testid="ask-turn"
      data-status={turn.status}
      data-abstained={abstained ? "true" : undefined}
      aria-labelledby={questionId}
      className="enter-rise flex flex-col gap-4"
    >
      <header className="flex flex-col gap-1">
        <p className="eyebrow">You asked</p>
        <Heading id={questionId} className="text-lg text-fg [overflow-wrap:anywhere]">
          {turn.question}
        </Heading>
        {rewritten && <p className="text-sm text-fg-muted">Searched as “{rewritten}”</p>}
      </header>

      <div data-testid="ask-answer" aria-busy={streaming} className="flex flex-col gap-4">
        {!abstained && keywordOnly && <DegradedBanner kind="keyword-only" />}
        {!abstained && unranked && <DegradedBanner kind="unranked" />}
        {abstained ? (
          <AbstentionCard message={completed?.message ?? ABSTENTION_FALLBACK} />
        ) : modelless && turn.sentences.length === 0 ? (
          <NoModelBanner message={completed?.message ?? null} />
        ) : (
          <AnswerText sentences={turn.sentences} sources={turn.sources} streaming={streaming} />
        )}
        {modelless && turn.sentences.length > 0 && (
          <p data-testid="ask-partial" className="flex items-start gap-2 text-sm text-fg-muted">
            <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
            {completed?.message ?? PARTIAL_FALLBACK}
          </p>
        )}
        {withheld && <WithheldNote note={withheld} />}
        {turn.status === "stopped" && (
          <p data-testid="ask-stopped" className="flex items-start gap-2 text-sm text-fg-muted">
            <Hand aria-hidden className="mt-0.5 size-4 shrink-0" />
            {turn.sentences.length > 0 ? "The answer was stopped. The sentences above are the part that arrived." : "The answer was stopped before it began."}
          </p>
        )}
        {turn.status === "failed" && turn.failure && <FailureNote failure={turn.failure} onRetry={onRetry && (() => onRetry(turn.question))} />}
        {!abstained && (
          <SourceList
            sources={turn.sources}
            headingLevel={Heading === "h2" ? "h3" : "h4"}
            title={modelless && turn.sentences.length === 0 ? "Passages that look most relevant" : "Sources"}
          />
        )}
      </div>

      {turn.status === "completed" && answerId && <AnswerFeedback onSend={(feedback) => sendFeedback(answerId, feedback)} />}
    </article>
  );
}
