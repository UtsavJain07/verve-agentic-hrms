/*
 * A parser for the server-sent events format (the text/event-stream format
 * of the HTML standard), fed one chunk of text at a time. The browser's own
 * EventSource does this too, but it hides the ": ping" comments a server
 * sends to show it is alive, and it cannot send the session's headers our
 * way; reading the stream with fetch() and this parser can do both.
 */

export interface SseMessage {
  /** The event's type: the `event:` field, or "message" when there is none. */
  event: string;
  /** The `data:` lines, joined with newlines. */
  data: string;
  /** The last `id:` the stream set, or null when it never set one. */
  id: string | null;
}

export interface SseHandlers {
  onMessage: (message: SseMessage) => void;
  /** The server asked for a different reconnection delay, in milliseconds. */
  onRetry?: (milliseconds: number) => void;
  /** A comment line, such as ": ping". */
  onComment?: (text: string) => void;
}

export class SseParser {
  private buffer = "";
  private dataLines: string[] = [];
  private eventType = "";
  private lastEventId: string | null = null;

  constructor(private readonly handlers: SseHandlers) {}

  /** Adds a chunk of the stream; every complete line in it is handled at once. */
  feed(chunk: string): void {
    this.buffer += chunk;
    for (;;) {
      const end = this.buffer.search(/[\r\n]/);
      if (end === -1) {
        return;
      }
      // A carriage return at the very end may be the first half of "\r\n": wait for the next chunk.
      if (this.buffer[end] === "\r" && end === this.buffer.length - 1) {
        return;
      }
      const line = this.buffer.slice(0, end);
      const skip = this.buffer[end] === "\r" && this.buffer[end + 1] === "\n" ? 2 : 1;
      this.buffer = this.buffer.slice(end + skip);
      this.handleLine(line);
    }
  }

  private handleLine(line: string): void {
    if (line === "") {
      this.dispatch();
      return;
    }
    if (line.startsWith(":")) {
      this.handlers.onComment?.(line.slice(1).trim());
      return;
    }
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }
    switch (field) {
      case "event":
        this.eventType = value;
        break;
      case "data":
        this.dataLines.push(value);
        break;
      case "id":
        // An id with a NUL character is ignored, as the standard says.
        if (!value.includes("\u0000")) {
          this.lastEventId = value;
        }
        break;
      case "retry":
        if (/^\d+$/.test(value)) {
          this.handlers.onRetry?.(Number(value));
        }
        break;
      default:
        // Unknown fields are ignored.
        break;
    }
  }

  /** A blank line ends an event: it is delivered when it carried data. */
  private dispatch(): void {
    if (this.dataLines.length > 0) {
      this.handlers.onMessage({ event: this.eventType || "message", data: this.dataLines.join("\n"), id: this.lastEventId });
    }
    this.dataLines = [];
    this.eventType = "";
  }
}
