"use client";

import { Check, X } from "lucide-react";
import { Dialog } from "radix-ui";

import { Button } from "@/components/ui/button";
import { GRID_CELLS, cellKey, cellName, cellTitle, levelWord, sameCell, type Cell } from "@/lib/performance/ninebox";
import type { Level, PersonView } from "@/lib/performance/types";
import { cn } from "@/lib/utils";

interface MoveDialogProps {
  person: PersonView;
  /** Where they sit now, or null while unplaced. */
  from: Cell | null;
  /** The performance their completed review suggests, for someone unplaced. */
  suggested: Level | null;
  onChoose: (cell: Cell) => void;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
  /** Where focus goes once the dialog has closed (the person's tile, wherever it now is). */
  onClosed: () => void;
}

/**
 * The 9-box without dragging: the nine cells as buttons, laid out as on the
 * board (performance across, potential up) and each named in words. Choosing
 * one moves the person there.
 */
export function MoveDialog({ person, from, suggested, onChoose, onClose, onClosed }: MoveDialogProps) {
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
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            onClosed();
          }}
          className="enter-dialog fixed inset-x-0 top-[8dvh] z-50 mx-auto flex max-h-[84dvh] w-[min(40rem,calc(100vw-1rem))] flex-col overflow-hidden rounded-card border border-grout-strong bg-surface-2 shadow-glaze"
          data-testid="move-dialog"
        >
          <header className="flex items-start gap-4 border-b border-grout px-6 pt-6 pb-5">
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <p className="eyebrow">9-box</p>
              <Dialog.Title className="text-2xl text-fg">Move {person.name}</Dialog.Title>
              <Dialog.Description className="text-md text-fg-muted">
                {from ? `Now: ${cellName(from)}. ` : "Not placed yet. "}
                {suggested !== null && from === null ? `Their completed review suggests ${levelWord(suggested)} performance. ` : ""}
                Performance runs across, potential up.
              </Dialog.Description>
            </div>
            <Dialog.Close asChild>
              <Button type="button" variant="ghost" size="icon" aria-label="Close" className="-mt-1 -mr-2">
                <X aria-hidden />
              </Button>
            </Dialog.Close>
          </header>
          <div className="min-h-0 overflow-y-auto px-6 py-6">
            <ul aria-label="Cells" className="grid gap-2 sm:grid-cols-3">
              {GRID_CELLS.map((cell) => {
                const current = from !== null && sameCell(cell, from);
                return (
                  <li key={cellKey(cell)}>
                    <button
                      type="button"
                      disabled={current}
                      aria-current={current ? "true" : undefined}
                      aria-label={`${cellTitle(cell)}: ${cellName(cell)}`}
                      onClick={() => onChoose(cell)}
                      className={cn(
                        "flex h-full w-full cursor-pointer flex-col items-start gap-0.5 rounded-tile border border-grout-strong bg-surface-1 px-3 py-2.5 text-left",
                        "transition-transform duration-hover ease-snappy hover:-translate-y-px motion-reduce:transition-none motion-reduce:hover:translate-y-0",
                        "disabled:cursor-default disabled:border-terracotta/50 disabled:bg-terracotta/10 disabled:hover:translate-y-0",
                      )}
                    >
                      <span className="flex w-full items-center justify-between gap-2 text-md text-fg">
                        {cellTitle(cell)}
                        {current && (
                          <span className="flex items-center gap-1 text-xs text-fg-muted">
                            <Check aria-hidden className="size-3.5 text-terracotta" />
                            Now
                          </span>
                        )}
                      </span>
                      <span className="text-xs text-fg-muted">{cellName(cell)}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
