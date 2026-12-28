import Link from "next/link";

import type { SuiteCard } from "@/lib/api/types";
import { runHref } from "@/lib/quality/links";
import { markValue, trendLines, type TrendLine } from "@/lib/quality/trends";

import { Section } from "./section";
import { TrendsLoader } from "./trends-loader";

/** Every point of every line, as rows: the same numbers the chart draws, rendered on the server. */
function TrendsTable({ lines }: { lines: readonly TrendLine[] }) {
  return (
    <div role="group" aria-labelledby="trends-table-caption" tabIndex={0} className="mt-2 max-h-96 overflow-auto rounded-tile border border-grout-strong bg-surface-1">
      <table className="w-full border-collapse text-sm" data-testid="trends-table">
        <caption id="trends-table-caption" className="sr-only">
          Headline metric of each suite over its runs, every run
        </caption>
        <thead className="sticky top-0 bg-surface-2">
          <tr>
            {["Suite", "Finished", "Value (95% CI)", "Mode", "Run"].map((name) => (
              <th key={name} scope="col" className="border-b border-grout-strong px-3 py-2 text-left font-medium whitespace-nowrap text-fg">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {lines.flatMap((line) =>
            line.points.map((mark) => (
              <tr key={`${line.suite}-${mark.runId}`} className="border-b border-grout last:border-b-0" data-suite={line.suite} data-fake-sourced={mark.fakeSourced ? "true" : "false"}>
                <th scope="row" className="px-3 py-1.5 text-left font-normal text-fg">
                  {line.label}
                </th>
                <td className="px-3 py-1.5 whitespace-nowrap text-fg tabular-nums">{mark.date}</td>
                <td className="px-3 py-1.5 whitespace-nowrap text-fg tabular-nums">{markValue(mark, line.kind)}</td>
                <td className="px-3 py-1.5 text-fg">{mark.modeLabel}</td>
                <td className="px-3 py-1.5">
                  <Link href={runHref(mark.runId)} className="font-mono text-xs text-terracotta underline-offset-4 [overflow-wrap:anywhere] hover:underline">
                    {mark.runId}
                  </Link>
                </td>
              </tr>
            )),
          )}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Trends: each suite's headline metric over its runs. The chart is an
 * island drawn after the page loads; "Show as table" holds the same numbers
 * and is part of the server's page.
 */
export function TrendsSection({ suites }: { suites: readonly SuiteCard[] }) {
  const lines = trendLines(suites);
  return (
    <Section
      id="trends"
      title="Trends"
      description="Each suite's headline metric over its runs, with 95% intervals as bars. Hollow points are fake-sourced: they check the plumbing, not the models."
    >
      {lines.length === 0 ? (
        <p className="text-md text-fg-muted">No runs loaded yet.</p>
      ) : (
        <>
          <TrendsLoader lines={lines} />
          <details className="group">
            <summary className="w-fit cursor-pointer rounded-[6px] text-sm text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline">
              <span className="group-open:hidden">Show as table</span>
              <span className="hidden group-open:inline">Hide table</span>
            </summary>
            <TrendsTable lines={lines} />
          </details>
        </>
      )}
    </Section>
  );
}
