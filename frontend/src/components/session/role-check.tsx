"use client";

import type { ReactNode } from "react";

import { PageProblem } from "@/components/feedback/page-problem";
import { useViewer } from "@/components/session/viewer-provider";
import type { Permission } from "@/lib/api/types";
import { roleRefusal } from "@/lib/session/refusal";
import { can } from "@/lib/session/viewer";

interface RoleCheckProps {
  /** What the viewer's role must allow. */
  permission: Permission;
  /** The refusal in one sentence, such as "Payroll is run by HR." */
  refusal: string;
  children: ReactNode;
}

/**
 * The permission check of a page part that runs in the browser: shows
 * `children` only to viewers whose role allows `permission`, and a plain
 * refusal with a way back to anyone else. Like PermissionGate, it is a
 * courtesy rather than the protection: the API refuses the same requests on
 * its own.
 *
 * Such a part goes straight into the page, never inside a <Suspense> section
 * that waits for the session cookie (as PermissionGate's does). The server
 * sends that kind of section after the rest of the page, and React can leave
 * a late section as plain HTML, its code not yet running, until someone
 * clicks in it; a browser part inside it would show its skeleton until then.
 * So the part waits for the viewer here instead, already in the browser.
 */
export function RoleCheck({ permission, refusal, children }: RoleCheckProps) {
  const viewer = useViewer();
  if (!can(viewer, permission)) {
    return <PageProblem problem={roleRefusal(refusal)} />;
  }
  return children;
}
