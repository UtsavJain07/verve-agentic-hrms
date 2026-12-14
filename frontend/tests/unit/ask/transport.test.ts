// @vitest-environment node
import { describe, expect, it, vi } from "vitest";

import {
  ASK_PATH,
  askBody,
  askPolicies,
  historyFrom,
  INTERRUPTED_MESSAGE,
  refusalMessage,
  withoutMarkers,
  type AskInput,
} from "@/lib/knowledge/ask";
import type { AskEvent } from "@/lib/knowledge/ask-events";

import {
  abstainedStream,
  answeredStream,
  completedEvent,
  fakeFetch,
  frame,
  headersOf,
  openStream,
  problemAnswer,
  resetSeq,
  retrievalEvent,
  streamResponse,
  streamText,
} from "../../support/ask";

const INPUT: AskInput = { question: "  Can I carry forward unused sick leave?  ", history: [] };

async function ask(fetch: typeof globalThis.fetch, input: AskInput = INPUT, signal = new AbortController().signal) {
  const events: AskEvent[] = [];
  const outcome = await askPolicies(input, { signal, onEvent: (event) => events.push(event), fetch });
  return { outcome, events };
}

describe("askPolicies", () => {
  it("posts the question through the proxy as a stream request with the CSRF header", async () => {
    const server = fakeFetch(() => streamResponse(answeredStream()));
    await ask(server.fetch, { question: "Sick leave?", history: [{ question: "Earlier?", answer: "Earlier answer." }], documentId: "doc-1" });
    const [request] = server.sent;
    expect(request?.url).toBe(ASK_PATH);
    expect(request?.init.method).toBe("POST");
    expect(headersOf(request?.init ?? {})).toMatchObject({ accept: "text/event-stream", "content-type": "application/json", "x-verve-csrf": "1" });
    expect(JSON.parse(String(request?.init.body))).toEqual({ question: "Sick leave?", history: [{ question: "Earlier?", answer: "Earlier answer." }], document_id: "doc-1" });
  });

  it("sends no document id when asking about every policy, and the question trimmed", () => {
    expect(JSON.parse(askBody(INPUT))).toEqual({ question: "Can I carry forward unused sick leave?", history: [] });
  });

  it("hands on every event in order and ends completed", async () => {
    const events = answeredStream();
    const { outcome, events: received } = await ask(fakeFetch(() => streamResponse(events)).fetch);
    expect(outcome).toEqual({ kind: "completed" });
    expect(received).toEqual(events);
  });

  it("reads a stream cut at awkward places, inside a field, a line ending or a character", async () => {
    resetSeq();
    const events: AskEvent[] = [retrievalEvent(), { ...completedEvent(), message: "Für alle: 12 Tage — ₹1,20,000" }];
    for (const size of [1, 3, 7, 64]) {
      const { outcome, events: received } = await ask(fakeFetch(() => streamResponse(events, size)).fetch);
      expect(outcome.kind).toBe("completed");
      expect(received).toEqual(events);
    }
  });

  it("skips pings, unknown events and malformed data without stopping", async () => {
    resetSeq();
    const retrieval = retrievalEvent();
    const completed = completedEvent();
    const text = `: ping\n\n${frame(retrieval)}event: answer.thinking\ndata: {"type":"answer.thinking"}\n\nevent: citation\ndata: {oops\n\n${frame(completed)}`;
    const stream = openStream();
    stream.send(text);
    stream.end();
    const { outcome, events } = await ask(fakeFetch(() => stream.response).fetch);
    expect(outcome.kind).toBe("completed");
    expect(events).toEqual([retrieval, completed]);
  });

  it("ends interrupted when the stream closes before the last event", async () => {
    resetSeq();
    const { outcome, events } = await ask(fakeFetch(() => streamResponse([retrievalEvent()])).fetch);
    expect(outcome).toEqual({ kind: "interrupted" });
    expect(events).toHaveLength(1);
  });

  it("ends stopped when the person stops it, keeping what arrived", async () => {
    resetSeq();
    const controller = new AbortController();
    const first = retrievalEvent();
    const events: AskEvent[] = [];
    const server = fakeFetch((_url, init) => {
      const stream = openStream(init.signal);
      stream.send(frame(first));
      return stream.response;
    });
    const pending = askPolicies(INPUT, { signal: controller.signal, onEvent: (event) => events.push(event), fetch: server.fetch });
    await vi.waitFor(() => expect(events).toHaveLength(1));
    controller.abort();
    expect(await pending).toEqual({ kind: "stopped" });
    expect(events).toEqual([first]);
  });

  it("counts an answer as complete when the connection breaks after its last event", async () => {
    const connection = new AbortController();
    const stream = openStream(connection.signal);
    stream.send(streamText(abstainedStream()));
    const events: AskEvent[] = [];
    const pending = askPolicies(INPUT, { signal: new AbortController().signal, onEvent: (event) => events.push(event), fetch: fakeFetch(() => stream.response).fetch });
    await vi.waitFor(() => expect(events.map((event) => event.type)).toContain("answer.completed"));
    connection.abort();
    expect(await pending).toEqual({ kind: "completed" });
  });

  it("is signed out on a 401", async () => {
    const { outcome } = await ask(fakeFetch(() => problemAnswer(401, "unauthorized")).fetch);
    expect(outcome).toEqual({ kind: "signed-out" });
  });

  it("is refused with the API's problem on a 422", async () => {
    const { outcome } = await ask(fakeFetch(() => problemAnswer(422, "validation-failed")).fetch);
    expect(outcome).toMatchObject({ kind: "refused", problem: { status: 422, type: "urn:verve:problem:validation-failed" }, retryAfterSeconds: null });
  });

  it("is refused on a 429 with how long to wait", async () => {
    const { outcome } = await ask(fakeFetch(() => problemAnswer(429, "rate-limited", "120")).fetch);
    expect(outcome).toMatchObject({ kind: "refused", problem: { status: 429 }, retryAfterSeconds: 120 });
  });

  it("is refused when the answer is not a stream", async () => {
    const { outcome } = await ask(fakeFetch(() => new Response("{}", { status: 200, headers: { "content-type": "application/json" } })).fetch);
    expect(outcome).toMatchObject({ kind: "refused", problem: { title: "Unexpected answer" } });
  });

  it("is offline when no answer comes back, and stopped when it was stopped first", async () => {
    const failing = fakeFetch(() => Promise.reject(new TypeError("Failed to fetch")));
    expect((await ask(failing.fetch)).outcome).toEqual({ kind: "offline" });
    const controller = new AbortController();
    controller.abort();
    expect((await ask(failing.fetch, INPUT, controller.signal)).outcome).toEqual({ kind: "stopped" });
  });
});

describe("refusalMessage", () => {
  it("says when asking works again after too many questions", () => {
    const problem = { type: "urn:verve:problem:rate-limited", title: "Too many requests", status: 429, detail: "Slow down." };
    expect(refusalMessage(problem, 120).detail).toBe("You have asked a lot of questions in a short time. You can ask again in 2 minutes.");
    expect(refusalMessage(problem, null).detail).toContain("in a few minutes");
  });

  it("gives other refusals the API's own words", () => {
    const problem = { type: "urn:verve:problem:validation-failed", title: "Invalid request", status: 422, detail: "The question is too short." };
    expect(refusalMessage(problem, null).detail).toBe("The question is too short.");
  });

  it("has words for an answer that broke off", () => {
    expect(INTERRUPTED_MESSAGE.title).toBe("The answer stopped arriving");
  });
});

describe("history", () => {
  it("strips the citation markers from an answer", () => {
    expect(withoutMarkers("It lapses [1]. Ask HR [1, 2][3].")).toBe("It lapses. Ask HR.");
  });

  it("sends the last two finished turns, oldest first, cut to the API's limit", () => {
    const turns = [
      { question: "First?", sentences: ["One [1]."], message: null },
      { question: "Second?", sentences: [], message: "Not covered." },
      { question: "Third?", sentences: ["x".repeat(1_500)], message: null },
    ];
    const history = historyFrom(turns);
    expect(history.map((turn) => turn.question)).toEqual(["Second?", "Third?"]);
    expect(history[0]?.answer).toBe("Not covered.");
    expect(history[1]?.answer).toHaveLength(1_200);
  });

  it("leaves out a turn that said nothing", () => {
    expect(historyFrom([{ question: "Empty?", sentences: [], message: null }])).toEqual([]);
  });
});
