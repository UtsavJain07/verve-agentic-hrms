"use client";

import { useState } from "react";
import { CheckCheck, Clock3 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { AgentMark } from "@/components/verve/agent-mark";
import type { Approval } from "@/lib/api/types";
import { deadlineText, requestName, requesterName, subjectOf } from "@/lib/approvals/format";
import { agentActionOf, decidesInBulk } from "@/lib/approvals/subjects";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { cn } from "@/lib/utils";

interface QueueListProps {
  items: Approval[];
  currentId: string | null;
  onShow: (id: string) => void;
  selected: ReadonlySet<string>;
  onSelectedChange: (selected: ReadonlySet<string>) => void;
  onApproveSelected: () => void;
  approving: boolean;
  /** While a card is being decided, nothing else changes. */
  busy: boolean;
}

function requests(count: number): string {
  return `${count} ${count === 1 ? "request" : "requests"}`;
}

/**
 * Every request waiting, oldest first: show one on top of the stack, or tick
 * several and approve them together. Payroll runs are left out of ticking:
 * each is finalized on its own, with its month typed.
 */
export function QueueList({ items, currentId, onShow, selected, onSelectedChange, onApproveSelected, approving, busy }: QueueListProps) {
  const now = useMinuteClock();
  const [confirming, setConfirming] = useState(false);
  const selectable = items.filter(decidesInBulk);
  const chosen = selectable.filter((item) => selected.has(item.id));
  const allChosen = selectable.length > 0 && chosen.length === selectable.length;

  function toggle(id: string) {
    const next = new Set(selected);
    if (!next.delete(id)) {
      next.add(id);
    }
    onSelectedChange(next);
  }

  return (
    <section aria-labelledby="queue-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="queue-heading" className="text-lg text-fg">
          In your inbox
        </h2>
        <label className="flex items-center gap-2 text-sm text-fg-muted">
          <input
            type="checkbox"
            className="size-6 accent-terracotta"
            checked={allChosen}
            // "Some but not all" can only be set from script.
            ref={(box) => {
              if (box) {
                box.indeterminate = chosen.length > 0 && !allChosen;
              }
            }}
            onChange={() => onSelectedChange(allChosen ? new Set() : new Set(selectable.map((item) => item.id)))}
            disabled={busy || selectable.length === 0}
          />
          Select all
        </label>
      </div>

      <ul className="flex flex-col gap-2">
        {items.map((item) => {
          const due = deadlineText(item, now);
          const current = item.id === currentId;
          return (
            <li
              key={item.id}
              data-testid="inbox-item"
              data-approval-id={item.id}
              className={cn(
                "flex items-start gap-3 rounded-tile border px-3 py-2.5",
                current ? "border-terracotta/60 bg-terracotta/8" : "border-grout bg-surface-1",
              )}
            >
              {decidesInBulk(item) ? (
                <input
                  type="checkbox"
                  aria-label={`Select ${requestName(item)}`}
                  className="mt-0.5 size-6 shrink-0 accent-terracotta"
                  checked={selected.has(item.id)}
                  onChange={() => toggle(item.id)}
                  disabled={busy}
                />
              ) : (
                // Keeps the names in line with the ticked rows.
                <span aria-hidden className="size-6 shrink-0" />
              )}
              <button
                type="button"
                aria-current={current ? "true" : undefined}
                onClick={() => onShow(item.id)}
                disabled={busy}
                className="flex min-w-0 flex-1 cursor-pointer flex-col items-start gap-0.5 text-left disabled:cursor-default"
              >
                <span className="flex items-center gap-1.5 text-md font-medium text-fg">
                  {agentActionOf(item) && <AgentMark className="size-3" />}
                  {requesterName(item)}
                </span>
                <span className="text-sm text-fg-muted">{subjectOf(item)}</span>
                <span className="flex items-center gap-1.5 text-xs text-fg-muted">
                  <Clock3 aria-hidden className={cn("size-3.5", due.overdue ? "text-vermilion" : "text-fg-muted")} />
                  {due.text}
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      <Button type="button" variant="secondary" disabled={chosen.length === 0 || busy} onClick={() => setConfirming(true)}>
        <CheckCheck aria-hidden />
        {approving ? "Approving…" : chosen.length === 0 ? "Approve selected" : `Approve ${requests(chosen.length)}`}
      </Button>

      {confirming && (
        <ConfirmDialog
          title={`Approve ${requests(chosen.length)}?`}
          description="Each one is approved on its own. Any that changed in the meantime stay in your inbox for another look."
          confirmLabel={`Approve ${requests(chosen.length)}`}
          pendingLabel="Approving…"
          cancelLabel="Not yet"
          pending={approving}
          onConfirm={() => {
            onApproveSelected();
            setConfirming(false);
          }}
          onCancel={() => setConfirming(false)}
        />
      )}
    </section>
  );
}
