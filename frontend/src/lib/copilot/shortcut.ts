/*
 * ⌘J (Ctrl+J off Apple devices) opens and closes Vera's drawer on every app
 * page. It leaves fields that take typing alone, except Vera's own message
 * boxes, which carry COMPOSER_ATTRIBUTE so the shortcut still closes the
 * drawer from inside it. On Vera's own page it goes to the page's box.
 */

/** Vera's own page. */
export const VERA_PAGE = "/app/vera";

/** Marks Vera's message boxes: "drawer" or "page". */
export const COMPOSER_ATTRIBUTE = "data-copilot-composer";

/** True when the shortcut is pressed: ⌘J on Apple devices, Ctrl+J elsewhere. */
export function isCopilotShortcut(event: KeyboardEvent): boolean {
  return event.key.toLowerCase() === "j" && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey;
}

/** True for a field that takes typing, other than Vera's own message boxes. */
export function isOtherField(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement) || target.closest(`[${COMPOSER_ATTRIBUTE}]`)) {
    return false;
  }
  return target.isContentEditable || target.matches("input, textarea, select");
}
