import { enterTileProps } from "@/components/motion/presets";
import { UPCOMING_AREAS } from "@/components/shell/navigation";
import { Badge } from "@/components/ui/badge";
import { AgentMark } from "@/components/verve/agent-mark";
import { Tile } from "@/components/verve/tile";

/**
 * The parts of Verve still being built, as outlined tiles. `firstStagger`
 * continues the entrance stagger from the tiles above them.
 */
export function ArrivingNext({ firstStagger = 0 }: { firstStagger?: number }) {
  return (
    <section aria-labelledby="arriving-next-heading" className="flex flex-col gap-5">
      <div className="flex flex-col gap-1">
        <h2 id="arriving-next-heading" className="text-xl text-fg">
          Arriving next
        </h2>
        <p className="text-md text-fg-muted">Outlined tiles are still being built. Each one lights up when it lands.</p>
      </div>
      <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3">
        {UPCOMING_AREAS.map(({ label, summary, icon: Icon }, index) => (
          <li key={label} {...enterTileProps(firstStagger + index)}>
            {/* Vera's tile is edged in lapis, the colour reserved for the AI. */}
            <Tile variant="outline" accent={Icon ? undefined : "lapis"} className="h-full">
              <div className="flex items-start justify-between gap-3">
                <span className="grid size-10 place-items-center rounded-tile border border-dashed border-grout-strong text-fg-muted">
                  {Icon ? <Icon aria-hidden className="size-5" strokeWidth={1.75} /> : <AgentMark />}
                </span>
                <Badge tone="upcoming">Soon</Badge>
              </div>
              <h3 className="mt-5 text-lg text-fg">{label}</h3>
              <p className="mt-1 text-md text-fg-muted">{summary}</p>
            </Tile>
          </li>
        ))}
      </ul>
    </section>
  );
}
