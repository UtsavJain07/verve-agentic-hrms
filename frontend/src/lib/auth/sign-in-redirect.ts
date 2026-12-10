/*
 * When the BFF answers 401, the session is over (it already tried to renew
 * it). The page then goes to the sign-in screen with a full navigation, which
 * also drops every cached answer of the previous session from memory.
 */

let redirecting = false;

/** The sign-in URL that returns to `path` afterwards. */
export function signInUrl(path: string, reason?: "expired"): string {
  const params = new URLSearchParams({ next: path });
  if (reason) {
    params.set("reason", reason);
  }
  return `/login?${params.toString()}`;
}

export function redirectToSignIn(): void {
  // Several requests can fail together; one navigation is enough.
  if (redirecting) {
    return;
  }
  redirecting = true;
  window.location.assign(signInUrl(`${window.location.pathname}${window.location.search}`, "expired"));
}
