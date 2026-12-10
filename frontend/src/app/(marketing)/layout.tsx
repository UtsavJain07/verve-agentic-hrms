import type { ReactNode } from "react";

import { SiteFooter } from "@/components/marketing/site-footer";
import { SiteHeader } from "@/components/marketing/site-header";
import { APP_VERSION } from "@/lib/app-version";

/** The public pages (the landing page and system status) share this header and footer. */
export default function MarketingLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <SiteHeader />
      {/* The skip link targets this; tabIndex lets it take focus without a visible ring. */}
      <main id="main" tabIndex={-1} className="flex-1 outline-none">
        {children}
      </main>
      <SiteFooter version={APP_VERSION} />
    </div>
  );
}
