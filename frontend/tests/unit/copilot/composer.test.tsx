import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Composer } from "@/components/copilot/composer";
import { RunFeedbackPrompt } from "@/components/copilot/feedback";
import { Suggestions } from "@/components/copilot/suggestions";
import { COMPOSER_ATTRIBUTE } from "@/lib/copilot/shortcut";

import { RUN_ID, json } from "../../support/copilot";
import { fakeApi, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
});

interface ComposerOptions {
  busy?: boolean;
  waiting?: boolean;
  sending?: boolean;
  onSend?: (message: string) => Promise<unknown>;
  onStop?: () => void;
}

function renderComposer({ busy = false, waiting = false, sending = false, onSend = vi.fn(() => Promise.resolve()), onStop = vi.fn() }: ComposerOptions = {}) {
  render(<Composer variant="page" busy={busy} waiting={waiting} sending={sending} stopping={false} onSend={onSend} onStop={onStop} />);
  return { box: screen.getByRole("textbox", { name: "Message Vera" }) as HTMLTextAreaElement, onSend, onStop };
}

describe("the message box", () => {
  it("is marked as Vera's, for the shortcut, and holds at most 1,000 characters", () => {
    const { box } = renderComposer();
    expect(box.getAttribute(COMPOSER_ATTRIBUTE)).toBe("page");
    expect(box.maxLength).toBe(1000);
  });

  it("sends on Enter, trimmed, and empties the box; Shift+Enter is a new line", async () => {
    const { box, onSend } = renderComposer();
    fireEvent.change(box, { target: { value: "  who is out next week?  " } });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("who is out next week?");
    await waitFor(() => expect(box.value).toBe(""));
  });

  it("sends nothing blank", () => {
    const { box, onSend } = renderComposer();
    fireEvent.change(box, { target: { value: "   " } });
    expect(screen.getByRole("button", { name: "Send" }).hasAttribute("disabled")).toBe(true);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
  });

  it("offers Stop in Send's place while a run is open, and says what stopping does", () => {
    const onSend = vi.fn(() => Promise.resolve());
    const onStop = vi.fn();
    const { box } = renderComposer({ busy: true, waiting: true, onSend, onStop });
    fireEvent.change(box, { target: { value: "and next month?" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Stop cancels the proposal/)).toBeTruthy();
  });

  it("puts the message back when sending it fails", async () => {
    const { box } = renderComposer({ onSend: () => Promise.reject(new Error("offline")) });
    fireEvent.change(box, { target: { value: "apply casual leave next Thu–Fri" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(box.value).toBe("apply casual leave next Thu–Fri"));
  });

  it("counts down the characters left near the limit", () => {
    const { box } = renderComposer();
    fireEvent.change(box, { target: { value: "x".repeat(950) } });
    expect(screen.getByText(/50 characters left\./)).toBeTruthy();
  });
});

describe("the prompts to start from", () => {
  it("shows the API's prompts for the page, and picking one sends its message", async () => {
    api.on("GET", /^\/copilot\/suggestions\?page=%2Fapp%2Fleave$/, () => json({ prompts: [{ label: "Apply for leave", message: "apply casual leave next Thu–Fri" }] }));
    const onPick = vi.fn();
    render(
      <QueryClientProvider client={testQueryClient()}>
        <Suggestions page="/app/leave" disabled={false} onPick={onPick} />
      </QueryClientProvider>,
    );
    const list = await screen.findByRole("list", { name: "Try asking" });
    fireEvent.click(within(list).getByRole("button", { name: "Apply for leave" }));
    expect(onPick).toHaveBeenCalledWith("apply casual leave next Thu–Fri");
  });
});

describe("feedback on a finished answer", () => {
  const FEEDBACK = new RegExp(`^/copilot/runs/${RUN_ID}/feedback$`);

  function renderFeedback() {
    render(
      <QueryClientProvider client={testQueryClient()}>
        <RunFeedbackPrompt runId={RUN_ID} initial={null} />
      </QueryClientProvider>,
    );
  }

  it("sends a yes at once", async () => {
    api.on("POST", FEEDBACK, () => json({ run_id: RUN_ID, rating: "up", tags: [], comment: null, updated_at: "2026-10-22T04:30:00Z" }));
    renderFeedback();
    fireEvent.click(within(screen.getByRole("group", { name: "Did Vera help?" })).getByRole("button", { name: "Yes" }));
    expect(await screen.findByText("Thanks for letting us know Vera helped.")).toBeTruthy();
    expect(await api.sent("POST", FEEDBACK)[0]!.json()).toEqual({ rating: "up", tags: [], comment: null });
  });

  it("asks what went wrong after a no, and sends the tags and the comment", async () => {
    api.on("POST", FEEDBACK, () => json({ run_id: RUN_ID, rating: "down", tags: ["not_cited"], comment: "No source.", updated_at: "2026-10-22T04:30:00Z" }));
    renderFeedback();
    fireEvent.click(screen.getByRole("button", { name: "No" }));
    const reasons = screen.getByRole("group", { name: "What went wrong?" });
    fireEvent.click(within(reasons).getByRole("checkbox", { name: "Its sources don't back it up" }));
    fireEvent.click(within(reasons).getByRole("checkbox", { name: "It took too long" }));
    fireEvent.change(screen.getByLabelText(/Anything to add/), { target: { value: "  No source.  " } });
    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(await screen.findByText("Thanks. This helps make Vera better.")).toBeTruthy();
    expect(await api.sent("POST", FEEDBACK)[0]!.json()).toEqual({ rating: "down", tags: ["not_cited", "too_slow"], comment: "No source." });
  });
});
