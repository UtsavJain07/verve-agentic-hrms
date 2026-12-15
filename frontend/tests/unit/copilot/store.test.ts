import { beforeEach, describe, expect, it } from "vitest";

import { useCopilotStore } from "@/lib/copilot/store";

const THREAD_ID = "0193a7c2-0000-7000-8000-0000000000a1";
const RUN_ID = "0193a7c2-0000-7000-8000-0000000000b1";

beforeEach(() => {
  useCopilotStore.setState({ isOpen: false, used: false, threadId: null, lastRunId: null, waiting: false, returnFocus: null });
});

describe("the copilot store", () => {
  it("starts closed, unused, on a new conversation, with no run yet", () => {
    const { isOpen, used, threadId, lastRunId, waiting } = useCopilotStore.getState();
    expect({ isOpen, used, threadId, lastRunId, waiting }).toEqual({ isOpen: false, used: false, threadId: null, lastRunId: null, waiting: false });
  });

  it("opens and closes the drawer, and opening twice keeps it open", () => {
    const { open, close } = useCopilotStore.getState();
    open();
    open();
    expect(useCopilotStore.getState()).toMatchObject({ isOpen: true, used: true });
    close();
    expect(useCopilotStore.getState()).toMatchObject({ isOpen: false, used: true });
  });

  it("toggles the drawer each time", () => {
    const { toggle } = useCopilotStore.getState();
    toggle();
    expect(useCopilotStore.getState().isOpen).toBe(true);
    toggle();
    expect(useCopilotStore.getState().isOpen).toBe(false);
  });

  it("remembers where focus was when the drawer opened, and keeps it while the drawer stays open", () => {
    const field = document.createElement("input");
    document.body.append(field);
    field.focus();
    useCopilotStore.getState().toggle();
    expect(useCopilotStore.getState().returnFocus).toBe(field);

    const opener = document.createElement("button");
    useCopilotStore.getState().open(opener);
    expect(useCopilotStore.getState().returnFocus).toBe(field);
    useCopilotStore.getState().close();
    useCopilotStore.getState().open(opener);
    expect(useCopilotStore.getState().returnFocus).toBe(opener);
    field.remove();
  });

  it("remembers the conversation on screen and the latest run, and starts a new conversation on null", () => {
    const { setThread, setLastRun } = useCopilotStore.getState();
    setThread(THREAD_ID);
    setLastRun(RUN_ID);
    expect(useCopilotStore.getState()).toMatchObject({ threadId: THREAD_ID, lastRunId: RUN_ID });
    setThread(null);
    expect(useCopilotStore.getState()).toMatchObject({ threadId: null, lastRunId: RUN_ID });
  });

  it("keeps the conversation when the drawer closes, so the Vera page shows the same one", () => {
    const { open, close, setThread } = useCopilotStore.getState();
    open();
    setThread(THREAD_ID);
    close();
    expect(useCopilotStore.getState()).toMatchObject({ isOpen: false, threadId: THREAD_ID });
  });

  it("says whether the latest run waits for approval", () => {
    useCopilotStore.getState().setWaiting(true);
    expect(useCopilotStore.getState().waiting).toBe(true);
  });
});
