import { NumberTicker } from "@/components/verve/number-ticker";
import { formatMeasure, measureUnit } from "@/lib/charts/format";

interface KpiTileProps {
  /** What the figure counts or measures, such as "Headcount". */
  label: string;
  value: number | null;
  unit: string | null | undefined;
  /** Roll the digits up to the value. Islands only: server-rendered pages show the figure still. */
  rolling?: boolean;
}

/** A whole count or a whole number of rupees can roll; fractions and percentages are written out. */
function canRoll(value: number, unit: string | null | undefined): boolean {
  const kind = measureUnit(unit);
  return Number.isInteger(value) && value >= 0 && (kind === null || kind === "count" || kind === "inr");
}

/**
 * One number as the answer: the figure, large, with what it measures under
 * it. Inside an island it may roll up to its value; the plain number is what
 * screen readers get either way.
 */
export function KpiTile({ label, value, unit, rolling = false }: KpiTileProps) {
  let figure;
  if (value === null) {
    figure = "–";
  } else if (rolling && canRoll(value, unit)) {
    figure = (
      <>
        {measureUnit(unit) === "inr" && "₹"}
        <NumberTicker value={value} />
      </>
    );
  } else {
    figure = formatMeasure(value, unit);
  }
  return (
    <div className="flex flex-col gap-1 py-2" data-chart-drawing="kpi">
      <p className="enter-rise text-4xl font-semibold tracking-tight text-fg">{figure}</p>
      <p className="text-md text-fg-muted">{label}</p>
    </div>
  );
}
