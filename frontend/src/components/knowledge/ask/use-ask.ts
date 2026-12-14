"use client";

import { useEffect, useReducer, useRef, useState } from "react";

import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { askPolicies } from "@/lib/knowledge/ask";

import { conversationReducer, historyOf, type Turn } from "./conversation";

export interface Asking {
  /** Newest first. */
  turns: Turn[];
  /** True while an answer is arriving; another question waits until it ends. */
  streaming: boolean;
  ask: (question: string) => void;
  /** Stops the answer that is arriving; what was released stays. */
  stop: () => void;
}

/**
 * A conversation with the policies: one question at a time, each answer read
 * as it streams in. Stopping it, or leaving the page, closes the connection,
 * and the API stops writing.
 */
export function useAsk(documentId?: string): Asking {
  const [turns, dispatch] = useReducer(conversationReducer, []);
  const [streaming, setStreaming] = useState(false);
  const active = useRef<AbortController | null>(null);

  // A hidden or closed page asks for nothing more.
  useEffect(() => () => active.current?.abort(), []);

  function ask(question: string) {
    if (active.current !== null) {
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    // Turns are never removed, so their count makes a fresh id.
    const id = `turn-${turns.length + 1}`;
    const asked = question.trim();
    dispatch({ type: "asked", id, question: asked });
    setStreaming(true);
    void askPolicies(
      { question: asked, history: historyOf(turns), documentId },
      { signal: controller.signal, onEvent: (event) => dispatch({ type: "event", id, event }) },
    ).then((outcome) => {
      if (outcome.kind === "signed-out") {
        redirectToSignIn();
      }
      dispatch({ type: "finished", id, outcome });
      if (active.current === controller) {
        active.current = null;
        setStreaming(false);
      }
    });
  }

  function stop() {
    active.current?.abort();
  }

  return { turns, streaming, ask, stop };
}
