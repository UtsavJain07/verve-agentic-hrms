"use client";

import { useId, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";

import { Baseline, BottomLabels, ValueGrid, categoryLabels } from "@/components/charts/axes";
import bars from "@/components/charts/bar-chart.module.css";
import chart from "@/components/charts/chart.module.css";
import { MAX_STAGGER } from "@/components/charts/columns";
import { InlineProblem } from "@/components/feedback/inline-problem";
import { QueryProvider } from "@/components/providers/query-provider";
import { useViewer } from "@/components/session/viewer-provider";
import { Skeleton } from "@/components/ui/skeleton";
import {
  HISTORY_DAYS,
  dayTitle,
  formatCount,
  hasCalls,
  historyDays,
  historyOptions,
  historySummary,
  historyTotals,
  limitInView,
  limitNote,
  orderModels,
  pointsOn,
  troubleCount,
  type ModelHistory,
  type UsagePoint,
} from "@/lib/ai/usage";
import { dateValue, formatDate, formatDateTick } from "@/lib/charts/format";
import { CHART_BOXES, MAX_BAR_WIDTH, SEGMENT_GAP, barPath, linePath, plotArea } from "@/lib/charts/geometry";
import { seriesColor } from "@/lib/charts/palette";
import { bandScale, linearScale, round2 } from "@/lib/charts/scales";
import { valueTicks } from "@/lib/charts/ticks";
import { can } from "@/lib/session/viewer";

/** The colours of the three things each chart draws; the key names each, and each has its own shape too. */
const COUNTED = seriesColor(0);
const REPLAYED = seriesColor(1);
const TROUBLE = seriesColor(3);

/** The key to every model's chart: bars, the line and the dashed limit, each named. */
function HistoryKey() {
  return (
    <ul aria-label="Legend" className="flex flex-wrap gap-x-5 gap-y-1.5 text-sm text-fg">
      <li className="flex items-center gap-2">
        <span aria-hidden className="size-2.5 shrink-0 rounded-[3px]" style={{ background: COUNTED }} />
        Requests the model answered, counted against its limit
      </li>
      <li className="flex items-center gap-2">
        <span aria-hidden className="size-2.5 shrink-0 rounded-[3px]" style={{ background: REPLAYED }} />
        Replayed from recordings, counted against nothing
      </li>
      <li className="flex items-center gap-2">
        <svg aria-hidden viewBox="0 0 16 10" className="h-2.5 w-4">
          <path d="M1 5H15" stroke={TROUBLE} strokeWidth="2" strokeLinecap="round" />
          <circle cx="8" cy="5" r="2.5" fill={TROUBLE} />
        </svg>
        Rate limited (429) or moved to another model
      </li>
      <li className="flex items-center gap-2">
        <svg aria-hidden viewBox="0 0 16 10" className="h-2.5 w-4">
          <path d="M1 5H15" stroke="var(--text-muted)" strokeWidth="1.5" strokeDasharray="3 2" />
        </svg>
        Daily request limit
      </li>
    </ul>
  );
}

/** A model's days as bars (counted, then replayed on top), the trouble as a line, and its daily limit as a dashed line when it is in view. */
function ModelChart({ model, points }: { model: ModelHistory; points: UsagePoint[] }) {
  const summaryId = useId();
  const box = CHART_BOXES.tile;
  const area = plotArea(box);
  const busiest = Math.max(0, ...points.map((point) => point.requests));
  const limit = limitInView(model.rpd, busiest) ? model.rpd : null;
  const values = points.flatMap((point) => [point.requests + point.replayed, troubleCount(point)]);
  const { domain, ticks } = valueTicks(limit === null ? values : [...values, limit], { zero: true });
  const y = linearScale(domain, [area.bottom, area.top]);
  const band = bandScale(
    points.map((point) => point.day),
    [area.left, area.right],
  );
  const width = Math.min(MAX_BAR_WIDTH, band.bandwidth);
  const labels = categoryLabels(
    points.map((point) => ({ key: point.day, label: formatDateTick(dateValue(point.day), "day", false) })),
    band,
  );
  const trouble = points.map((point) => ({ x: band.center(point.day) ?? 0, y: y.map(troubleCount(point)) }));
  const troubled = points.some((point) => troubleCount(point) > 0);
  const zero = y.map(0);

  return (
    <svg role="img" aria-labelledby={summaryId} viewBox={`0 0 ${box.width} ${box.height}`} className={chart.svg} data-testid="history-drawing">
      <title id={summaryId}>{historySummary(model, points)}</title>
      <ValueGrid ticks={ticks} y={y} area={area} unit={null} />
      {points.map((point, index) => {
        const x = (band.center(point.day) ?? 0) - width / 2;
        const countedTop = y.map(point.requests);
        const replayedTop = y.map(point.requests + point.replayed);
        const countedLast = point.replayed === 0;
        return (
          <g key={point.day} data-day={point.day} className={bars.bar} style={{ "--stagger": Math.min(index, MAX_STAGGER) }}>
            {zero - countedTop > 0.5 && (
              <path
                d={barPath({ x, y: countedTop + (countedLast ? 0 : SEGMENT_GAP), width, height: zero - countedTop - (countedLast ? 0 : SEGMENT_GAP) }, countedLast ? "top" : "none")}
                className={bars.segment}
                style={{ "--series": COUNTED }}
              />
            )}
            {countedTop - replayedTop > 0.5 && (
              <path d={barPath({ x, y: replayedTop, width, height: countedTop - replayedTop })} className={bars.segment} style={{ "--series": REPLAYED }} />
            )}
          </g>
        );
      })}
      <Baseline y={zero} area={area} />
      {limit !== null && (
        <g aria-hidden data-testid="history-limit-line">
          <line x1={area.left} x2={area.right} y1={y.map(limit)} y2={y.map(limit)} stroke="var(--text-muted)" strokeWidth={1.5} strokeDasharray="5 4" />
          <text x={area.right} y={round2(y.map(limit) - 6)} textAnchor="end" className={chart.tick}>
            Daily limit {formatCount(limit)}
          </text>
        </g>
      )}
      {troubled && (
        <g aria-hidden data-testid="history-trouble-line">
          {trouble.length > 1 && <path d={linePath(trouble)} fill="none" stroke={TROUBLE} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />}
          {trouble.map((position, index) => {
            const point = points[index]!;
            return troubleCount(point) > 0 && <circle key={point.day} cx={position.x} cy={position.y} r={3} fill={TROUBLE} />;
          })}
        </g>
      )}
      {points.map((point) => {
        const start = band.start(point.day) ?? 0;
        const air = (band.step - band.bandwidth) / 2;
        return (
          <rect key={point.day} x={round2(start - air)} y={area.top} width={band.step} height={area.bottom - area.top} className={chart.hit}>
            <title>{dayTitle(point)}</title>
          </rect>
        );
      })}
      <BottomLabels labels={labels} area={area} />
    </svg>
  );
}

/** Every number of a model's days, tokens included: what the chart shows and what it leaves out. */
function HistoryTable({ model, points }: { model: ModelHistory; points: UsagePoint[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[40rem] text-sm" data-testid="history-table" data-model={model.model}>
        <caption className="sr-only">{model.model}: calls per UTC day</caption>
        <thead>
          <tr className="border-b border-grout text-left text-xs text-fg-muted">
            <th scope="col" className="py-2 pr-3 font-medium">
              Day
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Requests
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Replayed
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Rate limited (429)
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Failovers
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Errors
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Input tokens
            </th>
            <th scope="col" className="py-2 text-right font-medium">
              Output tokens
            </th>
          </tr>
        </thead>
        <tbody>
          {points.map((point) => (
            <tr key={point.day} className="border-b border-grout last:border-b-0" data-day={point.day}>
              <th scope="row" className="py-2 pr-3 text-left font-normal whitespace-nowrap text-fg">
                {formatDate(point.day)}
              </th>
              <td className="py-2 pr-3 text-right text-fg tabular-nums">{formatCount(point.requests)}</td>
              <td className="py-2 pr-3 text-right text-fg tabular-nums">{formatCount(point.replayed)}</td>
              <td className="py-2 pr-3 text-right text-fg tabular-nums">{formatCount(point.rate_limited)}</td>
              <td className="py-2 pr-3 text-right text-fg tabular-nums">{formatCount(point.failovers)}</td>
              <td className="py-2 pr-3 text-right text-fg tabular-nums">{formatCount(point.errors)}</td>
              <td className="py-2 pr-3 text-right text-fg tabular-nums">{formatCount(point.input_tokens)}</td>
              <td className="py-2 text-right text-fg tabular-nums">{formatCount(point.output_tokens)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** One model's days: its totals, the chart, its limit in words, and the table behind a disclosure. */
function ModelHistoryCard({ model, days, order }: { model: ModelHistory; days: string[]; order: number }) {
  const headingId = useId();
  const points = pointsOn(model, days);
  const totals = historyTotals(points);
  const busiest = Math.max(0, ...points.map((point) => point.requests));
  return (
    <article
      aria-labelledby={headingId}
      className="enter-tile flex min-w-0 flex-col gap-4 rounded-card border border-grout bg-surface-1 p-5 shadow-glaze"
      style={{ "--stagger": order }}
      data-testid="history-model"
      data-model={model.model}
    >
      <header className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h3 id={headingId} className="min-w-0 font-mono text-md break-all text-fg">
          {model.model}
        </h3>
        <span className="text-xs text-fg-muted">{model.provider}</span>
      </header>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Requests</dt>
          <dd className="text-md text-fg tabular-nums">{formatCount(totals.requests)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Replayed</dt>
          <dd className="text-md text-fg tabular-nums">{formatCount(totals.replayed)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">429s and failovers</dt>
          <dd className="text-md text-fg tabular-nums">{formatCount(totals.trouble)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Tokens</dt>
          <dd className="text-md text-fg tabular-nums">{formatCount(totals.tokens)}</dd>
        </div>
      </dl>
      <ModelChart model={model} points={points} />
      <p className="text-sm text-fg-muted" data-testid="history-limit">
        {limitNote(model.rpd, busiest)}
      </p>
      <details className="group">
        <summary className="cursor-pointer text-sm text-fg-muted hover:text-fg">
          <span className="group-open:hidden">Show as table</span>
          <span className="hidden group-open:inline">Hide table</span>
        </summary>
        <div className="mt-3">
          <HistoryTable model={model} points={points} />
        </div>
      </details>
    </article>
  );
}

/** The section's frame: the heading always first, so the page's headings stay in order while it loads. */
function HistoryFrame({ children }: { children: ReactNode }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4" data-testid="ai-usage-history">
      <header className="flex flex-col gap-1">
        <h2 id={headingId} className="text-xl text-fg">
          Last {HISTORY_DAYS} days
        </h2>
        <p className="max-w-prose text-sm text-fg-muted">
          Each model&apos;s calls per UTC day, the day the providers&apos; daily limits count by. Replayed calls answered from recordings count against nothing.
        </p>
      </header>
      {children}
    </section>
  );
}

function UsageHistory() {
  const history = useQuery(historyOptions(HISTORY_DAYS));
  if (history.isPending) {
    return (
      <HistoryFrame>
        <div role="status" className="grid gap-grout md:grid-cols-2">
          <span className="sr-only">Loading the last {HISTORY_DAYS} days</span>
          <Skeleton className="h-80 rounded-card" />
          <Skeleton className="h-80 rounded-card" />
        </div>
      </HistoryFrame>
    );
  }
  if (history.isError) {
    return (
      <HistoryFrame>
        <InlineProblem error={history.error} onRetry={() => void history.refetch()} />
      </HistoryFrame>
    );
  }
  const models = orderModels(history.data.models);
  const busy = models.filter(hasCalls);
  const quiet = models.filter((model) => !hasCalls(model));
  const days = historyDays(busy, history.data.days);
  if (busy.length === 0) {
    return (
      <HistoryFrame>
        <p className="rounded-card border border-grout bg-surface-1 p-5 text-md text-fg-muted" data-testid="history-empty">
          No model calls in the last {history.data.days} days.
        </p>
      </HistoryFrame>
    );
  }
  return (
    <HistoryFrame>
      <HistoryKey />
      <div className="grid gap-grout md:grid-cols-2">
        {busy.map((model, index) => (
          <ModelHistoryCard key={model.model} model={model} days={days} order={index} />
        ))}
      </div>
      {quiet.length > 0 && (
        <p className="text-sm text-fg-muted" data-testid="history-quiet">
          No calls in these days: <span className="font-mono">{quiet.map((model) => model.model).join(", ")}</span>.
        </p>
      )}
    </HistoryFrame>
  );
}

/**
 * The last 14 days of model calls, for the people who watch the models'
 * quality and cost; nothing for anyone else (today's cards above already
 * say why), and the API refuses them on its own.
 */
export default function HistoryView() {
  const viewer = useViewer();
  if (!can(viewer, "ai.quality.read")) {
    return null;
  }
  return (
    <QueryProvider>
      <UsageHistory />
    </QueryProvider>
  );
}
