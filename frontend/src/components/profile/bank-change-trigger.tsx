"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { Clock3, Landmark, Undo2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { BankChangeInput } from "@/lib/payroll/bank-change";
import type { BankChangeView } from "@/lib/payroll/views";

/* The profile's first load stays small: the drawer and the confirmation load when first wanted. */
const loadDrawer = () => import("./bank-change-drawer");
const loadWithdraw = () => import("./bank-change-withdraw");
const BankChangeDrawer = dynamic(loadDrawer, { ssr: false });
const WithdrawBankChange = dynamic(loadWithdraw, { ssr: false });

export interface BankChangeTriggerProps {
  /** The account pay goes to now, masked; null when there is none on record. */
  currentMasked: string | null;
  /** The request waiting for HR, if any, as last read; a newer reading replaces what was sent or withdrawn here. */
  pending: BankChangeView | null;
  /** Sends a request and gives back the one created; throws the API's problem when refused. */
  onRequest: (input: BankChangeInput) => Promise<BankChangeView>;
  /** Withdraws the waiting request; throws the API's problem when refused. */
  onCancel: (change: BankChangeView) => Promise<void>;
}

/** What identifies a reading of the waiting change: a new one, or a decision, changes it. */
function readingOf(change: BankChangeView | null): string {
  return change ? `${change.id}:${change.status}:${change.version}` : "none";
}

/**
 * "Change bank account" on your own private record: the button and the
 * drawer it opens. While a change waits for HR, a chip says so instead,
 * with a way to withdraw it. A change sent or withdrawn here shows at once;
 * once the page reads the changes again (after HR decides, say), that
 * reading is what shows.
 */
export function BankChangeTrigger({ currentMasked, pending, onRequest, onCancel }: BankChangeTriggerProps) {
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  // The request just sent shows at once, before the page has caught up with it.
  const [sent, setSent] = useState<BankChangeView | null>(null);
  const [withdrawn, setWithdrawn] = useState<string | null>(null);
  const [reading, setReading] = useState(readingOf(pending));
  if (reading !== readingOf(pending)) {
    setReading(readingOf(pending));
    setSent(null);
    setWithdrawn(null);
  }
  // The button on show (Change, or Withdraw while a change waits): where focus goes back to.
  const focusTarget = useRef<HTMLButtonElement | null>(null);
  const keep = (node: HTMLButtonElement | null) => {
    if (node) {
      focusTarget.current = node;
    }
  };

  // Once a change is withdrawn, its chip and button are gone: focus moves to "Change bank account".
  useEffect(() => {
    if (withdrawn !== null) {
      focusTarget.current?.focus();
    }
  }, [withdrawn]);

  const waiting = [sent, pending].find((change) => change !== null && change.status === "pending" && change.id !== withdrawn) ?? null;

  if (waiting) {
    return (
      <div className="flex flex-wrap items-center justify-end gap-2" data-testid="bank-change-pending">
        <Badge tone="warning">
          <Clock3 aria-hidden />
          Change to <span className="font-mono">{waiting.accountMasked}</span> waiting for HR
        </Badge>
        <Button
          ref={keep}
          type="button"
          variant="ghost"
          size="sm"
          onPointerEnter={() => void loadWithdraw()}
          onFocus={() => void loadWithdraw()}
          onClick={() => setConfirming(true)}
        >
          <Undo2 aria-hidden />
          Withdraw
        </Button>
        {confirming && (
          <WithdrawBankChange
            change={waiting}
            onCancel={onCancel}
            onWithdrawn={(change) => {
              setWithdrawn(change.id);
              setConfirming(false);
            }}
            onClose={() => setConfirming(false)}
          />
        )}
      </div>
    );
  }

  return (
    <>
      <Button
        ref={keep}
        type="button"
        variant="secondary"
        size="sm"
        onPointerEnter={() => void loadDrawer()}
        onFocus={() => void loadDrawer()}
        onClick={() => setOpen(true)}
      >
        <Landmark aria-hidden />
        Change bank account
      </Button>
      {open && (
        <BankChangeDrawer
          currentMasked={currentMasked}
          onRequest={onRequest}
          onSent={(created) => {
            setSent(created);
            setWithdrawn(null);
            setOpen(false);
          }}
          onClose={() => setOpen(false)}
          returnFocus={focusTarget}
        />
      )}
    </>
  );
}
