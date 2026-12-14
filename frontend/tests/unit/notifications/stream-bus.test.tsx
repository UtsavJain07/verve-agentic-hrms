import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { publish, subscribe, useStreamEvent } from "@/lib/notifications/stream-bus";

const stops: Array<() => void> = [];

/** Follows `payroll.progress` events until the test ends; returns the run ids seen. */
function follow(): string[] {
  const seen: string[] = [];
  stops.push(subscribe("payroll.progress", ({ run_id }) => seen.push(run_id)));
  return seen;
}

afterEach(() => {
  for (const stop of stops.splice(0)) {
    stop();
  }
  vi.restoreAllMocks();
});

describe("the stream bus", () => {
  it("hands each event to everyone following it, in order", () => {
    const first = follow();
    const second = follow();

    publish("payroll.progress", { run_id: "r1" });
    publish("payroll.progress", { run_id: "r2" });

    expect(first).toEqual(["r1", "r2"]);
    expect(second).toEqual(["r1", "r2"]);
  });

  it("stops handing events to whoever stopped following", () => {
    const seen: string[] = [];
    const stop = subscribe("payroll.progress", ({ run_id }) => seen.push(run_id));

    publish("payroll.progress", { run_id: "r1" });
    stop();
    publish("payroll.progress", { run_id: "r2" });

    expect(seen).toEqual(["r1"]);
  });

  it("keeps handing out an event when one follower fails", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    stops.push(
      subscribe("payroll.progress", () => {
        throw new Error("A page failed.");
      }),
    );
    const after = follow();

    publish("payroll.progress", { run_id: "r1" });

    expect(after).toEqual(["r1"]);
    expect(error).toHaveBeenCalledWith(new Error("A page failed."));
  });

  it("hands a policy version's progress only to whoever follows that event", () => {
    const runs = follow();
    const versions: string[] = [];
    stops.push(subscribe("knowledge.progress", ({ version_id }) => versions.push(version_id)));

    publish("knowledge.progress", { version_id: "v1" });
    publish("payroll.progress", { run_id: "r1" });

    expect(versions).toEqual(["v1"]);
    expect(runs).toEqual(["r1"]);
  });

  it("lets a mounted component follow events until it unmounts", () => {
    const seen: string[] = [];
    function RunProgress() {
      useStreamEvent("payroll.progress", ({ run_id }) => seen.push(run_id));
      return null;
    }
    const { unmount } = render(<RunProgress />);

    act(() => publish("payroll.progress", { run_id: "r1" }));
    unmount();
    publish("payroll.progress", { run_id: "r2" });

    expect(seen).toEqual(["r1"]);
  });
});
