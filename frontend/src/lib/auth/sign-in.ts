import { OFFLINE_PROBLEM } from "@/lib/api/request";
import type { Me, Persona } from "@/lib/api/types";
import { isProblem, type Problem } from "@/lib/problem";

/*
 * Signing in from the browser. Both ways go to this web app's own auth
 * routes, which talk to the API and keep the tokens in an httpOnly cookie;
 * the browser only ever learns who signed in.
 */

export type SignInResult =
  | { ok: true; me: Me }
  | { ok: false; problem: Problem; /** From Retry-After, when the server asked to wait. */ retryAfterSeconds: number | null };

/** Seconds to wait from a Retry-After value (seconds, or an HTTP date); null when absent or unreadable. */
export function parseRetryAfter(value: string | null, now: number = Date.now()): number | null {
  if (value === null || value.trim() === "") {
    return null;
  }
  const seconds = Number(value);
  if (Number.isFinite(seconds)) {
    return Math.max(0, Math.ceil(seconds));
  }
  const date = Date.parse(value);
  return Number.isNaN(date) ? null : Math.max(0, Math.ceil((date - now) / 1000));
}

async function postSignIn(path: string, body: unknown): Promise<SignInResult> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      // The CSRF header: the BFF refuses changes without it.
      headers: { "content-type": "application/json", "x-verve-csrf": "1" },
      body: JSON.stringify(body),
    });
  } catch {
    return { ok: false, problem: OFFLINE_PROBLEM, retryAfterSeconds: null };
  }
  if (response.ok) {
    return { ok: true, me: (await response.json()) as Me };
  }
  const answer: unknown = await response.json().catch(() => null);
  return {
    ok: false,
    problem: isProblem(answer) ? answer : { type: "about:blank", title: "Sign-in failed", status: response.status },
    retryAfterSeconds: parseRetryAfter(response.headers.get("retry-after")),
  };
}

export function signInWithPassword(email: string, password: string): Promise<SignInResult> {
  return postSignIn("/api/auth/login", { email, password });
}

export function signInAsPersona(persona: Persona): Promise<SignInResult> {
  return postSignIn("/api/auth/persona", { persona });
}

/** "45 seconds", "2 minutes". */
function waitText(seconds: number): string {
  if (seconds < 90) {
    return `${seconds} second${seconds === 1 ? "" : "s"}`;
  }
  const minutes = Math.ceil(seconds / 60);
  return `${minutes} minute${minutes === 1 ? "" : "s"}`;
}

/** What to tell the person when signing in failed, in plain words. */
export function signInErrorMessage(result: Extract<SignInResult, { ok: false }>): string {
  const { problem, retryAfterSeconds } = result;
  switch (problem.status) {
    case 0:
      return problem.detail ?? "The browser could not reach Verve.";
    case 401:
      return "That email and password don't match an account. Check them and try again.";
    case 404:
      return "Signing in as a demo person is turned off on this server.";
    case 422:
      return "Enter an email address and a password.";
    case 429:
      return retryAfterSeconds === null
        ? "Too many sign-in attempts. Wait a little, then try again."
        : `Too many sign-in attempts. Try again in ${waitText(retryAfterSeconds)}.`;
    case 500:
      return "Signing in is not available: this server is not set up for sessions yet.";
    case 502:
    case 503:
      return "Verve's API is unreachable right now. Try again in a moment.";
    default:
      return problem.detail ?? problem.title;
  }
}
