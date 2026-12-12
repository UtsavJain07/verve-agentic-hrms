import { z } from "@/lib/zod";

import { readSessionSecretOrNull } from "@/lib/server/config";
import { internalErrorProblem, invalidBodyProblem } from "@/lib/server/problems";
import { readJsonBody, signIn } from "@/lib/server/sign-in";

/** The limits match the API's LoginRequest, so obviously bad input never leaves this server. */
const loginBody = z.object({
  email: z.string().trim().min(1).max(254),
  password: z.string().min(1).max(128),
});

/**
 * POST /api/auth/login {email, password}: signs in with a password. Answers
 * with who signed in and sets the session cookie; never returns a token.
 * The CSRF checks in src/proxy.ts run first.
 */
export async function POST(request: Request): Promise<Response> {
  const secret = readSessionSecretOrNull();
  if (secret === null) {
    console.error("Sign-in is disabled: SESSION_SECRET is missing or shorter than 32 characters.");
    return internalErrorProblem();
  }
  const parsed = loginBody.safeParse(await readJsonBody(request));
  if (!parsed.success) {
    return invalidBodyProblem("Send an email address and a password.");
  }
  return signIn(request, secret, "/auth/login", parsed.data);
}
