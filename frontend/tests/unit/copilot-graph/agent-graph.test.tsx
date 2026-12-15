import { render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import AgentGraph from "@/components/copilot/graph/agent-graph";
import GraphCanvas from "@/components/copilot/graph/graph-canvas";
import { REDUCED_MOTION_QUERY } from "@/components/motion/reduced-motion";
import { graphView } from "@/lib/copilot/graph";

import { setMediaQuery } from "../../support/media";
import { leaveRunDone, leaveRunWaiting, onCallRun } from "./run-logs";

function stepCard(container: HTMLElement, id: string): HTMLElement | null {
  return container.querySelector<HTMLElement>(`[data-step="${id}"]`);
}

describe("the graph's text list", () => {
  it("says every step's state in words, a plan's tasks included", () => {
    render(<AgentGraph events={onCallRun().events} variant="mini" />);
    const list = screen.getByRole("list", { name: "Steps of this run" });
    const items = within(list)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(items).toContain("Plan: done");
    expect(items).toContain("Time specialist, task 1 of the plan: done");
    expect(items).toContain("Knowledge, task 2 of the plan: done");
    expect(items).toContain("Approval gate: skipped");
    expect(screen.getByTestId("agent-graph").dataset.phase).toBe("completed");
  });

  it("follows the run as more events arrive", () => {
    const { rerender } = render(<AgentGraph events={leaveRunWaiting().events} variant="mini" />);
    expect(screen.getByText("Approval gate: waiting for approval")).toBeTruthy();
    rerender(<AgentGraph events={leaveRunDone().events} variant="mini" />);
    expect(screen.getByText("Approval gate: done")).toBeTruthy();
    expect(screen.getByText("Execute: done")).toBeTruthy();
  });
});

describe("the drawing", () => {
  it("draws a card per step with its state, named in the full graph", async () => {
    const { container } = render(
      <div style={{ width: 1200, height: 340 }}>
        <GraphCanvas view={graphView(onCallRun().events)} variant="full" />
      </div>,
    );
    await waitFor(() => expect(stepCard(container, "specialist:t1")).not.toBeNull());
    expect(stepCard(container, "specialist:t1")!.dataset.state).toBe("done");
    expect(stepCard(container, "specialist:t1")!.textContent).toBe("Time specialistTask 1 · 280 ms");
    expect(stepCard(container, "respond_direct")!.dataset.state).toBe("skipped");
    expect(stepCard(container, "respond_direct")!.textContent).toBe("Direct answerSkipped");
  });

  it("draws round marks only in the mini graph", async () => {
    const { container } = render(
      <div style={{ width: 400, height: 200 }}>
        <GraphCanvas view={graphView(onCallRun().events)} variant="mini" />
      </div>,
    );
    await waitFor(() => expect(stepCard(container, "plan")).not.toBeNull());
    expect(stepCard(container, "plan")!.textContent).toBe("");
  });

  it("moves along the edge into a running step, unless motion is reduced", async () => {
    const waiting = graphView(leaveRunWaiting().events);
    const { container, unmount } = render(<GraphCanvas view={waiting} variant="full" />);
    await waitFor(() => expect(container.querySelector(".react-flow__edge.active")).not.toBeNull());
    expect(container.querySelector(".react-flow__edge.active")!.classList.contains("animated")).toBe(true);
    expect(container.querySelectorAll(".react-flow__edge.taken").length).toBeGreaterThan(0);
    unmount();

    setMediaQuery(REDUCED_MOTION_QUERY, true);
    const still = render(<GraphCanvas view={waiting} variant="full" />);
    await waitFor(() => expect(still.container.querySelector(".react-flow__edge.active")).not.toBeNull());
    expect(still.container.querySelector(".react-flow__edge.active")!.classList.contains("animated")).toBe(false);
  });
});
