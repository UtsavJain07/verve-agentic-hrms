"use client";

import { useEffect, useId, useRef, useState, type FocusEvent, type MouseEvent, type PointerEvent } from "react";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { Popover } from "radix-ui";

import type { RunCitation } from "@/lib/copilot/events";
import { toolLabel } from "@/lib/copilot/format";
import { passageHref } from "@/lib/knowledge/passage-url";
import { cn } from "@/lib/utils";

/** How long the pointer rests on a chip before its source opens, and how long it may wander off before it closes. */
export const HOVER_OPEN_MS = 300;
export const HOVER_CLOSE_MS = 200;

/**
 * How the hovercard was opened, which decides where focus goes: a pointer
 * resting on the chip or keyboard focus arriving on it only shows the source
 * (focus stays put, so Tab moves on); a click, Enter or Space opens it for
 * use, with focus on its link when it has one.
 */
type OpenedBy = "hover" | "focus" | "press";

function isKeyboardFocus(element: HTMLElement): boolean {
  try {
    return element.matches(":focus-visible");
  } catch {
    return true;
  }
}

/** The chip's name for screen readers: "Source 1: On-call policy". */
export function sourceLabel(n: number, source: RunCitation | undefined): string {
  return source === undefined ? `Source ${n}` : `Source ${n}: ${source.title}`;
}

/** Where a passage opens: its policy, at the passage; null for a tool's fact or a passage without its ids. */
function passageLink(source: RunCitation): string | null {
  const { document_id: documentId, version_id: versionId, chunk_id: chunkId } = source;
  return source.kind === "passage" && documentId && versionId && chunkId ? passageHref({ documentId, versionId, chunkId, highlight: null }) : null;
}

/**
 * A citation in Vera's answer, "[1]", as a small button. Its hovercard shows
 * where the sentence comes from: a policy passage (the policy, the quoted
 * passage, and a link that opens the policy at it), or a fact one of Vera's
 * tools returned (which tool, and the fact). It opens when a pointer rests
 * on the chip, when keyboard focus reaches it, and on a click or Enter;
 * Escape closes it.
 */
export function CitationHover({ n, source }: { n: number; source: RunCitation | undefined }) {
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

  const href = source ? passageLink(source) : null;
  const isFact = source?.kind === "tool";

  return (
    <Popover.Root
      open={open}
      onOpenChange={(next) => {
        cancelTimer();
        setOpen(next);
      }}
    >
      <Popover.Trigger
        aria-label={sourceLabel(n, source)}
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
          data-source-kind={source?.kind}
          onOpenAutoFocus={(event) => {
            // Opened for use, focus goes to the passage link (Radix itself skips links); otherwise it stays on the chip.
            event.preventDefault();
            if (openedBy === "press") {
              link.current?.focus();
            }
          }}
          onCloseAutoFocus={(event) => {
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
            <p className="eyebrow text-lapis">{isFact && source.tool ? `Source ${n} · ${toolLabel(source.tool)}` : `Source ${n}`}</p>
            <p id={titleId} className="font-medium text-fg">
              {source?.title ?? `Source ${n}`}
            </p>
            {isFact && <p className="text-sm text-fg-muted">A fact from Verve&rsquo;s records that Vera read while answering.</p>}
          </div>
          {source?.quote && (
            <blockquote data-testid="citation-quote" className="border-l-2 border-lapis pl-3 whitespace-pre-line text-fg">
              {source.quote}
            </blockquote>
          )}
          {href && (
            <Link
              ref={link}
              href={href}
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
