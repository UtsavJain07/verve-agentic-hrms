"use client";

import { useRef, useState, useTransition } from "react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { problemStatus, unwrap } from "@/lib/api/request";
import type { AccessToken, AccessTokenCreate, CreatedAccessToken, McpScopeInfo } from "@/lib/api/types";
import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { ACTIVE_TOKEN_LIMIT } from "@/lib/settings/tokens";

/* The form and the reveal load when first wanted; opening the form fetches the reveal too, so it is ready. */
const loadReveal = () => import("./reveal-once");
const CreateTokenDialog = dynamic(() => import("./create-token-dialog"), { ssr: false });
const RevealOnce = dynamic(loadReveal, { ssr: false });

export interface CreateTokenControlProps {
  /** The scopes from GET /me/mcp, for the viewer's role. */
  scopes: McpScopeInfo[];
  /** How many tokens work now: at the limit, a new one has to wait until one is revoked. */
  activeCount: number;
}

/**
 * The token's text, between the API's answer and the reveal: the reveal
 * keeps it in its own state as it opens, and this control drops its copy at
 * once (`text` becomes null), so the text lives in the reveal alone.
 */
interface Revealing {
  record: AccessToken;
  text: string | null;
}

/** Sends the new token's request; a refused one throws, and an ended session goes to sign-in first. */
async function createToken(body: AccessTokenCreate, idempotencyKey: string): Promise<CreatedAccessToken> {
  try {
    return await unwrap(api.POST("/me/tokens", { params: { header: { "Idempotency-Key": idempotencyKey } }, body }));
  } catch (error) {
    if (problemStatus(error) === 401) {
      redirectToSignIn();
    }
    throw error;
  }
}

/**
 * "Create token": the form, then the one-time reveal of what it created,
 * then the list read again on the server so the new token shows in it. The
 * token's text never touches the query cache: the request is a plain call,
 * not a mutation whose result TanStack Query would keep.
 */
export default function CreateTokenControl({ scopes, activeCount }: CreateTokenControlProps) {
  const router = useRouter();
  const [, startRefresh] = useTransition();
  const [creating, setCreating] = useState(false);
  const [revealing, setRevealing] = useState<Revealing | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const full = activeCount >= ACTIVE_TOKEN_LIMIT;

  function open() {
    void loadReveal();
    setCreating(true);
  }

  function created(result: CreatedAccessToken) {
    setCreating(false);
    setRevealing({ record: result.access_token, text: result.token });
    startRefresh(() => router.refresh());
  }

  return (
    <div className="flex flex-col items-end gap-1.5">
      <Button ref={trigger} type="button" onClick={open} disabled={full} aria-describedby={full ? "token-limit-note" : undefined} data-testid="create-token">
        <Plus aria-hidden />
        Create token
      </Button>
      {full && (
        <p id="token-limit-note" className="max-w-xs text-right text-sm text-fg-muted">
          You have {ACTIVE_TOKEN_LIMIT} active tokens. Revoke one to create another.
        </p>
      )}
      {creating && <CreateTokenDialog scopes={scopes} onCreate={createToken} onCreated={created} onClose={() => setCreating(false)} returnFocus={trigger} />}
      {revealing && (
        <RevealOnce
          record={revealing.record}
          text={revealing.text}
          onKept={() => setRevealing((current) => current && { ...current, text: null })}
          onClose={() => setRevealing(null)}
          returnFocus={trigger}
        />
      )}
    </div>
  );
}
