"use client";

import { useSearchParams } from "next/navigation";

import { QueryProvider } from "@/components/providers/query-provider";
import { useViewer } from "@/components/session/viewer-provider";
import { ANALYTICS_PERMISSION } from "@/lib/analytics/answers";
import { can } from "@/lib/session/viewer";

import { AskBar } from "./ask-bar";

/**
 * Ask your data with its query cache, for viewers who may ask. Anyone else
 * gets nothing here: the dashboards below say why once. A new `?q=` (from
 * Vera's "Open in Analytics") starts the box afresh with that question.
 */
export default function AskView() {
  const viewer = useViewer();
  const params = useSearchParams();
  if (!can(viewer, ANALYTICS_PERMISSION)) {
    return null;
  }
  const initialQuestion = params.get("q") ?? "";
  return (
    <QueryProvider>
      <AskBar key={initialQuestion} initialQuestion={initialQuestion} focusOnMount={params.get("ask") === "1"} />
    </QueryProvider>
  );
}
