import { describe, expect, it } from "vitest";

import { toCycleView, toGoalView, toNineBoxBoard, toPersonView, toReviewView, withCheckIn } from "@/lib/performance/mappers";

import { candidateSource, cycleSource, employee, goalSource, keyResultSource, placementSource, reviewSource } from "../../support/talent";

describe("people", () => {
  it("keeps what the tile and the lists show", () => {
    expect(toPersonView(employee("Priya Nair"))).toEqual({
      id: "emp-priya-nair",
      name: "Priya Nair",
      tileColor: "#c8643c",
      title: "Software Engineer",
      department: "Engineering",
    });
    expect(toPersonView({ id: "emp-x", name: "Kabir Shah" })).toEqual({ id: "emp-x", name: "Kabir Shah", tileColor: "", title: null, department: null });
  });
});

describe("goals", () => {
  it("orders key results and names the cycle", () => {
    const goal = toGoalView(
      goalSource("g1", {
        key_results: [keyResultSource("kr-b", { sort_order: 2, title: "Second" }), keyResultSource("kr-a", { sort_order: 1, title: "First" })],
      }),
      new Map([["cycle-h2-2026", "H2 2026"]]),
    );
    expect(goal.keyResults.map((keyResult) => keyResult.title)).toEqual(["First", "Second"]);
    expect(goal.cycleName).toBe("H2 2026");
    expect(goal.owner.name).toBe("Priya Nair");
    expect(goal.keyResults[0]).toMatchObject({ start: 0, target: 20, current: 5, unit: "questions", progress: 25, version: 1 });
  });

  it("takes the API's progress, and works it out when it is missing", () => {
    expect(toGoalView(goalSource("g1", { progress: "61.5" })).progress).toBe(61.5);
    const computed = toGoalView(
      goalSource("g2", {
        progress: null,
        key_results: [
          keyResultSource("kr-1", { progress: null, start_value: "0", target_value: "10", current_value: "5" }),
          keyResultSource("kr-2", { progress: null, start_value: "0", target_value: "4", current_value: "1" }),
        ],
      }),
    );
    expect(computed.keyResults.map((keyResult) => keyResult.progress)).toEqual([50, 25]);
    expect(computed.progress).toBe(37.5);
  });

  it("treats an empty description, a missing cycle and an unknown cycle plainly", () => {
    const goal = toGoalView(goalSource("g1", { description: "  ", cycle_id: null, due_on: null }));
    expect(goal).toMatchObject({ description: null, cycleId: null, cycleName: null, dueOn: null });
    expect(toGoalView(goalSource("g2")).cycleName).toBeNull();
  });

  it("shows a check-in at once: the key result and the goal move together", () => {
    const goal = toGoalView(
      goalSource("g1", {
        key_results: [
          keyResultSource("kr-1", { start_value: "0", target_value: "10", current_value: "5", progress: "50.0" }),
          keyResultSource("kr-2", { start_value: "0", target_value: "10", current_value: "0", progress: "0.0" }),
        ],
        progress: "25.0",
      }),
    );
    const checkedIn = withCheckIn(goal, "kr-2", 10);
    expect(checkedIn.keyResults[1]).toMatchObject({ current: 10, progress: 100 });
    expect(checkedIn.progress).toBe(75);
    expect(goal.progress).toBe(25);
  });

  it("works a check-in's goal progress out from the key results' exact progress, as the API does", () => {
    const goal = toGoalView(
      goalSource("g1", {
        key_results: [
          keyResultSource("kr-1", { start_value: "0", target_value: "3", current_value: "0", progress: "0.0" }),
          keyResultSource("kr-2", { start_value: "0", target_value: "3", current_value: "2", progress: "66.7" }),
        ],
        progress: "33.3",
      }),
    );
    // A third and two thirds of the way: 33.3 and 66.7 on the key results, exactly 50 for the goal.
    const checkedIn = withCheckIn(goal, "kr-1", 1);
    expect(checkedIn.keyResults[0]?.progress).toBe(33.3);
    expect(checkedIn.progress).toBe(50);

    const tiny = toGoalView(
      goalSource("g2", {
        key_results: [
          keyResultSource("kr-a", { start_value: "0", target_value: "2000", current_value: "0", progress: "0.0" }),
          keyResultSource("kr-b", { start_value: "0", target_value: "10", current_value: "0", progress: "0.0" }),
        ],
        progress: "0.0",
      }),
    );
    // 0.05 % shows as 0.1 on the key result, but the goal's exact mean is 0.025 %, so it stays at 0.
    const nudged = withCheckIn(tiny, "kr-a", 1);
    expect(nudged.keyResults[0]?.progress).toBe(0.1);
    expect(nudged.progress).toBe(0);
  });
});

describe("cycles and reviews", () => {
  it("renames the cycle's fields for the pages", () => {
    expect(toCycleView(cycleSource("c1"))).toEqual({
      id: "c1",
      name: "H2 2026",
      kind: "h2",
      year: 2026,
      startsOn: "2026-07-01",
      endsOn: "2026-12-31",
      selfDue: "2026-12-15",
      managerDue: "2026-12-31",
      status: "active",
      version: 1,
    });
  });

  it("keeps a written review only when it is complete", () => {
    const pending = toReviewView(reviewSource("r1"));
    expect(pending).toMatchObject({ status: "self_pending", self: null, manager: null });
    expect(pending.reviewer?.name).toBe("Arjun Mehta");

    const completed = toReviewView(
      reviewSource("r2", {
        status: "completed",
        self_rating: 4,
        self_text: "Shipped the payslip explainer and halved the questions.",
        self_submitted_at: "2026-12-12T09:00:00Z",
        manager_rating: 5,
        manager_text: "Clear, careful work that the whole team leans on.",
        manager_submitted_at: "2026-12-20T09:00:00Z",
      }),
    );
    expect(completed.self).toEqual({ rating: 4, text: "Shipped the payslip explainer and halved the questions.", submittedAt: "2026-12-12T09:00:00Z" });
    expect(completed.manager?.rating).toBe(5);

    expect(toReviewView(reviewSource("r3", { self_rating: 9, self_text: "x", self_submitted_at: "2026-12-12T09:00:00Z" })).self).toBeNull();
    expect(toReviewView(reviewSource("r4", { reviewer: null })).reviewer).toBeNull();
  });
});

describe("the 9-box", () => {
  it("draws placements and the unplaced, leaving out levels it cannot place", () => {
    const board = toNineBoxBoard({
      placements: [placementSource("Priya Nair", 3, 3, 4, false), placementSource("Rohan Das", 4, 1)],
      unplaced: [candidateSource("Kabir Shah", 2), candidateSource("Meera Iyer", null, false)],
    });
    expect(board.placed).toEqual([
      { person: expect.objectContaining({ name: "Priya Nair" }), performance: 3, potential: 3, version: 4, canPlace: false },
    ]);
    expect(board.unplaced.map((candidate) => [candidate.person.name, candidate.suggested, candidate.canPlace])).toEqual([
      ["Kabir Shah", 2, true],
      ["Meera Iyer", null, false],
    ]);
  });
});
