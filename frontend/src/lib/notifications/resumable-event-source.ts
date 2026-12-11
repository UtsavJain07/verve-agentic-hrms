import { SseParser, type SseMessage } from "./sse-parser";

/*
 * A server-sent events client that keeps itself connected.
 *
 * - It reads the stream with fetch(), so it sees the server's ": ping"
 *   comments: when nothing at all arrives for a while (a heartbeat watchdog),
 *   the connection is treated as dead and replaced.
 * - It sends the last event id it saw as Last-Event-ID when it reconnects.
 * - A stream that ran for a good while and then ended (the server closes it
 *   on a schedule) reconnects after the server's retry delay. A stream that
 *   fails or ends early backs off exponentially, with jitter, so a struggling
 *   server is not hammered by every open tab at once.
 * - A 401 means the session is over: it stops for good.
 */

export type StreamState = "connecting" | "open" | "waiting" | "closed";

export interface ResumableEventSourceOptions {
  url: string;
  onMessage: (message: SseMessage) => void;
  /** Called on every successful (re)connection, so the page can catch up on what it missed. */
  onOpen?: () => void;
  onStateChange?: (state: StreamState) => void;
  /** The session is over; the source has stopped. */
  onUnauthorized?: () => void;
  /** Without a byte (event or ping) for this long, the connection counts as dead. */
  heartbeatTimeoutMs?: number;
  /** The reconnection delay until the server sends its own `retry:`. */
  retryMs?: number;
  /** The longest the back-off waits between attempts. */
  maxBackoffMs?: number;
  /** A stream that stayed open this long ended normally rather than failed. */
  healthyAfterMs?: number;
  fetch?: typeof fetch;
  random?: () => number;
}

/** The server pings every 15 s: three missed pings and the connection is replaced. */
export const HEARTBEAT_TIMEOUT_MS = 45_000;
export const DEFAULT_RETRY_MS = 3_000;
export const MAX_BACKOFF_MS = 60_000;
export const HEALTHY_AFTER_MS = 60_000;

/**
 * The wait before reconnection attempt `attempt` (1 for the first retry):
 * the step doubles each time up to `maxMs`, and the wait is a random point in
 * the upper half of the step.
 */
export function backoffDelay(attempt: number, baseMs: number, maxMs: number, random: () => number = Math.random): number {
  const step = Math.min(maxMs, baseMs * 2 ** Math.max(0, attempt - 1));
  return Math.round(step / 2 + (random() * step) / 2);
}

function isEventStream(response: Response): boolean {
  return (response.headers.get("content-type") ?? "").startsWith("text/event-stream");
}

export class ResumableEventSource {
  private lastEventId: string | null = null;
  private retryMs: number;
  private attempt = 0;
  private controller: AbortController | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private watchdogTimer: ReturnType<typeof setTimeout> | null = null;
  private closed = false;
  private started = false;

  constructor(private readonly options: ResumableEventSourceOptions) {
    this.retryMs = options.retryMs ?? DEFAULT_RETRY_MS;
  }

  /** Opens the stream. Calling it again does nothing. */
  start(): void {
    if (this.started || this.closed) {
      return;
    }
    this.started = true;
    void this.connect();
  }

  /** Closes the stream for good. */
  close(): void {
    if (this.closed) {
      return;
    }
    this.closed = true;
    this.clearTimers();
    this.controller?.abort();
    this.options.onStateChange?.("closed");
  }

  private async connect(): Promise<void> {
    this.options.onStateChange?.("connecting");
    const controller = new AbortController();
    this.controller = controller;
    const fetchStream = this.options.fetch ?? fetch;
    let openedAt: number | null = null;

    try {
      const headers: Record<string, string> = { accept: "text/event-stream" };
      // An empty id is the server resetting it: then nothing is sent.
      if (this.lastEventId) {
        headers["last-event-id"] = this.lastEventId;
      }
      // The watchdog also covers a server that never answers at all.
      this.armWatchdog(controller);
      const response = await fetchStream(this.options.url, { headers, cache: "no-store", signal: controller.signal });
      if (response.status === 401) {
        await response.body?.cancel();
        this.close();
        this.options.onUnauthorized?.();
        return;
      }
      if (!response.ok || response.body === null || !isEventStream(response)) {
        await response.body?.cancel();
        throw new Error(`The stream answered with HTTP ${response.status}.`);
      }

      openedAt = Date.now();
      this.options.onStateChange?.("open");
      this.options.onOpen?.();
      await this.read(response.body, controller);
    } catch {
      // Closed by close() or the watchdog, refused, or the network failed: all end up below.
    } finally {
      this.clearWatchdog();
    }

    if (!this.closed) {
      const healthy = openedAt !== null && Date.now() - openedAt >= (this.options.healthyAfterMs ?? HEALTHY_AFTER_MS);
      this.scheduleReconnect(healthy);
    }
  }

  private async read(body: ReadableStream<Uint8Array>, controller: AbortController): Promise<void> {
    const reader = body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser({
      onMessage: (message) => {
        // The id outlives the connection that set it, as with the browser's EventSource.
        if (message.id !== null) {
          this.lastEventId = message.id;
        }
        this.options.onMessage(message);
      },
      onRetry: (milliseconds) => {
        this.retryMs = milliseconds;
      },
    });
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        return;
      }
      // Any byte, a ping included, proves the connection is alive.
      this.armWatchdog(controller);
      parser.feed(decoder.decode(value, { stream: true }));
    }
  }

  private scheduleReconnect(healthy: boolean): void {
    this.attempt = healthy ? 0 : this.attempt + 1;
    const maxMs = this.options.maxBackoffMs ?? MAX_BACKOFF_MS;
    const delay = healthy ? this.retryMs : backoffDelay(this.attempt, this.retryMs, maxMs, this.options.random);
    this.options.onStateChange?.("waiting");
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, delay);
  }

  private armWatchdog(controller: AbortController): void {
    this.clearWatchdog();
    this.watchdogTimer = setTimeout(() => controller.abort(), this.options.heartbeatTimeoutMs ?? HEARTBEAT_TIMEOUT_MS);
  }

  private clearWatchdog(): void {
    if (this.watchdogTimer !== null) {
      clearTimeout(this.watchdogTimer);
      this.watchdogTimer = null;
    }
  }

  private clearTimers(): void {
    this.clearWatchdog();
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }
}
