import { Fraunces, Inter, JetBrains_Mono } from "next/font/google";

/*
 * next/font downloads these at build time and serves them from this origin,
 * so pages never call a font CDN. `display: swap` shows text immediately in a
 * metric-matched fallback while the font loads.
 */

/** Display face for headings and big numbers. The optical-size axis keeps large type crisp. */
export const fraunces = Fraunces({
  subsets: ["latin"],
  axes: ["opsz"],
  display: "swap",
  variable: "--font-fraunces",
});

/** Interface face. Tables and figures switch on tabular numbers with `tabular-nums`. */
export const inter = Inter({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-inter",
});

/** Versions, commit hashes and code. Not preloaded: it is never the main text on a page. */
export const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-jetbrains-mono",
  preload: false,
});
