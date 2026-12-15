import { AgentMark } from "@/components/verve/agent-mark";
import { Tile } from "@/components/verve/tile";
import { cn } from "@/lib/utils";

import styles from "./principle.module.css";

/** A sketch of the rule: Vera's proposal above, a person's decision below. Decorative. */
function DecisionSketch() {
  return (
    <div aria-hidden className="mx-auto flex w-full max-w-md flex-col items-stretch">
      <div className="reveal-on-scroll" style={{ "--stagger": 0 }}>
        <Tile accent="lapis">
          <p className="flex items-center gap-2.5 text-md font-medium text-fg">
            <AgentMark className="size-3" />
            Vera proposes
          </p>
          <div className="mt-5 flex flex-col gap-2.5">
            <span className="h-2.5 w-4/5 rounded-chip bg-fg/10" />
            <span className="h-2.5 w-3/5 rounded-chip bg-fg/10" />
            <span className="h-2.5 w-2/3 rounded-chip bg-fg/10" />
          </div>
          <p className="mt-5 text-sm text-fg-muted">Reasons and sources attached</p>
        </Tile>
      </div>
      <span className="mx-auto h-10 w-px bg-grout-strong" />
      <div className="reveal-on-scroll" style={{ "--stagger": 3 }}>
        <Tile accent="terracotta">
          <p className="text-md font-medium text-fg">A person decides</p>
          <div className="mt-5 flex gap-2">
            <span className="rounded-tile bg-terracotta px-3 py-1.5 text-sm font-medium text-on-accent">Approve</span>
            <span className="rounded-tile border border-grout-strong px-3 py-1.5 text-sm text-fg">Decline</span>
          </div>
          <span
            className={cn(
              styles.stamp,
              "absolute top-6 right-6 rounded-tile border-2 border-jade px-3 py-1 font-mono text-sm tracking-widest text-jade uppercase",
            )}
          >
            Approved
          </span>
        </Tile>
      </div>
    </div>
  );
}

/** The one rule the whole product is built around. */
export function Principle() {
  return (
    <section aria-labelledby="principle-heading" className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
      <div className="grid items-center gap-14 md:grid-cols-2">
        <div className="reveal-on-scroll flex flex-col gap-5">
          <p className="eyebrow">The rule Vera works by</p>
          <h2 id="principle-heading" className="text-3xl text-fg">
            AI proposes. <span className="text-kiln">People decide.</span>
          </h2>
          <p className="text-lg text-fg-muted">
            Vera prepares the work, such as a leave request, an attendance correction or a decision on an approval,
            each with the reasons behind it. Nothing it proposes changes a record until the person who asked approves
            it, and every decision stays on record.
          </p>
        </div>
        <DecisionSketch />
      </div>
    </section>
  );
}
