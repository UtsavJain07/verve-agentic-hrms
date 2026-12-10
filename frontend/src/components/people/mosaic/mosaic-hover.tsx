"use client";

import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { Clock } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { DepartmentChip } from "@/components/verve/department-chip";
import { TileAvatar } from "@/components/verve/tile-avatar";

import styles from "./mosaic.module.css";

/** What a tile says about its person, read from its data-* attributes. */
interface TileFacts {
  name: string;
  title: string;
  code: string;
  color: string;
  department: string;
  hue: number;
  joined: string;
  tenure: string;
  onNotice: boolean;
}

const CARD_WIDTH = 272;
const GAP = 10;
const EDGE = 8;
/** Room the card needs above a tile; with less, it opens below instead. */
const ROOM_ABOVE = 170;

function factsOf(tile: HTMLElement): TileFacts {
  const data = tile.dataset;
  return {
    name: data.name ?? "",
    title: data.title ?? "",
    code: data.code ?? "",
    color: data.color ?? "",
    department: data.department ?? "",
    hue: Number(data.hue ?? 0),
    joined: data.joined ?? "",
    tenure: data.tenure ?? "",
    onNotice: data.status === "notice",
  };
}

/** Where the card goes: centred over the tile, kept inside the window, below it near the top. */
function placeFor(tile: HTMLElement): CSSProperties {
  const rect = tile.getBoundingClientRect();
  const left = Math.min(Math.max(rect.left + rect.width / 2 - CARD_WIDTH / 2, EDGE), window.innerWidth - CARD_WIDTH - EDGE);
  return rect.top > ROOM_ABOVE ? { left, bottom: window.innerHeight - rect.top + GAP } : { left, top: rect.bottom + GAP };
}

/**
 * The wall's hover card. One card serves every tile: pointing at a tile, or
 * moving focus to it with the keyboard, shows who it is. The card repeats
 * what the tile's link already tells screen readers, so it is hidden from
 * them. Touch has no hover: a tap simply opens the profile.
 */
export function MosaicHover({ children }: { children: ReactNode }) {
  const [shown, setShown] = useState<{ facts: TileFacts; place: CSSProperties } | null>(null);

  function showFor(target: EventTarget) {
    const tile = target instanceof Element ? target.closest<HTMLElement>("[data-person]") : null;
    setShown(tile ? { facts: factsOf(tile), place: placeFor(tile) } : null);
  }

  // The card is placed for where the tile was; once the page scrolls, it would point at the wrong one.
  useEffect(() => {
    if (shown === null) {
      return;
    }
    const hide = () => setShown(null);
    window.addEventListener("scroll", hide, { passive: true, once: true });
    window.addEventListener("resize", hide, { once: true });
    return () => {
      window.removeEventListener("scroll", hide);
      window.removeEventListener("resize", hide);
    };
  }, [shown]);

  return (
    <div
      onPointerOver={(event) => {
        if (event.pointerType !== "touch") {
          showFor(event.target);
        }
      }}
      onPointerLeave={() => setShown(null)}
      onFocus={(event) => showFor(event.target)}
      onBlur={() => setShown(null)}
    >
      {children}
      {shown && (
        <div aria-hidden className={styles.card} style={shown.place}>
          <div className="flex flex-col gap-3 rounded-card border border-grout-strong bg-surface-2 p-4 shadow-glaze">
            <div className="flex items-center gap-3">
              <TileAvatar name={shown.facts.name} color={shown.facts.color} size="md" />
              <div className="flex min-w-0 flex-col">
                <p className="truncate text-md font-medium text-fg">{shown.facts.name}</p>
                <p className="truncate text-sm text-fg-muted">{shown.facts.title}</p>
              </div>
            </div>
            <div className="flex items-center justify-between gap-3 text-sm text-fg">
              <DepartmentChip name={shown.facts.department} hue={shown.facts.hue} />
              <span className="font-mono text-xs text-fg-muted">{shown.facts.code}</span>
            </div>
            <p className="text-sm text-fg-muted">
              Joined <span className="text-fg">{shown.facts.joined}</span> · {shown.facts.tenure}
            </p>
            {shown.facts.onNotice && (
              <Badge tone="warning" className="w-fit">
                <Clock aria-hidden />
                Serving notice
              </Badge>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
