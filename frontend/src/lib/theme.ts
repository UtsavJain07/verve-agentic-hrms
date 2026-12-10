/*
 * Theme rules shared by the inline head script (which runs before the first
 * paint) and the React theme switcher (which runs after hydration). The
 * preference is what the user chose; the resolved theme is what is shown.
 */

export const THEME_STORAGE_KEY = "verve-theme";
export const THEME_PREFERENCES = ["dark", "light", "system"] as const;
export const DEFAULT_THEME_PREFERENCE = "dark";
export const LIGHT_SCHEME_QUERY = "(prefers-color-scheme: light)";

export type ThemePreference = (typeof THEME_PREFERENCES)[number];
export type ResolvedTheme = Exclude<ThemePreference, "system">;

export function isThemePreference(value: unknown): value is ThemePreference {
  return THEME_PREFERENCES.some((preference) => preference === value);
}

/** Reads a stored value; anything missing or unknown falls back to the dark default. */
export function parseThemePreference(value: unknown): ThemePreference {
  return isThemePreference(value) ? value : DEFAULT_THEME_PREFERENCE;
}

export function resolveTheme(preference: ThemePreference, systemPrefersLight: boolean): ResolvedTheme {
  if (preference === "system") {
    return systemPrefersLight ? "light" : "dark";
  }
  return preference;
}

/** The stylesheet switches every colour token on this attribute. */
export function applyResolvedTheme(root: HTMLElement, theme: ResolvedTheme): void {
  root.dataset.theme = theme;
}

/**
 * Runs inside <head> before anything is painted, so a saved light theme never
 * flashes dark first. It repeats the rules above in plain ES5 because it is
 * shipped as a string; a unit test runs it against the TypeScript functions.
 */
export const themeInitScript = `(function(){try{var p=localStorage.getItem(${JSON.stringify(
  THEME_STORAGE_KEY,
)});if(p!=="light"&&p!=="system")p="dark";var t=p==="system"?(window.matchMedia(${JSON.stringify(
  LIGHT_SCHEME_QUERY,
)}).matches?"light":"dark"):p;document.documentElement.dataset.theme=t}catch(e){}})();`;
