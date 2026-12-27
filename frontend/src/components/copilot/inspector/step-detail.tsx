import { ChevronRight, CircleCheck, CircleX, Cpu, ShieldAlert, ShieldCheck, Wrench } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { CopilotStep } from "@/lib/api/types";
import type { components } from "@/lib/api/schema";
import { flagsInStep, type GuardFlag } from "@/lib/copilot/guard";
import {
  CHECK_LABELS,
  cassetteText,
  formatDuration,
  prettyJson,
  promptText,
  stepCounts,
  stepTitle,
  type ToolCall,
} from "@/lib/copilot/inspector";

import { StepGuardSummary, StepGuards } from "./guard-badges";

type Schemas = components["schemas"];
type CallInfo = Schemas["CallInfo"];
type ToolInfo = Schemas["ToolInfo"];
type Verdict = Schemas["Verdict"];

const COUNT = new Intl.NumberFormat("en-IN");

/**
 * Every step of the run, folded to one line each: what it was, how long it
 * took and what it did. Opening one shows its model calls (prompt and
 * version, model, tokens, latency, whether a recording answered), its tools'
 * inputs and outputs, and the checks' verdicts. A step that screened the
 * message or wrote the answer carries the badges of what its safety checks
 * did, from the run's `guard.flagged` events.
 */
export function StepList({
  steps,
  toolCalls,
  flags = [],
}: {
  steps: readonly CopilotStep[];
  toolCalls: ReadonlyMap<string, ToolCall>;
  flags?: readonly GuardFlag[];
}) {
  if (steps.length === 0) {
    return <p className="text-md text-fg-muted">No step has finished yet.</p>;
  }
  return (
    <ol className="flex flex-col gap-2" data-testid="steps">
      {steps.map((step) => {
        const stepFlags = flagsInStep(step, flags);
        return (
          <li key={`${step.node}:${step.task_id ?? ""}:${step.started_seq}`}>
            <details className="group rounded-tile border border-grout bg-surface-1 open:bg-surface-2" data-testid="step" data-node={step.node}>
              <summary className="flex min-h-11 cursor-pointer list-none items-center gap-3 rounded-tile px-3 py-2 [&::-webkit-details-marker]:hidden">
                <ChevronRight aria-hidden className="size-4 shrink-0 text-fg-muted transition-transform duration-ui group-open:rotate-90 motion-reduce:transition-none" />
                <span className="min-w-0 flex-1 truncate text-md text-fg">{stepTitle(step)}</span>
                <StepGuardSummary flags={stepFlags} />
                <span className="hidden text-sm text-fg-muted sm:inline">{stepCounts(step)}</span>
                <span className="w-16 shrink-0 text-right text-sm text-fg-muted tabular-nums">{step.ms == null ? "unfinished" : formatDuration(step.ms)}</span>
              </summary>
              <StepDetail step={step} toolCalls={toolCalls} flags={stepFlags} />
            </details>
          </li>
        );
      })}
    </ol>
  );
}

/** What one step did, in full; `flags` are the safety checks' events raised while it ran. */
export function StepDetail({ step, toolCalls, flags = [] }: { step: CopilotStep; toolCalls: ReadonlyMap<string, ToolCall>; flags?: readonly GuardFlag[] }) {
  const calls = step.calls ?? [];
  const tools = step.tools ?? [];
  const verdicts = step.verdicts ?? [];
  return (
    <div className="flex flex-col gap-5 border-t border-grout px-3 pt-3 pb-4" data-testid="step-detail">
      {calls.length + tools.length + verdicts.length + flags.length === 0 && (
        <p className="text-md text-fg-muted">This step called no model and no tool, and ran no check: it is plain code.</p>
      )}
      {calls.map((call, index) => (
        <ModelCall key={index} call={call} />
      ))}
      {tools.map((tool) => (
        <ToolUse key={tool.call_id} tool={tool} input={toolCalls.get(tool.call_id)?.args ?? null} />
      ))}
      {verdicts.length > 0 && <Verdicts verdicts={verdicts} />}
      <StepGuards flags={flags} />
    </div>
  );
}

function Fact({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-xs text-fg-muted">{term}</dt>
      <dd className="text-md break-words text-fg">{children}</dd>
    </div>
  );
}

function ModelCall({ call }: { call: CallInfo }) {
  const prompt = promptText(call.prompt_id, call.prompt_version);
  return (
    <section className="flex flex-col gap-2" data-testid="model-call" data-prompt={call.prompt_id ?? undefined}>
      <h4 className="flex items-center gap-2 text-sm font-medium text-fg">
        <Cpu aria-hidden className="size-4 text-lapis" />
        Model call: {call.purpose}
      </h4>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3 lg:grid-cols-6">
        <Fact term="Prompt">{prompt ? <code className="font-mono text-sm">{prompt}</code> : "None of its own"}</Fact>
        <Fact term="Model">
          <code className="font-mono text-sm">{call.model}</code>
        </Fact>
        <Fact term="Tokens in">{COUNT.format(call.tokens_in)}</Fact>
        <Fact term="Tokens out">{COUNT.format(call.tokens_out)}</Fact>
        <Fact term="Latency">{formatDuration(call.ms)}</Fact>
        <Fact term="Answered">{cassetteText(call.cassette)}</Fact>
      </dl>
    </section>
  );
}

function ToolUse({ tool, input }: { tool: ToolInfo; input: Record<string, unknown> | null }) {
  const output = tool.error ? { ok: tool.ok, summary: tool.summary, error: tool.error } : { ok: tool.ok, summary: tool.summary };
  return (
    <section className="flex flex-col gap-2" data-testid="tool-use" data-tool={tool.tool}>
      <h4 className="flex flex-wrap items-center gap-2 text-sm font-medium text-fg">
        <Wrench aria-hidden className="size-4 text-fg-muted" />
        Tool: <code className="font-mono">{tool.tool}</code>
        <Badge tone={tool.ok ? "success" : "danger"}>
          {tool.ok ? <CircleCheck aria-hidden /> : <CircleX aria-hidden />}
          {tool.ok ? "Returned" : "Failed"}
        </Badge>
        <span className="font-normal text-fg-muted tabular-nums">{formatDuration(tool.ms)}</span>
      </h4>
      <div className="grid gap-3 md:grid-cols-2">
        <JsonBlock label="Input" value={input ?? "Not in the events read so far"} />
        <JsonBlock label="Output" value={output} />
      </div>
    </section>
  );
}

function JsonBlock({ label, value }: { label: string; value: unknown }) {
  return (
    <figure className="flex min-w-0 flex-col gap-1">
      <figcaption className="text-xs text-fg-muted">{label}</figcaption>
      <pre className="max-h-64 overflow-auto rounded-[8px] border border-grout bg-surface-1 p-3 font-mono text-xs leading-relaxed text-fg">
        {typeof value === "string" ? value : prettyJson(value)}
      </pre>
    </figure>
  );
}

function Verdicts({ verdicts }: { verdicts: readonly Verdict[] }) {
  return (
    <section className="flex flex-col gap-2" data-testid="verdicts">
      <h4 className="text-sm font-medium text-fg">Checks</h4>
      <ul className="flex flex-col gap-1.5">
        {verdicts.map((verdict, index) => (
          <li key={index} className="flex flex-wrap items-center gap-2 text-md text-fg">
            <Badge tone={verdict.ok ? "success" : "warning"}>
              {verdict.ok ? <ShieldCheck aria-hidden /> : <ShieldAlert aria-hidden />}
              {verdict.ok ? "Passed" : "Flagged"}
            </Badge>
            <span className="font-medium">{CHECK_LABELS[verdict.check]}</span>
            {verdict.sentence != null && <span className="text-fg-muted">(sentence {verdict.sentence})</span>}
            <span className="text-fg-muted">{verdict.detail}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
