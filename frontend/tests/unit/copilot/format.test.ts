import { describe, expect, it } from "vitest";

import { RISK_LOOK, flagText, momentText, queueText, toolLabel, waitText } from "@/lib/copilot/format";

describe("Vera's words for what it does", () => {
  it("says where a run is in the queue, its place counted from 1", () => {
    expect(queueText(2, 20)).toBe("You are number 2 in line; about 20 seconds.");
    expect(queueText(1, 4)).toBe("You are next in line; about 4 seconds.");
    expect(queueText(3, 0)).toBe("You are number 3 in line.");
  });

  it("says a wait in seconds, then minutes", () => {
    expect(waitText(0.2)).toBe("1 second");
    expect(waitText(45)).toBe("45 seconds");
    expect(waitText(150)).toBe("3 minutes");
  });

  it("names each tool, and a tool it does not know by its name in words", () => {
    expect(toolLabel("who_is_out")).toBe("Checked who is out");
    expect(toolLabel("count_desks")).toBe("Count desks");
  });

  it("says each risk in words with its tone", () => {
    expect(RISK_LOOK.low).toEqual({ text: "Low risk", tone: "success" });
    expect(RISK_LOOK.high.text).toBe("High risk");
  });

  it("uses the leave preview's wording for its flags, keeps a flag that is already words, and puts a code in words", () => {
    expect(flagText("overlaps_own")).toBe("You already have leave on some of these days.");
    expect(flagText("Overlaps a team member's leave")).toBe("Overlaps a team member's leave");
    expect(flagText("missing_punch")).toBe("Missing punch");
  });

  it("gives a moment as a date and a time in the zone asked for", () => {
    expect(momentText("2026-10-27T04:00:00Z", "Asia/Kolkata")).toBe("Tue 27 Oct, 09:30");
    expect(momentText("not a time", "UTC")).toBe("not a time");
  });
});
