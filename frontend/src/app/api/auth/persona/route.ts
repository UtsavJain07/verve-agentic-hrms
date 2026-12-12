import { z } from "@/lib/zod";

import { readSessionSecretOrNull } from "@/lib/server/config";
import { internalErrorProblem, invalidBodyProblem } from "@/lib/server/problems";
import { readJsonBody, signIn } from "@/lib/server/sign-in";

const personaBody = z.object({
  persona: z.enum(["priya", "arjun", "meera", "rohan", "kabir"]),
});

/**
 * POST /api/auth/persona {persona}: signs in as one of the demo people from
 * the role picker. The API only allows it in development, test and demo
 * setups (elsewhere it answers 404, which is passed through).
 */
export async function POST(request: Request): Promise<Response> {
  const secret = readSessionSecretOrNull();
  if (secret === null) {
    console.error("Sign-in is disabled: SESSION_SECRET is missing or shorter than 32 characters.");
    return internalErrorProblem();
  }
  const parsed = personaBody.safeParse(await readJsonBody(request));
  if (!parsed.success) {
    return invalidBodyProblem("Choose one of the demo people.");
  }
  return signIn(request, secret, "/auth/persona", parsed.data);
}
