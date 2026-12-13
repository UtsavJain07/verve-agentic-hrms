import { FlaskConical } from "lucide-react";

/** What the sandbox notice says, word for word, on both careers pages. */
export const SANDBOX_NOTICE =
  "This is a demo company. Applications are kept in a sandbox and nobody reads them. Use a made-up name and an address at example.com.";

/**
 * The notice the careers pages show while applications go to a sandbox, so
 * nobody sends a real name or address to a demo.
 */
export function SandboxNotice() {
  return (
    <div role="note" className="flex items-start gap-3 rounded-card border border-marigold/45 bg-marigold/10 px-4 py-3.5" data-testid="sandbox-notice">
      <FlaskConical aria-hidden className="mt-0.5 size-5 shrink-0 text-marigold" strokeWidth={1.75} />
      <p className="text-md text-fg">{SANDBOX_NOTICE}</p>
    </div>
  );
}
