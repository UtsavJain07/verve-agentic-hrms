import { api } from "@/lib/api/client";
import { unwrap } from "@/lib/api/request";
import type { Compensation } from "@/lib/api/types";
import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { ProblemError } from "@/lib/problem";

/*
 * The one request behind "Read pay and record why". It lives in its own
 * module so the API client is downloaded only when an admin actually asks,
 * not with every profile page.
 */

export type PayRead = { ok: true; revisions: Compensation[] } | { ok: false; message: string };

export async function readPayWithReason(employeeId: string, reason: string): Promise<PayRead> {
  try {
    const revisions = await unwrap(
      api.GET("/people/{employee_id}/compensation", {
        params: { path: { employee_id: employeeId }, query: { break_glass_reason: reason } },
      }),
    );
    return { ok: true, revisions };
  } catch (failure) {
    if (failure instanceof ProblemError && failure.problem.status === 401) {
      redirectToSignIn();
    }
    return {
      ok: false,
      message: failure instanceof ProblemError ? (failure.problem.detail ?? failure.problem.title) : "The pay could not be read.",
    };
  }
}
