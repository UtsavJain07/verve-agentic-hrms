import type { JudgeCard } from "@/lib/api/types";
import { formatCount, formatInterval, formatN, formatValue } from "@/lib/quality/format";
import { CORRECTNESS_LEVELS, GROUNDED_LEVELS, NOT_CALIBRATED, QUOTE_RULE, STATE_LABELS, confusionLabels } from "@/lib/quality/judge";

import { MEASURES, QuoteBadge } from "./judge-card";
import { Section } from "./section";

interface ConfusionTableProps {
  caption: string;
  matrix: readonly (readonly number[])[];
  levels: readonly string[];
}

/** A confusion matrix as a small table: the owner's labels down the side, the judge's across the top. */
function ConfusionTable({ caption, matrix, levels }: ConfusionTableProps) {
  const labels = confusionLabels(matrix, levels);
  return (
    <table className="w-fit border-collapse text-sm" data-testid="confusion-table">
      <caption className="pb-2 text-left text-sm text-fg">{caption}</caption>
      <thead>
        <tr>
          <th scope="col" className="px-2 py-1.5 text-left text-xs font-medium text-fg-muted">
            Owner ↓ · Judge →
          </th>
          {labels.map((label) => (
            <th key={label} scope="col" className="px-2 py-1.5 text-right text-xs font-medium whitespace-nowrap text-fg-muted">
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {matrix.map((row, rowIndex) => (
          <tr key={labels[rowIndex]} className="border-t border-grout">
            <th scope="row" className="px-2 py-1.5 text-left text-xs font-medium whitespace-nowrap text-fg-muted">
              {labels[rowIndex]}
            </th>
            {row.map((count, columnIndex) => (
              <td
                key={labels[columnIndex] ?? columnIndex}
                className={rowIndex === columnIndex ? "bg-jade/12 px-2 py-1.5 text-right font-semibold text-fg tabular-nums" : "px-2 py-1.5 text-right text-fg tabular-nums"}
              >
                {formatCount(count)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * The judge's agreement with the owner's labels in full: both κ values with
 * their intervals and N, the confusion matrices (agreements on the
 * diagonal), the digest of the rubric the judge graded with, and the rule
 * that decides whether its numbers may be quoted.
 */
export function JudgeAgreement({ judge }: { judge: JudgeCard }) {
  const measured = judge.state !== "not_calibrated" && (judge.correctness !== null || judge.grounded !== null);
  return (
    <Section id="judge-agreement" title="Judge agreement" description={QUOTE_RULE}>
      {!measured ? (
        <p className="text-md text-fg-muted">{NOT_CALIBRATED}.</p>
      ) : (
        <div className="flex flex-col gap-6" data-testid="judge-agreement" data-state={judge.state}>
          <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2 xl:grid-cols-4">
            {MEASURES.map(({ key, label }) => {
              const metric = judge[key];
              if (metric === null) {
                return null;
              }
              const interval = formatInterval(metric);
              return (
                <div key={key} className="flex flex-col gap-1.5">
                  <dt className="text-sm text-fg-muted">{label}</dt>
                  <dd className="flex flex-col gap-1.5">
                    <span className="text-xl text-fg tabular-nums">
                      {formatValue(metric)}
                      {interval && <span className="text-md text-fg-muted"> ({interval})</span>}
                    </span>
                    <QuoteBadge metric={metric} tuning={judge.state === "tuning"} />
                  </dd>
                </div>
              );
            })}
            <div className="flex flex-col gap-1.5">
              <dt className="text-sm text-fg-muted">Compared</dt>
              <dd className="text-xl text-fg tabular-nums">{judge.n === null ? "–" : formatN(judge.n)}</dd>
            </div>
            <div className="flex flex-col gap-1.5">
              <dt className="text-sm text-fg-muted">State</dt>
              <dd className="text-xl text-fg">{STATE_LABELS[judge.state]}</dd>
            </div>
          </dl>
          <div className="flex flex-wrap gap-x-10 gap-y-6">
            {judge.confusion_correctness && <ConfusionTable caption="Correctness" matrix={judge.confusion_correctness} levels={CORRECTNESS_LEVELS} />}
            {judge.confusion_grounded && <ConfusionTable caption="Groundedness" matrix={judge.confusion_grounded} levels={GROUNDED_LEVELS} />}
          </div>
          <dl className="grid gap-x-8 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
            {judge.model && (
              <>
                <dt className="text-fg-muted">Judge model</dt>
                <dd className="font-mono text-fg [overflow-wrap:anywhere]">{judge.model}</dd>
              </>
            )}
            {judge.prompt_sha256 && (
              <>
                <dt className="text-fg-muted">Rubric (SHA-256)</dt>
                <dd className="font-mono text-fg [overflow-wrap:anywhere]" data-testid="rubric-hash">
                  {judge.prompt_sha256}
                </dd>
              </>
            )}
          </dl>
        </div>
      )}
    </Section>
  );
}
