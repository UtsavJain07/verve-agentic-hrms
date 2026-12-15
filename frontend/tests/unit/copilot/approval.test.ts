import { describe, expect, it } from "vitest";

import { decisionBatch, decisionFailure, stampFor, withStatus } from "@/lib/copilot/approval";
import { ProblemError } from "@/lib/problem";

import { ACTION_ID, SECOND_ACTION_ID, actionExecuted, leaveCard, regularisationCard, resetSeq } from "../../support/copilot";

function problem(status: number, slug: string) {
  return new ProblemError({ type: `urn:verve:problem:${slug}`, title: slug, status, detail: null });
}

describe("where each proposed change stands", () => {
  it("takes how carrying it out ended from the stream", () => {
    resetSeq(10);
    const [done] = withStatus([leaveCard()], { [ACTION_ID]: actionExecuted(true) }, undefined);
    expect(done).toMatchObject({ status: "executed", result: { ok: true, code: "LV-0042", link: "/app/leave" } });
    resetSeq(10);
    const [broken] = withStatus([leaveCard()], { [ACTION_ID]: actionExecuted(false) }, undefined);
    expect(broken).toMatchObject({ status: "failed", error: "insufficient-balance" });
  });

  it("lets the run read again from the API win: rejected, expired, cancelled", () => {
    const [rejected, waiting] = withStatus([leaveCard(), regularisationCard()], {}, [leaveCard({ status: "rejected" }), regularisationCard()]);
    expect(rejected?.status).toBe("rejected");
    expect(waiting?.status).toBe("proposed");
  });

  it("stamps approved changes (carried out or not) and rejected ones only", () => {
    expect(["approved", "executed", "failed"].map((status) => stampFor(status as never))).toEqual(["approve", "approve", "approve"]);
    expect(stampFor("rejected")).toBe("reject");
    expect(["proposed", "expired", "cancelled"].map((status) => stampFor(status as never))).toEqual([null, null, null]);
  });
});

describe("the batch of decisions", () => {
  it("waits until every proposed change has a decision", () => {
    expect(decisionBatch([leaveCard(), regularisationCard()], { [ACTION_ID]: { decision: "approve" } })).toBeNull();
    expect(decisionBatch([leaveCard({ status: "rejected" })], {})).toBeNull();
  });

  it("sends the digest of the preview the asker saw, and arguments only with an edit", () => {
    expect(
      decisionBatch([leaveCard(), regularisationCard(), leaveCard({ id: "done", status: "executed" })], {
        [ACTION_ID]: { decision: "edit", args: { start: "2026-10-29", end: "2026-10-29" } },
        [SECOND_ACTION_ID]: { decision: "reject", args: { ignored: true } },
      }),
    ).toEqual([
      { action_id: ACTION_ID, decision: "edit", preview_sha256: "a".repeat(64), args: { start: "2026-10-29", end: "2026-10-29" } },
      { action_id: SECOND_ACTION_ID, decision: "reject", preview_sha256: "b".repeat(64) },
    ]);
  });
});

describe("what a refused batch means", () => {
  it("tells a changed preview, refused arguments, a run that moved on and a plain failure apart", () => {
    expect(decisionFailure(problem(409, "preview-changed"))).toEqual({ kind: "changed" });
    expect(decisionFailure(problem(422, "action-args-invalid")).kind).toBe("invalid");
    expect(decisionFailure(problem(409, "run-not-waiting"))).toMatchObject({ kind: "stale", title: "This proposal is no longer waiting" });
    expect(decisionFailure(problem(404, "not-found")).kind).toBe("stale");
    expect(decisionFailure(problem(503, "unavailable")).kind).toBe("failed");
    expect(decisionFailure(new TypeError("Failed to fetch"))).toMatchObject({ kind: "failed", title: "Something went wrong" });
  });
});
