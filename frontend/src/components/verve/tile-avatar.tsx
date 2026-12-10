import type { CSSProperties } from "react";

import { initialsOf } from "@/lib/people/names";
import { inkOn, safeTileColor } from "@/lib/people/tile-color";
import { cn } from "@/lib/utils";

import styles from "./tile-avatar.module.css";

// Full class strings, so Tailwind finds them when it scans the source.
const SIZES = {
  xs: "size-6 rounded-[6px] text-[0.625rem]",
  sm: "size-8 rounded-[7px] text-xs",
  md: "size-10 rounded-tile text-sm",
  lg: "size-14 rounded-tile text-lg",
  xl: "size-24 rounded-card text-3xl",
} as const;

export type TileAvatarSize = keyof typeof SIZES;

interface TileAvatarProps {
  name: string;
  /** The person's tile colour from the API (#rrggbb). */
  color: string;
  size?: TileAvatarSize;
  /** Build the tile from four flying pieces (the sign-in cards). */
  assemble?: boolean;
  /** With `assemble`: this avatar's place in a row, so neighbours assemble one after another. */
  order?: number;
  className?: string;
}

/**
 * A person as a glazed tile with their initials. Decorative: the name always
 * appears next to it in text, so assistive technology skips the tile.
 */
export function TileAvatar({ name, color, size = "md", assemble = false, order = 0, className }: TileAvatarProps) {
  const tile = safeTileColor(color);
  const style: CSSProperties = { "--tile": tile, "--ink": inkOn(tile), "--delay": order };
  return (
    <span aria-hidden className={cn(styles.avatar, assemble && styles.assemble, SIZES[size], className)} style={style}>
      {assemble && (
        <>
          <span className={styles.piece} />
          <span className={styles.piece} />
          <span className={styles.piece} />
          <span className={styles.piece} />
        </>
      )}
      <span className={styles.face}>{initialsOf(name)}</span>
    </span>
  );
}
