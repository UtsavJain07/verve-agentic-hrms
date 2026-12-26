import { describe, expect, it } from "vitest";

import { joiningNote } from "@/lib/org/joining";

describe("joiningNote", () => {
  it("says nothing when nobody is waiting to start", () => {
    expect(joiningNote([])).toBeNull();
  });

  it("names the one start date", () => {
    expect(joiningNote([{ day: "2026-11-25", people: 1 }])).toBe("1 joining on 25 Nov");
    expect(joiningNote([{ day: "2026-11-25", people: 2 }])).toBe("2 joining on 25 Nov");
  });

  it("counts everyone from the first of several start dates", () => {
    expect(
      joiningNote([
        { day: "2026-11-25", people: 1 },
        { day: "2026-12-01", people: 2 },
      ]),
    ).toBe("3 joining from 25 Nov");
  });
});
