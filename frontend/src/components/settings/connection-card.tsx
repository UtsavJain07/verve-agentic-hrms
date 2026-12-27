import type { ReactNode } from "react";
import { Cable } from "lucide-react";

import type { McpConnection } from "@/lib/api/types";

import { CopySlot } from "./copy-slot";

const COUNT = new Intl.NumberFormat("en-IN");

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-sm text-fg-muted">{term}</dt>
      <dd className="text-md break-words text-fg">{children}</dd>
    </div>
  );
}

/**
 * Where an MCP client connects, and how much it may ask: the URL to paste
 * into its settings, the protocol versions Verve speaks, and the limits each
 * token has.
 */
export function ConnectionCard({ connection }: { connection: McpConnection }) {
  const { limits } = connection;
  return (
    <section aria-labelledby="connection-heading" className="glaze flex min-w-0 flex-col gap-5 rounded-card p-5" data-testid="connection-card">
      <div className="flex items-center gap-2.5">
        <Cable aria-hidden className="size-5 text-terracotta" />
        <h2 id="connection-heading" className="text-xl text-fg">
          Connection
        </h2>
      </div>
      <div className="flex flex-col gap-1.5">
        <p className="text-sm text-fg-muted">MCP URL</p>
        <code className="rounded-tile border border-grout bg-surface-1 px-3 py-2 font-mono text-md break-all text-fg" data-testid="mcp-url">
          {connection.url}
        </code>
        <CopySlot value={connection.url} what="the MCP URL" testId="copy-mcp-url" />
      </div>
      <dl className="grid gap-4 sm:grid-cols-2">
        <Fact term="Limits per token">
          {COUNT.format(limits.per_minute)} calls a minute, {COUNT.format(limits.per_day)} a day
        </Fact>
        <Fact term="Protocol versions">
          <span className="font-mono text-sm">{connection.protocol_versions.join(", ")}</span>
        </Fact>
      </dl>
      <p className="text-sm text-fg-muted">Each token sees only the tools its scopes and your role allow. A change it asks for waits for your confirmation, in your editor or in your Approvals inbox.</p>
    </section>
  );
}
