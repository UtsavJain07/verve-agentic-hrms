import { afterEach, describe, expect, it, vi } from "vitest";

import type { RunEvent } from "@/lib/copilot/events";
import { openRunStream, runEventsUrl, type RunStream } from "@/lib/copilot/run-stream";
import type { StreamState } from "@/lib/notifications/resumable-event-source";

import { fakeFetch, headersOf, openStream, piecesOf } from "../../support/ask";
import { RUN_ID, leaveProposalLog, onCallLog, streamText } from "../../support/copilot";

let stream: RunStream | null = null;

afterEach(() => {
  stream?.close();
  stream = null;
});

describe("a run's event stream", () => {
  it("reads the run's events through the proxy, from the start or after a known event", () => {
    expect(runEventsUrl(RUN_ID)).toBe(`/api/proxy/copilot/runs/${RUN_ID}/events`);
    expect(runEventsUrl(RUN_ID, 9)).toBe(`/api/proxy/copilot/runs/${RUN_ID}/events?after=9`);
  });

  it("hands over each event in order, even split at awkward places, and stops after the last one", async () => {
    const log = onCallLog();
    const network = fakeFetch(() => {
      const body = openStream();
      piecesOf(streamText(log), 37).forEach(body.send);
      return body.response;
    });
    const events: RunEvent[] = [];
    const states: StreamState[] = [];
    stream = openRunStream({ runId: RUN_ID, onEvent: (event) => events.push(event), onStateChange: (state) => states.push(state), fetch: network.fetch });

    await vi.waitFor(() => expect(states.at(-1)).toBe("closed"));
    expect(events).toEqual(log);
    expect(network.sent).toHaveLength(1);
    expect(network.sent[0]?.url).toBe(runEventsUrl(RUN_ID));
  });

  it("stays open while a proposal waits, with what it has so far", async () => {
    const log = leaveProposalLog();
    const network = fakeFetch(() => {
      const body = openStream();
      body.send(streamText(log));
      return body.response;
    });
    const events: RunEvent[] = [];
    const states: StreamState[] = [];
    stream = openRunStream({ runId: RUN_ID, after: 0, onEvent: (event) => events.push(event), onStateChange: (state) => states.push(state), fetch: network.fetch });

    await vi.waitFor(() => expect(events).toHaveLength(log.length));
    expect(states.at(-1)).toBe("open");
  });

  it("asks only for what came after the last known event, and skips frames it cannot read", async () => {
    const log = leaveProposalLog();
    const network = fakeFetch(() => {
      const body = openStream();
      body.send(`event: run.teleported\nid: 10\ndata: {}\n\n${streamText(log.slice(-1))}`);
      return body.response;
    });
    const events: RunEvent[] = [];
    stream = openRunStream({ runId: RUN_ID, after: 8, onEvent: (event) => events.push(event), fetch: network.fetch });

    await vi.waitFor(() => expect(events).toHaveLength(1));
    expect(events[0]?.type).toBe("approval.required");
    expect(network.sent[0]?.url).toBe(runEventsUrl(RUN_ID, 8));
    expect(headersOf(network.sent[0]?.init ?? {}).accept).toBe("text/event-stream");
  });

  it("gives up on a run that is not there, and says so", async () => {
    const network = fakeFetch(() => new Response(null, { status: 404 }));
    const onMissing = vi.fn();
    const states: StreamState[] = [];
    stream = openRunStream({ runId: RUN_ID, onEvent: () => {}, onMissing, onStateChange: (state) => states.push(state), fetch: network.fetch });

    await vi.waitFor(() => expect(onMissing).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(states.at(-1)).toBe("closed"));
    expect(network.sent).toHaveLength(1);
  });
});
