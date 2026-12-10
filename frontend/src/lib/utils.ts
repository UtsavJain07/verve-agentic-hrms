import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/*
 * tailwind-merge only knows Tailwind's default scale names. Registering
 * Verve's own names lets it settle conflicts such as `rounded-tile` against a
 * `rounded-card` passed in by a caller (the later class wins).
 */
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      radius: ["tile", "card", "chip"],
      shadow: ["glaze"],
      spacing: ["grout"],
      ease: ["snappy", "tile", "soft"],
    },
    classGroups: {
      duration: [{ duration: ["hover", "ui", "enter", "hero"] }],
    },
  },
});

/** Joins class names, dropping falsy values and resolving Tailwind conflicts. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
