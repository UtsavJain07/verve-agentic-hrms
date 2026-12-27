import { PageProblem } from "@/components/feedback/page-problem";
import { load, pageApi } from "@/lib/server/page-api";
import { scopeLabels } from "@/lib/settings/scopes";
import { TOKENS_HEADING_ID, activeCountText, splitTokens } from "@/lib/settings/tokens";

import { ActivitySlot } from "./activity-slot";
import { ClientSnippetsSlot } from "./client-snippets-slot";
import { ConnectionCard } from "./connection-card";
import { CreateTokenSlot } from "./create-token-slot";
import { ActiveTokens, PastTokens } from "./token-list";

/**
 * The viewer's tokens and connection, rendered on the server per request:
 * two API calls, and the HTML arrives with both in it. What changes or polls
 * (creating, revealing, revoking, the snippets' tabs, the activity) loads
 * after the page, as islands of its own.
 */
export async function AiConnections() {
  const api = await pageApi();
  const [tokens, connection] = await Promise.all([load(api.GET("/me/tokens")), load(api.GET("/me/mcp"))]);
  if (!tokens.ok) {
    return <PageProblem problem={tokens.problem} />;
  }
  if (!connection.ok) {
    return <PageProblem problem={connection.problem} />;
  }
  const { active, past } = splitTokens(tokens.data.items);
  const labelOf = scopeLabels(connection.data.scopes);

  return (
    <div className="flex flex-col gap-10">
      <section aria-labelledby={TOKENS_HEADING_ID} className="flex flex-col gap-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-col gap-1">
            {/* Focusable from code only: a revoked token's row leaves the list with its button, and focus comes here. */}
            <h2 id={TOKENS_HEADING_ID} tabIndex={-1} className="text-xl text-fg">
              Access tokens
            </h2>
            <p className="text-sm text-fg-muted">
              {activeCountText(active.length)}. A token is shown once, when you create it.
            </p>
          </div>
          <CreateTokenSlot scopes={connection.data.scopes} activeCount={active.length} />
        </div>
        <ActiveTokens tokens={active} labelOf={labelOf} />
        <PastTokens tokens={past} labelOf={labelOf} more={tokens.data.next_cursor != null} />
      </section>

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <ConnectionCard connection={connection.data} />
        <section aria-labelledby="snippets-heading" className="flex min-w-0 flex-col gap-3">
          <h2 id="snippets-heading" className="text-xl text-fg">
            Connect a client
          </h2>
          <ClientSnippetsSlot url={connection.data.url} />
        </section>
      </div>

      <section aria-labelledby="activity-heading" className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <h2 id="activity-heading" className="text-xl text-fg">
            Activity
          </h2>
          <p className="text-sm text-fg-muted">Each call your clients make: the tool or resource, how it went and how long it took. Never what was sent or returned.</p>
        </div>
        <ActivitySlot />
      </section>
    </div>
  );
}
