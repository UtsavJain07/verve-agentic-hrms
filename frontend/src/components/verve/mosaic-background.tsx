"use client";

import { useEffect, useRef, useState } from "react";

import { REDUCED_MOTION_QUERY } from "@/components/motion/reduced-motion";
import { cn } from "@/lib/utils";

import styles from "./mosaic-background.module.css";
import type { MosaicRenderer } from "./mosaic-renderer";

/**
 * - idle: not started yet (the CSS stand-in shows)
 * - running: drifting and following the cursor
 * - paused: scrolled out of view, or the tab is hidden
 * - static: one still frame, because the user prefers reduced motion
 */
export type MosaicState = "idle" | "running" | "paused" | "static";

/** Runs `task` when the browser is idle. Returns a function that cancels it. */
function whenIdle(task: () => void): () => void {
  // Safari has no idle callbacks; a short timeout after mount is a fair stand-in there.
  if (typeof window.requestIdleCallback === "function") {
    const handle = window.requestIdleCallback(task, { timeout: 1500 });
    return () => window.cancelIdleCallback(handle);
  }
  const handle = setTimeout(task, 200);
  return () => clearTimeout(handle);
}

/**
 * A slowly drifting field of glazed tiles that brighten and lift around the
 * cursor. Purely decorative. The drawing code loads only after the page has
 * painted and the browser is idle; it stops whenever the field is off screen
 * or the tab is hidden, and with reduced motion it draws one still frame.
 */
export function MosaicBackground({ className }: { className?: string }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [state, setState] = useState<MosaicState>("idle");

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) {
      return;
    }

    let renderer: MosaicRenderer | null = null;
    let disposed = false;
    let onScreen = true;
    const reducedMotion = window.matchMedia(REDUCED_MOTION_QUERY);

    /** Chooses between animating, pausing and a still frame from the current conditions. */
    function sync() {
      if (!renderer) {
        return;
      }
      if (reducedMotion.matches) {
        renderer.pause();
        renderer.drawStill();
        setState("static");
      } else if (onScreen && document.visibilityState === "visible") {
        renderer.play();
        setState("running");
      } else {
        renderer.pause();
        setState("paused");
      }
    }

    const cancelStart = whenIdle(() => {
      void import("./mosaic-renderer").then(({ createMosaicRenderer }) => {
        if (disposed) {
          return;
        }
        renderer = createMosaicRenderer(canvas);
        renderer?.resize();
        sync();
      });
    });

    const resizeObserver = new ResizeObserver(() => renderer?.resize());
    resizeObserver.observe(container);

    const visibilityObserver = new IntersectionObserver(([entry]) => {
      onScreen = entry?.isIntersecting ?? true;
      sync();
    });
    visibilityObserver.observe(container);

    // A theme switch changes data-theme on <html>; the canvas then re-reads its colours.
    const themeObserver = new MutationObserver(() => renderer?.refreshPalette());
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    // Only a mouse moves the glow: on touch screens a finger is busy scrolling.
    function handlePointerMove(event: PointerEvent) {
      if (event.pointerType === "mouse") {
        renderer?.pointerMoved(event.clientX, event.clientY);
      }
    }
    function handlePointerLeave() {
      renderer?.pointerLeft();
    }

    document.addEventListener("visibilitychange", sync);
    reducedMotion.addEventListener("change", sync);
    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    document.documentElement.addEventListener("pointerleave", handlePointerLeave);

    return () => {
      disposed = true;
      cancelStart();
      renderer?.destroy();
      resizeObserver.disconnect();
      visibilityObserver.disconnect();
      themeObserver.disconnect();
      document.removeEventListener("visibilitychange", sync);
      reducedMotion.removeEventListener("change", sync);
      window.removeEventListener("pointermove", handlePointerMove);
      document.documentElement.removeEventListener("pointerleave", handlePointerLeave);
    };
  }, []);

  return (
    <div
      ref={containerRef}
      aria-hidden
      data-testid="mosaic-background"
      data-state={state}
      className={cn(styles.field, className)}
    >
      <canvas ref={canvasRef} className={styles.canvas} />
    </div>
  );
}
