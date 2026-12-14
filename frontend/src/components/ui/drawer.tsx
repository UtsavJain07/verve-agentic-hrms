"use client";

import type { FormEvent, ReactNode, RefObject } from "react";
import { X } from "lucide-react";
import { Dialog } from "radix-ui";

import { cn } from "@/lib/utils";

import { Button } from "./button";

interface DrawerProps {
  eyebrow?: string;
  title: string;
  description: string;
  /** Closing is the parent's job: the drawer is mounted only while it is open. */
  onClose: () => void;
  /** Where focus returns after closing, usually the button that opened the drawer. */
  returnFocus?: RefObject<HTMLElement | null>;
  /** Makes the drawer a form: the body and the footer are inside it. */
  onSubmit?: (event: FormEvent<HTMLFormElement>) => void;
  /** The bar at the bottom, usually the buttons. */
  footer?: ReactNode;
  /** Keep a stray click outside from closing it, for drawers that hold typing. */
  holdsInput?: boolean;
  className?: string;
  children: ReactNode;
}

/**
 * A panel that slides in over the page: from the right on wide screens, and
 * as a sheet from the bottom on phones. It is a modal dialog, so focus stays
 * inside until it closes, Escape closes it, and focus then goes back to where
 * it was. It never prints: on paper only the page beneath shows.
 */
export function Drawer({ eyebrow, title, description, onClose, returnFocus, onSubmit, footer, holdsInput = false, className, children }: DrawerProps) {
  const body = (
    <>
      {/* Focusable, so a keyboard can scroll it when it holds only text. */}
      <div
        role="region"
        aria-label={title}
        tabIndex={0}
        className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-5 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-(--focus-ring) sm:px-6"
      >
        {children}
      </div>
      {footer && <footer className="flex flex-col gap-3 border-t border-grout px-5 py-4 sm:px-6">{footer}</footer>}
    </>
  );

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
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out] print:hidden" />
        <Dialog.Content
          onInteractOutside={holdsInput ? (event) => event.preventDefault() : undefined}
          onCloseAutoFocus={(event) => {
            if (returnFocus?.current) {
              event.preventDefault();
              returnFocus.current.focus();
            }
          }}
          className={cn(
            "enter-drawer fixed inset-x-0 bottom-0 z-50 flex max-h-[92dvh] flex-col overflow-hidden rounded-t-card border-t border-grout-strong bg-surface-2 shadow-glaze",
            "md:inset-y-0 md:right-0 md:left-auto md:max-h-none md:w-[min(32rem,100vw)] md:rounded-none md:rounded-l-card md:border-t-0 md:border-l print:hidden",
            className,
          )}
        >
          <header className="flex items-start gap-4 border-b border-grout px-5 pt-5 pb-4 sm:px-6">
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
          {onSubmit ? (
            <form noValidate onSubmit={onSubmit} className="flex min-h-0 flex-1 flex-col">
              {body}
            </form>
          ) : (
            body
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
