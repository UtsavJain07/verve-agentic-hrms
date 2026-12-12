"use client";

import { useRef, useState, type FormEvent, type RefObject } from "react";
import { CircleAlert, Landmark, LoaderCircle, Send } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import {
  ACCOUNT_MAX,
  ACCOUNT_MIN,
  REASON_MAX,
  accountProblem,
  bankChangeInput,
  confirmProblem,
  maskAccount,
  reasonProblem,
  type BankChangeInput,
} from "@/lib/payroll/bank-change";
import type { BankChangeView } from "@/lib/payroll/views";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";

type Field = "account" | "reason";

/** The form's field for each body field the API may complain about. */
const API_FIELDS: Readonly<Record<string, Field>> = {
  account_number: "account",
  reason: "reason",
};

export interface BankChangeDrawerProps {
  /** The account pay goes to now, masked; null when there is none on record. */
  currentMasked: string | null;
  /** Sends the request and gives back the one created; throws the API's problem when refused. */
  onRequest: (input: BankChangeInput) => Promise<BankChangeView>;
  /** The request went through: the parent closes the drawer and shows the change as waiting. */
  onSent: (created: BankChangeView) => void;
  /** Closing is the parent's job: the drawer is mounted only while it is open. */
  onClose: () => void;
  /** Where focus returns after closing, usually the button that opened the drawer. */
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * Asking HR to send pay to a new account: the number typed twice (so one
 * slip cannot send pay to a stranger), an optional reason, and a preview of
 * the masked form that is all Verve keeps. Loaded when first opened.
 */
export default function BankChangeDrawer({ currentMasked, onRequest, onSent, onClose, returnFocus }: BankChangeDrawerProps) {
  const [account, setAccount] = useState("");
  const [again, setAgain] = useState("");
  const [reason, setReason] = useState("");
  const [checked, setChecked] = useState(false);
  const [sending, setSending] = useState(false);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [serverErrors, setServerErrors] = useState<Partial<Record<Field, string>>>({});
  const accountField = useRef<HTMLInputElement>(null);
  const againField = useRef<HTMLInputElement>(null);
  const reasonField = useRef<HTMLTextAreaElement>(null);

  const problems = {
    account: accountProblem(account),
    again: confirmProblem(account, again),
    reason: reasonProblem(reason),
  };
  const masked = problems.account === null ? maskAccount(account) : null;

  async function send(input: BankChangeInput) {
    setAlert(null);
    setServerErrors({});
    setSending(true);
    try {
      const created = await onRequest(input);
      toast.success("Sent to HR. Your pay moves to the new account once HR approves.");
      onSent(created);
    } catch (error) {
      if (isProblemOf(error, "bank-change-pending")) {
        setAlert(describeFailure(error));
      } else {
        setAlert(
          explainSaveFailure<Field>(error, {
            fieldFor: (apiField) => API_FIELDS[apiField] ?? null,
            showOnField: (field, message) => setServerErrors((all) => ({ ...all, [field]: message })),
          }),
        );
      }
    } finally {
      setSending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    const first = problems.account ? accountField : problems.again ? againField : problems.reason ? reasonField : null;
    if (first) {
      first.current?.focus();
      return;
    }
    if (!sending) {
      void send(bankChangeInput(account, reason));
    }
  }

  return (
    <Drawer
      eyebrow="Your private record"
      title="Change bank account"
      description="HR approves the change before your pay goes to the new account. Verve keeps only the last four digits."
      onClose={onClose}
      returnFocus={returnFocus}
      onSubmit={submit}
      holdsInput
      footer={
        <>
          {alert && (
            <div role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5">
              <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
              <p className="text-md text-fg">
                <span className="font-medium">{alert.title}.</span> {alert.detail}
              </p>
            </div>
          )}
          <div className="flex justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={sending}>
              {sending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Send aria-hidden />}
              {sending ? "Sending…" : "Send to HR"}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-6">
        <p className="flex items-start gap-2.5 rounded-tile border border-grout bg-surface-1 px-3 py-2.5 text-md text-fg">
          <Landmark aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
          <span>
            {currentMasked ? (
              <>
                Pay goes to <span className="font-mono">{currentMasked}</span> now.
              </>
            ) : (
              "There is no bank account on record yet, so your pay has nowhere to go."
            )}
          </span>
        </p>

        <TextField
          ref={accountField}
          label="New account number"
          inputMode="numeric"
          autoComplete="off"
          spellCheck={false}
          hint={`${ACCOUNT_MIN} to ${ACCOUNT_MAX} digits, as your bank writes it. Spaces are fine.`}
          value={account}
          onChange={(event) => setAccount(event.target.value)}
          error={(checked ? (problems.account ?? undefined) : undefined) ?? serverErrors.account}
        />
        <TextField
          ref={againField}
          label="The same number again"
          inputMode="numeric"
          autoComplete="off"
          spellCheck={false}
          hint="Typed twice, so a slip of a finger cannot send your pay to someone else."
          value={again}
          onChange={(event) => setAgain(event.target.value)}
          error={checked ? (problems.again ?? undefined) : undefined}
        />
        <TextAreaField
          ref={reasonField}
          label="Reason (optional)"
          rows={2}
          maxLength={REASON_MAX}
          hint={`${reason.trim().length} of ${REASON_MAX} characters. HR reads it.`}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          error={(checked ? (problems.reason ?? undefined) : undefined) ?? serverErrors.reason}
        />

        <p className="min-h-5 text-md text-fg-muted" data-testid="bank-preview">
          {masked && (
            <>
              HR will see the new account as <span className="font-mono text-fg">{masked}</span>; the full number is not kept.
            </>
          )}
        </p>
      </div>
    </Drawer>
  );
}
