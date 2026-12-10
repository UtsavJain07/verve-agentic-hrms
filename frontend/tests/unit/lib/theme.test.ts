import { describe, expect, it } from "vitest";

import { saveThemePreference, readStoredPreference } from "@/components/theme/theme-store";
import {
  LIGHT_SCHEME_QUERY,
  THEME_STORAGE_KEY,
  applyResolvedTheme,
  parseThemePreference,
  resolveTheme,
  themeInitScript,
} from "@/lib/theme";

import { setMediaQuery } from "../../support/media";

/** Runs the inline head script the way the browser does: as a script element. */
function runHeadScript() {
  const script = document.createElement("script");
  script.textContent = themeInitScript;
  document.head.append(script);
  script.remove();
}

describe("theme rules", () => {
  it("falls back to dark for anything missing or unknown", () => {
    expect(parseThemePreference(null)).toBe("dark");
    expect(parseThemePreference("sepia")).toBe("dark");
    expect(parseThemePreference("light")).toBe("light");
    expect(parseThemePreference("system")).toBe("system");
  });

  it("resolves system to the operating system's scheme", () => {
    expect(resolveTheme("system", true)).toBe("light");
    expect(resolveTheme("system", false)).toBe("dark");
    expect(resolveTheme("light", false)).toBe("light");
    expect(resolveTheme("dark", true)).toBe("dark");
  });

  it("applies a theme as data-theme on the root", () => {
    applyResolvedTheme(document.documentElement, "light");
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});

describe("inline head script", () => {
  it.each([
    [null, false, "dark"],
    ["light", false, "light"],
    ["dark", true, "dark"],
    ["system", true, "light"],
    ["system", false, "dark"],
    ["not-a-theme", true, "dark"],
  ])("stored %s with a light OS = %s paints %s, like resolveTheme", (stored, osLight, expected) => {
    if (stored !== null) {
      window.localStorage.setItem(THEME_STORAGE_KEY, stored);
    }
    setMediaQuery(LIGHT_SCHEME_QUERY, osLight);

    runHeadScript();

    expect(document.documentElement.dataset.theme).toBe(expected);
    expect(resolveTheme(parseThemePreference(stored), osLight)).toBe(expected);
  });
});

describe("saving a preference", () => {
  it("persists the choice and repaints at once", () => {
    saveThemePreference("light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(readStoredPreference()).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("follows the OS when saving system", () => {
    setMediaQuery(LIGHT_SCHEME_QUERY, true);
    saveThemePreference("system");
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});
