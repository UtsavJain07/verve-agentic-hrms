"use client";

import { useEffect, useRef } from "react";
import dynamic from "next/dynamic";

import { useShortcutLabel } from "@/components/command/command-launcher";
import { AgentMark } from "@/components/verve/agent-mark";
import { readMemory } from "@/lib/copilot/memory";
import { COMPOSER_ATTRIBUTE, VERA_PAGE, isCopilotShortcut, isOtherField } from "@/lib/copilot/shortcut";
import { useCopilotStore } from "@/lib/copilot/store";
import { cn } from "@/lib/utils";

const loadDrawer = () => import("./copilot-drawer");

/* The drawer's code (the conversation, its stream and its cards) loads the first time anyone asks for it. */
const CopilotDrawer = dynamic(loadDrawer, { ssr: false });

/** On Vera's page, ⌘J closes the drawer if it is open and puts focus in the page's message box. */
function focusPageComposer() {
  const box = document.querySelector<HTMLElement>(`[${COMPOSER_ATTRIBUTE}="page"]`);
  const { isOpen, close } = useCopilotStore.getState();
  if (isOpen) {
    // The drawer hands focus back as it closes: to the box, then.
    useCopilotStore.setState({ returnFocus: box });
    close();
  } else {
    box?.focus();
  }
}

/**
 * The topbar's "Ask Vera" button and the ⌘J / Ctrl+J shortcut, on every app
 * page: they open and close Vera's drawer. It stays tiny because every page
 * loads it; hovering or focusing it starts loading the drawer. Phones have no
 * room for it in the topbar: there Vera is in the account menu, and "Ask
 * Vera" in the palette. A dot says a proposal waits for the asker's approval; when the
 * tab remembers a run, the drawer's code loads with the page to watch it.
 */
export function CopilotLauncher() {
  const used = useCopilotStore((state) => state.used);
  const waiting = useCopilotStore((state) => state.waiting && !state.isOpen);
  const open = useCopilotStore((state) => state.open);
  const toggle = useCopilotStore((state) => state.toggle);
  const shortcut = useShortcutLabel("J");
  const button = useRef<HTMLButtonElement>(null);

  // A run this tab remembers may still wait for approval: after a reload, load the drawer (closed) to watch it, so the dot comes back.
  useEffect(() => {
    if (readMemory().lastRunId !== null) {
      useCopilotStore.setState({ used: true });
    }
  }, []);

  useEffect(() => {
    const launcher = button.current;
    function onKeyDown(event: KeyboardEvent) {
      if (!isCopilotShortcut(event) || isOtherField(event.target)) {
        return;
      }
      event.preventDefault();
      if (window.location.pathname === VERA_PAGE) {
        focusPageComposer();
      } else {
        toggle();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    // Until this runs, the shortcut does nothing: the browser tests wait for the mark before pressing it.
    launcher?.setAttribute("data-shortcut", "ready");
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      launcher?.removeAttribute("data-shortcut");
    };
  }, [toggle]);

  return (
    <>
      <button
        ref={button}
        type="button"
        onClick={(event) => (useCopilotStore.getState().isOpen ? toggle() : open(event.currentTarget))}
        onPointerEnter={() => void loadDrawer()}
        onFocus={() => void loadDrawer()}
        aria-haspopup="dialog"
        aria-keyshortcuts="Meta+J Control+J"
        data-testid="copilot-launcher"
        data-waiting={waiting ? "true" : undefined}
        className={cn(
          "relative hidden h-9 items-center gap-2 rounded-tile border border-grout bg-surface-1 px-2.5 text-md text-fg-muted sm:flex",
          "transition-colors duration-hover hover:border-grout-strong hover:text-fg",
        )}
      >
        <AgentMark className="mx-0.5 size-3" />
        <span className="sr-only xl:not-sr-only">Ask Vera</span>
        {waiting && <span className="sr-only">, a proposal waits for your approval</span>}
        <kbd className="ml-3 hidden rounded-[6px] border border-grout-strong px-1.5 font-mono text-[0.6875rem] text-fg-muted xl:inline">{shortcut}</kbd>
        {waiting && <span aria-hidden className="absolute -top-1 -right-1 size-2.5 rounded-full bg-marigold ring-2 ring-bg" />}
      </button>
      {used && <CopilotDrawer />}
    </>
  );
}
