import { can, type Viewer } from "@/lib/session/viewer";

import type { GoalScope } from "./types";

/*
 * What the performance pages offer a viewer. These only shape the interface;
 * the API decides every request on its own (and says per goal, review and
 * 9-box tile what the viewer may do with it).
 */

/** The goal lists a viewer can switch between: their own; their team's if they may lead one; everyone's for HR and admins. */
export function goalScopes(viewer: Viewer): GoalScope[] {
  const scopes: GoalScope[] = ["mine"];
  if (viewer.role !== "employee") {
    scopes.push("team");
  }
  if (can(viewer, "performance.manage") || viewer.role === "admin") {
    scopes.push("all");
  }
  return scopes;
}

/** HR runs the review cycles: creates, starts and closes them. */
export function managesCycles(viewer: Viewer): boolean {
  return can(viewer, "performance.manage");
}

/** Managers, HR and admins calibrate on the 9-box. */
export function calibrates(viewer: Viewer): boolean {
  return can(viewer, "performance.calibrate");
}
