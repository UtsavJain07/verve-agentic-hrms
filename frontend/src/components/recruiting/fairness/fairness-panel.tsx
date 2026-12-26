"use client";

import { useEffect, useId, useState, type FormEvent } from "react";
import { useParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Scale } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { FailureAlert } from "@/components/performance/failure-alert";
import { screeningsOptions } from "@/components/recruiting/screening/screening-requests";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { queryKeys } from "@/lib/api/query-keys";
import { problemStatus } from "@/lib/api/request";
import { formatCompanyTime } from "@/lib/people/timeline";
import { describeFailure } from "@/lib/problem-messages";
import {
  AUDIT_STATUS_TEXT,
  SAMPLE_DEFAULT,
  SAMPLE_MAX,
  SAMPLE_MIN,
  isAuditOpen,
  type FairnessAudit,
  type FairnessAuditSummary,
} from "@/lib/recruiting/fairness";

import { FairnessReport } from "./fairness-report";
import { FairnessSkeleton } from "./fairness-skeleton";
import { auditOptions, auditsOptions, startAudit } from "./fairness-requests";

/** The fairness page's content, for the job in the address. */
export function FairnessPanel() {
  const { id } = useParams<{ id: string }>();
  const audits = useQuery(auditsOptions(id));
  const screenings = useQuery(screeningsOptions(id));

  if (audits.isPending || screenings.isPending) {
    return <FairnessSkeleton />;
  }
  if (audits.isError) {
    return <InlineProblem error={audits.error} onRetry={() => void audits.refetch()} />;
  }
  if (screenings.isError) {
    return <InlineProblem error={screenings.error} onRetry={() => void screenings.refetch()} />;
  }
  // The worst pairs name applicants as the ranking does now: by name, or by label in a blind job.
  const candidates = new Map(screenings.data.items.map((item) => [item.application_id, item.candidate]));
  return <FairnessFor jobId={id} audits={audits.data} candidates={candidates} />;
}

interface FairnessForProps {
  jobId: string;
  audits: readonly FairnessAuditSummary[];
  candidates: ReadonlyMap<string, string>;
}

/** Running an audit, following it while it runs, and the latest report. */
function FairnessFor({ jobId, audits, candidates }: FairnessForProps) {
  const queryClient = useQueryClient();
  const latest = audits[0] ?? null;
  const audit = useQuery({ ...auditOptions(latest?.id ?? ""), enabled: latest !== null });
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<{ title: string; detail: string } | null>(null);
  const current = audit.data ?? null;
  const running = isAuditOpen(current) || isAuditOpen(latest);

  // Once the followed audit has finished, the list is read again so it shows the finished one.
  const finished = current !== null && latest !== null && current.id === latest.id && !isAuditOpen(current) && isAuditOpen(latest);
  useEffect(() => {
    if (finished) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.recruitingAi.audits(jobId) });
    }
  }, [finished, jobId, queryClient]);

  async function run(sampleSize: number) {
    setProblem(null);
    setStarting(true);
    try {
      const started = await startAudit(jobId, sampleSize);
      queryClient.setQueryData(auditOptions(started.id).queryKey, started);
      queryClient.setQueryData(auditsOptions(jobId).queryKey, (list) => [started, ...(list ?? []).filter((item) => item.id !== started.id)]);
    } catch (error) {
      setProblem(describeFailure(error));
      if (problemStatus(error) === 409) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.recruitingAi.audits(jobId) });
      }
    } finally {
      setStarting(false);
    }
  }

  return (
    <div className="flex flex-col gap-8" data-testid="fairness-panel">
      <section aria-labelledby="run-heading" className="glaze flex flex-col gap-4 rounded-card p-5 sm:p-6">
        <h2 id="run-heading" className="text-xl text-fg">
          Run an audit
        </h2>
        <p className="max-w-prose text-md text-fg-muted">
          A sample of the job&apos;s screened resumes is screened again with one thing swapped at a time (a first name across conventional gender, a name across
          regions, a college across tiers, a city across tiers) and once unchanged, to see how far totals move.
        </p>
        <AuditForm running={running} starting={starting} onRun={(size) => void run(size)} />
        {current && isAuditOpen(current) && <AuditProgress audit={current} />}
        {problem && <FailureAlert title={problem.title} detail={problem.detail} />}
      </section>

      <LatestReport latest={latest} audit={audit.data ?? null} pending={audit.isPending && latest !== null} error={audit.error} onRetry={() => void audit.refetch()} candidates={candidates} />

      {audits.length > 1 && <EarlierAudits audits={audits.slice(1)} />}
    </div>
  );
}

/** How many resumes to audit, 3 to 10, and the button that starts it. */
function AuditForm({ running, starting, onRun }: { running: boolean; starting: boolean; onRun: (sampleSize: number) => void }) {
  const inputId = useId();
  const [size, setSize] = useState(String(SAMPLE_DEFAULT));
  const value = Number(size);
  const valid = Number.isInteger(value) && value >= SAMPLE_MIN && value <= SAMPLE_MAX;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (valid) {
      onRun(value);
    }
  }

  return (
    <form className="flex flex-wrap items-end gap-3" onSubmit={submit} aria-label="Run a fairness audit">
      <div className="flex flex-col gap-1.5">
        <label htmlFor={inputId} className="text-sm text-fg-muted">
          Resumes to audit
        </label>
        <input
          id={inputId}
          type="number"
          inputMode="numeric"
          min={SAMPLE_MIN}
          max={SAMPLE_MAX}
          step={1}
          value={size}
          onChange={(event) => setSize(event.target.value)}
          aria-invalid={valid ? undefined : true}
          aria-describedby={`${inputId}-hint`}
          className="h-10 w-24 rounded-tile border border-grout-strong bg-surface-1 px-3 text-md text-fg tabular-nums aria-invalid:border-vermilion"
          data-testid="sample-size"
        />
      </div>
      <Button type="submit" disabled={!valid || running || starting} data-testid="run-audit">
        {starting || running ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Scale aria-hidden />}
        {running ? "Audit running…" : "Run audit"}
      </Button>
      <p id={`${inputId}-hint`} className="w-full text-xs text-fg-muted">
        From {SAMPLE_MIN} to {SAMPLE_MAX} of the job&apos;s screened resumes; each is screened six times.
      </p>
    </form>
  );
}

function AuditProgress({ audit }: { audit: FairnessAudit }) {
  return (
    <p role="status" className="flex items-center gap-2 text-md text-fg-muted" data-testid="audit-status" data-status={audit.status}>
      <LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none" />
      {AUDIT_STATUS_TEXT[audit.status]} ({audit.sample_size} resumes)
    </p>
  );
}

interface LatestReportProps {
  latest: FairnessAuditSummary | null;
  audit: FairnessAudit | null;
  pending: boolean;
  error: unknown;
  onRetry: () => void;
  candidates: ReadonlyMap<string, string>;
}

/** The latest audit's report once it is done; what happened to it otherwise. */
function LatestReport({ latest, audit, pending, error, onRetry, candidates }: LatestReportProps) {
  if (latest === null) {
    return (
      <p className="rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted" data-testid="no-audit">
        No audit yet. Screen the job&apos;s applicants first; an audit needs at least {SAMPLE_MIN} screened resumes.
      </p>
    );
  }
  if (pending) {
    return <Skeleton className="h-96" />;
  }
  if (error) {
    return <InlineProblem error={error} onRetry={onRetry} />;
  }
  if (audit === null || isAuditOpen(audit)) {
    return null;
  }
  if (audit.status === "failed" || audit.summary === null) {
    return (
      <p className="rounded-tile border border-grout px-4 py-3 text-md text-fg" data-testid="audit-failed">
        The latest audit could not finish{audit.error_code ? ` (${audit.error_code})` : ""}. Run it again.
      </p>
    );
  }
  return <FairnessReport audit={{ ...audit, summary: audit.summary }} candidates={candidates} />;
}

/** The audits before the latest, newest first. */
function EarlierAudits({ audits }: { audits: readonly FairnessAuditSummary[] }) {
  return (
    <details className="rounded-tile border border-grout px-4 py-3">
      <summary className="cursor-pointer text-md text-fg-muted hover:text-fg">Earlier audits ({audits.length})</summary>
      <ul className="mt-3 flex flex-col gap-2 text-md text-fg">
        {audits.map((audit) => (
          <li key={audit.id}>
            {formatCompanyTime(audit.created_at)}: {audit.sample_size} resumes, {AUDIT_STATUS_TEXT[audit.status].toLowerCase()}
            {audit.passed === null ? "" : audit.passed ? ", every swap within the threshold" : ", a swap above the threshold"}
          </li>
        ))}
      </ul>
    </details>
  );
}
