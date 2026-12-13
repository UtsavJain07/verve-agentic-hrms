import { parseRetryAfter } from "@/lib/auth/sign-in";
import { isProblem } from "@/lib/problem";

import { applyBody, type ApplyAnswer, type ApplyValues } from "./apply";

/** The careers form's route, through this web app's proxy like every change. */
export const APPLY_PATH = "/api/proxy/careers/apply";

/**
 * Sends an application from the browser as multipart form data (the file
 * cannot travel as JSON), with the CSRF header the proxy asks of every
 * change. The browser sets the multipart boundary itself, so no content type
 * is given. Never throws: a request that got no answer reports status 0.
 */
export async function sendApplication(jobId: string, values: ApplyValues): Promise<ApplyAnswer> {
  let response: Response;
  try {
    response = await fetch(APPLY_PATH, {
      method: "POST",
      headers: { accept: "application/json", "x-verve-csrf": "1" },
      body: applyBody(jobId, values),
    });
  } catch {
    return { status: 0, problem: null, retryAfterSeconds: null };
  }
  if (response.ok) {
    return { status: response.status, problem: null, retryAfterSeconds: null };
  }
  const answer: unknown = await response.json().catch(() => null);
  return {
    status: response.status,
    problem: isProblem(answer) ? answer : null,
    retryAfterSeconds: parseRetryAfter(response.headers.get("retry-after")),
  };
}
