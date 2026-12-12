import type { ReactNode } from "react";

import { PageProblem } from "@/components/feedback/page-problem";
import type { Permission } from "@/lib/api/types";
import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import type { Problem } from "@/lib/problem";
import { getViewer } from "@/lib/server/viewer";
import { roleRefusal } from "@/lib/session/refusal";
import { can } from "@/lib/session/viewer";

const SIGNED_OUT: Problem = {
  type: PROBLEM_TYPES.sessionExpired,
  title: "Your session has ended",
  status: 401,
  detail: "Sign in again to continue where you left off.",
};

interface PermissionGateProps {
  /** What the viewer's role must allow. */
  permission: Permission;
  /** The refusal in one sentence, such as "Only admins manage users." */
  refusal: string;
  children: ReactNode;
}

/**
 * Shows `children` only to viewers whose role allows `permission`; anyone
 * else gets a plain refusal with a way back. This is a courtesy rather than
 * the protection: the API refuses the same requests on its own. It reads the
 * session cookie, so pages render it inside a Suspense boundary and the rest
 * of the page can still be prerendered.
 *
 * It is for sections the server renders. A page part that runs in the
 * browser checks the role itself with RoleCheck instead (it explains why).
 */
export async function PermissionGate({ permission, refusal, children }: PermissionGateProps) {
  const viewer = await getViewer();
  if (viewer === null) {
    return <PageProblem problem={SIGNED_OUT} />;
  }
  if (!can(viewer, permission)) {
    return <PageProblem problem={roleRefusal(refusal)} />;
  }
  return children;
}
