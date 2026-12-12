import { describe, expect, it } from "vitest";

import { z } from "@/lib/zod";

describe("zod", () => {
  it("runs jitless, so it never checks for eval, which the Content Security Policy forbids", () => {
    expect(z.config().jitless).toBe(true);
  });

  it("still parses objects", () => {
    const person = z.object({ name: z.string().min(1) });
    expect(person.parse({ name: "Priya" })).toEqual({ name: "Priya" });
    expect(person.safeParse({ name: "" }).success).toBe(false);
  });
});
