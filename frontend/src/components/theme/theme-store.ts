import {
  LIGHT_SCHEME_QUERY,
  THEME_STORAGE_KEY,
  applyResolvedTheme,
  parseThemePreference,
  resolveTheme,
  type ThemePreference,
} from "@/lib/theme";
import { prefersReducedMotion } from "@/components/motion/reduced-motion";

/*
 * A tiny external store for the theme preference, read by React through
 * useSyncExternalStore. localStorage is the source of truth; the in-memory copy
 * only matters when the browser blocks storage (some private modes do).
 */

const listeners = new Set<() => void>();
let memoryPreference: ThemePreference | null = null;

export function readStoredPreference(): ThemePreference {
  try {
    return parseThemePreference(window.localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return memoryPreference ?? parseThemePreference(null);
  }
}

/** Notifies on saves in this tab and in other tabs (the `storage` event). */
export function subscribeToPreference(onChange: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === THEME_STORAGE_KEY) onChange();
  };
  listeners.add(onChange);
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(onChange);
    window.removeEventListener("storage", onStorage);
  };
}

export function readSystemPrefersLight(): boolean {
  return window.matchMedia(LIGHT_SCHEME_QUERY).matches;
}

export function subscribeToSystemScheme(onChange: () => void): () => void {
  const media = window.matchMedia(LIGHT_SCHEME_QUERY);
  media.addEventListener("change", onChange);
  return () => media.removeEventListener("change", onChange);
}

/**
 * Saves the choice and repaints at once. Where the browser supports view
 * transitions, the old and new themes crossfade instead of snapping.
 */
export function saveThemePreference(preference: ThemePreference): void {
  memoryPreference = preference;
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, preference);
  } catch {
    // Storage is blocked: the choice still applies, for this page view only.
  }

  const repaint = () => {
    applyResolvedTheme(document.documentElement, resolveTheme(preference, readSystemPrefersLight()));
    listeners.forEach((listener) => listener());
  };

  if (typeof document.startViewTransition === "function" && !prefersReducedMotion()) {
    document.startViewTransition(repaint);
  } else {
    repaint();
  }
}
