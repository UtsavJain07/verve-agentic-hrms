import "server-only";

import { createCipheriv, createDecipheriv, hkdfSync, randomBytes } from "node:crypto";

/*
 * Sealing: turning a small JSON value into an opaque string that only this
 * server can open, and that nobody can change without it noticing.
 *
 * - Encryption is AES-256-GCM. GCM both hides the content and adds a 16-byte
 *   authentication tag, so a single flipped bit makes unsealing fail.
 * - The 256-bit key is derived from the secret with HKDF-SHA256, so the
 *   secret itself is never used directly as a key, and a different "info"
 *   label would give an unrelated key for any future purpose.
 * - Every seal gets a fresh random 12-byte IV (nonce): sealing the same value
 *   twice gives two different strings.
 * - The purpose (for example the cookie name) is bound in as associated data,
 *   so a value sealed for one purpose cannot be replayed as another.
 *
 * Layout: "v1." + base64url(iv ‖ ciphertext ‖ tag)
 */

const ALGORITHM = "aes-256-gcm";
const KEY_BYTES = 32;
const IV_BYTES = 12;
const TAG_BYTES = 16;
const FORMAT_PREFIX = "v1.";

/** HKDF inputs. The salt is fixed on purpose: the secret already carries the randomness. */
const HKDF_SALT = "verve-bff";
const HKDF_INFO = "verve-session-v1";

/** Derivation is cheap, but every request needs the key, so the last one is kept. */
let cachedKey: { secret: string; key: Buffer } | null = null;

export function deriveSealKey(secret: string): Buffer {
  if (cachedKey?.secret !== secret) {
    cachedKey = { secret, key: Buffer.from(hkdfSync("sha256", secret, HKDF_SALT, HKDF_INFO, KEY_BYTES)) };
  }
  return cachedKey.key;
}

/** Encrypts and authenticates `value` (anything JSON can hold) for `purpose`. */
export function seal(value: unknown, secret: string, purpose: string): string {
  const iv = randomBytes(IV_BYTES);
  const cipher = createCipheriv(ALGORITHM, deriveSealKey(secret), iv, { authTagLength: TAG_BYTES });
  cipher.setAAD(Buffer.from(purpose, "utf8"));
  const ciphertext = Buffer.concat([cipher.update(JSON.stringify(value), "utf8"), cipher.final()]);
  return FORMAT_PREFIX + Buffer.concat([iv, ciphertext, cipher.getAuthTag()]).toString("base64url");
}

/**
 * Opens a sealed string. Returns null for anything that was not sealed by
 * this secret for this purpose: tampered, truncated, another key, or garbage.
 * It never throws, so callers treat a bad cookie exactly like a missing one.
 */
export function unseal(sealed: string, secret: string, purpose: string): unknown {
  if (!sealed.startsWith(FORMAT_PREFIX)) {
    return null;
  }
  const raw = Buffer.from(sealed.slice(FORMAT_PREFIX.length), "base64url");
  if (raw.length <= IV_BYTES + TAG_BYTES) {
    return null;
  }
  try {
    const iv = raw.subarray(0, IV_BYTES);
    const tag = raw.subarray(raw.length - TAG_BYTES);
    const ciphertext = raw.subarray(IV_BYTES, raw.length - TAG_BYTES);
    const decipher = createDecipheriv(ALGORITHM, deriveSealKey(secret), iv, { authTagLength: TAG_BYTES });
    decipher.setAAD(Buffer.from(purpose, "utf8"));
    decipher.setAuthTag(tag);
    const plaintext = Buffer.concat([decipher.update(ciphertext), decipher.final()]).toString("utf8");
    return JSON.parse(plaintext) as unknown;
  } catch {
    // A failed tag check or broken JSON: either way, not ours.
    return null;
  }
}
