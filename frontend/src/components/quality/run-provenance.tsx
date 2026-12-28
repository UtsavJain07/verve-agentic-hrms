import type { ReactNode } from "react";

import type { ProvenanceView } from "@/lib/api/types";
import { formatCount, formatRunDate } from "@/lib/quality/format";
import { REGISTRY_LABELS, sourcesText } from "@/lib/quality/suites";

import { CopyText } from "./copy-text";
import { Section } from "./section";

function Row({ term, children, testId }: { term: string; children: ReactNode; testId?: string }) {
  return (
    <div className="grid gap-x-6 gap-y-0.5 border-b border-grout py-2.5 last:border-b-0 sm:grid-cols-[12rem_1fr]">
      <dt className="text-sm text-fg-muted">{term}</dt>
      <dd className="font-mono text-sm text-fg [overflow-wrap:anywhere]" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

/** The models the run called: tier, model, whether the tier was pinned to it, calls and tokens. */
function ModelList({ models }: { models: ProvenanceView["models"] }) {
  if (models.length === 0) {
    return <>none</>;
  }
  return (
    <ul className="flex flex-col gap-1">
      {models.map((model) => (
        <li key={`${model.tier}-${model.model}`} data-model={model.model}>
          {model.tier}: {model.model}
          {model.pinned ? " (pinned)" : ""}
          <span className="text-fg-muted">
            {" "}
            · {formatCount(model.calls)} calls · {formatCount(model.input_tokens)} in / {formatCount(model.output_tokens)} out
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Where the run's numbers come from: the code tree and commit it measured,
 * the dataset split's digest and its status in the registry, the models
 * with their pins, the judge's prompt digest, and who answered. In the
 * monospaced face, so digests can be compared by eye.
 */
export function RunProvenance({ provenance }: { provenance: ProvenanceView }) {
  return (
    <Section id="run-provenance" title="Provenance" description="What the run measured and with what, so anyone can check the numbers against the repository.">
      <dl className="rounded-tile border border-grout bg-surface-1 px-4" data-testid="run-provenance">
        <Row term="Code tree" testId="provenance-tree">
          {provenance.code_tree}
        </Row>
        <Row term="Commit" testId="provenance-commit">
          {provenance.code_commit ?? "uncommitted tree"}
        </Row>
        <Row term="Split (SHA-256)" testId="provenance-split">
          {provenance.split_sha256}
          <span className="text-fg-muted"> · {REGISTRY_LABELS[provenance.registry_status]} in the registry</span>
        </Row>
        <Row term="Models">
          <ModelList models={provenance.models} />
        </Row>
        <Row term="Judge prompt (SHA-256)">
          {provenance.judge === null ? (
            "no judge"
          ) : (
            <>
              {provenance.judge.prompt_sha256}
              <span className="text-fg-muted">
                {" "}
                · {provenance.judge.model}
                {provenance.judge.calibration_run_id ? ` · calibrated by ${provenance.judge.calibration_run_id}` : " · not yet calibrated"}
              </span>
            </>
          )}
        </Row>
        <Row term="Answered by">{sourcesText(provenance.sources)}</Row>
        <Row term="Frozen clock">{formatRunDate(provenance.anchor_date)}</Row>
      </dl>
    </Section>
  );
}

/** "Verify this report": the command that re-derives the run's numbers from git, with Copy. */
export function VerifyReport({ command }: { command: string }) {
  return (
    <Section
      id="verify-report"
      title="Verify this report"
      description="From a checkout of the repository, this command recomputes the report's hashes, models and every number from its results, reading git only."
    >
      <div className="flex flex-wrap items-center gap-3">
        <pre className="min-w-0 flex-1 overflow-x-auto rounded-tile border border-grout-strong bg-surface-2 px-3 py-2.5 font-mono text-sm text-fg" tabIndex={0}>
          <code data-testid="verify-command">{command}</code>
        </pre>
        <CopyText value={command} what="the verify command" testId="copy-verify-command" />
      </div>
    </Section>
  );
}
