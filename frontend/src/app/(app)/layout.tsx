import type { ReactNode } from "react";

import { ViewerProvider } from "@/components/session/viewer-provider";
import { AppShell } from "@/components/shell/app-shell";
import { APP_VERSION } from "@/lib/app-version";
import { getViewer } from "@/lib/server/viewer";

/**
 * Every page under /app renders inside the workspace shell. The viewer (who
 * is signed in) is handed down as a promise without waiting for it, so the
 * shell can be prerendered and sent at once; only the parts that depend on
 * the viewer, such as the admin links, wait for the session cookie.
 */
export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <ViewerProvider viewer={getViewer()}>
      <AppShell version={APP_VERSION}>{children}</AppShell>
    </ViewerProvider>
  );
}
