"use client";

import { useEffect, useEffectEvent, useId, useRef, useState, type RefObject } from "react";
import { CircleAlert, TriangleAlert, X } from "lucide-react";
import { Dialog } from "radix-ui";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import type { AccessToken } from "@/lib/api/types";
import { expiresText } from "@/lib/settings/tokens";

import { CopyButton } from "./copy-button";

export interface RevealOnceProps {
  /** The token just created, as the list will show it. */
  record: AccessToken;
  /**
   * Its text, read once as the reveal opens and kept in the reveal's own
   * state only. Null when a retried request came back without it: the API
   * never stores the text, so a replayed answer cannot carry it.
   */
  text: string | null;
  /** The reveal holds the text now: the parent drops its own copy. */
  onKept: () => void;
  /** Closing is the parent's job: the reveal is mounted only while it is open. */
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * The new token's text, shown this once. It sits in a read-only field in
 * JetBrains Mono, focused as the dialog opens, with a Copy button and the
 * warning that Verve will not show it again. The text lives only in this
 * component's state: never in the query cache, storage, the address or a
 * log, and it is cleared on close. Closing (Done, the close button or
 * Escape) first asks whether it was copied.
 */
export default function RevealOnce({ record, text, onKept, onClose, returnFocus }: RevealOnceProps) {
  const [token, setToken] = useState(text);
  const [asking, setAsking] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const fieldId = useId();
  const kept = useEffectEvent(onKept);

  useEffect(() => {
    kept();
  }, []);

  function close() {
    setToken(null);
    onClose();
  }

  /** With nothing to copy there is nothing to lose, so it closes at once. */
  function askToClose() {
    if (token === null) {
      close();
    } else {
      setAsking(true);
    }
  }

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) {
          askToClose();
        }
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out]" />
        <Dialog.Content
          data-testid="reveal-once"
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            field.current?.focus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            returnFocus?.current?.focus();
          }}
          onInteractOutside={(event) => event.preventDefault()}
          onEscapeKeyDown={(event) => {
            event.preventDefault();
            askToClose();
          }}
          className="enter-dialog fixed inset-x-0 top-[12dvh] z-50 mx-auto flex w-[min(36rem,calc(100vw-1rem))] flex-col gap-5 rounded-card border border-grout-strong bg-surface-2 p-6 shadow-glaze"
        >
          <header className="flex items-start gap-4">
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <p className="eyebrow">AI connections</p>
              <Dialog.Title className="text-2xl text-fg">{token === null ? `“${record.name}” is created` : `Copy your token for “${record.name}”`}</Dialog.Title>
              <Dialog.Description className="text-md text-fg-muted">
                {token === null
                  ? "Its text came from an earlier attempt and cannot be shown again."
                  : "Set it as VERVE_TOKEN in the environment your editor starts from. Keep it there only, never in a file."}
              </Dialog.Description>
            </div>
            <Button type="button" variant="ghost" size="icon" aria-label="Close" className="-mt-1 -mr-2" onClick={askToClose}>
              <X aria-hidden />
            </Button>
          </header>

          {token === null ? (
            <p className="flex items-start gap-2.5 rounded-tile border border-grout bg-surface-1 px-3 py-2.5 text-md text-fg" data-testid="reveal-missing">
              <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
              If you did not copy it then, revoke “{record.name}” and create another.
            </p>
          ) : (
            <div className="flex flex-col gap-2">
              <label htmlFor={fieldId} className="text-sm text-fg-muted">
                Your new token
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  ref={field}
                  id={fieldId}
                  readOnly
                  value={token}
                  autoComplete="off"
                  spellCheck={false}
                  onFocus={(event) => event.currentTarget.select()}
                  className="h-10 min-w-0 flex-1 rounded-tile border border-grout-strong bg-surface-1 px-3 font-mono text-sm text-fg"
                  data-testid="revealed-token"
                />
                <CopyButton text={() => token} what="the token" fallbackFocus={field} testId="copy-token" />
              </div>
              <p className="flex items-start gap-2.5 rounded-tile border border-marigold/45 bg-marigold/10 px-3 py-2.5 text-md text-fg">
                <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
                Verve will not show this token again. If you lose it, revoke it and create another.
              </p>
            </div>
          )}

          <p className="text-sm text-fg-muted">
            {record.scopes.length} {record.scopes.length === 1 ? "scope" : "scopes"}. {expiresText(record)}.
          </p>

          <div className="flex justify-end">
            <Button type="button" onClick={askToClose}>
              Done
            </Button>
          </div>

          {asking && (
            <ConfirmDialog
              title="Have you copied it?"
              description="Once this closes, Verve cannot show the token again."
              confirmLabel="Yes, close"
              pendingLabel="Closing…"
              cancelLabel="Not yet"
              pending={false}
              onConfirm={close}
              onCancel={() => setAsking(false)}
            />
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
