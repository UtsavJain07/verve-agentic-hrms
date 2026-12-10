/*
 * Signing out: the BFF revokes the session at the API and clears the cookie.
 * Then a full page load of the sign-in screen drops everything the previous
 * session had cached in memory.
 */
export async function signOut(): Promise<void> {
  try {
    await fetch("/api/auth/logout", { method: "POST", headers: { "x-verve-csrf": "1" } });
  } catch {
    // Unreachable server: the sign-in page still loads, and the next sign-in replaces the session.
  }
  // A full page load on purpose: client-side navigation would keep the old session's data in memory.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- see the line above
  window.location.assign("/login");
}
