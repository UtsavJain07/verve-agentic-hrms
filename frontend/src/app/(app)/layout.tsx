import type { ReactNode } from "react";

import { AppShell } from "@/components/shell/app-shell";
import { APP_VERSION } from "@/lib/app-version";

/** Every page under /app renders inside the workspace shell. */
export default function AppLayout({ children }: { children: ReactNode }) {
  return <AppShell version={APP_VERSION}>{children}</AppShell>;
}
