import "server-only";

import { z } from "@/lib/zod";

import type { TokenPair } from "@/lib/api/types";
import { viewerFromMe, type Viewer } from "@/lib/session/viewer";

import { seal, unseal } from "./seal";

/*
 * The signed-in session, kept in one httpOnly cookie. Its value is sealed
 * (encrypted and authenticated, see seal.ts), so browser JavaScript can never
 * read the tokens inside, and nobody can edit the cookie without it being
 * rejected.
 *
 * What it holds:
 *   access   the short-lived access token (about 15 minutes) and its expiry
 *   refresh  the long-lived refresh token (about 7 days) and its expiry
 *   viewer   who is signed in, without any token (see lib/session/viewer.ts)
 */

export const SESSION_COOKIE = "verve_session";

export interface SessionToken {
  value: string;
  /** Epoch milliseconds. */
  expiresAt: number;
}

export interface Session {
  access: SessionToken;
  refresh: SessionToken;
  viewer: Viewer;
}

/** The shape a cookie must have after unsealing; anything else is treated as no session. */
const sessionSchema = z.object({
  access: z.object({ value: z.string().min(1), expiresAt: z.number() }),
  refresh: z.object({ value: z.string().min(1), expiresAt: z.number() }),
  viewer: z.object({
    userId: z.string(),
    email: z.string(),
    role: z.enum(["employee", "manager", "hr", "admin"]),
    permissions: z.array(z.string()),
    employee: z
      .object({ id: z.string(), code: z.string(), name: z.string(), title: z.string(), tileColor: z.string() })
      .nullable(),
  }),
});

/** Builds a session from the API's answer to a sign-in or a refresh. */
export function sessionFromTokenPair(pair: TokenPair): Session {
  return {
    access: { value: pair.access_token, expiresAt: Date.parse(pair.access_expires_at) },
    refresh: { value: pair.refresh_token, expiresAt: Date.parse(pair.refresh_expires_at) },
    viewer: viewerFromMe(pair.user),
  };
}

export function sealSession(session: Session, secret: string): string {
  return seal(session, secret, SESSION_COOKIE);
}

/** Opens a cookie value; null when it is missing, forged, from another secret or malformed. */
export function unsealSession(sealed: string | undefined | null, secret: string): Session | null {
  if (!sealed) {
    return null;
  }
  const parsed = sessionSchema.safeParse(unseal(sealed, secret, SESSION_COOKIE));
  // The permission names were written by this server from the API's answer, so the cast only narrows strings.
  return parsed.success ? (parsed.data as Session) : null;
}

/** A session can still be refreshed until its refresh token expires. */
export function isSessionAlive(session: Session, now: number = Date.now()): boolean {
  return session.refresh.expiresAt > now;
}

/**
 * The access token is treated as expired a little early, so a request never
 * leaves with a token that dies on the way to the API.
 */
const ACCESS_EXPIRY_MARGIN_MS = 10_000;

export function needsRefresh(session: Session, now: number = Date.now()): boolean {
  return session.access.expiresAt - ACCESS_EXPIRY_MARGIN_MS <= now;
}
