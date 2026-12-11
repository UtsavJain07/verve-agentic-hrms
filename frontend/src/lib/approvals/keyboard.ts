/*
 * The inbox's keyboard flow: A approves, R rejects, J and K move to the next
 * and previous request. The keys work anywhere on the page except where
 * someone is typing or a dialog is open, so a note can contain any letter.
 */

export type InboxCommand = "approve" | "reject" | "next" | "previous";

const COMMANDS: Readonly<Record<string, InboxCommand>> = {
  a: "approve",
  r: "reject",
  j: "next",
  k: "previous",
};

/** Inputs that take no typing: a letter pressed on them can still be a command. */
const NOT_TYPED = new Set(["checkbox", "radio", "button", "submit", "reset", "range", "color", "file"]);

/** Whether keys pressed in `target` are someone typing. */
function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) {
    return false;
  }
  if (target instanceof HTMLInputElement) {
    return !NOT_TYPED.has(target.type);
  }
  if (target.closest("textarea, select, [contenteditable=''], [contenteditable='true']")) {
    return true;
  }
  return target.closest("[role='dialog'], [role='alertdialog']") !== null;
}

/** The command a key press asks for, or null when it is not one (or should be left alone). */
export function inboxCommandFor(event: Pick<KeyboardEvent, "key" | "altKey" | "ctrlKey" | "metaKey" | "defaultPrevented" | "target">): InboxCommand | null {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || isTyping(event.target)) {
    return null;
  }
  return COMMANDS[event.key.toLowerCase()] ?? null;
}

/** The index J or K moves to in a list of `count`; it stops at either end. */
export function stepIndex(index: number, command: "next" | "previous", count: number): number {
  if (count === 0) {
    return 0;
  }
  return command === "next" ? Math.min(count - 1, index + 1) : Math.max(0, index - 1);
}
