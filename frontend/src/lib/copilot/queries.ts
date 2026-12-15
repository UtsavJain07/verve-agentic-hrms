import { queryOptions, skipToken } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type {
  CopilotMessage,
  CopilotRun,
  CopilotRunDetail,
  CopilotRunSummary,
  CopilotSuggestion,
  CopilotThread,
  CopilotThreadSummary,
} from "@/lib/api/types";

export type Thread = CopilotThread;
export type ThreadSummary = CopilotThreadSummary;
export type RunSummary = CopilotRunSummary;
export type Run = CopilotRun;
export type RunDetail = CopilotRunDetail;
export type Message = CopilotMessage;
export type Suggestion = CopilotSuggestion;

/** Conversations in the list: the newest ones, enough to pick from. */
export const THREADS_PAGE_SIZE = 30;

/** The signed-in person's conversations, newest first. */
export function threadsOptions() {
  return queryOptions({
    queryKey: queryKeys.copilot.threads(),
    queryFn: ({ signal }) => unwrap(api.GET("/copilot/threads", { params: { query: { limit: THREADS_PAGE_SIZE } }, signal })),
  });
}

/** A conversation with its messages and runs; nothing while there is none. */
export function threadOptions(threadId: string | null) {
  return queryOptions({
    queryKey: queryKeys.copilot.thread(threadId ?? ""),
    queryFn:
      threadId === null
        ? skipToken
        : ({ signal }) => unwrap(api.GET("/copilot/threads/{thread_id}", { params: { path: { thread_id: threadId } }, signal })),
  });
}

/** A run in full: its actions with where they stand, after a reload or a refused decision. */
export function runOptions(runId: string | null) {
  return queryOptions({
    queryKey: queryKeys.copilot.run(runId ?? ""),
    queryFn: runId === null ? skipToken : ({ signal }) => unwrap(api.GET("/copilot/runs/{run_id}", { params: { path: { run_id: runId } }, signal })),
    staleTime: 0,
  });
}

/** The prompts suggested on the page at `page` (a path), for the asker's role. */
export function suggestionsOptions(page: string) {
  return queryOptions({
    queryKey: queryKeys.copilot.suggestions(page),
    queryFn: ({ signal }) => unwrap(api.GET("/copilot/suggestions", { params: { query: { page } }, signal })),
    staleTime: 10 * 60_000,
  });
}
