// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ResumableEventSource, backoffDelay, type StreamState } from "@/lib/notifications/resumable-event-source";
import type { SseMessage } from "@/lib/notifications/sse-parser";

/** A stream the test writes to, answered as fetch would answer it. */
interface FakeStream {
  send: (text: string) => void;
  end: () => void;
}

/**
 * A fetch that answers each call with the next prepared answer: a status
 * code, or an open event stream the test controls. Aborting the request
 * fails the stream, as a real fetch does.
 */
function fakeServer() {
  const answers: Array<number | "stream" | "network-error"> = [];
  const streams: FakeStream[] = [];
  const calls: Array<{ headers: Record<string, string>; signal: AbortSignal }> = [];
  const fetch = vi.fn(async (_url: string, init: RequestInit) => {
    const signal = init.signal as AbortSignal;
    calls.push({ headers: init.headers as Record<string, string>, signal });
    const answer = answers.shift() ?? "stream";
    if (answer === "network-error") {
      throw new TypeError("Failed to fetch");
    }
    if (typeof answer === "number") {
      return new Response("{}", { status: answer, headers: { "content-type": "application/problem+json" } });
    }
    const encoder = new TextEncoder();
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({
      start(streamController) {
        controller = streamController;
      },
    });
    signal.addEventListener("abort", () => controller.error(new DOMException("Aborted", "AbortError")));
    streams.push({ send: (text) => controller.enqueue(encoder.encode(text)), end: () => controller.close() });
    return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
  });
  return { fetch, answers, streams, calls };
}

function openSource(server: ReturnType<typeof fakeServer>, extra: { random?: () => number } = {}) {
  const messages: SseMessage[] = [];
  const states: StreamState[] = [];
  const onOpen = vi.fn();
  const onUnauthorized = vi.fn();
  const source = new ResumableEventSource({
    url: "/api/stream",
    onMessage: (message) => messages.push(message),
    onOpen,
    onStateChange: (state) => states.push(state),
    onUnauthorized,
    fetch: server.fetch as unknown as typeof fetch,
    random: extra.random ?? (() => 1),
  });
  source.start();
  return { source, messages, states, onOpen, onUnauthorized };
}

const NOTIFICATION = '{"id":"n1","kind":"leave.requested","title":"Priya asked for leave","link":"/app/approvals","created_at":"2026-12-10T04:30:00Z","unread":3}';

beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse("2026-12-10T04:30:00Z") });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("backoffDelay", () => {
  it("doubles the step each attempt, up to the cap, and waits in the upper half of it", () => {
    expect([1, 2, 3, 4].map((attempt) => backoffDelay(attempt, 3_000, 60_000, () => 1))).toEqual([3_000, 6_000, 12_000, 24_000]);
    expect(backoffDelay(1, 3_000, 60_000, () => 0)).toBe(1_500);
    expect(backoffDelay(10, 3_000, 60_000, () => 1)).toBe(60_000);
  });
});

describe("ResumableEventSource", () => {
  it("delivers typed events and announces each connection", async () => {
    const server = fakeServer();
    const { messages, states, onOpen } = openSource(server);
    await vi.advanceTimersByTimeAsync(0);
    server.streams[0]!.send(`: connected\nretry: 3000\n\nevent: notification\nid: 7\ndata: ${NOTIFICATION}\n\n`);
    await vi.advanceTimersByTimeAsync(0);

    expect(server.calls[0]!.headers).toEqual({ accept: "text/event-stream" });
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(states).toEqual(["connecting", "open"]);
    expect(messages).toEqual([{ event: "notification", id: "7", data: NOTIFICATION }]);
  });

  it("reconnects after the server's retry delay when a long stream ends, naming the last event", async () => {
    const server = fakeServer();
    const { onOpen } = openSource(server);
    await vi.advanceTimersByTimeAsync(0);
    const stream = server.streams[0]!;
    stream.send(`retry: 5000\n\nevent: notification\nid: 7\ndata: ${NOTIFICATION}\n\n`);
    // Pings keep it alive for over a minute, then the server ends it on schedule.
    for (let ping = 0; ping < 5; ping += 1) {
      await vi.advanceTimersByTimeAsync(15_000);
      stream.send(": ping\n\n");
    }
    stream.end();
    await vi.advanceTimersByTimeAsync(4_999);
    expect(server.fetch).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1);
    expect(server.fetch).toHaveBeenCalledTimes(2);
    expect(server.calls[1]!.headers).toEqual({ accept: "text/event-stream", "last-event-id": "7" });
    await vi.advanceTimersByTimeAsync(0);
    expect(onOpen).toHaveBeenCalledTimes(2);
  });

  it("backs off for longer and longer while the stream keeps failing", async () => {
    const server = fakeServer();
    server.answers.push("network-error", 502, 503);
    const { states } = openSource(server);
    await vi.advanceTimersByTimeAsync(0);
    expect(server.fetch).toHaveBeenCalledTimes(1);

    // With the random part at its top: 3 s, then 6 s, then 12 s.
    await vi.advanceTimersByTimeAsync(3_000);
    expect(server.fetch).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(5_999);
    expect(server.fetch).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(server.fetch).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(12_000);
    expect(server.fetch).toHaveBeenCalledTimes(4);
    expect(states.filter((state) => state === "waiting")).toHaveLength(3);
  });

  it("treats a stream that ends early as a failure, not a scheduled end", async () => {
    const server = fakeServer();
    openSource(server, { random: () => 0 });
    await vi.advanceTimersByTimeAsync(0);
    server.streams[0]!.end();
    await vi.advanceTimersByTimeAsync(0);
    server.answers.push("network-error");
    // The first back-off step: half of 3 s with the random part at zero.
    await vi.advanceTimersByTimeAsync(1_499);
    expect(server.fetch).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(server.fetch).toHaveBeenCalledTimes(2);
    // The next failure waits a doubled step.
    await vi.advanceTimersByTimeAsync(2_999);
    expect(server.fetch).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(server.fetch).toHaveBeenCalledTimes(3);
  });

  it("replaces a connection that goes silent, but not one that keeps pinging", async () => {
    const server = fakeServer();
    openSource(server);
    await vi.advanceTimersByTimeAsync(0);
    const first = server.streams[0]!;
    await vi.advanceTimersByTimeAsync(40_000);
    first.send(": ping\n\n");
    await vi.advanceTimersByTimeAsync(40_000);
    expect(server.calls[0]!.signal.aborted).toBe(false);

    // Nothing at all for 45 s: the watchdog gives up on it and connects again.
    await vi.advanceTimersByTimeAsync(5_000);
    expect(server.calls[0]!.signal.aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(server.fetch).toHaveBeenCalledTimes(2);
  });

  it("stops for good when the session is over", async () => {
    const server = fakeServer();
    server.answers.push(401);
    const { states, onUnauthorized } = openSource(server);
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    expect(server.fetch).toHaveBeenCalledTimes(1);
    expect(states.at(-1)).toBe("closed");
  });

  it("treats an answer that is not an event stream as a failure", async () => {
    const server = fakeServer();
    server.answers.push(200);
    openSource(server);
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(server.fetch).toHaveBeenCalledTimes(2);
  });

  it("closes the connection and cancels any reconnection when closed", async () => {
    const server = fakeServer();
    const { source, states } = openSource(server);
    await vi.advanceTimersByTimeAsync(0);
    source.close();
    expect(server.calls[0]!.signal.aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(server.fetch).toHaveBeenCalledTimes(1);
    expect(states.at(-1)).toBe("closed");
  });
});
