import { cn } from "@/lib/utils";

import { GLYPH_TILES, warmTileColor } from "./glyph";

interface MosaicIllustrationProps {
  /**
   * "missing": the agent's slot is empty (nothing here).
   * "broken": the agent tile has slipped out of the grid (something failed).
   */
  variant: "missing" | "broken";
  className?: string;
}

/**
 * A small glyph for empty and error states. The warm tiles settle in one by
 * one; the agent's tile tells the story. Purely decorative: the heading next
 * to it says what happened.
 */
export function MosaicIllustration({ variant, className }: MosaicIllustrationProps) {
  return (
    <div aria-hidden className={cn("grid size-24 grid-cols-3 gap-1.5", className)}>
      {GLYPH_TILES.map((tile) => {
        if (!tile.agent) {
          return (
            <span
              key={`${tile.row}-${tile.col}`}
              className="enter-tile rounded-[5px] shadow-glaze"
              style={{ backgroundColor: warmTileColor(tile.warmth), "--stagger": tile.order }}
            />
          );
        }
        return variant === "missing" ? (
          <span
            key="agent"
            className="enter-tile rounded-[5px] border border-dashed border-grout-strong"
            style={{ "--stagger": tile.order }}
          />
        ) : (
          <span
            key="agent"
            className="enter-tile translate-x-1.5 translate-y-3 rotate-12 rounded-[5px] bg-vermilion shadow-glaze"
            style={{ "--stagger": tile.order }}
          />
        );
      })}
    </div>
  );
}
