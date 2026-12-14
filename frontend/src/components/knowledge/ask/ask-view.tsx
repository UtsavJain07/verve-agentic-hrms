"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import AskPanelBody from "./ask-panel-body";

/** The Ask policies page's conversation, with the query cache the mode note reads through. */
export default function AskView() {
  return (
    <QueryProvider>
      <AskPanelBody compact={false} />
    </QueryProvider>
  );
}
