import type { ReactNode } from "react";

import { PageProblem } from "@/components/feedback/page-problem";
import type { Permission } from "@/lib/api/types";
import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import type { Problem } from "@/lib/problem";
import { getViewer } from "@/lib/server/viewer";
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
 */
export async function PermissionGate({ permission, refusal, children }: PermissionGateProps) {
  const viewer = await getViewer();
  if (viewer === null) {
    return <PageProblem problem={SIGNED_OUT} />;
  }
  if (!can(viewer, permission)) {
    // The API's own problem type for a refusal, so this reads like any other 403.
    const forbidden: Problem = { type: "urn:verve:problem:forbidden", title: "This page is not part of your role", status: 403, detail: refusal };
    return <PageProblem problem={forbidden} />;
  }
  return children;
}
