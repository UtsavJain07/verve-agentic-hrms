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
