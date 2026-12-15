import { useEffect, useSyncExternalStore } from "react";

import { useCopilotStore } from "./store";

/*
 * The conversation on screen survives a reload of the tab: its id (and the
 * latest run's) are kept in the tab's session storage, so a reload, or the
 * next full page load, opens Vera on the same conversation, with a proposal
 * still waiting where it was. Session storage belongs to one tab and is gone
 * when the tab closes; it holds two ids and nothing else.
 */

export const MEMORY_KEY = "verve.vera.conversation";

interface Remembered {
  threadId: string | null;
  lastRunId: string | null;
}

const ID = /^[0-9a-f-]{36}$/i;

function idOrNull(value: unknown): string | null {
  return typeof value === "string" && ID.test(value) ? value : null;
}

/** What the tab remembers; nulls when nothing (or something unreadable) is there. */
export function readMemory(): Remembered {
  try {
    const parsed: unknown = JSON.parse(window.sessionStorage.getItem(MEMORY_KEY) ?? "null");
    if (typeof parsed === "object" && parsed !== null) {
      const record = parsed as Record<string, unknown>;
      return { threadId: idOrNull(record.threadId), lastRunId: idOrNull(record.lastRunId) };
    }
  } catch {
    // Storage may be off or full of something else: start afresh.
  }
  return { threadId: null, lastRunId: null };
}

function writeMemory(remembered: Remembered) {
  try {
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify(remembered));
  } catch {
    // Without storage the conversation is simply not remembered.
  }
}

let restored = false;
const restoreReaders = new Set<() => void>();

/** Puts the remembered conversation back once per page load, unless one is on screen already. */
export function restoreConversation() {
  if (restored) {
    return;
  }
  restored = true;
  const { threadId, lastRunId } = useCopilotStore.getState();
  if (threadId === null && lastRunId === null) {
    const remembered = readMemory();
    useCopilotStore.setState(remembered);
  }
  restoreReaders.forEach((reader) => reader());
}

/** For tests: the next restore reads storage again. */
export function forgetRestore() {
  restored = false;
}

function subscribeRestore(reader: () => void) {
  restoreReaders.add(reader);
  return () => restoreReaders.delete(reader);
}

/**
 * Restores the conversation, then remembers every change to it, while the
 * component is mounted. True once the restore has happened, so what shows
 * the conversation can wait for it instead of flashing a new one first.
 */
export function useConversationMemory(): boolean {
  useEffect(() => {
    restoreConversation();
    return useCopilotStore.subscribe((state, previous) => {
      if (state.threadId !== previous.threadId || state.lastRunId !== previous.lastRunId) {
        writeMemory({ threadId: state.threadId, lastRunId: state.lastRunId });
      }
    });
  }, []);
  return useSyncExternalStore(
    subscribeRestore,
    () => restored,
    () => false,
  );
}
