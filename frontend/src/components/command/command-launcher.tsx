"use client";

import { useEffect, useSyncExternalStore } from "react";
import dynamic from "next/dynamic";
import { Search } from "lucide-react";

import { cn } from "@/lib/utils";

import { usePaletteStore } from "./palette-store";

const loadPalette = () => import("./command-palette");

/* The palette's code (cmdk and its dialog) loads the first time anyone asks for it. */
const CommandPalette = dynamic(loadPalette, { ssr: false });

const noSubscription = () => () => {};
const isApple = () => /mac|iphone|ipad/i.test(navigator.userAgent);

/**
 * How to write the shortcut for `letter` on this device: "⌘K" on Apple
 * devices, "Ctrl K" elsewhere. The server, which cannot know, writes "⌘K".
 */
export function useShortcutLabel(letter: string): string {
  return useSyncExternalStore(noSubscription, () => (isApple() ? `⌘${letter}` : `Ctrl ${letter}`), () => `⌘${letter}`);
}

/** True when the shortcut is pressed: ⌘K on Apple devices, Ctrl+K elsewhere. */
function isPaletteShortcut(event: KeyboardEvent): boolean {
  return event.key.toLowerCase() === "k" && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey;
}

/**
 * The topbar's search button, and the ⌘K / Ctrl+K shortcut, which work on
 * every app page. Hovering or focusing the button starts loading the
 * palette, so it is usually ready by the time it is clicked.
 */
export function CommandLauncher({ className }: { className?: string }) {
  const used = usePaletteStore((state) => state.used);
  const setOpen = usePaletteStore((state) => state.setOpen);
  const toggle = usePaletteStore((state) => state.toggle);
  const shortcut = useShortcutLabel("K");

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (isPaletteShortcut(event)) {
        event.preventDefault();
        toggle();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [toggle]);

  return (
    <>
      <button
        type="button"
        onClick={(event) => setOpen(true, event.currentTarget)}
        onPointerEnter={() => void loadPalette()}
        onFocus={() => void loadPalette()}
        aria-haspopup="dialog"
        aria-keyshortcuts="Meta+K Control+K"
        className={cn(
          "flex h-9 items-center gap-2 rounded-tile border border-grout bg-surface-1 px-2.5 text-md text-fg-muted",
          "transition-colors duration-hover hover:border-grout-strong hover:text-fg",
          className,
        )}
      >
        <Search aria-hidden className="size-4" strokeWidth={1.75} />
        <span className="sr-only sm:not-sr-only">Search people and pages</span>
        <kbd className="ml-3 hidden rounded-[6px] border border-grout-strong px-1.5 font-mono text-[0.6875rem] text-fg-muted sm:inline">
          {shortcut}
        </kbd>
      </button>
      {used && <CommandPalette />}
    </>
  );
}
