import { describe, expect, it } from "vitest";

import {
  clampWeight,
  criteriaSummary,
  emptyRubricForm,
  evenWeights,
  maxWeight,
  moveItem,
  rebalanceWeights,
  rubricBody,
  rubricFormFor,
  rubricFormSchema,
  rubricStage,
  shareByLargestRemainder,
  weightTotal,
  weightsAfterAdding,
  weightsAfterRemoving,
  withRubric,
  type CriterionRow,
} from "@/lib/recruiting/rubric";

import { CRITERIA, approvedRubric, rubric, rubricView } from "./fixtures";

describe("sharing weights", () => {
  it("shares by the largest remainder, the earlier part winning a tie", () => {
    expect(shareByLargestRemainder([1, 1, 1], 100)).toEqual([34, 33, 33]);
    expect(shareByLargestRemainder([3, 1], 10)).toEqual([8, 2]);
    expect(shareByLargestRemainder([0, 0], 5)).toEqual([3, 2]);
    expect(shareByLargestRemainder([], 100)).toEqual([]);
  });

  it("gives even weights that add up to 100", () => {
    expect(evenWeights(5)).toEqual([20, 20, 20, 20, 20]);
    expect(evenWeights(6)).toEqual([17, 17, 17, 17, 16, 16]);
    expect(evenWeights(7).reduce((sum, weight) => sum + weight, 0)).toBe(100);
  });

  it("keeps the total at 100 when one weight moves, the others keeping their balance", () => {
    expect(rebalanceWeights([20, 20, 20, 20, 20], 0, 25)).toEqual([25, 19, 19, 19, 18]);
    expect(rebalanceWeights([40, 30, 20, 10], 3, 20)).toEqual([35, 27, 18, 20]);
    for (const value of [1, 5, 33, 60, 96]) {
      const weights = rebalanceWeights([10, 20, 30, 25, 15], 2, value);
      expect(weightTotal(weights)).toBe(100);
      expect(weights[2]).toBe(value);
      expect(Math.min(...weights)).toBeGreaterThanOrEqual(1);
    }
  });

  it("never lets one weight take the minimum the others need", () => {
    expect(maxWeight(5)).toBe(96);
    expect(clampWeight(100, 5)).toBe(96);
    expect(clampWeight(0, 5)).toBe(1);
    expect(clampWeight(Number.NaN, 4)).toBe(1);
    expect(clampWeight(22.6, 4)).toBe(23);
    expect(rebalanceWeights([25, 25, 25, 25], 0, 100)).toEqual([97, 1, 1, 1]);
    expect(rebalanceWeights([25, 25, 25, 25], 9, 50)).toEqual([25, 25, 25, 25]);
  });

  it("makes room for an added criterion and shares a removed one's weight", () => {
    const added = weightsAfterAdding([20, 20, 20, 20, 20]);
    expect(added).toHaveLength(6);
    expect(weightTotal(added)).toBe(100);
    expect(added.at(-1)).toBe(17);
    const removed = weightsAfterRemoving([40, 30, 20, 10], 0);
    expect(removed).toEqual([50, 33, 17]);
  });

  it("moves an item and leaves the list alone for a move off its ends", () => {
    expect(moveItem(["a", "b", "c"], 0, 2)).toEqual(["b", "c", "a"]);
    expect(moveItem(["a", "b", "c"], 2, 1)).toEqual(["a", "c", "b"]);
    expect(moveItem(["a", "b"], 0, 5)).toEqual(["a", "b"]);
  });
});

function row(name: string, weight: number, overrides: Partial<CriterionRow> = {}): CriterionRow {
  return { id: null, name, description: `Evidence of ${name} in recent work.`, weight, mustHave: false, ...overrides };
}

describe("the rubric form", () => {
  it("accepts four to eight criteria whose weights add up to 100", () => {
    expect(rubricFormSchema.safeParse({ criteria: [row("Go", 25), row("Rust", 25), row("Java", 25), row("Kotlin", 25)] }).success).toBe(true);
    const three = rubricFormSchema.safeParse({ criteria: [row("Go", 40), row("Rust", 30), row("Java", 30)] });
    expect(three.success).toBe(false);
    const nine = rubricFormSchema.safeParse({ criteria: Array.from({ length: 9 }, (_, index) => row(`Skill ${index}`, index === 0 ? 20 : 10)) });
    expect(nine.success).toBe(false);
  });

  it("names the total when the weights do not add up to 100", () => {
    const result = rubricFormSchema.safeParse({ criteria: [row("Go", 30), row("Rust", 25), row("Java", 25), row("Kotlin", 25)] });
    expect(result.success).toBe(false);
    expect(result.error?.issues.map((issue) => issue.message)).toContain("The weights add up to 105; they must add up to 100.");
  });

  it("refuses two criteria with the same name, ignoring case and spaces around it", () => {
    const result = rubricFormSchema.safeParse({ criteria: [row("Python", 25), row(" python ", 25), row("Java", 25), row("Kotlin", 25)] });
    expect(result.success).toBe(false);
    expect(result.error?.issues.find((issue) => issue.path.join(".") === "criteria.1.name")?.message).toBe("Another criterion has this name.");
  });

  it("checks names, descriptions and whole weights", () => {
    const result = rubricFormSchema.safeParse({ criteria: [row("A", 25), row("Rust", 25, { description: "short" }), row("Java", 24.5), row("Kotlin", 25.5)] });
    const paths = result.error?.issues.map((issue) => issue.path.join("."));
    expect(paths).toEqual(expect.arrayContaining(["criteria.0.name", "criteria.1.description", "criteria.2.weight", "criteria.3.weight"]));
  });

  it("starts a rubric by hand with five empty criteria of 20", () => {
    expect(emptyRubricForm().criteria.map((criterion) => criterion.weight)).toEqual([20, 20, 20, 20, 20]);
  });

  it("round-trips the API's criteria and sends ids only for saved ones, trimmed", () => {
    const form = rubricFormFor(CRITERIA);
    expect(form.criteria[0]).toEqual({ id: "c1", name: "Python", description: "Evidence of Python in recent work.", weight: 20, mustHave: true });
    const body = rubricBody({ criteria: [...form.criteria.slice(0, 4), row("  Kafka  ", 20)] });
    expect(body.criteria[0]).toEqual({ id: "c1", name: "Python", description: "Evidence of Python in recent work.", weight: 20, must_have: true });
    expect(body.criteria[4]).toEqual({ name: "Kafka", description: "Evidence of   Kafka   in recent work.", weight: 20, must_have: false });
  });

  it("summarises the criteria and their must-haves", () => {
    expect(criteriaSummary(CRITERIA)).toBe("5 criteria, 1 must-have");
    expect(criteriaSummary(CRITERIA.map((criterion) => ({ ...criterion, must_have: false })))).toBe("5 criteria");
  });
});

describe("where a rubric stands", () => {
  it("is nothing yet, a draft, waiting, or approved", () => {
    expect(rubricStage(rubricView()).kind).toBe("none");
    expect(rubricStage(rubricView({ open: rubric() })).kind).toBe("draft");
    expect(rubricStage(rubricView({ open: rubric({ status: "pending_approval" }) })).kind).toBe("pending");
    expect(rubricStage(rubricView({ approved: approvedRubric() })).kind).toBe("approved");
    // An open draft beside an approved revision is the one being worked on.
    expect(rubricStage(rubricView({ approved: approvedRubric(), open: rubric({ id: "rubric-2", revision: 2 }) })).kind).toBe("draft");
  });

  it("remembers a rejection when nothing newer is open", () => {
    const view = rubricView({
      history: [{ id: "rubric-1", revision: 1, status: "rejected", drafted_by_ai: true, created_at: "2026-10-26T09:00:00+05:30", decided_at: "2026-10-26T09:30:00+05:30" }],
    });
    const stage = rubricStage(view);
    expect(stage.kind === "none" && stage.lastRejected?.revision).toBe(1);
  });

  it("puts a saved, submitted or approved revision in its place", () => {
    const draft = rubric();
    const withDraft = withRubric(rubricView(), draft);
    expect(withDraft.open?.id).toBe("rubric-1");
    expect(withDraft.history).toHaveLength(1);
    const pending = withRubric(withDraft, rubric({ status: "pending_approval", version: 2 }));
    expect(pending.open?.status).toBe("pending_approval");
    expect(pending.history).toHaveLength(1);
    const approved = withRubric(pending, approvedRubric());
    expect(approved.open).toBeNull();
    expect(approved.approved?.status).toBe("approved");
  });
});
