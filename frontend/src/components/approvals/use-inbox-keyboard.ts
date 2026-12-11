import { useEffect, useEffectEvent } from "react";

import { inboxCommandFor, type InboxCommand } from "@/lib/approvals/keyboard";

/** Runs `onCommand` for A, R, J and K pressed anywhere on the page (see inboxCommandFor for when not). */
export function useInboxKeyboard(onCommand: (command: InboxCommand) => void, enabled: boolean): void {
  const handle = useEffectEvent((event: KeyboardEvent) => {
    const command = inboxCommandFor(event);
    if (command !== null) {
      event.preventDefault();
      onCommand(command);
    }
  });

  useEffect(() => {
    if (!enabled) {
      return;
    }
    const listener = (event: KeyboardEvent) => handle(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, [enabled]);
}
