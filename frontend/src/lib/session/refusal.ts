import type { Problem } from "@/lib/problem";

/**
 * What a page shows someone whose role does not include it, with the refusal
 * in one sentence (`detail`). It uses the API's own problem type for a
 * refusal, so it reads like any other 403.
 */
export function roleRefusal(detail: string): Problem {
  return { type: "urn:verve:problem:forbidden", title: "This page is not part of your role", status: 403, detail };
}
