"use client";

import { useEffect, useReducer } from "react";

import type { IngestSnapshot } from "@/lib/knowledge/pipeline";
import { advance, EMPTY_QUEUE, nextChangeAt, receive, type QueuedStep, type StageQueue } from "@/lib/knowledge/stage-queue";

type QueueAction = { type: "receive"; snapshot: IngestSnapshot; now: number } | { type: "advance"; now: number };

function queueReducer(queue: StageQueue, action: QueueAction): StageQueue {
  return action.type === "receive" ? receive(queue, action.snapshot, action.now) : advance(queue, action.now);
}

/**
 * The moment of a reading to show now: updates go into the stage queue as
 * they arrive, and each stage stays on screen for its minimum time before
 * the next one takes its place. Null until the first update.
 */
export function useStageQueue(snapshot: IngestSnapshot | null): QueuedStep | null {
  const [queue, dispatch] = useReducer(queueReducer, EMPTY_QUEUE);

  useEffect(() => {
    if (snapshot !== null) {
      dispatch({ type: "receive", snapshot, now: Date.now() });
    }
  }, [snapshot]);

  useEffect(() => {
    const at = nextChangeAt(queue);
    if (at === null) {
      return;
    }
    const timer = window.setTimeout(() => dispatch({ type: "advance", now: Date.now() }), Math.max(0, at - Date.now()));
    return () => window.clearTimeout(timer);
  }, [queue]);

  return queue.shown;
}
