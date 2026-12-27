import { ChevronRight, KeySquare } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { AccessToken, AccessTokenScope } from "@/lib/api/types";
import { TOKEN_STATE_LABELS, TOKEN_STATE_TONES, endedText, expiresText, lastUsedText } from "@/lib/settings/tokens";

import { RevokeSlot } from "./revoke-slot";

type LabelOf = (scope: AccessTokenScope) => string;

/** The token's display prefix, in JetBrains Mono: enough to recognise it by, never enough to use it. */
function Prefix({ prefix }: { prefix: string }) {
  return (
    <code className="font-mono text-sm text-fg-muted" data-testid="token-prefix">
      <span className="sr-only">starts with </span>
      {prefix}…
    </code>
  );
}

function ScopeChips({ scopes, labelOf }: { scopes: readonly AccessTokenScope[]; labelOf: LabelOf }) {
  return (
    <ul aria-label="Scopes" className="flex flex-wrap gap-1.5">
      {scopes.map((scope) => (
        <li key={scope}>
          <Badge>{labelOf(scope)}</Badge>
        </li>
      ))}
    </ul>
  );
}

function TokenRow({ token, labelOf }: { token: AccessToken; labelOf: LabelOf }) {
  const active = token.state === "active";
  return (
    <li
      className="flex flex-wrap items-start justify-between gap-4 rounded-tile border border-grout bg-surface-1 px-4 py-3"
      data-testid="access-token"
      data-token-id={token.id}
      data-state={token.state}
    >
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-md font-medium break-words text-fg">{token.name}</span>
          <Prefix prefix={token.prefix} />
          <Badge tone={TOKEN_STATE_TONES[token.state]}>{TOKEN_STATE_LABELS[token.state]}</Badge>
        </p>
        <ScopeChips scopes={token.scopes} labelOf={labelOf} />
        <p className="text-sm text-fg-muted">
          {active ? expiresText(token) : endedText(token)}
          <span aria-hidden> · </span>
          <span className="sr-only">. </span>
          {lastUsedText(token)}
        </p>
      </div>
      {active && <RevokeSlot tokenId={token.id} name={token.name} />}
    </li>
  );
}

/** The tokens that work now, newest first, each with its revoke button. */
export function ActiveTokens({ tokens, labelOf }: { tokens: readonly AccessToken[]; labelOf: LabelOf }) {
  if (tokens.length === 0) {
    return (
      <p className="flex items-start gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted" data-testid="no-tokens">
        <KeySquare aria-hidden className="mt-0.5 size-4 shrink-0" />
        No active tokens. Create one to connect your editor&apos;s agent.
      </p>
    );
  }
  return (
    <ul aria-label="Active tokens" className="flex flex-col gap-2" data-testid="active-tokens">
      {tokens.map((token) => (
        <TokenRow key={token.id} token={token} labelOf={labelOf} />
      ))}
    </ul>
  );
}

/** Revoked and expired tokens, folded away: they no longer work, and are kept to show what was used and when. */
export function PastTokens({ tokens, labelOf, more }: { tokens: readonly AccessToken[]; labelOf: LabelOf; more: boolean }) {
  if (tokens.length === 0) {
    return null;
  }
  return (
    <details className="group rounded-tile border border-grout" data-testid="past-tokens">
      <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-tile px-4 py-2 text-md text-fg-muted hover:text-fg [&::-webkit-details-marker]:hidden">
        <ChevronRight aria-hidden className="size-4 shrink-0 transition-transform duration-ui group-open:rotate-90 motion-reduce:transition-none" />
        Past tokens <span className="tabular-nums">({tokens.length})</span>
      </summary>
      <div className="flex flex-col gap-2 border-t border-grout p-3">
        <ul aria-label="Past tokens" className="flex flex-col gap-2">
          {tokens.map((token) => (
            <TokenRow key={token.id} token={token} labelOf={labelOf} />
          ))}
        </ul>
        {more && <p className="text-sm text-fg-muted">Only your latest tokens are listed here.</p>}
      </div>
    </details>
  );
}
