import type { BankChangeStatus } from "./views";

/*
 * Changing the bank account pay goes to. The number is typed twice, checked
 * here, and sent once; the server keeps only its masked form (all but the
 * last four digits as X), and HR approves the change before pay moves.
 */

/** The API's limits: an account number of 9 to 18 digits, a reason of up to 200 characters. */
export const ACCOUNT_MIN = 9;
export const ACCOUNT_MAX = 18;
export const REASON_MAX = 200;

/** What the form sends. */
export interface BankChangeInput {
  accountNumber: string;
  reason: string | null;
}

/** The number without the spaces or dashes people type between groups of digits. */
export function accountDigits(typed: string): string {
  return typed.replace(/[\s-]/g, "");
}

/** What is wrong with a typed account number, or null when it will do. */
export function accountProblem(typed: string): string | null {
  const digits = accountDigits(typed);
  if (digits === "") {
    return "Enter the new account number.";
  }
  if (!/^\d+$/.test(digits)) {
    return "Use digits only: an account number has no letters.";
  }
  if (digits.length < ACCOUNT_MIN || digits.length > ACCOUNT_MAX) {
    return `An account number has ${ACCOUNT_MIN} to ${ACCOUNT_MAX} digits; this one has ${digits.length}.`;
  }
  return null;
}

/** What is wrong with the second typing, or null when it matches the first. */
export function confirmProblem(first: string, second: string): string | null {
  if (accountDigits(second) === "") {
    return "Type the number again, to be sure of it.";
  }
  return accountDigits(first) === accountDigits(second) ? null : "The two numbers do not match. Check both against your bank's papers.";
}

/** What is wrong with the reason, or null; the reason may be left out. */
export function reasonProblem(reason: string): string | null {
  return reason.trim().length > REASON_MAX ? `Keep the reason to ${REASON_MAX} characters.` : null;
}

/** The number as it will be kept: "XXXXXXXX1234". Shorter than five digits, nothing is shown. */
export function maskAccount(typed: string): string | null {
  const digits = accountDigits(typed);
  if (digits.length <= 4 || !/^\d+$/.test(digits)) {
    return null;
  }
  return `${"X".repeat(digits.length - 4)}${digits.slice(-4)}`;
}

/** The request as sent: the digits only, and no reason rather than an empty one. */
export function bankChangeInput(account: string, reason: string): BankChangeInput {
  const trimmed = reason.trim();
  return { accountNumber: accountDigits(account), reason: trimmed === "" ? null : trimmed };
}

export const BANK_CHANGE_STATUS_LABELS: Record<BankChangeStatus, string> = {
  pending: "Waiting for HR",
  approved: "Approved",
  rejected: "Not approved",
  cancelled: "Cancelled",
};
