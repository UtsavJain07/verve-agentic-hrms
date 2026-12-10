"use client";

import type { FormEvent, ReactNode, RefObject } from "react";
import { CircleAlert, LoaderCircle, X } from "lucide-react";
import { Dialog } from "radix-ui";

import type { SaveAlert } from "@/lib/forms/save-failure";
import { cn } from "@/lib/utils";

import { Button } from "./button";

interface FormDialogProps {
  eyebrow?: string;
  title: string;
  description: string;
  submitLabel: string;
  pendingLabel: string;
  pending: boolean;
  /** A failure no single field explains, shown above the buttons. */
  alert: SaveAlert | null;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
  /** Where focus returns after closing, usually the button that opened the dialog. */
  returnFocus?: RefObject<HTMLElement | null>;
  className?: string;
  children: ReactNode;
}

/**
 * A modal form in Verve's style: a header that names it, the fields in a
 * scrolling middle, and Cancel and Save at the bottom with room for an alert.
 * A stray click outside never throws the typing away; Cancel or Escape does.
 */
export function FormDialog({
  eyebrow,
  title,
  description,
  submitLabel,
  pendingLabel,
  pending,
  alert,
  onSubmit,
  onClose,
  returnFocus,
  className,
  children,
}: FormDialogProps) {
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) {
          onClose();
        }
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out]" />
        <Dialog.Content
          onInteractOutside={(event) => event.preventDefault()}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            returnFocus?.current?.focus();
          }}
          className={cn(
            "enter-dialog fixed inset-x-0 top-[6dvh] z-50 mx-auto flex max-h-[88dvh] w-[min(36rem,calc(100vw-1rem))] flex-col overflow-hidden rounded-card border border-grout-strong bg-surface-2 shadow-glaze",
            className,
          )}
        >
          <form noValidate onSubmit={onSubmit} className="flex min-h-0 flex-1 flex-col">
            <header className="flex items-start gap-4 border-b border-grout px-6 pt-6 pb-5">
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                {eyebrow && <p className="eyebrow">{eyebrow}</p>}
                <Dialog.Title className="text-2xl text-fg">{title}</Dialog.Title>
                <Dialog.Description className="text-md text-fg-muted">{description}</Dialog.Description>
              </div>
              <Dialog.Close asChild>
                <Button type="button" variant="ghost" size="icon" aria-label="Close" className="-mt-1 -mr-2">
                  <X aria-hidden />
                </Button>
              </Dialog.Close>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-6 py-6">{children}</div>
            <footer className="flex flex-col gap-3 border-t border-grout px-6 py-4">
              {alert && (
                <div role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5">
                  <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
                  <p className="text-md text-fg">
                    <span className="font-medium">{alert.title}.</span> {alert.detail}
                  </p>
                </div>
              )}
              <div className="flex justify-end gap-3">
                <Dialog.Close asChild>
                  <Button type="button" variant="secondary">
                    Cancel
                  </Button>
                </Dialog.Close>
                <Button type="submit" disabled={pending}>
                  {pending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
                  {pending ? pendingLabel : submitLabel}
                </Button>
              </div>
            </footer>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
