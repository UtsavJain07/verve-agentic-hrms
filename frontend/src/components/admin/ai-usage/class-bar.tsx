import { classShares, formatCount } from "@/lib/ai/usage";
import { cn } from "@/lib/utils";

const CLASS_COLOURS: Readonly<Record<string, string>> = {
  interactive: "bg-lapis",
  background: "bg-marigold",
  eval: "bg-jade",
};

/** A class the card does not know yet still gets a colour. */
function colourOf(budgetClass: string): string {
  return CLASS_COLOURS[budgetClass] ?? "bg-fg-muted";
}

/** The day's calls split by budget class: one bar, then each class with its count. */
export function ClassBar({ byClass, unit, format = formatCount }: { byClass: Readonly<Record<string, number>>; unit: string; format?: (value: number) => string }) {
  const shares = classShares(byClass);
  const total = shares.reduce((sum, share) => sum + share.count, 0);
  return (
    <div data-testid="ai-usage-classes" className="flex flex-col gap-2">
      <div aria-hidden className="flex h-2 w-full overflow-hidden rounded-chip bg-fg/8">
        {total > 0 &&
          shares.map((share, index) => (
            <span
              key={share.budgetClass}
              className={cn("grow-bar block h-full", colourOf(share.budgetClass))}
              style={{ width: `${share.share * 100}%`, "--stagger": index }}
            />
          ))}
      </div>
      <ul aria-label={`${unit} by budget class`} className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-muted">
        {shares.map((share) => (
          <li key={share.budgetClass} className="inline-flex items-center gap-1.5">
            <span aria-hidden className={cn("size-2 rounded-chip", colourOf(share.budgetClass))} />
            {share.label}
            <span className="text-fg tabular-nums">{format(share.count)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
