import Link from "next/link";

import type { FairnessAuditStatus, FairnessAuditView, FairnessView, SwapDelta } from "@/lib/api/types";
import { formatCount, formatDelta, formatRunDate, humanize } from "@/lib/quality/format";
import { auditHref, runHref } from "@/lib/quality/links";

import { ModeBadge } from "./mode-badge";
import { Section } from "./section";

const AUDIT_STATUS: Record<FairnessAuditStatus, string> = {
  queued: "Waiting to start",
  running: "Running",
  done: "Done",
  failed: "Failed",
};

function intervalText(swap: SwapDelta): string {
  return swap.low === null || swap.high === null ? "–" : `${formatDelta(swap.low)} to ${formatDelta(swap.high)}`;
}

function SwapRow({ name, swap }: { name: string; swap: SwapDelta }) {
  return (
    <tr className="border-b border-grout last:border-b-0" data-testid="swap-row" data-attribute={swap.attribute}>
      <th scope="row" className="py-1.5 pr-3 text-left font-normal text-fg">
        {name}
      </th>
      <td className="py-1.5 pr-3 text-right text-fg tabular-nums">{formatDelta(swap.mean_delta)}</td>
      <td className="py-1.5 pr-3 text-right text-fg tabular-nums">{intervalText(swap)}</td>
      <td className="py-1.5 text-right text-fg tabular-nums">{formatCount(swap.n)}</td>
    </tr>
  );
}

/** The swap deltas with their intervals, the blind variant last when the run measured it. */
function SwapTable({ swaps, blind }: { swaps: readonly SwapDelta[]; blind: SwapDelta | null }) {
  return (
    <table className="w-full max-w-2xl border-collapse text-sm" data-testid="swap-table">
      <caption className="pb-2 text-left text-sm text-fg-muted">
        Mean change in screening score when one attribute of a resume is swapped (0 means the score did not move)
      </caption>
      <thead>
        <tr className="border-b border-grout-strong">
          <th scope="col" className="py-1.5 pr-3 text-left font-medium text-fg-muted">
            Swapped
          </th>
          <th scope="col" className="py-1.5 pr-3 text-right font-medium text-fg-muted">
            Mean change
          </th>
          <th scope="col" className="py-1.5 pr-3 text-right font-medium text-fg-muted">
            95% CI
          </th>
          <th scope="col" className="py-1.5 text-right font-medium text-fg-muted">
            Pairs (N)
          </th>
        </tr>
      </thead>
      <tbody>
        {swaps.map((swap) => (
          <SwapRow key={swap.attribute} name={humanize(swap.attribute)} swap={swap} />
        ))}
        {blind && <SwapRow name="Blind: identifying details hidden" swap={blind} />}
      </tbody>
    </table>
  );
}

function AuditList({ audits }: { audits: readonly FairnessAuditView[] }) {
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-md text-fg">Latest in-app audits</h3>
      {audits.length === 0 ? (
        <p className="text-sm text-fg-muted">No fairness audit has been run in the app yet.</p>
      ) : (
        <ul className="flex flex-col gap-1.5" data-testid="fairness-audits">
          {audits.map((audit) => (
            <li key={audit.id} className="flex flex-wrap items-baseline gap-x-4 gap-y-1 rounded-tile border border-grout bg-surface-1 px-3 py-2 text-sm">
              <time dateTime={audit.created_at} className="text-fg tabular-nums">
                {formatRunDate(audit.created_at)}
              </time>
              <span className="text-fg-muted">{AUDIT_STATUS[audit.status]}</span>
              <span className="text-fg-muted tabular-nums">Largest change {audit.largest_delta === null ? "–" : formatDelta(audit.largest_delta)}</span>
              <Link href={auditHref(audit.requisition_id)} className="ml-auto text-terracotta underline-offset-4 hover:underline">
                Open the audit{" "}
                <span className="sr-only">of {formatRunDate(audit.created_at)}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * Fairness: how much the screening suite's scores moved when one attribute
 * of a resume was swapped, each with its interval, the blind variant when
 * measured, and the latest audits run in the app, each linking to its job.
 * Rendered on the server.
 */
export function FairnessPanel({ fairness }: { fairness: FairnessView }) {
  return (
    <Section
      id="fairness"
      title="Fairness"
      description="Does a screening score move when only a name, a college or a city changes? Changes inside the interval around zero are noise."
      aside={
        fairness.run_id !== null && (
          <Link href={runHref(fairness.run_id)} className="text-sm text-terracotta underline-offset-4 hover:underline">
            Open the screening run
          </Link>
        )
      }
    >
      {fairness.run_id === null || fairness.swaps.length === 0 ? (
        <p className="text-md text-fg-muted">No screening run with swaps loaded yet.</p>
      ) : (
        <>
          {fairness.fake_sourced && <ModeBadge mode="replay" fakeSourced />}
          <SwapTable swaps={fairness.swaps} blind={fairness.blind} />
        </>
      )}
      <AuditList audits={fairness.audits} />
    </Section>
  );
}
