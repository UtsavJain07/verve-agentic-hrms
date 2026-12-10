import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { SkipLink } from "@/components/shell/skip-link";
import { ThemeProvider } from "@/components/theme/theme-provider";
import { themeInitScript } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { fraunces, inter, jetbrainsMono } from "@/styles/fonts";
import "@/styles/globals.css";

export const metadata: Metadata = {
  title: { default: "Verve, the agentic HR platform", template: "%s · Verve" },
  description:
    "Verve is an HR platform built in the open, one version at a time. Vera, its AI copilot, proposes; people decide.",
  applicationName: "Verve",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#0b0c10" },
    { media: "(prefers-color-scheme: light)", color: "#f6f3ee" },
  ],
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // The head script may switch data-theme before React hydrates, hence suppressHydrationWarning.
    <html
      lang="en"
      data-theme="dark"
      suppressHydrationWarning
      className={cn(fraunces.variable, inter.variable, jetbrainsMono.variable)}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body>
        <SkipLink />
        <ThemeProvider>{children}</ThemeProvider>
      </body>
    </html>
  );
}
