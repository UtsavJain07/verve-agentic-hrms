import { act, render } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { MEMORY_KEY, forgetRestore, readMemory, restoreConversation, useConversationMemory } from "@/lib/copilot/memory";
import { useCopilotStore } from "@/lib/copilot/store";

import { RUN_ID, THREAD_ID } from "../../support/copilot";

beforeEach(() => {
  window.sessionStorage.clear();
  forgetRestore();
  useCopilotStore.setState({ isOpen: false, used: false, threadId: null, lastRunId: null, waiting: false, returnFocus: null });
});

function Remembering({ onRestored }: { onRestored: (restored: boolean) => void }) {
  onRestored(useConversationMemory());
  return null;
}

describe("remembering the conversation across reloads of the tab", () => {
  it("reads nothing from empty or unreadable storage", () => {
    expect(readMemory()).toEqual({ threadId: null, lastRunId: null });
    window.sessionStorage.setItem(MEMORY_KEY, "{not json");
    expect(readMemory()).toEqual({ threadId: null, lastRunId: null });
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify({ threadId: "../../etc", lastRunId: 7 }));
    expect(readMemory()).toEqual({ threadId: null, lastRunId: null });
  });

  it("puts the remembered conversation back once, unless one is on screen already", () => {
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify({ threadId: THREAD_ID, lastRunId: RUN_ID }));
    restoreConversation();
    expect(useCopilotStore.getState()).toMatchObject({ threadId: THREAD_ID, lastRunId: RUN_ID });

    useCopilotStore.setState({ threadId: null, lastRunId: null });
    restoreConversation();
    expect(useCopilotStore.getState().threadId).toBeNull();

    forgetRestore();
    useCopilotStore.setState({ threadId: "0193a7c2-0000-7000-8000-0000000000ff" });
    restoreConversation();
    expect(useCopilotStore.getState().threadId).toBe("0193a7c2-0000-7000-8000-0000000000ff");
  });

  it("restores on mount, says so, and then keeps every change to the conversation", () => {
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify({ threadId: THREAD_ID, lastRunId: null }));
    const seen: boolean[] = [];
    render(<Remembering onRestored={(restored) => seen.push(restored)} />);
    expect(seen.at(0)).toBe(false);
    expect(seen.at(-1)).toBe(true);
    expect(useCopilotStore.getState().threadId).toBe(THREAD_ID);

    act(() => useCopilotStore.getState().setLastRun(RUN_ID));
    expect(JSON.parse(window.sessionStorage.getItem(MEMORY_KEY) ?? "null")).toEqual({ threadId: THREAD_ID, lastRunId: RUN_ID });
    act(() => useCopilotStore.getState().open());
    expect(JSON.parse(window.sessionStorage.getItem(MEMORY_KEY) ?? "null")).toEqual({ threadId: THREAD_ID, lastRunId: RUN_ID });
  });
});
