import { cn } from "@/lib/utils";

import { AGENT_OFFSET, GLYPH_TILES, warmTileColor } from "./glyph";
import styles from "./logo.module.css";

/* Drawing units: 9 tiles of 8 with 2-unit grout and a 2-unit margin = 32. */
const TILE = 8;
const STEP = 10;
const MARGIN = 2;

interface LogoProps {
  /** Width and height in pixels. */
  size?: number;
  /** Accessible name. Ignored when `decorative` is set. */
  title?: string;
  /** Hide from assistive technology, for when a visible "Verve" label sits next to it. */
  decorative?: boolean;
  className?: string;
}

/**
 * The Verve mark: a 3×3 mosaic whose offset, glowing lapis tile is the agent.
 * Its tiles drop into place when it mounts (a plain fade under reduced motion).
 */
export function Logo({ size = 32, title = "Verve", decorative = false, className }: LogoProps) {
  return (
    <svg
      viewBox="0 0 32 32"
      width={size}
      height={size}
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : title}
      aria-hidden={decorative ? true : undefined}
      focusable="false"
      className={cn(styles.logo, className)}
    >
      {GLYPH_TILES.map((tile) => {
        const x = MARGIN + tile.col * STEP + (tile.agent ? AGENT_OFFSET.x * TILE : 0);
        const y = MARGIN + tile.row * STEP + (tile.agent ? AGENT_OFFSET.y * TILE : 0);
        return (
          <rect
            key={`${tile.row}-${tile.col}`}
            data-agent={tile.agent || undefined}
            x={x}
            y={y}
            width={TILE}
            height={TILE}
            rx={1.75}
            className={cn(styles.tile, tile.agent && styles.agent)}
            style={{ fill: tile.agent ? "var(--lapis)" : warmTileColor(tile.warmth), "--order": tile.order }}
          />
        );
      })}
    </svg>
  );
}
