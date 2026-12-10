import { describe, expect, it } from "vitest";

import { DEFAULT_NEXT_PATH, safeNextPath } from "@/lib/auth/next-path";

describe("safeNextPath", () => {
  it.each(["/app", "/app/people", "/app/people?department=eng&view=grid", "/app/people/0193a7c2#timeline"])(
    "keeps a path inside the app: %s",
    (path) => {
      expect(safeNextPath(path)).toBe(path);
    },
  );

  it.each([
    null,
    undefined,
    "",
    "https://evil.example/app",
    "//evil.example/app",
    "/\\evil.example",
    "\\\\evil.example",
    "javascript:alert(1)",
    "/status",
    "/api/auth/logout",
    "/app/../api/proxy/people",
    "/appendix",
    "/app\u0000/x",
    `/app/${"a".repeat(3000)}`,
  ])("falls back to the Command Center for %j", (path) => {
    expect(safeNextPath(path)).toBe(DEFAULT_NEXT_PATH);
  });
});
