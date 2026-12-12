"use client";

import { useState } from "react";
import { CircleAlert } from "lucide-react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { payrollFailureText } from "@/lib/payroll/problems";
import type { BankChangeView } from "@/lib/payroll/views";

interface WithdrawBankChangeProps {
  change: BankChangeView;
  /** Withdraws the request; throws the API's problem when refused. */
  onCancel: (change: BankChangeView) => Promise<void>;
  /** The request is withdrawn: the parent closes this and offers a new change again. */
  onWithdrawn: (change: BankChangeView) => void;
  onClose: () => void;
}

/** "Withdraw this change?" for a bank account change still waiting for HR. Loaded when first wanted. */
export default function WithdrawBankChange({ change, onCancel, onWithdrawn, onClose }: WithdrawBankChangeProps) {
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function withdraw() {
    setFailure(null);
    setPending(true);
    try {
      await onCancel(change);
      toast.success("Withdrawn. Your pay keeps going to the account on record.");
      onWithdrawn(change);
    } catch (error) {
      setFailure(payrollFailureText(error));
    } finally {
      setPending(false);
    }
  }

  return (
    <ConfirmDialog
      title="Withdraw this change?"
      description={`HR will no longer be asked to send your pay to ${change.accountMasked}. Your pay keeps going to the account on record.`}
      confirmLabel="Withdraw the change"
      pendingLabel="Withdrawing…"
      pending={pending}
      onConfirm={() => void withdraw()}
      onCancel={onClose}
      alert={
        failure && (
          <p role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5 text-md text-fg">
            <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
            {failure}
          </p>
        )
      }
    />
  );
}
