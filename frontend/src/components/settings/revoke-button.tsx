"use client";

import { useEffect, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { CircleAlert, KeyRound } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { api } from "@/lib/api/client";
import { problemStatus, unwrap } from "@/lib/api/request";
import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import { TOKENS_HEADING_ID } from "@/lib/settings/tokens";

export interface RevokeButtonProps {
  tokenId: string;
  /** The token's name, so the question says which one goes. */
  name: string;
}

/**
 * Revokes one active token after asking, naming it. Then the list is read
 * again on the server, and the token moves to "Past tokens". A client that
 * still holds it is refused at its next call.
 */
export default function RevokeButton({ tokenId, name }: RevokeButtonProps) {
  const router = useRouter();
  const [refreshing, startRefresh] = useTransition();
  const [asking, setAsking] = useState(false);
  const [sending, setSending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [revoked, setRevoked] = useState(false);

  // Revoked, the row moves to "Past tokens" and this button leaves with it. Focus would fall to the
  // page's start, so it goes to the list's heading instead (only when it was lost, never taken).
  useEffect(() => {
    if (!revoked) {
      return;
    }
    return () => {
      requestAnimationFrame(() => {
        if (document.activeElement === document.body) {
          document.getElementById(TOKENS_HEADING_ID)?.focus();
        }
      });
    };
  }, [revoked]);

  function done() {
    setRevoked(true);
    setAsking(false);
    toast.success(`“${name}” is revoked. Clients using it can no longer connect.`);
    startRefresh(() => router.refresh());
  }

  async function revoke() {
    setSending(true);
    setFailure(null);
    try {
      await unwrap(api.DELETE("/me/tokens/{token_id}", { params: { path: { token_id: tokenId } } }));
      done();
    } catch (error) {
      if (problemStatus(error) === 401) {
        redirectToSignIn();
      } else if (isProblemOf(error, "not-found")) {
        // Gone already (revoked elsewhere, or expired and cleaned up): the list catches up.
        done();
      } else {
        const { title, detail } = describeFailure(error);
        setFailure(`${title}. ${detail}`);
      }
    } finally {
      setSending(false);
    }
  }

  return (
    <>
      <Button type="button" variant="secondary" size="sm" disabled={refreshing} onClick={() => setAsking(true)} data-testid="revoke-token">
        <KeyRound aria-hidden />
        Revoke <span className="sr-only">{name}</span>
      </Button>
      {asking && (
        <ConfirmDialog
          title={`Revoke “${name}”?`}
          description="Any client using this token is refused from its next call. This cannot be undone: to connect again, create a new token."
          confirmLabel="Revoke token"
          pendingLabel="Revoking…"
          pending={sending}
          onConfirm={() => void revoke()}
          onCancel={() => {
            setAsking(false);
            setFailure(null);
          }}
          alert={
            failure && (
              <p role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5 text-md text-fg">
                <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
                {failure}
              </p>
            )
          }
        />
      )}
    </>
  );
}
