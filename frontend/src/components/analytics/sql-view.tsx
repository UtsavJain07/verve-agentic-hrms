import { layoutSql, tokenizeSql, type SqlTokenKind } from "@/lib/analytics/sql";
import { cn } from "@/lib/utils";

import { LazyCopyButton } from "./lazy-buttons";

/* Text colours only, each readable on the panel in both themes; the shape of the statement is in the layout. */
const TOKEN_CLASS: Record<SqlTokenKind, string> = {
  keyword: "font-medium text-terracotta",
  function: "text-jade",
  identifier: "text-fg",
  string: "text-marigold",
  number: "text-marigold",
  comment: "italic text-fg-muted",
  operator: "text-fg-muted",
  punctuation: "text-fg-muted",
  space: "",
};

interface SqlViewProps {
  sql: string;
  /** Open from the start, as on a page that is about the statement. */
  defaultOpen?: boolean;
  className?: string;
}

/**
 * The statement behind an answer, behind "Show SQL": laid out one clause per
 * line in JetBrains Mono, keywords, functions and literals in their own
 * colours, with a Copy button. It is read-only text; the API ran exactly it.
 * Only the button runs in the browser: on a server page the statement is
 * laid out and coloured on the server.
 */
export function SqlView({ sql, defaultOpen = false, className }: SqlViewProps) {
  const tokens = layoutSql(tokenizeSql(sql));
  return (
    <details open={defaultOpen} data-testid="sql-view" className={cn("group flex flex-col", className)}>
      <summary className="w-fit cursor-pointer rounded-[6px] text-sm font-medium text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline">
        <span className="group-open:hidden">Show SQL</span>
        <span className="hidden group-open:inline">Hide SQL</span>
      </summary>
      <div className="mt-2 flex flex-col gap-2 rounded-tile border border-grout-strong bg-surface-2 p-3">
        <pre data-testid="sql-text" className="overflow-x-auto font-mono text-sm leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere] text-fg">
          <code>
            {tokens.map((token, index) =>
              token.kind === "space" ? (
                token.text
              ) : (
                <span key={index} className={TOKEN_CLASS[token.kind]}>
                  {token.text}
                </span>
              ),
            )}
          </code>
        </pre>
        <LazyCopyButton text={sql} />
      </div>
    </details>
  );
}
