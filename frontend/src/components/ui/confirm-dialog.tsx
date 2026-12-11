"use client";

import type { ReactNode } from "react";
import { LoaderCircle } from "lucide-react";
import { AlertDialog } from "radix-ui";

import { Button } from "./button";

interface ConfirmDialogProps {
  title: string;
  description: string;
  confirmLabel: string;
  pendingLabel: string;
  /** The safe choice, which closes the dialog and changes nothing. */
  cancelLabel?: string;
  pending: boolean;
  onConfirm: () => void;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onCancel: () => void;
  /** Shown above the buttons when the action failed. */
  alert?: ReactNode;
}

/** "Are you sure?" before an action that cannot be undone from here. Focus starts on the safe choice. */
export function ConfirmDialog({ title, description, confirmLabel, pendingLabel, cancelLabel = "Keep it", pending, onConfirm, onCancel, alert }: ConfirmDialogProps) {
  return (
    <AlertDialog.Root
      open
      onOpenChange={(open) => {
        if (!open) {
          onCancel();
        }
      }}
    >
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out]" />
        <AlertDialog.Content className="enter-dialog fixed inset-x-0 top-[20dvh] z-50 mx-auto flex w-[min(28rem,calc(100vw-1rem))] flex-col gap-5 rounded-card border border-grout-strong bg-surface-2 p-6 shadow-glaze">
          <div className="flex flex-col gap-2">
            <AlertDialog.Title className="text-xl text-fg">{title}</AlertDialog.Title>
            <AlertDialog.Description className="text-md text-fg-muted">{description}</AlertDialog.Description>
          </div>
          {alert}
          <div className="flex justify-end gap-3">
            <AlertDialog.Cancel asChild>
              <Button type="button" variant="secondary">
                {cancelLabel}
              </Button>
            </AlertDialog.Cancel>
            <Button
              type="button"
              disabled={pending}
              onClick={(event) => {
                // The dialog stays open until the action has finished; the parent closes it.
                event.preventDefault();
                onConfirm();
              }}
            >
              {pending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
              {pending ? pendingLabel : confirmLabel}
            </Button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
