"use client";

import dynamic from "next/dynamic";

import { QueryProvider } from "@/components/providers/query-provider";

import { AskSkeleton } from "./ask-skeleton";

/* The conversation's code (the stream reader, the chips and their popovers) arrives when the panel is first shown. */
const AskPanelBody = dynamic(() => import("./ask-panel-body"), {
  ssr: false,
  loading: () => <AskSkeleton compact />,
});

/**
 * Questions about the policies, answered from them with their sources: in a
 * drawer beside the library or a policy. Each answer arrives one checked
 * sentence at a time, its sources numbered. A new policy starts a new
 * conversation.
 */
export function AskPanel({
  documentId,
  compact,
}: {
  /** Asks about this one policy; left out, about every policy the person may read. */
  documentId?: string;
  /** The narrower layout of a drawer. */
  compact?: boolean;
}) {
  return (
    <QueryProvider>
      <AskPanelBody key={documentId ?? "every-policy"} documentId={documentId} compact={compact ?? false} />
    </QueryProvider>
  );
}
