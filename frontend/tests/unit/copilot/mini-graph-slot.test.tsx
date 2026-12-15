import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MiniGraphSlot } from "@/components/copilot/mini-graph-slot";

import { onCallLog } from "../../support/copilot";

const idle = vi.hoisted(() => {
  let release: () => void = () => {};
  const ready = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { ready, release: () => release() };
});
vi.mock("@/lib/browser/after-load", () => ({ afterPageIdle: () => idle.ready, afterPageLoad: () => idle.ready }));
vi.mock("@/components/copilot/graph/agent-graph", () => ({
  default: ({ events, variant }: { events: readonly unknown[]; variant: string }) => <div data-testid="agent-graph" data-variant={variant} data-events={events.length} />,
}));

describe("the small graph's place beside the answer", () => {
  it("holds its space first, then loads the graph once the page is idle, with the run's events", async () => {
    const events = onCallLog();
    render(<MiniGraphSlot events={events} />);
    const slot = screen.getByTestId("mini-graph-slot");
    expect(slot.className).toContain("h-40");
    expect(screen.getByTestId("mini-graph-placeholder").getAttribute("aria-hidden")).toBe("true");
    expect(screen.queryByTestId("agent-graph")).toBeNull();

    idle.release();
    const graph = await screen.findByTestId("agent-graph");
    expect(graph.dataset.variant).toBe("mini");
    expect(graph.dataset.events).toBe(String(events.length));
  });
});
