import type { InfiniteData } from "@tanstack/react-query";

import type { AdminUser, AdminUserUpdate, AdminUsersPage } from "@/lib/api/types";
import type { Problem } from "@/lib/problem";
import { ROLE_LABELS } from "@/lib/session/viewer";

/*
 * Rules of the "Users and roles" page that do not need React: names, the
 * words for a change or a failure, and how the cached list is patched while a
 * change is on its way to the API.
 */

export type UsersPages = InfiniteData<AdminUsersPage, string | null>;

/** A user by their name when they are an employee, otherwise by their sign-in email. */
export function userName(user: Pick<AdminUser, "email" | "employee">): string {
  return user.employee?.name ?? user.email;
}

/** The cached list with one user replaced by `update(user)`; every other user and page is kept as it was. */
export function withUpdatedUser<PageParam>(
  data: InfiniteData<AdminUsersPage, PageParam> | undefined,
  userId: string,
  update: (user: AdminUser) => AdminUser,
): InfiniteData<AdminUsersPage, PageParam> | undefined {
  if (data === undefined) {
    return undefined;
  }
  return {
    ...data,
    pages: data.pages.map((page) => ({
      ...page,
      items: page.items.map((user) => (user.id === userId ? update(user) : user)),
    })),
  };
}

/** What a change did, for the confirmation: "Arjun Mehta now has the HR role." */
export function describeUserChange(name: string, change: AdminUserUpdate): string {
  const sentences: string[] = [];
  if (change.role) {
    sentences.push(`${name} now has the ${ROLE_LABELS[change.role]} role.`);
  }
  if (change.is_active === false) {
    sentences.push(`${name} can no longer sign in, and their sessions have ended.`);
  } else if (change.is_active === true) {
    sentences.push(`${name} can sign in again.`);
  }
  return sentences.join(" ") || `${name} is unchanged.`;
}

/** Why a change did not happen, in words the admin can act on. */
export function updateFailureMessage(problem: Problem | null, name: string): string {
  if (problem === null) {
    return `${name} was not changed. Try again in a moment.`;
  }
  if (problem.status === 412 || problem.status === 428) {
    return `Someone changed ${name} just now. The list has been refreshed: check it and try again.`;
  }
  return problem.detail ?? `${name} was not changed: ${problem.title}.`;
}

const MINUTE_MS = 60_000;
const RELATIVE = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const LONG_AGO = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium" });

function capitalized(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** When someone last signed in, in words: "Never", "Just now", "5 minutes ago", "Yesterday", or a date after a week. */
export function lastSignInText(timestamp: string | null, now: number): string {
  if (timestamp === null) {
    return "Never";
  }
  const at = Date.parse(timestamp);
  if (Number.isNaN(at)) {
    return "Unknown";
  }
  const minutes = Math.floor((now - at) / MINUTE_MS);
  if (minutes < 1) {
    return "Just now";
  }
  if (minutes < 60) {
    return capitalized(RELATIVE.format(-minutes, "minute"));
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return capitalized(RELATIVE.format(-hours, "hour"));
  }
  const days = Math.floor(hours / 24);
  return days < 7 ? capitalized(RELATIVE.format(-days, "day")) : LONG_AGO.format(at);
}
