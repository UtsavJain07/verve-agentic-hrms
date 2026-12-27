"use client";

import { useState } from "react";
import { ShieldCheck } from "lucide-react";
import { Tabs } from "radix-ui";

import { USER_SETTINGS_ONLY, clientSnippets, type ClientId, type ClientSnippet } from "@/lib/settings/snippets";

import { CopyButton } from "./copy-button";

const TRIGGER =
  "relative inline-flex h-11 shrink-0 cursor-pointer items-center px-3 text-md whitespace-nowrap text-fg-muted hover:text-fg data-[state=active]:text-fg after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:rounded-full after:bg-terracotta after:opacity-0 data-[state=active]:after:opacity-100";

export interface ClientSnippetsProps {
  /** The connection's MCP URL, which every snippet points at. */
  url: string;
}

/**
 * How to connect VS Code, Cursor and MCP Inspector, one tab each: the text to
 * paste with its Copy button, and two lines of steps. No snippet holds the
 * token: each reads it from the VERVE_TOKEN environment variable.
 */
export default function ClientSnippets({ url }: ClientSnippetsProps) {
  const snippets = clientSnippets(url);
  const [tab, setTab] = useState<ClientId>("vscode");
  return (
    <Tabs.Root value={tab} onValueChange={(value) => setTab(value as ClientId)} className="flex flex-col gap-4" data-testid="client-snippets">
      <Tabs.List aria-label="MCP clients" className="flex overflow-x-auto border-b border-grout">
        {snippets.map((snippet) => (
          <Tabs.Trigger key={snippet.id} value={snippet.id} className={TRIGGER}>
            {snippet.label}
          </Tabs.Trigger>
        ))}
      </Tabs.List>
      {snippets.map((snippet) => (
        <Tabs.Content key={snippet.id} value={snippet.id} className="flex flex-col gap-3" data-testid={`snippet-${snippet.id}`}>
          <SnippetPanel snippet={snippet} />
        </Tabs.Content>
      ))}
    </Tabs.Root>
  );
}

function SnippetPanel({ snippet }: { snippet: ClientSnippet }) {
  return (
    <>
      <figure className="flex min-w-0 flex-col gap-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <figcaption className="font-mono text-sm text-fg-muted">{snippet.caption}</figcaption>
          <CopyButton text={() => snippet.code} what={`the ${snippet.label} snippet`} testId={`copy-${snippet.id}`} />
        </div>
        {/* Scrolls sideways on a narrow screen, so it takes focus to be scrolled by keyboard. */}
        <pre
          tabIndex={0}
          className="overflow-x-auto rounded-tile border border-grout bg-surface-1 p-3 font-mono text-xs leading-relaxed text-fg"
          data-testid="snippet-code"
        >
          {snippet.code}
        </pre>
      </figure>
      <ol className="flex list-decimal flex-col gap-1 pl-5 text-sm text-fg">
        <li>{snippet.steps[0]}</li>
        <li>{snippet.steps[1]}</li>
      </ol>
      <p className="flex items-start gap-2 text-sm text-fg-muted">
        <ShieldCheck aria-hidden className="mt-0.5 size-4 shrink-0 text-jade" />
        {USER_SETTINGS_ONLY}
      </p>
    </>
  );
}
