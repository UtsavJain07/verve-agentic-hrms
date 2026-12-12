import { newIdempotencyKey } from "@/lib/api/request";

/*
 * Idempotency keys for creates. Sending the same body again (a retry after a
 * timeout, say) reuses its key, so the API answers with what it already
 * created instead of creating it twice; a changed body is a new request and
 * gets a new key. Once a create has succeeded its key is let go, so creating
 * an identical record on purpose later is a new request too.
 */

export interface IdempotencyKeys {
  /** The key for sending `body` to `target`. */
  keyFor(target: string, body: unknown): string;
  /** `body` was created: its next sending is a new request. */
  settled(target: string, body: unknown): void;
}

export function idempotencyKeys(): IdempotencyKeys {
  const keys = new Map<string, string>();
  const signature = (target: string, body: unknown) => `${target} ${JSON.stringify(body)}`;
  return {
    keyFor(target, body) {
      const known = keys.get(signature(target, body));
      if (known !== undefined) {
        return known;
      }
      const key = newIdempotencyKey();
      keys.set(signature(target, body), key);
      return key;
    },
    settled(target, body) {
      keys.delete(signature(target, body));
    },
  };
}
