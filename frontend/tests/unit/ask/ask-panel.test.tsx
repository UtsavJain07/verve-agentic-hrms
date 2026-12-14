import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AskPanelBody from "@/components/knowledge/ask/ask-panel-body";
import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import type { AskEvent } from "@/lib/knowledge/ask-events";
import type { MetaResponse } from "@/lib/system/types";

import {
  ABSTENTION,
  ANSWER_ID,
  abstainedStream,
  answeredStream,
  citationEvent,
  completedEvent,
  deltaEvent,
  fakeFetch,
  knowledgeViewer,
  openStream,
  problemAnswer,
  resetSeq,
  retrievalEvent,
  withheldEvent,
  withMeta,
  type OpenStream,
} from "../../support/ask";
import { fakeApi, pageWrapper, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("@/lib/auth/sign-in-redirect", () => ({ redirectToSignIn: vi.fn() }));

let api: FakeApi;
let streams: OpenStream[];
let browser: ReturnType<typeof fakeFetch>;

/** The browser's fetch answers each question with a stream the test writes to, unless `answer` says otherwise. */
function serveAnswers(answer?: (url: string, init: RequestInit) => Response) {
  streams = [];
  browser = fakeFetch((url, init) => {
    if (answer) {
      return answer(url, init);
    }
    const stream = openStream(init.signal);
    streams.push(stream);
    return stream.response;
  });
  vi.stubGlobal("fetch", browser.fetch);
}

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  vi.mocked(redirectToSignIn).mockClear();
  serveAnswers();
});

function renderPanel({ mode = "live", documentId, compact = false }: { mode?: MetaResponse["ai"]["mode"]; documentId?: string; compact?: boolean } = {}) {
  render(<AskPanelBody documentId={documentId} compact={compact} />, {
    wrapper: pageWrapper(withMeta(testQueryClient(), mode), knowledgeViewer("employee")),
  });
}

function box(): HTMLTextAreaElement {
  return screen.getByRole("textbox", { name: /Ask/ }) as HTMLTextAreaElement;
}

function askByKeyboard(question: string) {
  fireEvent.change(box(), { target: { value: question } });
  fireEvent.keyDown(box(), { key: "Enter" });
}

/** Sends `events` on the latest stream and lets the page catch up. */
async function stream(events: readonly AskEvent[], end = false) {
  const current = streams.at(-1);
  if (!current) {
    throw new Error("no question was asked");
  }
  await act(async () => {
    current.sendEvents(events);
    if (end) {
      current.end();
    }
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function sentBody(index = 0): unknown {
  return JSON.parse(String(browser.sent[index]?.init.body));
}

describe("asking a question", () => {
  it("sends the question on Enter, keeps Shift+Enter for a new line, and offers three questions to start from", async () => {
    renderPanel();
    expect(within(screen.getByRole("list", { name: "Or start with one of these" })).getAllByRole("button")).toHaveLength(3);
    fireEvent.change(box(), { target: { value: "Can I carry forward" } });
    fireEvent.keyDown(box(), { key: "Enter", shiftKey: true });
    expect(browser.sent).toHaveLength(0);
    askByKeyboard("Can I carry forward unused sick leave?");
    await waitFor(() => expect(browser.sent).toHaveLength(1));
    expect(sentBody()).toEqual({ question: "Can I carry forward unused sick leave?", history: [] });
    expect(box().value).toBe("");
    expect(screen.queryByRole("list", { name: "Or start with one of these" })).toBeNull();
  });

  it("asks about one policy when it is given one", async () => {
    renderPanel({ documentId: "doc-1", compact: true });
    expect(screen.getByRole("textbox", { name: "Ask about this policy" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "What does this policy cover?" }));
    await waitFor(() => expect(browser.sent).toHaveLength(1));
    expect(sentBody()).toMatchObject({ question: "What does this policy cover?", document_id: "doc-1" });
    expect(document.activeElement).toBe(box());
  });

  it("will not send a question shorter than three characters", () => {
    renderPanel();
    askByKeyboard("Hi");
    expect(browser.sent).toHaveLength(0);
    expect((screen.getByTestId("ask-send") as HTMLButtonElement).disabled).toBe(true);
  });

  it("streams the answer sentence by sentence, busy until it completes, and announces it once", async () => {
    renderPanel();
    askByKeyboard("Can I carry forward unused sick leave?");
    await waitFor(() => expect(streams).toHaveLength(1));
    const answer = screen.getByTestId("ask-answer");
    const announcement = screen.getByTestId("ask-announcement");
    expect(screen.getByRole("heading", { level: 2, name: "Can I carry forward unused sick leave?" })).toBeTruthy();
    expect(answer.getAttribute("aria-busy")).toBe("true");
    expect(screen.getByTestId("ask-stop")).toBeTruthy();

    const [retrieval, citation, first, second, completed] = answeredStream();
    await stream([retrieval, citation, first].filter((event) => event !== undefined));
    expect(screen.getAllByTestId("ask-sentence")).toHaveLength(1);
    expect(screen.getByTestId("ask-caret")).toBeTruthy();
    expect(announcement.textContent).toBe("");

    await stream([second, completed].filter((event) => event !== undefined), true);
    expect(screen.getAllByTestId("ask-sentence")).toHaveLength(2);
    expect(screen.queryByTestId("ask-caret")).toBeNull();
    expect(answer.getAttribute("aria-busy")).toBe("false");
    expect(announcement.getAttribute("role")).toBe("status");
    expect(announcement.textContent).toBe("Unused sick leave does not carry forward. It lapses at the end of the leave year. Answer complete, with 1 source.");
    expect(screen.getAllByTestId("citation-chip").map((chip) => chip.getAttribute("aria-label"))).toEqual([
      "Source 1: Leave policy, version 2",
      "Source 1: Leave policy, version 2",
    ]);
    const sources = screen.getAllByTestId("ask-source");
    expect(sources).toHaveLength(1);
    expect(within(sources[0] as HTMLElement).getByRole("link").getAttribute("href")).toContain("chunk=");
    expect(screen.getByTestId("ask-send")).toBeTruthy();
    expect(screen.getByTestId("ask-feedback").getAttribute("data-state")).toBe("asking");
  });

  it("sends the last answers back with a follow-up, without their markers", async () => {
    renderPanel();
    askByKeyboard("Can I carry forward unused sick leave?");
    await waitFor(() => expect(streams).toHaveLength(1));
    await stream(answeredStream(), true);
    askByKeyboard("What about earned leave?");
    await waitFor(() => expect(browser.sent).toHaveLength(2));
    expect(sentBody(1)).toEqual({
      question: "What about earned leave?",
      history: [{ question: "Can I carry forward unused sick leave?", answer: "Unused sick leave does not carry forward. It lapses at the end of the leave year." }],
    });
    expect(screen.getAllByTestId("ask-turn").map((turn) => turn.getAttribute("data-status"))).toEqual(["streaming", "completed"]);
  });

  it("shows the abstention as a calm card with no chips and no sources", async () => {
    renderPanel();
    askByKeyboard("What does the manager handbook say about calibration huddles?");
    await waitFor(() => expect(streams).toHaveLength(1));
    await stream(abstainedStream(), true);
    expect(screen.getByTestId("ask-abstention").textContent).toContain(ABSTENTION);
    expect(screen.getByTestId("ask-turn").getAttribute("data-abstained")).toBe("true");
    expect(screen.queryByTestId("citation-chip")).toBeNull();
    expect(screen.queryByTestId("ask-source")).toBeNull();
    expect(screen.getByTestId("ask-announcement").textContent).toBe(ABSTENTION);
  });

  it("marks a keyword-only search and a search ranked without the reranker", async () => {
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    await waitFor(() => expect(streams).toHaveLength(1));
    resetSeq();
    await stream([retrievalEvent({ mode: "keyword_only", degraded: ["embeddings_unavailable", "reranker_unavailable"] })]);
    expect(screen.getAllByTestId("ask-degraded").map((banner) => banner.getAttribute("data-kind"))).toEqual(["keyword-only", "unranked"]);
  });

  it("shows the passages, under the API's words, when no model could write the answer", async () => {
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    await waitFor(() => expect(streams).toHaveLength(1));
    resetSeq();
    const message = "Vera can't write an answer right now (the AI models are at their free limit, try again in 3 minutes). These passages look most relevant:";
    await stream([retrievalEvent(), citationEvent(1), completedEvent({ degraded: ["quota_exhausted"], message, model: null })], true);
    expect(screen.getByTestId("ask-degraded").getAttribute("data-kind")).toBe("no-model");
    expect(screen.getByTestId("ask-degraded").textContent).toBe(message);
    expect(screen.getByRole("heading", { name: "Passages that look most relevant" })).toBeTruthy();
    expect(screen.getAllByTestId("ask-source")).toHaveLength(1);
  });

  it("keeps the sentences that arrived and says the rest could not be written", async () => {
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    await waitFor(() => expect(streams).toHaveLength(1));
    resetSeq();
    await stream(
      [retrievalEvent(), citationEvent(1), deltaEvent(0, "It lapses [1]."), completedEvent({ degraded: ["llm_unavailable"], message: "The rest of the answer could not be written." })],
      true,
    );
    expect(screen.getAllByTestId("ask-sentence")).toHaveLength(1);
    expect(screen.getByTestId("ask-partial").textContent).toBe("The rest of the answer could not be written.");
  });

  it("says how many sentences were withheld", async () => {
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    await waitFor(() => expect(streams).toHaveLength(1));
    resetSeq();
    await stream([retrievalEvent(), citationEvent(1), deltaEvent(0, "It lapses [1]."), withheldEvent(1), completedEvent({ withheld: 1 })], true);
    expect(screen.getByTestId("ask-withheld").textContent).toBe("One sentence was withheld because the sources did not support it.");
  });

  it("stops the answer, keeping what arrived", async () => {
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    await waitFor(() => expect(streams).toHaveLength(1));
    resetSeq();
    await stream([retrievalEvent(), citationEvent(1), deltaEvent(0, "It lapses [1].")]);
    fireEvent.click(screen.getByTestId("ask-stop"));
    await waitFor(() => expect(screen.getByTestId("ask-turn").getAttribute("data-status")).toBe("stopped"));
    expect(screen.getAllByTestId("ask-sentence")).toHaveLength(1);
    expect(screen.getByTestId("ask-stopped")).toBeTruthy();
    expect(screen.getByTestId("ask-answer").getAttribute("aria-busy")).toBe("false");
    expect(screen.getByTestId("ask-announcement").textContent).toBe("The answer was stopped.");
  });

  it("says how long to wait after too many questions, and offers to ask again", async () => {
    serveAnswers(() => problemAnswer(429, "rate-limited", "90"));
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    const failure = await screen.findByTestId("ask-failure");
    expect(failure.textContent).toContain("You have asked a lot of questions in a short time. You can ask again in");
    serveAnswers();
    fireEvent.click(within(failure).getByRole("button", { name: "Ask again" }));
    await waitFor(() => expect(streams).toHaveLength(1));
    expect(sentBody()).toMatchObject({ question: "Sick leave carry forward?" });
  });

  it("shows a refused question's reason from the API", async () => {
    serveAnswers(() => problemAnswer(422, "validation-failed"));
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    expect((await screen.findByTestId("ask-failure")).textContent).toContain("The API refused this in a test (validation-failed).");
  });

  it("goes to sign in when the session is over", async () => {
    serveAnswers(() => problemAnswer(401, "unauthorized"));
    renderPanel();
    askByKeyboard("Sick leave carry forward?");
    await waitFor(() => expect(redirectToSignIn).toHaveBeenCalledOnce());
  });
});

describe("the note about the models", () => {
  it("is shown for demo models and replayed answers only", async () => {
    renderPanel({ mode: "fake" });
    expect((await screen.findByTestId("ai-mode-note")).textContent).toContain("Demo models");
  });

  it("names replayed answers", async () => {
    renderPanel({ mode: "replay" });
    expect((await screen.findByTestId("ai-mode-note")).textContent).toContain("Replayed answers");
  });

  it("is absent with live models", () => {
    renderPanel({ mode: "live" });
    expect(screen.queryByTestId("ai-mode-note")).toBeNull();
  });
});

describe("feedback", () => {
  async function answered() {
    renderPanel();
    askByKeyboard("Can I carry forward unused sick leave?");
    await waitFor(() => expect(streams).toHaveLength(1));
    await stream(answeredStream(), true);
  }

  it("sends a yes at once", async () => {
    api.on("POST", /^\/knowledge\/answers\/([^/]+)\/feedback$/, () => Response.json({ id: ANSWER_ID }));
    await answered();
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(screen.getByTestId("ask-feedback").getAttribute("data-state")).toBe("sent"));
    const [request] = api.sent("POST", /feedback$/);
    expect(request?.url).toContain(`/knowledge/answers/${ANSWER_ID}/feedback`);
    expect(await request?.json()).toEqual({ helpful: true });
  });

  it("asks what was wrong before sending a no, with an optional note", async () => {
    api.on("POST", /feedback$/, () => Response.json({ id: ANSWER_ID }));
    await answered();
    fireEvent.click(screen.getByRole("button", { name: "No" }));
    const form = screen.getByTestId("ask-feedback");
    expect(within(form).getByRole("group", { name: "What was wrong with the answer?" })).toBeTruthy();
    fireEvent.click(within(form).getByRole("radio", { name: "It's out of date" }));
    fireEvent.change(within(form).getByRole("textbox", { name: /Anything to add/ }), { target: { value: "  The 2025 rule changed.  " } });
    fireEvent.click(within(form).getByRole("button", { name: "Send feedback" }));
    await waitFor(() => expect(screen.getByTestId("ask-feedback").getAttribute("data-state")).toBe("sent"));
    expect(await api.sent("POST", /feedback$/)[0]?.json()).toEqual({ helpful: false, reason: "outdated", note: "The 2025 rule changed." });
    fireEvent.click(screen.getByRole("button", { name: "Change your feedback" }));
    expect(screen.getByTestId("ask-feedback").getAttribute("data-state")).toBe("asking");
  });

  it("shows a failure with a way to try again", async () => {
    api.on("POST", /feedback$/, () => problemAnswer(404, "not-found"));
    await answered();
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(screen.getByTestId("ask-feedback").getAttribute("data-state")).toBe("failed"));
    api.on("POST", /feedback$/, () => Response.json({ id: ANSWER_ID }));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByTestId("ask-feedback").getAttribute("data-state")).toBe("sent"));
  });
});
