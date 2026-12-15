"use client";

import { useId, useRef, useState } from "react";
import Link from "next/link";
import { useMutation } from "@tanstack/react-query";
import { ArrowRight, Check, CircleAlert, LoaderCircle, PencilLine, ShieldAlert, ShieldCheck, ShieldX, TriangleAlert, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { AgentMark } from "@/components/verve/agent-mark";
import { Stamp } from "@/components/verve/stamp";
import { decideActions, type ActionDecision, type DecisionKind } from "@/lib/copilot/actions";
import { PREVIEW_CHANGED_NOTICE, decisionBatch, decisionFailure, stampFor, type Choice, type DecisionFailure } from "@/lib/copilot/approval";
import { argsProblems } from "@/lib/copilot/edit-form";
import type { ActionCard, PreviewRow, Risk } from "@/lib/copilot/events";
import { ACTION_STATUS_TEXT, RISK_LOOK, momentText, flagText } from "@/lib/copilot/format";
import { describeProblem } from "@/lib/problem-messages";

import { ActionEditForm } from "./action-edit-form";

const RISK_ICONS = { low: ShieldCheck, medium: ShieldAlert, high: ShieldX } as const;

/** "Low risk" in jade, "Medium risk" in amber, "High risk" in vermilion: the words carry it, the colour repeats it. */
export function RiskChip({ risk }: { risk: Risk }) {
  const look = RISK_LOOK[risk];
  const Icon = RISK_ICONS[risk];
  return (
    <Badge tone={look.tone} data-testid="risk-chip" data-risk={risk}>
      <Icon aria-hidden />
      {look.text}
    </Badge>
  );
}

/** What the change does, row by row: "Balance: 6 days → 4 days". */
function PreviewRows({ rows }: { rows: readonly PreviewRow[] }) {
  if (rows.length === 0) {
    return null;
  }
  return (
    <dl className="grid gap-x-4 gap-y-1.5 text-md sm:grid-cols-[minmax(8rem,auto)_minmax(0,1fr)]">
      {rows.map((row) => (
        <div key={row.label} className="contents">
          <dt className="text-fg-muted">{row.label}</dt>
          <dd className="flex flex-wrap items-center gap-x-1.5 text-fg">
            {row.before !== null && row.before !== undefined && row.before !== row.after ? (
              <>
                <span className="sr-only">from </span>
                <span className="text-fg-muted line-through decoration-grout-strong">{row.before}</span>
                <ArrowRight aria-hidden className="size-3.5 text-fg-muted" />
                <span className="sr-only"> to </span>
                <span className="font-medium">{row.after}</span>
              </>
            ) : (
              <span className="font-medium">{row.after}</span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Where the change stands, in words: waiting, done (with the record it made and whose approval it waits for), or why it did not happen. */
function StatusLine({ card }: { card: ActionCard }) {
  const result = card.result;
  if (card.status === "executed") {
    return (
      <>
        {ACTION_STATUS_TEXT.executed}
        {result?.code && <span className="font-mono">: {result.code}</span>}
        {result?.approver && `, waiting for ${result.approver}’s approval`}
        {result?.link && (
          <>
            {" · "}
            <Link href={result.link} className="font-medium text-terracotta underline decoration-terracotta/40 underline-offset-4 hover:decoration-terracotta">
              Open
            </Link>
          </>
        )}
      </>
    );
  }
  if (card.status === "failed") {
    const slug = card.error ?? result?.error ?? null;
    const reason = result?.detail ?? (slug ? `${describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 0 }).title}.` : null);
    return <>{reason ? `${ACTION_STATUS_TEXT.failed}: ${reason}` : `${ACTION_STATUS_TEXT.failed}.`}</>;
  }
  return <>{ACTION_STATUS_TEXT[card.status]}</>;
}

interface SectionProps {
  card: ActionCard;
  /** More than one change: decisions are picked, then sent together. */
  batch: boolean;
  /** The asker may decide now. */
  decidable: boolean;
  /** The decision picked for it, in a batch. */
  choice: Choice | undefined;
  /** The decision on its way to the API. */
  pending: DecisionKind | null;
  /** The stamp from a decision just accepted, until the run says so itself. */
  sentStamp: "approve" | "reject" | null;
  args: Record<string, unknown> | null;
  editing: boolean;
  argErrors: Record<string, string>;
  onChoose: (choice: Choice) => void;
  onEdit: (editing: boolean) => void;
  statusRef?: (element: HTMLParagraphElement | null) => void;
}

/** One proposed change: what it is, what it changes, its risk, where it stands, and the asker's buttons. */
function ActionSection({ card, batch, decidable, choice, pending, sentStamp, args, editing, argErrors, onChoose, onEdit, statusRef }: SectionProps) {
  const headingId = useId();
  const flags = card.preview.flags ?? [];
  const notes = card.preview.notes ?? [];
  const stamp = stampFor(card.status) ?? sentStamp;
  const open = decidable && card.status === "proposed" && stamp === null;
  const busy = pending !== null;
  const picked = (decision: DecisionKind) => (batch ? choice?.decision === decision : undefined);
  // In a batch every section has the same three buttons: each one also reads out which change it is for.
  const described = batch ? headingId : undefined;

  return (
    <article
      aria-labelledby={headingId}
      data-testid="approval-action"
      data-action-id={card.id}
      data-status={card.status}
      className="relative flex flex-col gap-3 overflow-hidden rounded-tile border border-grout bg-surface-1/70 p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <p className="eyebrow">{card.preview.title}</p>
          <h5 id={headingId} className="text-base font-medium text-fg [overflow-wrap:anywhere]">
            {card.summary}
          </h5>
        </div>
        <RiskChip risk={card.risk} />
      </div>

      <PreviewRows rows={card.preview.rows ?? []} />

      {flags.length > 0 && (
        <ul aria-label="Points to weigh" className="flex flex-col gap-1.5">
          {flags.map((flag) => (
            <li key={flag} className="flex items-start gap-2 text-sm text-fg">
              <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0 text-marigold" />
              {flagText(flag)}
            </li>
          ))}
        </ul>
      )}
      {notes.length > 0 && (
        <ul aria-label="Notes" className="flex flex-col gap-1 text-sm text-fg-muted">
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}

      <p ref={statusRef} tabIndex={-1} data-testid="approval-status" className="text-sm text-fg outline-none">
        {sentStamp && card.status === "proposed" ? (sentStamp === "approve" ? "Approved" : "Rejected: nothing was changed") : <StatusLine card={card} />}
        {batch && open && choice && ` · You picked: ${choice.decision === "edit" ? "approve as edited" : choice.decision}`}
      </p>

      {open && editing && (
        <ActionEditForm
          editable={card.editable}
          args={choice?.decision === "edit" && choice.args ? choice.args : args}
          serverErrors={argErrors}
          pending={pending === "edit"}
          onCancel={() => onEdit(false)}
          onSave={(edited) => onChoose({ decision: "edit", args: edited })}
        />
      )}
      {open && !editing && (
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" disabled={busy} aria-pressed={picked("reject")} aria-describedby={described} onClick={() => onChoose({ decision: "reject" })}>
            {pending === "reject" ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <X aria-hidden />}
            Reject
          </Button>
          {card.editable.length > 0 && (
            <Button type="button" variant="secondary" size="sm" disabled={busy} aria-pressed={picked("edit")} aria-describedby={described} onClick={() => onEdit(true)}>
              <PencilLine aria-hidden />
              Edit
            </Button>
          )}
          <Button type="button" size="sm" disabled={busy} aria-pressed={picked("approve")} aria-describedby={described} onClick={() => onChoose({ decision: "approve" })}>
            {pending === "approve" ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Check aria-hidden />}
            Approve
          </Button>
        </div>
      )}

      {stamp && <Stamp decision={stamp} />}
    </article>
  );
}

/** No objections: one object, so an edit form does not take every render for new ones. */
const NO_ERRORS: Record<string, string> = {};

interface ApprovalCardProps {
  runId: string;
  /** The run's proposed changes, each with where it stands now. */
  cards: readonly ActionCard[];
  /** The run waits for the asker's decision. */
  waiting: boolean;
  /** The arguments each change starts an edit from. */
  argsOf: (card: ActionCard) => Record<string, unknown> | null;
  /** A batch was accepted: the run resumes. */
  onDecided: () => void;
  /** The run moved on without this card: read it again. */
  onStale: () => void;
}

/** What a sent batch looks like for each change, as stamps, until the run's own events take over. */
function stampsOf(decisions: readonly ActionDecision[]): Record<string, "approve" | "reject"> {
  return Object.fromEntries(decisions.map((decision) => [decision.action_id, decision.decision === "reject" ? "reject" : "approve"]));
}

/**
 * Vera's proposal, waiting for the asker: one card per run, with a section
 * per change (what it is, before and after, points to weigh, its risk) and
 * Approve, Edit and Reject on each. One change is decided with a press; a
 * few are picked one by one and sent together, or approved all at once.
 * Nothing changes until the asker decides. An accepted decision lands a
 * stamp; a preview that changed meanwhile brings the new card back with a
 * notice, to be checked again.
 */
export function ApprovalCard({ runId, cards, waiting, argsOf, onDecided, onStale }: ApprovalCardProps) {
  const titleId = useId();
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [argErrors, setArgErrors] = useState<Record<string, Record<string, string>>>({});
  const [failure, setFailure] = useState<DecisionFailure | null>(null);
  const [sent, setSent] = useState<Record<string, "approve" | "reject">>({});
  const firstStatus = useRef<HTMLParagraphElement | null>(null);

  const proposed = cards.filter((card) => card.status === "proposed" && sent[card.id] === undefined);
  const batch = cards.length > 1;
  const open = waiting && proposed.length > 0;

  const decide = useMutation({
    mutationFn: (decisions: ActionDecision[]) => decideActions(runId, decisions),
    onSuccess: (_run, decisions) => {
      setSent((current) => ({ ...current, ...stampsOf(decisions) }));
      setChoices({});
      setEditing(null);
      setArgErrors({});
      setFailure(null);
      onDecided();
      // The buttons are gone: focus goes to what happened instead.
      requestAnimationFrame(() => firstStatus.current?.focus());
    },
    onError: (error, decisions) => {
      const found = decisionFailure(error);
      setFailure(found);
      if (found.kind === "changed") {
        setChoices({});
        setEditing(null);
      } else if (found.kind === "invalid") {
        const errors = Object.fromEntries(decisions.map((decision, index) => [decision.action_id, argsProblems(found.error.problem, index).byField]));
        setArgErrors(errors);
        // The edit the API objected to opens again, with its objections on its fields.
        const objected = decisions.find((decision) => Object.keys(errors[decision.action_id] ?? {}).length > 0);
        if (objected) {
          setEditing(objected.action_id);
        }
      } else if (found.kind === "stale") {
        onStale();
      }
    },
  });

  const pendingFor = (cardId: string): DecisionKind | null => {
    if (!decide.isPending) {
      return null;
    }
    return decide.variables.find((decision) => decision.action_id === cardId)?.decision ?? null;
  };

  function send(next: Record<string, Choice>) {
    const decisions = decisionBatch(
      cards.filter((card) => sent[card.id] === undefined),
      next,
    );
    if (decisions) {
      setFailure(null);
      decide.mutate(decisions);
    }
  }

  function choose(card: ActionCard, choice: Choice) {
    const next = { ...choices, [card.id]: choice };
    setChoices(next);
    // One change is decided with a press (an edit stays open until the API accepts it); a batch waits for "Send decisions".
    if (!batch) {
      send(next);
    } else if (choice.decision === "edit") {
      setEditing(null);
    }
  }

  function approveAll() {
    send(Object.fromEntries(proposed.map((card) => [card.id, { decision: "approve" } satisfies Choice])));
  }

  const everyChosen = proposed.length > 0 && proposed.every((card) => choices[card.id] !== undefined);
  const expiresAt = proposed[0]?.expires_at;

  return (
    <section
      aria-labelledby={titleId}
      data-testid="approval-card"
      data-open={open ? "true" : undefined}
      className="glaze flex flex-col gap-4 rounded-card border border-lapis/30 p-4 sm:p-5"
    >
      <header className="flex flex-col gap-1">
        <p className="eyebrow flex items-center gap-2 text-lapis">
          <AgentMark className="size-2.5" />
          Proposed by Vera
        </p>
        <h4 id={titleId} className="text-lg text-fg">
          {open ? "Your approval is needed" : "Your decision"}
        </h4>
        {open && (
          <p className="text-sm text-fg-muted">
            Nothing changes until you approve.{expiresAt && ` Decide by ${momentText(expiresAt)}; after that it expires.`}
          </p>
        )}
      </header>

      {failure?.kind === "changed" && (
        <p role="alert" data-testid="preview-changed" className="flex items-start gap-2 rounded-tile border border-marigold/45 bg-marigold/10 px-3 py-2 text-md text-fg">
          <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
          {PREVIEW_CHANGED_NOTICE}
        </p>
      )}

      <ol className="flex flex-col gap-3">
        {cards.map((card, index) => (
          <li key={card.id}>
            <ActionSection
              card={card}
              batch={batch}
              decidable={open}
              choice={choices[card.id]}
              pending={pendingFor(card.id)}
              sentStamp={sent[card.id] ?? null}
              args={argsOf(card)}
              editing={editing === card.id}
              argErrors={argErrors[card.id] ?? NO_ERRORS}
              onChoose={(choice) => choose(card, choice)}
              onEdit={(on) => setEditing(on ? card.id : null)}
              statusRef={
                index === 0
                  ? (element) => {
                      firstStatus.current = element;
                    }
                  : undefined
              }
            />
          </li>
        ))}
      </ol>

      {(failure?.kind === "failed" || failure?.kind === "stale" || failure?.kind === "invalid") && (
        <p role="alert" className="flex items-start gap-2 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2 text-md text-fg">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
          <span>
            {failure.kind === "invalid" ? (
              <>
                <span className="font-medium">{describeProblem(failure.error.problem).title}.</span> Check the marked fields and save again.
              </>
            ) : (
              <>
                <span className="font-medium">{failure.title}.</span> {failure.detail}
              </>
            )}
          </span>
        </p>
      )}

      {batch && open && (
        <div className="flex flex-wrap justify-end gap-2 border-t border-grout pt-4">
          <Button type="button" variant="secondary" disabled={decide.isPending} onClick={approveAll}>
            <Check aria-hidden />
            Approve all
          </Button>
          <Button type="button" disabled={decide.isPending || !everyChosen} onClick={() => send(choices)}>
            {decide.isPending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
            Send decisions
          </Button>
        </div>
      )}
    </section>
  );
}
