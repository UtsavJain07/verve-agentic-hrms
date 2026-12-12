import type { Metadata } from "next";

import { Button } from "@/components/ui/button";
import { BRAND_LINK_CLASS, BrandMark } from "@/components/verve/brand-mark";
import { MosaicIllustration } from "@/components/verve/mosaic-illustration";

export const metadata: Metadata = {
  title: "Page not found",
};

/**
 * Any URL that matches no page.
 *
 * Its links are plain links: every page refers to this page, and a router link
 * here would add the link code's own bundle to pages that draw none.
 */
export default function NotFound() {
  return (
    <div className="mx-auto flex min-h-dvh max-w-3xl flex-col gap-16 px-6 py-6">
      <header>
        <a href="/" className={BRAND_LINK_CLASS}>
          <BrandMark />
        </a>
      </header>
      <main id="main" tabIndex={-1} className="flex flex-col items-start gap-6 outline-none">
        <MosaicIllustration variant="missing" />
        <div className="flex flex-col gap-3">
          <p className="font-mono text-xs tracking-widest text-fg-muted uppercase">Error 404</p>
          <h1 className="text-2xl text-fg sm:text-3xl">This tile is missing</h1>
          <p className="max-w-prose text-base text-fg-muted">
            There is no page at this address. It may have moved, or it may belong to a part of Verve that is
            still being built.
          </p>
        </div>
        <div className="flex flex-wrap gap-3">
          <Button asChild>
            <a href="/">Back to home</a>
          </Button>
          <Button asChild variant="secondary">
            <a href="/app">Open the app</a>
          </Button>
        </div>
      </main>
    </div>
  );
}
