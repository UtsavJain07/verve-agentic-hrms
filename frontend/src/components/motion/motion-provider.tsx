"use client";

import type { ReactNode } from "react";
import { LazyMotion, MotionConfig } from "motion/react";

import { springs } from "./presets";

const loadFeatures = () => import("./features").then((module) => module.default);

/**
 * Motion setup for any part of the page that uses `m.*` components. It wraps
 * only those parts (not the whole app), so pages without them ship no Motion
 * code at all.
 * - LazyMotion with `strict` only allows the lightweight `m.*` components, and
 *   it loads the animation features asynchronously.
 * - `reducedMotion="user"` makes every Motion animation honour the OS setting:
 *   movement is skipped and only opacity still animates.
 */
export function MotionProvider({ children }: { children: ReactNode }) {
  return (
    <LazyMotion features={loadFeatures} strict>
      <MotionConfig reducedMotion="user" transition={springs.tile}>
        {children}
      </MotionConfig>
    </LazyMotion>
  );
}
