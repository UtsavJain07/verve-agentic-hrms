/*
 * Small text helpers for people's names and roles, shared by every page
 * that lists or shows a person.
 */

/** Up to two initials: the first letters of the first and last words ("Priya Nair" → "PN"). */
export function initialsOf(name: string): string {
  const words = name.trim().split(/\s+/u).filter(Boolean);
  const first = words[0]?.[0] ?? "";
  const last = words.length > 1 ? (words.at(-1)?.[0] ?? "") : "";
  return `${first}${last}`.toLocaleUpperCase();
}

/** The name to greet someone by: their preferred name if they gave one, else their first name. */
export function firstNameOf(name: string, preferredName?: string | null): string {
  return preferredName?.trim() || name.trim().split(/\s+/u)[0] || name;
}
