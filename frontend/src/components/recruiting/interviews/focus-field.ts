/** What can take focus inside a field. */
const CONTROLS = "input:not([type='hidden']), select, textarea, button";

/**
 * Moves focus to the field marked `data-field="<field>"` inside `form`: the
 * control itself, or the first control inside it (a group's first choice).
 * Forms use it to take people to the first problem when they submit.
 */
export function focusField(form: HTMLElement, field: string): void {
  const marked = form.querySelector<HTMLElement>(`[data-field="${field}"]`);
  const control = marked?.matches(CONTROLS) ? marked : marked?.querySelector<HTMLElement>(CONTROLS);
  control?.focus();
}
