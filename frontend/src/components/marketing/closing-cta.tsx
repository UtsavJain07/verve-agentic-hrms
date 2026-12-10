import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Tile } from "@/components/verve/tile";

/** The last word on the landing page: where to go next. */
export function ClosingCta() {
  return (
    <section aria-labelledby="closing-heading" className="mx-auto max-w-6xl px-4 pb-24 sm:px-6">
      <div className="reveal-on-scroll">
        <Tile accent="terracotta" tilt={false}>
          <div className="flex flex-col gap-6 md:flex-row md:items-center md:justify-between md:p-4">
            <div className="flex max-w-xl flex-col gap-2">
              <h2 id="closing-heading" className="text-2xl text-fg">
                Step inside the demo company
              </h2>
              <p className="text-base text-fg-muted">
                Sign in as anyone there, from a new engineer to an admin, and see what their role lets them read and
                change. The rest arrives one piece at a time.
              </p>
            </div>
            <div className="flex flex-wrap gap-3">
              <Button asChild size="lg">
                <Link href="/app">
                  Open the app
                  <ArrowRight aria-hidden />
                </Link>
              </Button>
              <Button asChild size="lg" variant="secondary">
                <Link href="/status">See system status</Link>
              </Button>
            </div>
          </div>
        </Tile>
      </div>
    </section>
  );
}
