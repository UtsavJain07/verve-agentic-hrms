"use client";

import { useState } from "react";

import type { AnswerSentence } from "@/lib/copilot/events";
import { withoutMarkers } from "@/lib/copilot/markdown";
import type { TurnStatus } from "@/lib/copilot/reducer";

/** Said once the answer is complete. */
export const FINISHED_ANNOUNCEMENT = "Vera finished.";

/** What the announcer has said of a turn so far. */
export interface Heard {
  /** Sentences already said (or already there when the turn was first seen). */
  count: number;
  /** The run was seen still going, so its end is news. */
  sawOpen: boolean;
  /** Its end has been dealt with. */
  ended: boolean;
  /** What the region says now. */
  text: string;
}

/**
 * The announcer's next state: the same object when there is nothing new to
 * say. The first time the turn is known, whatever is there already counts
 * as heard, unless the asker has just sent it (`fresh`).
 */
export function hear(heard: Heard | null, sentences: readonly AnswerSentence[], status: TurnStatus, fresh: boolean): Heard | null {
  const completed = status === "completed";
  if (heard === null) {
    if (status === "pending" && sentences.length === 0) {
      return null;
    }
    heard = { count: fresh ? 0 : sentences.length, sawOpen: fresh || !completed, ended: !fresh && completed, text: "" };
  }
  const fresher = sentences.slice(heard.count);
  const ends = completed && !heard.ended;
  if (fresher.length === 0 && !ends) {
    return heard;
  }
  const said = fresher.map((sentence) => withoutMarkers(sentence.text).trim()).filter(Boolean);
  if (ends && heard.sawOpen) {
    said.push(FINISHED_ANNOUNCEMENT);
  }
  return { count: sentences.length, sawOpen: heard.sawOpen, ended: heard.ended || ends, text: said.length > 0 ? said.join(" ") : heard.text };
}

interface AnnouncerProps {
  /** The released sentences, in order. */
  sentences: readonly AnswerSentence[];
  status: TurnStatus;
  /** The asker sent this run here: everything it says is news. */
  fresh: boolean;
}

/**
 * What a screen reader hears of Vera's answer: each sentence once, as it is
 * released, then "Vera finished." A turn read back after a reload (or on a
 * later visit) is not read out again: only what arrives while the asker is
 * here is news. The region is polite, so it never interrupts typing.
 */
export function Announcer({ sentences, status, fresh }: AnnouncerProps) {
  const [heard, setHeard] = useState<Heard | null>(null);
  const next = hear(heard, sentences, status, fresh);
  if (next !== heard) {
    // Adjusting state while rendering, as React suggests for state that follows props.
    setHeard(next);
  }
  return (
    <p role="status" aria-live="polite" data-testid="vera-announcer" className="sr-only">
      {next?.text ?? ""}
    </p>
  );
}
