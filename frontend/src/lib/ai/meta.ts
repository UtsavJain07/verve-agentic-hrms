import { queryOptions } from "@tanstack/react-query";

import { fetchMeta } from "@/lib/system/fetchers";
import { systemKeys } from "@/lib/system/queries";
import type { MetaResponse } from "@/lib/system/types";

/*
 * How the AI features reach their models, from /meta. A stack running on the
 * demo models, or playing back recordings, says so beside every answer, so
 * nobody mistakes it for a live model.
 */

export type AiInfo = MetaResponse["ai"];
export type LlmMode = AiInfo["mode"];

/** /meta, shared with the status pages; how the models are reached changes only when the stack restarts. */
export function metaOptions() {
  return queryOptions({
    queryKey: systemKeys.meta(),
    queryFn: () => fetchMeta(),
    staleTime: 5 * 60_000,
  });
}

export interface AiModeNote {
  title: string;
  detail: string;
}

/** The note an answer carries on a stack that does not use live models; null on one that does. */
export function aiModeNote(mode: LlmMode): AiModeNote | null {
  switch (mode) {
    case "fake":
      return {
        title: "Demo models",
        detail: "Answers come from a stand-in model that quotes the policies word for word, to show how answering works without a live model.",
      };
    case "replay":
      return {
        title: "Replayed answers",
        detail: "Answers were recorded earlier and are played back, so the same question always gets the same answer.",
      };
    case "live":
    case "record":
    case "replay_or_record":
      return null;
  }
}
