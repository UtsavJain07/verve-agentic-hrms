import type { Metadata } from "next";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { BrandLink } from "@/components/verve/brand-link";
import { MosaicIllustration } from "@/components/verve/mosaic-illustration";

export const metadata: Metadata = {
  title: "Page not found",
};

/** Any URL that matches no page. */
export default function NotFound() {
  return (
    <div className="mx-auto flex min-h-dvh max-w-3xl flex-col gap-16 px-6 py-6">
      <header>
        <BrandLink />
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
            <Link href="/">Back to home</Link>
          </Button>
          <Button asChild variant="secondary">
            <Link href="/app">Open the app</Link>
          </Button>
        </div>
      </main>
    </div>
  );
}
