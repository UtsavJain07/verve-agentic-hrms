import { createElement, type ComponentType, type ReactNode, type Ref } from "react";

/*
 * Motion without the animation: `m.*` components render their plain element,
 * and AnimatePresence shows its children as they are. Tests that check what
 * a component does (not how it moves) use this, so nothing waits for frames
 * that jsdom never paints.
 *
 *   vi.mock("motion/react", () => import("../../support/motion"));
 */

const MOTION_PROPS = new Set(["initial", "animate", "exit", "variants", "transition", "custom", "layout", "whileHover", "whileTap", "whileInView"]);

const components = new Map<string, ComponentType<Record<string, unknown>>>();

function plain(tag: string): ComponentType<Record<string, unknown>> {
  let component = components.get(tag);
  if (!component) {
    component = function Plain({ ref, ...props }: Record<string, unknown> & { ref?: Ref<Element> }) {
      const kept = Object.fromEntries(Object.entries(props).filter(([name]) => !MOTION_PROPS.has(name)));
      return createElement(tag, { ...kept, ref });
    };
    components.set(tag, component);
  }
  return component;
}

export const m = new Proxy({}, { get: (_target, tag: string) => plain(tag) }) as Record<string, ComponentType<Record<string, unknown>>>;
export const motion = m;

export function AnimatePresence({ children }: { children?: ReactNode }) {
  return children;
}

export function LazyMotion({ children }: { children?: ReactNode }) {
  return children;
}

export function MotionConfig({ children }: { children?: ReactNode }) {
  return children;
}

export const domAnimation = {};
