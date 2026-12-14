"use client";

import { useEffect, useId, useRef, useState, type FocusEvent, type MouseEvent, type PointerEvent } from "react";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { Popover } from "radix-ui";

import type { SentenceCitation } from "@/lib/knowledge/ask-events";
import { chipLabel, placeLine, sourceHref, versionLine, type SourceFields } from "@/lib/knowledge/citations";
import { cn } from "@/lib/utils";

/** How long the pointer rests on a chip before its source opens, and how long it may wander off before it closes. */
export const HOVER_OPEN_MS = 300;
export const HOVER_CLOSE_MS = 200;

/**
 * How the popover was opened, which decides where focus goes: a pointer
 * resting on the chip or keyboard focus arriving on it only shows the source
 * (focus stays put, so Tab moves on to the next chip); a click, Enter or
 * Space opens it for use, with focus on "Open at passage".
 */
type OpenedBy = "hover" | "focus" | "press";

/** True when focus arrived from the keyboard; a click focuses too, but shows no ring. */
function isKeyboardFocus(element: HTMLElement): boolean {
  try {
    return element.matches(":focus-visible");
  } catch {
    return true;
  }
}

interface CitationChipProps {
  n: number;
  /** The numbered source; undefined when the answer never named it. */
  source: SourceFields | undefined;
  /** This sentence's citation of the source: the supporting sentence and where it is. */
  citation: SentenceCitation | undefined;
  /** The source's own start, shown when this sentence's citation does not quote it. */
  snippet?: string;
}

/**
 * A citation in an answer, "[1]", as a small button. Its popover shows where
 * the sentence comes from (the policy, its version and date, the section and
 * page) and the exact sentence it rests on, with a link that opens the policy
 * scrolled to that passage. It opens when a pointer rests on the chip, when
 * keyboard focus reaches it, and on a click or Enter; Escape closes it.
 */
export function CitationChip({ n, source, citation, snippet }: CitationChipProps) {
  const [open, setOpen] = useState(false);
  const [openedBy, setOpenedBy] = useState<OpenedBy>("hover");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const link = useRef<HTMLAnchorElement | null>(null);
  const titleId = useId();

  function cancelTimer() {
    if (timer.current !== null) {
      clearTimeout(timer.current);
      timer.current = null;
    }
  }

  function after(milliseconds: number, action: () => void) {
    cancelTimer();
    timer.current = setTimeout(() => {
      timer.current = null;
      action();
    }, milliseconds);
  }

  // A chip that leaves the page takes its pending timer with it.
  useEffect(() => cancelTimer, []);

  function show(by: OpenedBy) {
    cancelTimer();
    setOpenedBy(by);
    setOpen(true);
  }

  function handlePointerEnter(event: PointerEvent<HTMLElement>) {
    if (event.pointerType !== "mouse") {
      return;
    }
    if (open) {
      cancelTimer();
    } else {
      after(HOVER_OPEN_MS, () => show("hover"));
    }
  }

  function handlePointerLeave(event: PointerEvent<HTMLElement>) {
    if (event.pointerType !== "mouse") {
      return;
    }
    if (!open) {
      cancelTimer();
    } else if (openedBy === "hover") {
      after(HOVER_CLOSE_MS, () => setOpen(false));
    }
  }

  function handleFocus(event: FocusEvent<HTMLButtonElement>) {
    if (!open && isKeyboardFocus(event.currentTarget)) {
      show("focus");
    }
  }

  function handleClick(event: MouseEvent<HTMLButtonElement>) {
    // Radix would toggle; a press always opens for use instead.
    event.preventDefault();
    if (open) {
      cancelTimer();
      setOpenedBy("press");
      link.current?.focus();
    } else {
      show("press");
    }
  }

  const quote = citation?.quote || snippet || null;
  const place = source ? placeLine(source) : null;

  return (
    <Popover.Root
      open={open}
      onOpenChange={(next) => {
        cancelTimer();
        setOpen(next);
      }}
    >
      <Popover.Trigger
        aria-label={chipLabel(n, source)}
        data-testid="citation-chip"
        data-source-n={n}
        onPointerEnter={handlePointerEnter}
        onPointerLeave={handlePointerLeave}
        onFocus={handleFocus}
        onClick={handleClick}
        className={cn(
          "mx-0.5 inline-flex h-5 min-w-5 translate-y-[-0.1em] cursor-pointer items-center justify-center rounded-[6px] border border-lapis/45 bg-lapis/12 px-1",
          "align-baseline text-xs leading-none font-semibold text-fg tabular-nums transition-colors duration-hover",
          "hover:bg-lapis/25 data-[state=open]:border-lapis data-[state=open]:bg-lapis/25",
        )}
      >
        {n}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          side="top"
          align="start"
          sideOffset={8}
          collisionPadding={12}
          aria-labelledby={titleId}
          data-testid="citation-popover"
          data-source-n={n}
          onOpenAutoFocus={(event) => {
            // Opened for use, focus goes to the passage link (Radix itself skips links); otherwise it stays on the chip.
            event.preventDefault();
            if (openedBy === "press") {
              link.current?.focus();
            }
          }}
          onCloseAutoFocus={(event) => {
            // Only a source opened for use hands focus back to its chip.
            if (openedBy !== "press") {
              event.preventDefault();
            }
          }}
          onPointerEnter={cancelTimer}
          onPointerLeave={(event) => {
            if (event.pointerType === "mouse" && openedBy === "hover") {
              after(HOVER_CLOSE_MS, () => setOpen(false));
            }
          }}
          className="enter-dialog z-50 flex w-[min(22rem,calc(100vw-2rem))] flex-col gap-3 rounded-tile border border-grout-strong bg-surface-2 p-4 text-md shadow-glaze"
        >
          <div className="flex flex-col gap-1">
            <p className="eyebrow text-lapis">Source {n}</p>
            <p id={titleId} className="font-medium text-fg">
              {source?.title ?? `Source ${n}`}
            </p>
            {source && <p className="text-sm text-fg-muted">{versionLine(source)}</p>}
            {place && <p className="text-sm text-fg-muted">{place}</p>}
          </div>
          {quote && (
            <blockquote data-testid="citation-quote" className="border-l-2 border-lapis pl-3 text-fg">
              {quote}
            </blockquote>
          )}
          {source && (
            <Link
              ref={link}
              href={sourceHref(source, citation?.highlight ?? null)}
              onClick={() => setOpen(false)}
              className="inline-flex w-fit items-center gap-1 rounded-tile text-sm font-medium text-lapis underline-offset-4 hover:underline"
            >
              Open at passage
              <ArrowUpRight aria-hidden className="size-3.5" />
            </Link>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
