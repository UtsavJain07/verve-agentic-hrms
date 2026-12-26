import Link from "next/link";
import { ArrowLeft, Download, EyeOff, TriangleAlert } from "lucide-react";

import { jobTabHref } from "@/components/recruiting/job-tabs/job-tabs";
import { formatCompanyTime } from "@/lib/people/timeline";
import { shownBlind } from "@/lib/recruiting/blind";
import { resumeFileUrl } from "@/lib/recruiting/queries";
import {
  FLAG_DESCRIPTIONS,
  isTestModel,
  orderedFlags,
  parseTotal,
  quarantinedSpansOf,
  quoteSpansOf,
  scorecardText,
  yearsText,
  type Screening,
} from "@/lib/recruiting/screening";

import { CopyButton } from "./copy-button";
import { CriterionEvidence } from "./criterion-evidence";
import { FlagBadges, TestModelChip } from "./flag-badges";
import { ResumeText } from "./resume-text";
import styles from "./scorecard.module.css";
import { ScoreTiles } from "./score-tiles";

/**
 * One applicant's AI scorecard, rendered on the server: the total and flags;
 * on the left the criteria with their evidence, each quote a link; on the
 * right the resume exactly as screened, each quote highlighted where its link
 * lands. In a blind job the resume is the redacted one and there is no file.
 * How it was screened (the guard, the model and prompt) sits in a panel below.
 */
export function ScorecardView({ screening }: { screening: Screening }) {
  const total = parseTotal(screening.total);
  const blind = shownBlind(screening);
  const years = yearsText(screening.total_years);

  return (
    <article aria-labelledby="scorecard-heading" className="flex flex-col gap-8" data-testid="scorecard">
      <header className="flex flex-col gap-3">
        <Link href={jobTabHref(screening.requisition_id, "screening")} className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          Back to the ranking
        </Link>
        <p className="eyebrow enter-rise">AI scorecard</p>
        <h1 id="scorecard-heading" className="text-3xl text-fg" data-testid="scorecard-candidate">
          {screening.candidate}
        </h1>
      </header>

      <section aria-label="Summary" className="glaze flex flex-col gap-4 rounded-card p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            {total === null ? <span className="text-md text-fg-muted">Not screened</span> : <ScoreTiles value={total} kind="total" />}
            <FlagBadges flags={screening.flags} />
            {isTestModel(screening.provenance.source) && <TestModelChip />}
          </div>
          <CopyButton text={scorecardText(screening)} label={`Copy the scorecard of ${screening.candidate}`} />
        </div>
        <p className="text-sm text-fg-muted">
          Screened {formatCompanyTime(screening.screened_at)} against revision {screening.rubric_revision} of the rubric
          {years ? `. Total experience, worked out from the resume's dates: ${years}` : ""}
          {screening.years_note ? ` (${screening.years_note})` : ""}.
        </p>
        {orderedFlags(screening.flags).length > 0 && (
          <ul className="flex flex-col gap-1 text-sm text-fg-muted">
            {orderedFlags(screening.flags).map((flag) => (
              <li key={flag}>{FLAG_DESCRIPTIONS[flag]}</li>
            ))}
          </ul>
        )}
        {screening.status === "failed" && (
          <p className="flex items-start gap-2 text-md text-fg">
            <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
            This screening could not finish{screening.error_code ? ` (${screening.error_code})` : ""}. Screen the applicant again from the ranking.
          </p>
        )}
      </section>

      <div className="grid gap-8 lg:grid-cols-2 lg:items-start">
        <section aria-labelledby="criteria-heading" className="flex flex-col gap-4">
          <h2 id="criteria-heading" className="text-xl text-fg">
            Criteria
          </h2>
          {screening.criteria.map((criterion) => (
            <CriterionEvidence key={criterion.criterion_id} criterion={criterion} />
          ))}
        </section>

        <section aria-labelledby="resume-heading" className="flex flex-col gap-3 lg:sticky lg:top-20">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 id="resume-heading" className="text-xl text-fg">
              {blind ? "Resume, redacted" : "Resume"}
            </h2>
            {!blind && (
              <a
                href={resumeFileUrl(screening.application_id)}
                download
                className="inline-flex items-center gap-1.5 text-md text-terracotta underline-offset-4 hover:underline"
                data-testid="resume-file"
              >
                <Download aria-hidden className="size-4" />
                Download the file
              </a>
            )}
          </div>
          {blind && (
            <p className="flex items-start gap-2 text-sm text-fg-muted">
              <EyeOff aria-hidden className="mt-0.5 size-4 shrink-0" />
              Blind mode is on: names, contact details, colleges and gendered words are hidden, and so is the file.
            </p>
          )}
          {!screening.screened_text_matches && (
            <p className="flex items-start gap-2 text-sm text-fg">
              <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
              This text no longer matches what was screened, so the highlights may be off.
            </p>
          )}
          <div
            role="region"
            aria-label="Screened resume text"
            tabIndex={0}
            className={`${styles.resume} rounded-tile border border-grout bg-surface-1 p-4 lg:max-h-[calc(100dvh-9rem)] lg:overflow-y-auto`}
          >
            <ResumeText text={screening.screened_text} quotes={quoteSpansOf(screening)} quarantined={quarantinedSpansOf(screening)} />
          </div>
        </section>
      </div>

      <ScreeningDetails screening={screening} />
    </article>
  );
}

/** How the screening was made: the check for text aimed at an AI, and the model and prompt behind the scores. */
function ScreeningDetails({ screening }: { screening: Screening }) {
  const { guard, provenance } = screening;
  const rows: [string, string][] = [
    ["Model", provenance.model ?? "No model answered"],
    ["Prompt", `${provenance.prompt_id}, version ${provenance.prompt_version}`],
    ["Rubric", `Revision ${screening.rubric_revision}`],
    ["Answered by", provenance.source === "fake" ? "The test model" : provenance.source === "live" ? "A live model" : "Not recorded"],
    ...(provenance.request_sha256 ? [["Request digest", provenance.request_sha256] as [string, string]] : []),
  ];
  const guardRows: [string, string][] = guard
    ? [
        ["Flagged", guard.flagged ? "Yes" : "No"],
        ["Judged by", guard.source === "model" ? "The guard model and the heuristics" : "The heuristics (no guard model)"],
        ["Highest window score", guard.max_score === null ? "No window scored" : `${guard.max_score} (flags at ${guard.threshold})`],
        ["Windows scored", `${guard.windows_scored} of ${guard.windows}`],
        ["Reasons", guard.reasons.length > 0 ? guard.reasons.join(", ") : "None"],
      ]
    : [["Flagged", "Not checked"]];
  return (
    <details className="rounded-tile border border-grout px-4 py-3" data-testid="screening-details">
      <summary className="cursor-pointer text-md text-fg-muted hover:text-fg">How this was screened</summary>
      <div className="mt-4 grid gap-6 md:grid-cols-2">
        <DetailList title="Text aimed at an AI" rows={guardRows} />
        <DetailList title="Model and prompt" rows={rows} />
      </div>
    </details>
  );
}

function DetailList({ title, rows }: { title: string; rows: readonly [string, string][] }) {
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-base font-medium text-fg">{title}</h3>
      <dl className="flex flex-col gap-2">
        {rows.map(([term, value]) => (
          <div key={term} className="flex flex-col gap-0.5">
            <dt className="text-sm text-fg-muted">{term}</dt>
            <dd className="text-md break-all text-fg">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
