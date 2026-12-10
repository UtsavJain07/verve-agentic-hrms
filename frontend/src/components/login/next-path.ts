import { safeNextPath } from "@/lib/auth/next-path";

/** Where to go after signing in: the page that sent the visitor here, if it is safe to return to. */
export function nextPathFromLocation(): string {
  return safeNextPath(new URLSearchParams(window.location.search).get("next"));
}
