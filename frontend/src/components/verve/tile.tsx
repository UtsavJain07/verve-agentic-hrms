"use client";

import type { ComponentProps, PointerEvent } from "react";

import { useReducedMotion } from "@/components/motion/reduced-motion";
import { cn } from "@/lib/utils";

/** The most a tile leans toward the pointer, in degrees. */
const TILT_DEGREES = 2;

export type TileAccent = "terracotta" | "marigold" | "jade" | "lapis" | "vermilion";

// Full class strings, so Tailwind can find them when it scans the source.
const ACCENT_CLASS: Record<TileAccent, string> = {
  terracotta: "[--tile-accent:var(--terracotta)]",
  marigold: "[--tile-accent:var(--marigold)]",
  jade: "[--tile-accent:var(--jade)]",
  lapis: "[--tile-accent:var(--lapis)]",
  vermilion: "[--tile-accent:var(--vermilion)]",
};

interface TileProps extends Omit<ComponentProps<"div">, "onPointerMove" | "onPointerLeave"> {
  /** "glazed" is a finished tile; "outline" is a slot for something still to come. */
  variant?: "glazed" | "outline";
  /** Lights the top edge and corner in an accent colour. */
  accent?: TileAccent;
  /** Lean toward a mouse pointer on hover. Glazed tiles only, never with reduced motion. */
  tilt?: boolean;
}

/** Writes the lean for a pointer at (x, y), each from -0.5 to 0.5 across the tile. */
function setTilt(element: HTMLElement, x: number, y: number) {
  element.style.setProperty("--tilt-x", `${(-y * 2 * TILT_DEGREES).toFixed(2)}deg`);
  element.style.setProperty("--tilt-y", `${(x * 2 * TILT_DEGREES).toFixed(2)}deg`);
}

/**
 * Verve's basic surface. A glazed tile has a highlight, a soft shadow and fine
 * grain; on hover it tilts up to 2° toward the mouse while a band of light
 * sweeps across it. The pointer only sets two CSS variables; the `tile-tilt`
 * utility eases toward them on the soft spring curve. Only transform and
 * opacity animate.
 */
export function Tile({ variant = "glazed", accent, tilt = true, className, children, ...props }: TileProps) {
  const reducedMotion = useReducedMotion();
  const canTilt = tilt && variant === "glazed" && !reducedMotion;

  function handlePointerMove(event: PointerEvent<HTMLDivElement>) {
    if (event.pointerType !== "mouse") return;
    const bounds = event.currentTarget.getBoundingClientRect();
    setTilt(
      event.currentTarget,
      (event.clientX - bounds.left) / bounds.width - 0.5,
      (event.clientY - bounds.top) / bounds.height - 0.5,
    );
  }

  function handlePointerLeave(event: PointerEvent<HTMLDivElement>) {
    setTilt(event.currentTarget, 0, 0);
  }

  return (
    <div
      data-variant={variant}
      className={cn("group/tile relative perspective-distant", className)}
      onPointerMove={canTilt ? handlePointerMove : undefined}
      onPointerLeave={canTilt ? handlePointerLeave : undefined}
      {...props}
    >
      <div
        className={cn(
          "relative h-full overflow-hidden rounded-card",
          variant === "glazed" ? "glaze" : "border border-dashed border-grout-strong",
          canTilt && "tile-tilt",
          accent && ACCENT_CLASS[accent],
        )}
      >
        {accent && (
          <>
            <span aria-hidden className="tile-glow pointer-events-none absolute inset-0" />
            <span aria-hidden className="tile-edge pointer-events-none absolute inset-x-6 top-0 h-px opacity-80" />
          </>
        )}
        {variant === "glazed" && (
          <span
            aria-hidden
            className="tile-sweep pointer-events-none absolute inset-y-0 left-0 w-1/2 -translate-x-full -skew-x-12 transition-transform duration-hero ease-out group-hover/tile:translate-x-[260%] motion-reduce:hidden"
          />
        )}
        <div className="relative flex h-full flex-col p-5 sm:p-6">{children}</div>
      </div>
    </div>
  );
}
