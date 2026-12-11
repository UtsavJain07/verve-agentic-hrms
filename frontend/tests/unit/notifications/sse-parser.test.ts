import { describe, expect, it, vi } from "vitest";

import { SseParser, type SseMessage } from "@/lib/notifications/sse-parser";

function parse(...chunks: string[]) {
  const messages: SseMessage[] = [];
  const comments: string[] = [];
  const retries: number[] = [];
  const parser = new SseParser({
    onMessage: (message) => messages.push(message),
    onComment: (text) => comments.push(text),
    onRetry: (milliseconds) => retries.push(milliseconds),
  });
  for (const chunk of chunks) {
    parser.feed(chunk);
  }
  return { messages, comments, retries };
}

describe("SseParser", () => {
  it("reads the stream's greeting, pings and retry delay", () => {
    const { messages, comments, retries } = parse(": connected\nretry: 3000\n\n: ping\n\n");
    expect(comments).toEqual(["connected", "ping"]);
    expect(retries).toEqual([3000]);
    expect(messages).toEqual([]);
  });

  it("delivers an event with its type, id and data", () => {
    const { messages } = parse('event: notification\nid: 42\ndata: {"id":"n1"}\n\n');
    expect(messages).toEqual([{ event: "notification", id: "42", data: '{"id":"n1"}' }]);
  });

  it("joins data lines, and calls an event without a type a message", () => {
    const { messages } = parse("data: first\ndata:second\ndata\n\n");
    expect(messages).toEqual([{ event: "message", id: null, data: "first\nsecond\n" }]);
  });

  it("waits for the blank line that ends an event, across chunks", () => {
    const { messages } = parse("event: notifi", "cation\ndata: {}", "\n", "\n");
    expect(messages).toEqual([{ event: "notification", id: null, data: "{}" }]);
  });

  it("accepts CRLF and CR line ends, even when a CRLF is split between chunks", () => {
    expect(parse("data: a\r\n\r\ndata: b\r\rdata: c\r", "\n\r\n").messages.map((message) => message.data)).toEqual(["a", "b", "c"]);
  });

  it("keeps the last id for later events, and ignores an id with a NUL in it", () => {
    const { messages } = parse("id: 1\ndata: a\n\ndata: b\n\nid: 2\u00003\ndata: c\n\n");
    expect(messages.map((message) => message.id)).toEqual(["1", "1", "1"]);
  });

  it("ignores events without data, unknown fields and a retry that is not a number", () => {
    const onMessage = vi.fn();
    const onRetry = vi.fn();
    const parser = new SseParser({ onMessage, onRetry });
    parser.feed("event: notification\n\nfoo: bar\nretry: soon\n\n");
    expect(onMessage).not.toHaveBeenCalled();
    expect(onRetry).not.toHaveBeenCalled();
  });
});
