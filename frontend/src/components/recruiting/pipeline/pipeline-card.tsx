"use client";

import { useRef } from "react";
import { m } from "motion/react";
import { ArrowRightLeft, CalendarClock, Clock, FileText, FileWarning, FileX, Handshake, LoaderCircle, Star, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { cardDescription, daysInStage, daysText, formatInterviewTime, type CompanyDay } from "@/lib/recruiting/pipeline";
import { OFFER_STATUS, SOURCE_LABELS } from "@/lib/recruiting/stages";
import type { CandidateCard, ParseStatus } from "@/lib/recruiting/types";
import { cn } from "@/lib/utils";

interface Point {
  x: number;
  y: number;
}

/** The resume's state in a word, as the card has room for; the full words are in the card's description. */
const RESUME_SIGNAL: Record<ParseStatus | "none", { label: string; icon: LucideIcon }> = {
  none: { label: "No resume", icon: FileX },
  pending: { label: "Reading", icon: LoaderCircle },
  parsed: { label: "Resume", icon: FileText },
  empty: { label: "No text", icon: FileWarning },
  encrypted: { label: "Locked", icon: FileWarning },
  unreadable: { label: "Unreadable", icon: FileWarning },
  timed_out: { label: "Unreadable", icon: FileWarning },
};

interface PipelineCardProps {
  card: CandidateCard;
  day: CompanyDay;
  /** Whether the card can be dragged: on wide screens, when it has somewhere to go. */
  draggable: boolean;
  /** Called as a drag starts, so the board can measure its columns once. */
  onDragStart: (card: CandidateCard) => void;
  /** The pointer's position on the page as it drags. */
  onDrag: (point: Point) => void;
  /** Where the pointer let go, on the page. */
  onDrop: (card: CandidateCard, point: Point) => void;
  /** The card itself: opens the candidate's drawer. */
  onOpen: (card: CandidateCard) => void;
  /** The Move button: the stages it may go to. */
  onOpenMove: (card: CandidateCard) => void;
}

/**
 * A candidate on the board: their initials and name, how long they have been
 * in the stage, where they came from, and what is under way (resume,
 * interview, scorecards and, for HR, the offer). The card opens the drawer;
 * its Move button lists the stages it may go to; on wide screens the whole
 * card can be dragged to a column. Its layout id is the same in every column,
 * so a moved card glides to its new place and the cards around it close up.
 */
export function PipelineCard({ card, day, draggable, onDragStart, onDrag, onDrop, onOpen, onOpenMove }: PipelineCardProps) {
  // A drag ends in a click on the card; that click is not a request to open anything.
  const dragged = useRef(false);
  const descriptionId = `pipeline-card-${card.id}`;
  const canMove = card.allowedMoves.length > 0;
  // A card waiting for the API's answer to its last move stays put until it comes.
  const canDrag = draggable && canMove && !card.pending;
  const resume = RESUME_SIGNAL[card.resumeStatus ?? "none"];
  const ResumeIcon = resume.icon;

  function unlessDragged(action: () => void) {
    if (dragged.current) {
      dragged.current = false;
      return;
    }
    action();
  }

  return (
    <m.div
      layoutId={`application-${card.id}`}
      drag={canDrag}
      dragSnapToOrigin
      dragMomentum={false}
      whileDrag={{ scale: 1.04, zIndex: 30 }}
      onPointerDown={() => {
        dragged.current = false;
      }}
      onDragStart={
        canDrag
          ? () => {
              dragged.current = true;
              onDragStart(card);
            }
          : undefined
      }
      onDrag={canDrag ? (_event, info) => onDrag(info.point) : undefined}
      onDragEnd={canDrag ? (_event, info) => onDrop(card, info.point) : undefined}
      aria-busy={card.pending || undefined}
      data-testid="pipeline-card"
      data-application-id={card.id}
      data-stage={card.stage}
      className={cn(
        "relative flex items-start gap-1 rounded-tile border border-grout-strong bg-surface-2 p-2.5 shadow-glaze",
        canDrag && "cursor-grab active:cursor-grabbing",
        card.pending && "opacity-75",
      )}
    >
      <button
        type="button"
        onClick={() => unlessDragged(() => onOpen(card))}
        aria-describedby={descriptionId}
        data-card-button
        className="flex min-w-0 flex-1 cursor-[inherit] items-start gap-2.5 rounded-[6px] text-left"
      >
        <TileAvatar name={card.name} color="" size="sm" />
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="truncate text-md font-medium text-fg">{card.name}</span>
          <span aria-hidden className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
            <span className="inline-flex items-center gap-1 tabular-nums">
              <Clock className="size-3.5" />
              {daysText(daysInStage(card, day))}
            </span>
            <span>{SOURCE_LABELS[card.source]}</span>
          </span>
          <span aria-hidden className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
            <span className="inline-flex items-center gap-1">
              <ResumeIcon className={cn("size-3.5", card.resumeStatus === "pending" && "animate-spin motion-reduce:animate-none")} />
              {resume.label}
            </span>
            {card.nextInterviewAt && (
              <span className="inline-flex items-center gap-1">
                <CalendarClock className="size-3.5" />
                {formatInterviewTime(card.nextInterviewAt, day.timeZone)}
              </span>
            )}
            {card.scorecards > 0 && (
              <span className="inline-flex items-center gap-1 tabular-nums">
                <Star className="size-3.5" />
                {card.scorecards}
              </span>
            )}
          </span>
          {card.offerStatus && (
            <Badge aria-hidden tone={OFFER_STATUS[card.offerStatus].tone} className="mt-0.5">
              <Handshake />
              {OFFER_STATUS[card.offerStatus].label}
            </Badge>
          )}
        </span>
      </button>
      {card.pending ? (
        <LoaderCircle aria-hidden className="m-1.5 size-4 shrink-0 animate-spin text-fg-muted motion-reduce:animate-none" />
      ) : (
        canMove && (
          <button
            type="button"
            onClick={() => unlessDragged(() => onOpenMove(card))}
            aria-haspopup="dialog"
            aria-label={`Move ${card.name}`}
            data-testid="move-card"
            className="grid size-7 shrink-0 cursor-pointer place-items-center rounded-[6px] text-fg-muted hover:bg-fg/6 hover:text-fg"
          >
            <ArrowRightLeft aria-hidden className="size-4" />
          </button>
        )
      )}
      {/* Hidden, yet read as the card's description: everything it shows, in words. */}
      <span id={descriptionId} hidden>
        {cardDescription(card, day)} Press Enter to open.
      </span>
    </m.div>
  );
}
