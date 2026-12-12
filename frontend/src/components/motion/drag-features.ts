import { domMax } from "motion/react";

/*
 * Motion's full feature set: everything in features.ts plus dragging and
 * layout animation (shared layout ids, siblings reflowing). It is larger, so
 * only views that drag load it, and only once they are on screen, through
 * their own LazyMotion; every other page keeps the lighter set.
 */
export default domMax;
