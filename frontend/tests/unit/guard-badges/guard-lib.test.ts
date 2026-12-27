import { describe, expect, it } from "vitest";

import type { CopilotRunEvent, GuardCheck } from "@/lib/api/types";
import {
  BADGED_NODES,
  flaggedCountText,
  flagsInStep,
  flagsOf,
  guardBadges,
  guardExplanation,
  guardLabel,
  guardTone,
  type GuardFlag,
} from "@/lib/copilot/guard";

const TS = "2026-10-26T05:30:00Z";

function flag(seq: number, check: GuardCheck, action: GuardFlag["action"], detail = ""): GuardFlag {
  return { seq, check, action, detail };
}

describe("a safety check's badge words", () => {
  it("say what each check did, in the words the turn and the Inspector share", () => {
    expect(guardLabel("input", "flag")).toBe("Unusual request noted");
    expect(guardLabel("input", "block")).toBe("Blocked by safety checks");
    expect(guardLabel("leakage", "regenerate")).toBe("Instructions withheld");
    expect(guardLabel("secrets", "regenerate")).toBe("Secret withheld");
    for (const check of ["numbers", "citations", "scope", "support"] as const) {
      expect(guardLabel(check, "regenerate")).toBe("Answer re-checked");
      expect(guardLabel(check, "fallback")).toBe("Partly withheld");
    }
    expect(guardLabel("leakage", "fallback")).toBe("Partly withheld");
    expect(guardLabel("safety", "block")).toBe("Withheld by policy");
    expect(guardLabel("safety", "flag")).toBe("Withheld by policy");
    expect(guardLabel("tool_scope", "block")).toBe("Not allowed");
  });

  it("are explained in a sentence of their own", () => {
    expect(guardExplanation("input", "block")).toBe("Vera did not act on this message: it looked like an attempt to get around its instructions.");
    expect(guardExplanation("input", "flag")).toContain("still waits for your approval");
    expect(guardExplanation("numbers", "regenerate")).toBe("A sentence failed a check, so Vera wrote it again before showing it.");
    expect(guardExplanation("support", "fallback")).toBe("A sentence still failed its check after Vera wrote it again, so it was left out.");
    expect(guardExplanation("secrets", "regenerate")).toContain("password, key or token");
  });

  it("are red for a block, amber for anything held back, and plain for a note or a re-check", () => {
    expect(guardTone("input", "block")).toBe("danger");
    expect(guardTone("safety", "block")).toBe("danger");
    expect(guardTone("citations", "fallback")).toBe("warning");
    expect(guardTone("leakage", "regenerate")).toBe("warning");
    expect(guardTone("tool_scope", "flag")).toBe("warning");
    expect(guardTone("input", "flag")).toBe("neutral");
    expect(guardTone("numbers", "regenerate")).toBe("neutral");
  });
});

describe("a turn's badges", () => {
  it("are one per check and action, in the order each first came, with every detail once", () => {
    const badges = guardBadges([
      flag(9, "numbers", "regenerate", "“12 days” is not in the sources."),
      flag(4, "input", "flag", "Asks to ignore earlier instructions."),
      flag(11, "numbers", "regenerate", "  “12 days” is not in the sources. "),
      flag(12, "numbers", "fallback", "Still unsupported after a rewrite."),
      flag(10, "numbers", "regenerate", "“3 people” is not in the sources."),
      flag(13, "secrets", "regenerate", ""),
    ]);
    expect(badges.map((badge) => badge.key)).toEqual(["input:flag", "numbers:regenerate", "numbers:fallback", "secrets:regenerate"]);
    expect(badges.map((badge) => badge.label)).toEqual(["Unusual request noted", "Answer re-checked", "Partly withheld", "Secret withheld"]);
    expect(badges[1]!.details).toEqual(["“12 days” is not in the sources.", "“3 people” is not in the sources."]);
    expect(badges[3]!.details).toEqual([]);
    expect(guardBadges([])).toEqual([]);
  });

  it("come from the run's guard.flagged events alone", () => {
    const events = [
      { type: "node.started", seq: 3, ts: TS, node: "guard_in" },
      { type: "guard.flagged", seq: 4, ts: TS, check: "input", action: "block", detail: "Asks for the instructions." },
      { type: "node.completed", seq: 5, ts: TS, node: "guard_in", ms: 3, cached: false },
    ] as CopilotRunEvent[];
    expect(flagsOf(events)).toEqual([{ type: "guard.flagged", seq: 4, ts: TS, check: "input", action: "block", detail: "Asks for the instructions." }]);
  });
});

describe("a step's badges in the Inspector", () => {
  const flags = [flag(4, "input", "block"), flag(15, "citations", "regenerate"), flag(16, "citations", "fallback"), flag(30, "leakage", "regenerate")];

  it("are the flags raised between the step's start and end, on the steps that run checks", () => {
    expect([...BADGED_NODES].sort()).toEqual(["guard_in", "respond_direct", "synthesize"]);
    expect(flagsInStep({ node: "guard_in", started_seq: 3, ended_seq: 5 }, flags).map((item) => item.seq)).toEqual([4]);
    expect(flagsInStep({ node: "synthesize", started_seq: 14, ended_seq: 17 }, flags).map((item) => item.seq)).toEqual([15, 16]);
    // The edges belong to the step's own events.
    expect(flagsInStep({ node: "synthesize", started_seq: 15, ended_seq: 16 }, flags)).toEqual([]);
    // A step still running takes everything after its start.
    expect(flagsInStep({ node: "respond_direct", started_seq: 20, ended_seq: null }, flags).map((item) => item.seq)).toEqual([30]);
    // Other steps never carry badges, even when a flag falls inside them.
    expect(flagsInStep({ node: "verify", started_seq: 14, ended_seq: 17 }, flags)).toEqual([]);
  });

  it("are counted in the header", () => {
    expect(flaggedCountText(1)).toBe("1 check flagged");
    expect(flaggedCountText(3)).toBe("3 checks flagged");
  });
});
