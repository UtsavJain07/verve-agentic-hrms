"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowLeft, X } from "lucide-react";
import { Dialog } from "radix-ui";

import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { NOTE_MAX, allowedMove, isClosedStage, legalStages, reasonProblems, reasonsFor, stageLabel, type ReasonProblems } from "@/lib/recruiting/stages";
import type { AllowedMove, CloseReason, ClosedStage, MoveChoice, Stage } from "@/lib/recruiting/types";

import { STAGE_ICONS } from "./stage-badge";

/** What the dialog needs of an application: who, where they are, and where they may go. */
export interface MoveSubject {
  name: string;
  stage: Stage;
  allowedMoves: readonly AllowedMove[];
}

interface MoveDialogProps {
  card: MoveSubject;
  /** Open at a closed stage's reasons (after a drop on Rejected or Withdrawn) instead of the list of stages. */
  closingTo?: ClosedStage | null;
  onMove: (choice: MoveChoice) => void;
  /** Hired was chosen: only the hire dialog reaches it. */
  onHire: () => void;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
  /** Where focus goes once the dialog has closed (the card, wherever it now is). */
  onClosed: () => void;
}

/**
 * The board without dragging: the stages the application may go to, as
 * buttons. Rejected and Withdrawn ask for a reason from their own list
 * first; Hired opens the hire dialog. The same dialog takes the reason after
 * a card is dropped on a closed column.
 */
export function MoveDialog({ card, closingTo = null, onMove, onHire, onClose, onClosed }: MoveDialogProps) {
  const [closing, setClosing] = useState<ClosedStage | null>(closingTo);

  function choose(move: AllowedMove) {
    if (move.via === "hire") {
      onHire();
    } else if (move.needsReason && isClosedStage(move.stage)) {
      setClosing(move.stage);
    } else {
      onMove({ to: move.stage, reason: null, note: null });
    }
  }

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
          className="enter-dialog fixed inset-x-0 top-[8dvh] z-50 mx-auto flex max-h-[84dvh] w-[min(30rem,calc(100vw-1rem))] flex-col overflow-hidden rounded-card border border-grout-strong bg-surface-2 shadow-glaze"
          data-testid="move-dialog"
        >
          {closing === null ? (
            <StageList card={card} onChoose={choose} />
          ) : (
            <ReasonForm name={card.name} stage={closing} onBack={closingTo === null ? () => setClosing(null) : null} onMove={onMove} />
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** Puts focus on `ref` once mounted: the first stage, or the reason list, rather than the close button. */
function useFocusOnMount<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  useEffect(() => {
    ref.current?.focus();
  }, []);
  return ref;
}

function DialogHeader({ title, description }: { title: string; description: string }) {
  return (
    <header className="flex items-start gap-4 border-b border-grout px-6 pt-6 pb-5">
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="eyebrow">Pipeline</p>
        <Dialog.Title className="text-2xl text-fg">{title}</Dialog.Title>
        <Dialog.Description className="text-md text-fg-muted">{description}</Dialog.Description>
      </div>
      <Dialog.Close asChild>
        <Button type="button" variant="ghost" size="icon" aria-label="Close" className="-mt-1 -mr-2">
          <X aria-hidden />
        </Button>
      </Dialog.Close>
    </header>
  );
}

/** What choosing a stage will do, when it is more than a move. */
function consequence(move: AllowedMove, from: Stage): string | null {
  if (move.via === "hire") {
    return "Opens the hire dialog";
  }
  if (move.needsReason) {
    return "Asks for a reason";
  }
  return isClosedStage(from) ? "Reopens the application" : null;
}

function StageList({ card, onChoose }: { card: MoveSubject; onChoose: (move: AllowedMove) => void }) {
  const first = useFocusOnMount<HTMLButtonElement>();
  const stages = legalStages(card);
  return (
    <>
      <DialogHeader title={`Move ${card.name}`} description={`Now in ${stageLabel(card.stage)}. These are the stages ${card.name} can go to from here.`} />
      <div className="min-h-0 overflow-y-auto px-6 py-6">
        <ul aria-label="Stages" className="flex flex-col gap-2">
          {stages.map((stage, index) => {
            const move = allowedMove(card, stage);
            if (move === null) {
              return null;
            }
            const Icon = STAGE_ICONS[stage];
            const note = consequence(move, card.stage);
            return (
              <li key={stage}>
                <button
                  ref={index === 0 ? first : undefined}
                  type="button"
                  onClick={() => onChoose(move)}
                  data-stage={stage}
                  className="flex w-full cursor-pointer items-center gap-3 rounded-tile border border-grout-strong bg-surface-1 px-3 py-2.5 text-left transition-transform duration-hover ease-snappy hover:-translate-y-px motion-reduce:transition-none motion-reduce:hover:translate-y-0"
                >
                  <Icon aria-hidden className="size-4 shrink-0 text-fg-muted" />
                  <span className="flex min-w-0 flex-col">
                    <span className="text-md text-fg">{stageLabel(stage)}</span>
                    {note && (
                      <span className="text-xs text-fg-muted">
                        <span className="sr-only">,</span> {note}
                      </span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </>
  );
}

interface ReasonFormProps {
  name: string;
  stage: ClosedStage;
  /** Back to the list of stages, when the dialog started there. */
  onBack: (() => void) | null;
  onMove: (choice: MoveChoice) => void;
}

/** Why the application closes: a reason from the stage's own list, and a note (required for Other). */
function ReasonForm({ name, stage, onBack, onMove }: ReasonFormProps) {
  const reasonField = useFocusOnMount<HTMLSelectElement>();
  const noteField = useRef<HTMLTextAreaElement>(null);
  const [reason, setReason] = useState<CloseReason | "">("");
  const [note, setNote] = useState("");
  const [problems, setProblems] = useState<ReasonProblems>({});
  const rejecting = stage === "rejected";

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = reasonProblems(stage, reason === "" ? null : reason, note);
    setProblems(found);
    if (found.reason) {
      reasonField.current?.focus();
    } else if (found.note) {
      noteField.current?.focus();
    } else if (reason !== "") {
      onMove({ to: stage, reason, note: note.trim() === "" ? null : note.trim() });
    }
  }

  return (
    <form noValidate onSubmit={submit} className="flex min-h-0 flex-col">
      <DialogHeader
        title={rejecting ? `Reject ${name}` : `Mark ${name} as withdrawn`}
        description={
          rejecting
            ? "Choose the reason. It stays with the application, and nothing is sent to the candidate."
            : "Choose why the candidate withdrew. It stays with the application."
        }
      />
      <div className="flex min-h-0 flex-col gap-4 overflow-y-auto px-6 py-6">
        <SelectField ref={reasonField} label="Reason" value={reason} onChange={(event) => setReason(event.target.value as CloseReason | "")} error={problems.reason}>
          <option value="">Choose a reason</option>
          {reasonsFor(stage).map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </SelectField>
        <TextAreaField
          ref={noteField}
          label={reason === "other" ? "Note" : "Note (optional)"}
          hint={`Up to ${NOTE_MAX} characters.`}
          value={note}
          onChange={(event) => setNote(event.target.value)}
          error={problems.note}
        />
      </div>
      <footer className="flex flex-wrap items-center justify-end gap-3 border-t border-grout px-6 py-4">
        {onBack && (
          <Button type="button" variant="ghost" onClick={onBack} className="mr-auto">
            <ArrowLeft aria-hidden />
            Other stages
          </Button>
        )}
        <Dialog.Close asChild>
          <Button type="button" variant="secondary">
            Cancel
          </Button>
        </Dialog.Close>
        <Button type="submit">{rejecting ? "Reject" : "Mark as withdrawn"}</Button>
      </footer>
    </form>
  );
}
