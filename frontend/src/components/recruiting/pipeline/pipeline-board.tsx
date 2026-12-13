"use client";

import { useRef, useState } from "react";
import { LazyMotion, MotionConfig, m } from "motion/react";
import { Eye, EyeOff } from "lucide-react";

import { springs } from "@/components/motion/presets";
import { Button } from "@/components/ui/button";
import { cardsIn, closedCount, columnAtPoint, findCard, type ColumnBox, type CompanyDay } from "@/lib/recruiting/pipeline";
import { BOARD_STAGES, CLOSED_STAGES, allowedMove, isClosedStage, moveAnnouncement, refusalAnnouncement, refusalReason } from "@/lib/recruiting/stages";
import type { CandidateCard, ClosedStage, MoveChoice, PipelineView, Stage } from "@/lib/recruiting/types";

import { MoveDialog } from "./move-dialog";
import { PipelineCard } from "./pipeline-card";
import { PipelineColumn } from "./pipeline-column";
import { useDragAllowed } from "./use-drag-allowed";

/* Dragging and layout animation come with the larger feature set (the 9-box's), fetched once this view is on screen. */
const loadDragFeatures = () => import("@/components/motion/drag-features").then((module) => module.default);

interface Point {
  x: number;
  y: number;
}

interface PipelineBoardProps {
  /** The job and every application the viewer may see; each card lists where the viewer may move it. */
  pipeline: PipelineView;
  /** The company's today, for the time each card has spent in its stage. */
  day: CompanyDay;
  /** Whether the viewer has HR's say over offers and hires (compensation.write); it only changes why a refused drop is refused. */
  viewerIsHr: boolean;
  /** A legal move: the page changes the board at once and puts it back if the API refuses. */
  onMove: (card: CandidateCard, choice: MoveChoice) => void;
  /** A drop on Hired, or Hired chosen from the list: the page opens the hire dialog. */
  onHire: (card: CandidateCard) => void;
  /** A card was pressed: the page opens the candidate's drawer. */
  onOpen: (card: CandidateCard) => void;
}

/** The card whose Move dialog is open, and the closed stage it opened at after a drop. */
interface Moving {
  cardId: string;
  closingTo: ClosedStage | null;
}

/**
 * A job's pipeline: a column per stage, Applied to Hired, and the closed
 * applications behind a switch. Cards are dragged from column to column on
 * wide screens, or moved with each card's Move list anywhere; either way a
 * polite announcement says what happened. While a card is dragged, the
 * columns it may not go to dim and refuse it (it springs back, and the
 * announcement says why). Drops settle on the snappy spring; with reduced
 * motion they simply land.
 */
export function PipelineBoard({ pipeline, day, viewerIsHr, onMove, onHire, onOpen }: PipelineBoardProps) {
  const root = useRef<HTMLDivElement>(null);
  const closedSwitch = useRef<HTMLButtonElement>(null);
  const columnNodes = useRef(new Map<Stage, HTMLElement>());
  const boxes = useRef<ColumnBox[]>([]);
  const overStage = useRef<Stage | null>(null);
  const dragging = useRef<CandidateCard | null>(null);
  const hireNext = useRef<CandidateCard | null>(null);
  const [showClosed, setShowClosed] = useState(false);
  const [message, setMessage] = useState("");
  const [moving, setMoving] = useState<Moving | null>(null);
  const dragAllowed = useDragAllowed();

  const stages: readonly Stage[] = showClosed ? [...BOARD_STAGES, ...CLOSED_STAGES] : BOARD_STAGES;
  const shownCards = stages.reduce((total, stage) => total + cardsIn(pipeline, stage).length, 0);
  // Looked up afresh on every render, so an open dialog follows the card if the board refreshes.
  const movingCard = moving ? findCard(pipeline, moving.cardId) : null;

  function register(stage: Stage, node: HTMLElement | null) {
    if (node) {
      columnNodes.current.set(stage, node);
    } else {
      columnNodes.current.delete(stage);
    }
  }

  /** The columns' boxes on the page, measured once per drag. */
  function measure() {
    boxes.current = stages.flatMap((stage) => {
      const node = columnNodes.current.get(stage);
      if (!node) {
        return [];
      }
      const rect = node.getBoundingClientRect();
      return [{ stage, left: rect.left + window.scrollX, top: rect.top + window.scrollY, right: rect.right + window.scrollX, bottom: rect.bottom + window.scrollY }];
    });
  }

  function isTarget(card: CandidateCard, stage: Stage): boolean {
    return stage !== card.stage && allowedMove(card, stage) !== null;
  }

  /* The marks below are written to the DOM, so dragging re-renders nothing. */

  function startDrag(card: CandidateCard) {
    dragging.current = card;
    measure();
    columnNodes.current.forEach((node, stage) => {
      if (stage !== card.stage && !isTarget(card, stage)) {
        node.setAttribute("data-refuses", "true");
      }
    });
  }

  /** Lights the column under the pointer, if the card may go there. */
  function highlight(stage: Stage | null) {
    const card = dragging.current;
    const target = stage !== null && card !== null && isTarget(card, stage) ? stage : null;
    if (target === overStage.current) {
      return;
    }
    if (overStage.current) {
      columnNodes.current.get(overStage.current)?.removeAttribute("data-over");
    }
    if (target) {
      columnNodes.current.get(target)?.setAttribute("data-over", "true");
    }
    overStage.current = target;
  }

  function endDrag() {
    highlight(null);
    columnNodes.current.forEach((node) => node.removeAttribute("data-refuses"));
    dragging.current = null;
  }

  function move(card: CandidateCard, choice: MoveChoice) {
    onMove(card, choice);
    setMessage(moveAnnouncement(card.name, choice.to));
  }

  function drop(card: CandidateCard, point: Point) {
    endDrag();
    const to = columnAtPoint(boxes.current, point);
    if (to === null || to === card.stage) {
      return;
    }
    const allowed = allowedMove(card, to);
    if (allowed === null) {
      const reason = refusalReason(card, to, { jobStatus: pipeline.job.status, hr: viewerIsHr });
      setMessage(reason ? refusalAnnouncement(card.name, card.stage, reason) : "");
    } else if (allowed.via === "hire") {
      onHire(card);
    } else if (allowed.needsReason && isClosedStage(to)) {
      // The card springs back while the reason is asked for; cancelling leaves it there.
      setMoving({ cardId: card.id, closingTo: to });
    } else {
      move(card, { to, reason: null, note: null });
    }
  }

  function cardButton(cardId: string): HTMLElement | null {
    return root.current?.querySelector<HTMLElement>(`[data-application-id="${cardId}"] [data-card-button]`) ?? null;
  }

  /** Once the Move list has closed: focus goes back to the card, and then the hire dialog opens if Hired was chosen. */
  function moveClosed(card: CandidateCard) {
    const hiring = hireNext.current;
    hireNext.current = null;
    if (hiring) {
      // Focus is on the card before the hire dialog opens, so closing that dialog comes back to it.
      cardButton(hiring.id)?.focus();
      onHire(hiring);
      return;
    }
    // A moved card is drawn anew in its new column, so it is found once the move has rendered. A card
    // moved to a closed stage while those are hidden is not on the board: the switch that shows it is.
    requestAnimationFrame(() => (cardButton(card.id) ?? closedSwitch.current)?.focus());
  }

  return (
    <LazyMotion features={loadDragFeatures} strict>
      <MotionConfig reducedMotion="user" transition={springs.snappy}>
        <div ref={root} className="flex flex-col gap-4" data-testid="pipeline-board">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-fg-muted">
              {dragAllowed ? "Drag a card to another stage, or use its Move button." : "Use a card's Move button to move it to another stage."}
            </p>
            <Button ref={closedSwitch} type="button" variant="secondary" size="sm" aria-pressed={showClosed} onClick={() => setShowClosed((shown) => !shown)} data-testid="show-closed">
              {showClosed ? <EyeOff aria-hidden /> : <Eye aria-hidden />}
              Show closed
              <span className="text-fg-muted tabular-nums">({closedCount(pipeline)})</span>
            </Button>
          </div>

          {/* Without a card to focus, the scrolling row takes focus itself, so the keyboard can scroll it. */}
          <m.div
            layoutScroll
            role={shownCards === 0 ? "group" : undefined}
            aria-label={shownCards === 0 ? "Stages" : undefined}
            tabIndex={shownCards === 0 ? 0 : undefined}
            className="flex snap-x snap-mandatory gap-3 overflow-x-auto pb-2 md:snap-none"
            data-testid="pipeline-columns"
          >
            {stages.map((stage) => (
              <PipelineColumn
                key={stage}
                stage={stage}
                cards={cardsIn(pipeline, stage)}
                register={register}
                renderCard={(card) => (
                  <PipelineCard
                    card={card}
                    day={day}
                    draggable={dragAllowed}
                    onDragStart={startDrag}
                    onDrag={(point) => highlight(columnAtPoint(boxes.current, point))}
                    onDrop={drop}
                    onOpen={onOpen}
                    onOpenMove={(chosen) => setMoving({ cardId: chosen.id, closingTo: null })}
                  />
                )}
              />
            ))}
          </m.div>

          <p role="status" className="sr-only" data-testid="pipeline-announcement">
            {message}
          </p>

          {moving && movingCard && (
            <MoveDialog
              card={movingCard}
              closingTo={moving.closingTo}
              onMove={(choice) => {
                move(movingCard, choice);
                setMoving(null);
              }}
              onHire={() => {
                hireNext.current = movingCard;
                setMoving(null);
              }}
              onClose={() => setMoving(null)}
              onClosed={() => moveClosed(movingCard)}
            />
          )}
        </div>
      </MotionConfig>
    </LazyMotion>
  );
}
