import { describe, expect, it } from "vitest";

import { queryKeys } from "@/lib/api/query-keys";

/** Expects every key in `keys` to start with `prefix`, so invalidating the prefix refreshes them all. */
function expectWithin(prefix: readonly unknown[], ...keys: (readonly unknown[])[]) {
  for (const key of keys) {
    expect(key.slice(0, prefix.length)).toEqual(prefix);
  }
}

describe("Vera's query keys", () => {
  const { copilot } = queryKeys;

  it("covers every conversation, run and suggestion with one key", () => {
    expectWithin(copilot.all, copilot.threads(), copilot.thread("t1"), copilot.runs({}), copilot.run("r1"), copilot.suggestions("/app/leave"));
  });

  it("groups the conversations apart from the runs, so refreshing one group leaves the other alone", () => {
    const threads = copilot.thread("t1").slice(0, 2);
    const runs = copilot.run("r1").slice(0, 2);
    expectWithin(threads, copilot.threads(), copilot.thread("t2"));
    expectWithin(runs, copilot.runs({ status: "completed" }), copilot.run("r2"));
    expect(threads).not.toEqual(runs);
  });

  it("tells lists, filters, pages and ids apart", () => {
    expect(copilot.thread("t1")).not.toEqual(copilot.thread("t2"));
    expect(copilot.run("r1")).not.toEqual(copilot.run("r2"));
    expect(copilot.runs({ status: "completed" })).not.toEqual(copilot.runs({ status: "failed" }));
    expect(copilot.runs({ user_id: "u1" })).not.toEqual(copilot.runs({}));
    expect(copilot.suggestions("/app/leave")).not.toEqual(copilot.suggestions("/app/vera"));
    // A list never shares its key with a run or a conversation whose id happens to read "list".
    expect(copilot.threads()).not.toEqual(copilot.thread("list"));
    expect(copilot.runs({})).not.toEqual(copilot.run("list"));
  });

  it("keeps the approvals keys as they were", () => {
    expect(queryKeys.approvals).toEqual({
      all: ["approvals"],
      inbox: ["approvals", "inbox"],
      history: ["approvals", "history"],
      detail: expect.any(Function),
    });
    expect(queryKeys.approvals.detail("a1")).toEqual(["approvals", "detail", "a1"]);
  });
});

describe("Recruiting AI's query keys", () => {
  const { recruitingAi } = queryKeys;

  it("sits under recruiting, so refreshing recruiting refreshes screenings, rubrics and audits too", () => {
    expectWithin(queryKeys.recruiting.all, recruitingAi.all);
    expectWithin(
      recruitingAi.all,
      recruitingAi.rubric("j1"),
      recruitingAi.allScreenings,
      recruitingAi.screenings("j1"),
      recruitingAi.batch("b1"),
      recruitingAi.screening("s1"),
      recruitingAi.allAudits,
      recruitingAi.audits("j1"),
      recruitingAi.audit("a1"),
    );
  });

  it("refreshes every screening list, batch and scorecard together, and every audit together", () => {
    expectWithin(recruitingAi.allScreenings, recruitingAi.screenings("j1"), recruitingAi.batch("b1"), recruitingAi.screening("s1"));
    expectWithin(recruitingAi.allAudits, recruitingAi.audits("j1"), recruitingAi.audit("a1"));
  });

  it("tells a job's list, a batch and a scorecard apart, even with the same id", () => {
    const keys = [recruitingAi.screenings("x"), recruitingAi.batch("x"), recruitingAi.screening("x"), recruitingAi.audits("x"), recruitingAi.audit("x"), recruitingAi.rubric("x")];
    expect(new Set(keys.map((key) => JSON.stringify(key))).size).toBe(keys.length);
  });
});

describe("Analytics' query keys", () => {
  const { analytics } = queryKeys;

  it("covers the dashboards, the questions, the pins and the catalogue with one key, each apart from the others", () => {
    expectWithin(
      analytics.all,
      analytics.dashboards(),
      analytics.questions(),
      analytics.pins(),
      analytics.catalogue(),
    );
    const keys = [analytics.dashboards(), analytics.questions(), analytics.pins(), analytics.catalogue()];
    expect(new Set(keys.map((key) => JSON.stringify(key))).size).toBe(keys.length);
  });
});

describe("Quality's query keys", () => {
  const { quality } = queryKeys;

  it("sits under quality, so refreshing quality refreshes every card, run, result and view", () => {
    expectWithin(
      quality.all,
      quality.overview(),
      quality.runs({}),
      quality.run("r1"),
      quality.results("r1", {}),
      quality.redteam(),
      quality.fairness(),
      quality.guardrails(14),
      quality.judge(),
    );
  });

  it("tells runs, filters, ids and days apart, and names the latest red-team run", () => {
    expect(quality.runs({ suite: "rag" })).not.toEqual(quality.runs({ suite: "agent" }));
    expect(quality.run("r1")).not.toEqual(quality.run("r2"));
    expect(quality.results("r1", { passed: false })).not.toEqual(quality.results("r1", {}));
    expect(quality.guardrails(7)).not.toEqual(quality.guardrails(14));
    expect(quality.redteam()).toEqual(["quality", "redteam", "latest"]);
    expectWithin(["quality", "runs"], quality.runs({}), quality.run("r1"), quality.results("r1", {}));
  });

  it("keeps the AI usage history apart from today's usage", () => {
    expect(queryKeys.ai.usage).toEqual(["ai", "usage"]);
    expect(queryKeys.ai.usageHistory(14)).toEqual(["ai", "usageHistory", 14]);
  });
});
