"use client";

import { useEffect, useRef, type CSSProperties } from "react";

import { useReducedMotion } from "@/components/motion/reduced-motion";
import { cn } from "@/lib/utils";

import { GLYPH_TILES, warmTileColor, type GlyphTile } from "./glyph";
import styles from "./hero-glyph.module.css";

/**
 * Where a tile flies in from: outward from the centre column, from above,
 * turned a little. Offsets are fractions of the tile's own size.
 */
function scatterFrom(tile: GlyphTile): CSSProperties {
  const cell = tile.row * 3 + tile.col;
  const turn = (cell % 2 === 0 ? 1 : -1) * (8 + ((cell * 7) % 11));
  return {
    "--from-x": `${(tile.col - 1) * 70}%`,
    "--from-y": `${(tile.row - 1) * 50 - 110}%`,
    "--from-rotate": `${turn}deg`,
  };
}

/** How far a tile follows the pointer: the agent floats highest, so it moves the most. */
function depthOf(tile: GlyphTile): number {
  return tile.agent ? 2.4 : 0.7 + tile.warmth * 0.8;
}

/**
 * The Verve glyph at poster size for the landing hero: it assembles itself on
 * load, then its tiles drift with the mouse at different depths. The pointer
 * only sets two CSS variables; each tile's depth and easing live in CSS.
 * Decorative: the headline beside it carries the meaning.
 */
export function HeroGlyph({ className }: { className?: string }) {
  const glyphRef = useRef<HTMLDivElement>(null);
  const reducedMotion = useReducedMotion();

  useEffect(() => {
    const glyph = glyphRef.current;
    if (!glyph || reducedMotion) {
      return;
    }
    // The pointer across the viewport, from -1 to 1 on each axis.
    function handlePointerMove(event: PointerEvent) {
      if (event.pointerType !== "mouse") {
        return;
      }
      glyph?.style.setProperty("--pointer-x", ((event.clientX / window.innerWidth) * 2 - 1).toFixed(3));
      glyph?.style.setProperty("--pointer-y", ((event.clientY / window.innerHeight) * 2 - 1).toFixed(3));
    }
    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      glyph.style.removeProperty("--pointer-x");
      glyph.style.removeProperty("--pointer-y");
    };
  }, [reducedMotion]);

  return (
    <div ref={glyphRef} aria-hidden className={cn(styles.glyph, className)}>
      {GLYPH_TILES.map((tile) => (
        // The slot follows the pointer while the tile inside it assembles, so the two motions never fight.
        <div key={`${tile.row}-${tile.col}`} className={styles.slot} style={{ "--depth": depthOf(tile) }}>
          <div
            className={cn("glaze", styles.tile, tile.agent && styles.agent)}
            style={{
              ...scatterFrom(tile),
              "--order": tile.order,
              backgroundColor: tile.agent ? undefined : warmTileColor(tile.warmth),
            }}
          />
        </div>
      ))}
    </div>
  );
}
