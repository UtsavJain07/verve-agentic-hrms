/*
 * Where to go after signing in. The sign-in page receives it as `?next=`,
 * so anyone can craft a link with any value: only paths inside this site's
 * app area are followed, everything else falls back to the Command Center.
 * This closes the "open redirect" hole, where a trusted sign-in page would
 * forward people to a look-alike site.
 */

export const DEFAULT_NEXT_PATH = "/app";

/** Any made-up origin works: it only lets the URL parser resolve relative paths. */
const PARSE_BASE = "http://verve.invalid";

const CONTROL_CHARACTERS = /[\u0000-\u001f\u007f]/;

export function safeNextPath(raw: string | null | undefined): string {
  // "//host" and "/\host" are read by browsers as another site; backslashes never belong in our paths.
  if (!raw || raw.length > 2048 || !raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return DEFAULT_NEXT_PATH;
  }
  if (CONTROL_CHARACTERS.test(raw)) {
    return DEFAULT_NEXT_PATH;
  }
  let url: URL;
  try {
    url = new URL(raw, PARSE_BASE);
  } catch {
    return DEFAULT_NEXT_PATH;
  }
  // The parser has resolved any "/../" by now, so the area check sees the real destination.
  const inApp = url.pathname === "/app" || url.pathname.startsWith("/app/");
  if (url.origin !== PARSE_BASE || !inApp) {
    return DEFAULT_NEXT_PATH;
  }
  return `${url.pathname}${url.search}${url.hash}`;
}
