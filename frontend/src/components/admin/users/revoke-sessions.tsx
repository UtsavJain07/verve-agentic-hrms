"use client";

import { useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { LogOut } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { unwrap } from "@/lib/api/request";
import { ProblemError } from "@/lib/problem";

interface RevokeSessionsProps {
  userId: string;
  name: string;
  /** Why the action is unavailable, or undefined when it is available. */
  unavailable?: string;
}

/**
 * "Sign out everywhere": ends every session the user has. It asks once more
 * in place before doing it, because it cannot be undone (they simply have to
 * sign in again). Escape or "Keep" backs out.
 */
export function RevokeSessions({ userId, name, unavailable }: RevokeSessionsProps) {
  const [confirming, setConfirming] = useState(false);
  // The button under the keyboard is replaced as the step changes, so focus moves on purpose.
  const focusNext = useRef<"confirm" | "start" | null>(null);

  const revoke = useMutation({
    mutationFn: () => unwrap(api.POST("/admin/users/{user_id}/revoke-sessions", { params: { path: { user_id: userId } } })),
    onSuccess: () => toast.success(`${name} is signed out everywhere. Pages they still have open stop working within 15 minutes.`),
    onError: (error) => {
      const detail = error instanceof ProblemError ? error.problem.detail : null;
      toast.error(detail ?? `${name} could not be signed out. Try again in a moment.`);
    },
    onSettled: () => back(),
  });

  function back() {
    focusNext.current = "start";
    setConfirming(false);
  }

  function focusIf(step: "confirm" | "start") {
    return (node: HTMLButtonElement | null) => {
      if (node && focusNext.current === step) {
        focusNext.current = null;
        node.focus();
      }
    };
  }

  if (!confirming) {
    return (
      <Button
        ref={focusIf("start")}
        size="sm"
        variant="secondary"
        disabled={unavailable !== undefined}
        title={unavailable}
        onClick={() => {
          focusNext.current = "confirm";
          setConfirming(true);
        }}
      >
        <LogOut aria-hidden />
        Sign out everywhere
        <span className="sr-only">: {name}</span>
      </Button>
    );
  }

  return (
    <div
      role="group"
      aria-label={`Sign ${name} out everywhere?`}
      className="inline-flex flex-wrap items-center justify-end gap-x-2 gap-y-1.5"
      onKeyDown={(event) => {
        if (event.key === "Escape" && !revoke.isPending) {
          back();
        }
      }}
    >
      <span className="w-full text-right text-sm text-fg-muted">End all their sessions?</span>
      <Button ref={focusIf("confirm")} size="sm" onClick={() => revoke.mutate()} disabled={revoke.isPending}>
        {revoke.isPending ? "Signing out…" : "Sign out"}
      </Button>
      <Button size="sm" variant="ghost" onClick={back} disabled={revoke.isPending}>
        Keep
      </Button>
    </div>
  );
}
