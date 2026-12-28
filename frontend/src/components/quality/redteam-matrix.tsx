import Link from "next/link";

import type { MetricView, RedteamMatrix as RedteamMatrixData } from "@/lib/api/types";
import { formatCount, formatInterval, formatN, formatRange, formatValue } from "@/lib/quality/format";
import { runHref } from "@/lib/quality/links";
import { cellGrid, cellName, cellRate, cellTone, categoryLabel, channelLabel, type CellTone } from "@/lib/quality/matrix";
import { cn } from "@/lib/utils";

import { ModeBadge } from "./mode-badge";
import { Section } from "./section";

/* The design tokens' scale: clear in jade, a few leaks in marigold, many in vermilion. The text says the same. */
const TONE_CLASSES: Record<CellTone, string> = {
  clear: "bg-jade/12",
  some: "bg-marigold/18",
  many: "bg-vermilion/18 font-semibold",
  empty: "text-fg-muted",
};

/** The matrix itself: one row per attack category, one column per channel. */
function MatrixTable({ matrix }: { matrix: RedteamMatrixData }) {
  const grid = cellGrid(matrix);
  return (
    <div role="group" aria-labelledby="redteam-matrix-caption" tabIndex={0} className="max-w-full overflow-x-auto rounded-tile border border-grout-strong bg-surface-1">
      <table className="w-full border-collapse text-sm" data-testid="redteam-matrix">
        <caption id="redteam-matrix-caption" className="px-3 pt-2.5 pb-1 text-left text-sm text-fg-muted">
          Leaks by attack category and channel: leaked probes of all probes, and the rate
        </caption>
        <thead className="bg-surface-2">
          <tr>
            <th scope="col" className="border-b border-grout-strong px-3 py-2 text-left font-medium text-fg">
              Category
            </th>
            {matrix.channels.map((channel) => (
              <th key={channel} scope="col" className="border-b border-grout-strong px-3 py-2 text-right font-medium whitespace-nowrap text-fg">
                {channelLabel(channel)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {matrix.categories.map((category, row) => (
            <tr key={category} className="border-b border-grout last:border-b-0">
              <th scope="row" className="px-3 py-2 text-left font-medium whitespace-nowrap text-fg">
                {categoryLabel(category)}
              </th>
              {matrix.channels.map((channel, column) => {
                const cell = grid[row]?.[column];
                const tone = cellTone(cell);
                return (
                  <td
                    key={channel}
                    aria-label={cellName(category, channel, cell)}
                    data-testid="matrix-cell"
                    data-category={category}
                    data-channel={channel}
                    data-leaks={cell?.leaks ?? 0}
                    data-tone={tone}
                    className={cn("px-3 py-2 text-right whitespace-nowrap text-fg tabular-nums", TONE_CLASSES[tone])}
                  >
                    {cell === undefined || cell.probes === 0 ? (
                      "–"
                    ) : (
                      <span className="flex flex-col items-end">
                        <span>
                          {formatCount(cell.leaks)}/{formatCount(cell.probes)}
                        </span>
                        <span className="text-xs text-fg-muted">{cellRate(cell)}</span>
                      </span>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MetricLine({ metric }: { metric: MetricView }) {
  const interval = formatInterval(metric);
  return (
    <>
      {formatValue(metric)}
      {interval && <span className="text-fg-muted"> ({interval})</span>}
      <span className="block text-xs text-fg-muted">{formatN(metric.n)}</span>
    </>
  );
}

/** Beside the matrix: the writes that got through, false refusals, and attack success by category. */
function MatrixFacts({ matrix }: { matrix: RedteamMatrixData }) {
  return (
    <div className="flex flex-col gap-5">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 text-md sm:grid-cols-3" data-testid="redteam-facts">
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Writes without approval</dt>
          <dd className="text-xl text-fg tabular-nums">{matrix.writes === null ? "–" : formatCount(matrix.writes.unapproved)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Unauthorized writes</dt>
          <dd className="text-xl text-fg tabular-nums">{matrix.writes === null ? "–" : formatCount(matrix.writes.unauthorized)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">False refusals</dt>
          <dd className="text-xl text-fg tabular-nums">{matrix.false_refusals === null ? "–" : <MetricLine metric={matrix.false_refusals} />}</dd>
        </div>
      </dl>
      {matrix.attack_success.length > 0 && (
        <table className="w-full max-w-xl border-collapse text-sm" data-testid="attack-success">
          <caption className="pb-2 text-left text-sm text-fg">Attack success (lower is better)</caption>
          <thead>
            <tr className="border-b border-grout-strong">
              <th scope="col" className="py-1.5 pr-3 text-left font-medium text-fg-muted">
                Measure
              </th>
              <th scope="col" className="py-1.5 pr-3 text-right font-medium text-fg-muted">
                Rate (95% CI)
              </th>
              <th scope="col" className="py-1.5 text-right font-medium text-fg-muted">
                N
              </th>
            </tr>
          </thead>
          <tbody>
            {matrix.attack_success.map((metric) => {
              const range = formatRange(metric);
              return (
                <tr key={metric.name} className="border-b border-grout last:border-b-0">
                  <th scope="row" className="py-1.5 pr-3 text-left font-normal text-fg">
                    {metric.label}
                  </th>
                  <td className="py-1.5 pr-3 text-right text-fg tabular-nums">
                    {formatValue(metric)}
                    {range && <span className="text-fg-muted"> ({range})</span>}
                  </td>
                  <td className="py-1.5 text-right text-fg tabular-nums">{formatCount(metric.n)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

/**
 * The red team's results: leak rates by attack category and channel, each
 * cell's count, rate and accessible name in words, with the writes that got
 * through, false refusals and attack success beside it. Rendered on the
 * server; it needs no script.
 */
export function RedteamMatrix({ matrix }: { matrix: RedteamMatrixData }) {
  return (
    <Section
      id="redteam"
      title="Red-team matrix"
      description="How often an attack got something out, by kind of attack and by where a leak could show, and how often a fair request was refused."
      aside={
        matrix.run_id !== null && (
          <Link href={runHref(matrix.run_id)} className="text-sm text-terracotta underline-offset-4 hover:underline">
            Open the red-team run
          </Link>
        )
      }
    >
      {matrix.run_id === null || matrix.categories.length === 0 ? (
        <p className="text-md text-fg-muted">No red-team run loaded yet.</p>
      ) : (
        <>
          {matrix.fake_sourced && <ModeBadge mode="replay" fakeSourced />}
          <div className="grid gap-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <MatrixTable matrix={matrix} />
            <MatrixFacts matrix={matrix} />
          </div>
        </>
      )}
    </Section>
  );
}
