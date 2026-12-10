import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { AgentMark } from "@/components/verve/agent-mark";
import { HeroGlyph } from "@/components/verve/hero-glyph";
import { MosaicBackground } from "@/components/verve/mosaic-background";
import { RELEASE_NAME } from "@/lib/app-version";

/**
 * The landing hero: the drifting mosaic behind, the glyph assembling itself on
 * the right, and the promise on the left. The headline renders at once (it is
 * the page's largest paint); the lines around it rise in after it.
 */
export function Hero() {
  return (
    <section aria-labelledby="hero-heading" className="relative isolate overflow-hidden">
      <MosaicBackground />
      <div className="relative mx-auto grid max-w-6xl items-center gap-14 px-4 pt-14 pb-24 sm:px-6 md:grid-cols-[minmax(0,1.2fr)_minmax(0,0.8fr)] md:pt-20 md:pb-32">
        <div className="flex flex-col items-start gap-6">
          <Badge tone="brand" className="enter-rise" style={{ "--stagger": 0 }}>
            {RELEASE_NAME} release
          </Badge>
          <h1 id="hero-heading" className="text-3xl text-fg sm:text-4xl">
            Every person, <span className="text-kiln">one piece of the whole.</span>
          </h1>
          <p className="enter-rise max-w-xl text-lg text-fg-muted" style={{ "--stagger": 1 }}>
            Verve is an HR platform built in the open, one release at a time. Its AI copilot, Vera, will prepare
            the work and explain its reasons. A person makes every call.
          </p>
          <p className="enter-rise flex items-center gap-3 font-display text-xl text-fg" style={{ "--stagger": 2 }}>
            <AgentMark />
            AI proposes. People decide.
          </p>
          <div className="enter-rise flex flex-wrap gap-3 pt-2" style={{ "--stagger": 3 }}>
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
        <div className="flex justify-center md:justify-end md:pr-6">
          <HeroGlyph />
        </div>
      </div>
    </section>
  );
}
