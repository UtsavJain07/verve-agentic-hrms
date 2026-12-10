"use client";

import { createContext, use, useEffect, useSyncExternalStore, type ReactNode } from "react";

import { applyResolvedTheme, resolveTheme, type ResolvedTheme, type ThemePreference } from "@/lib/theme";

import {
  readStoredPreference,
  readSystemPrefersLight,
  saveThemePreference,
  subscribeToPreference,
  subscribeToSystemScheme,
} from "./theme-store";

interface ThemeContextValue {
  /** The saved choice; null on the server and during hydration, when it is unknown. */
  preference: ThemePreference | null;
  /** The theme on screen; null until known, like `preference`. */
  resolvedTheme: ResolvedTheme | null;
  setPreference: (preference: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

/**
 * The inline head script has already painted the right theme; this provider
 * keeps it right afterwards: when the OS scheme flips while "system" is chosen,
 * and when another tab saves a different theme.
 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const preference = useSyncExternalStore(subscribeToPreference, readStoredPreference, () => null);
  const systemPrefersLight = useSyncExternalStore(subscribeToSystemScheme, readSystemPrefersLight, () => false);
  const resolvedTheme = preference === null ? null : resolveTheme(preference, systemPrefersLight);

  useEffect(() => {
    if (resolvedTheme !== null) {
      applyResolvedTheme(document.documentElement, resolvedTheme);
    }
  }, [resolvedTheme]);

  return (
    <ThemeContext value={{ preference, resolvedTheme, setPreference: saveThemePreference }}>
      {children}
    </ThemeContext>
  );
}

export function useTheme(): ThemeContextValue {
  const context = use(ThemeContext);
  if (context === null) {
    throw new Error("useTheme must be used inside <ThemeProvider>.");
  }
  return context;
}
