"use client";

import { CopyButton } from "@/components/settings/copy-button";

/**
 * Copy for a value the server rendered: the shared Copy button, which says
 * "Copied" on the button and through a live region, with the value passed as
 * text (a server page cannot hand a function to the browser).
 */
export function CopyText({ value, what, testId }: { value: string; what: string; testId?: string }) {
  return <CopyButton text={() => value} what={what} testId={testId} />;
}
