"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { MessageSquarePlus } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { queryKeys } from "@/lib/api/query-keys";
import { newIdempotencyKey } from "@/lib/api/request";
import { cancelRun, startConversation, startRun } from "@/lib/copilot/actions";
import type { RunOutcome, RunStatus } from "@/lib/copilot/events";
import type { PageContext } from "@/lib/copilot/page-context";
import { threadOptions, type Thread } from "@/lib/copilot/queries";
import { isFinished, isOpen, type TurnStatus } from "@/lib/copilot/reducer";
import { useRunView, type RunView } from "@/lib/copilot/run-sessions";
import { useCopilotStore } from "@/lib/copilot/store";
import { ProblemError } from "@/lib/problem";
import { isProblemOf } from "@/lib/problem-messages";

import { Composer } from "./composer";
import { Suggestions } from "./suggestions";
import { LiveTurn, PendingTurn, StoredTurn } from "./turn";

/** A turn of the conversation: a run, its question and (once kept) its reply. */
export interface TurnRef {
  runId: string;
  question: string;
  /** Vera's reply as the conversation keeps it; null while there is none. */
  answer: string | null;
  status: RunStatus;
  outcome: RunOutcome | null;
}

/** A message this page sent, until the conversation read back includes its run. */
export interface SentMessage {
  threadId: string;
  runId: string;
  message: string;
}

/** The conversation's turns, oldest first: its runs, and the one just sent if the conversation does not list it yet. */
export function turnsOf(threadId: string | null, thread: Thread | undefined, sent: SentMessage | null): TurnRef[] {
  const turns: TurnRef[] = (thread?.id === threadId ? (thread?.runs ?? []) : []).map((run) => {
    const replies = (thread?.messages ?? []).filter((message) => message.role === "assistant" && message.run_id === run.id);
    return {
      runId: run.id,
      question: run.message,
      answer: replies.length > 0 ? replies.map((message) => message.content).join("\n\n") : null,
      status: run.status,
      outcome: run.outcome,
    };
  });
  if (sent && sent.threadId === threadId && !turns.some((turn) => turn.runId === sent.runId)) {
    turns.push({ runId: sent.runId, question: sent.message, answer: null, status: "queued", outcome: null });
  }
  return turns;
}

export interface Conversation {
  threadId: string | null;
  thread: UseQueryResult<Thread>;
  turns: TurnRef[];
  /** The latest run, read live; null before the first message. */
  liveRunId: string | null;
  live: RunView;
  /** Where the latest run stands, from its events or (before they arrive) the conversation. */
  status: TurnStatus;
  /** The latest run still holds the conversation: the next message waits. */
  busy: boolean;
  waiting: boolean;
  /** The message on its way, before its run exists. */
  pendingMessage: string | null;
  sent: SentMessage | null;
  send: (message: string) => Promise<unknown>;
  sendError: unknown;
  stop: () => void;
  stopping: boolean;
  stopError: unknown;
  /** Starts a new conversation. */
  startNew: () => void;
  page: PageContext;
}

interface SendInput {
  message: string;
  idempotencyKey: string;
}

/**
 * One conversation as the drawer and the Vera page share it: the
 * conversation on screen comes from the store, its turns from `get_thread`
 * and its latest turn live from the run's stream. Sending the first message
 * starts the conversation; the next ones wait while a run is open.
 */
export function useConversation(page: PageContext): Conversation {
  const threadId = useCopilotStore((state) => state.threadId);
  const setThread = useCopilotStore((state) => state.setThread);
  const setLastRun = useCopilotStore((state) => state.setLastRun);
  const queryClient = useQueryClient();
  const thread = useQuery(threadOptions(threadId));
  const [sent, setSent] = useState<SentMessage | null>(null);
  // The message on its way, kept beside `sent` and handed over to it in one update, so the question
  // never shows twice: the mutation's own pending flag reaches React later than its result does.
  const [inFlight, setInFlight] = useState<string | null>(null);

  const turns = turnsOf(threadId, thread.data, sent);
  const latest = turns.at(-1) ?? null;
  const liveRunId = latest?.runId ?? null;
  const live = useRunView(liveRunId);
  const status: TurnStatus = live.turn.status === "pending" && latest !== null && sent?.runId !== latest.runId ? latest.status : live.turn.status;
  const busy = liveRunId !== null && !live.missing && isOpen(status);
  const finished = isFinished(live.turn.status);

  // The latest run is remembered with the conversation, for the launcher's dot and the next page load.
  useEffect(() => {
    if (liveRunId !== null) {
      setLastRun(liveRunId);
    }
  }, [liveRunId, setLastRun]);

  // Once the run ends, the conversation keeps its reply and the list its new order: read both again.
  useEffect(() => {
    if (finished && threadId !== null) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.copilot.thread(threadId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.copilot.threads() });
    }
  }, [finished, liveRunId, queryClient, threadId]);

  const sending = useMutation({
    mutationFn: async ({ message, idempotencyKey }: SendInput): Promise<SentMessage> => {
      if (threadId === null) {
        const started = await startConversation({ message, page, idempotencyKey });
        return { threadId: started.thread.id, runId: started.run.id, message: message.trim() };
      }
      const run = await startRun(threadId, { message, page, idempotencyKey });
      return { threadId, runId: run.id, message: message.trim() };
    },
    onMutate: ({ message }) => {
      setInFlight(message.trim());
    },
    onSuccess: (result) => {
      setSent(result);
      setInFlight(null);
      setThread(result.threadId);
      setLastRun(result.runId);
      void queryClient.invalidateQueries({ queryKey: queryKeys.copilot.thread(result.threadId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.copilot.threads() });
    },
    onError: () => {
      setInFlight(null);
    },
  });

  const stopping = useMutation({
    mutationFn: (runId: string) => cancelRun(runId),
  });

  return {
    threadId,
    thread,
    turns,
    liveRunId,
    live,
    status,
    busy,
    waiting: status === "waiting_approval",
    pendingMessage: inFlight,
    sent,
    send: (message) => sending.mutateAsync({ message, idempotencyKey: newIdempotencyKey() }),
    sendError: sending.error,
    stop: () => {
      if (liveRunId !== null) {
        stopping.mutate(liveRunId);
      }
    },
    stopping: stopping.isPending,
    // Stopping a run that has just ended is no failure: there was nothing left to stop.
    stopError: stopping.error && !isProblemOf(stopping.error, "run-finished") ? stopping.error : null,
    startNew: () => {
      setThread(null);
      setLastRun(null);
      setSent(null);
      setInFlight(null);
      sending.reset();
      stopping.reset();
    },
    page,
  };
}

function ConversationSkeleton() {
  return (
    <div data-testid="vera-conversation-loading" className="flex flex-col gap-3">
      <Skeleton className="h-4 w-24" />
      <Skeleton className="h-6 w-3/4" />
      <Skeleton className="h-20" />
    </div>
  );
}

interface ConversationTurnsProps {
  conversation: Conversation;
  /** What an empty conversation says first. */
  intro: string;
}

/**
 * The conversation's turns, oldest first, the latest one live; for a new
 * conversation, a line on what Vera does and prompts to start from.
 */
export function ConversationTurns({ conversation, intro }: ConversationTurnsProps) {
  const { threadId, thread, turns, live, liveRunId, pendingMessage, sent, status, page } = conversation;

  if (threadId !== null && thread.isError && turns.length === 0) {
    const gone = thread.error instanceof ProblemError && thread.error.problem.status === 404;
    return gone ? (
      <div data-testid="vera-thread-missing" className="flex flex-col items-start gap-3">
        <p className="text-md text-fg-muted">This conversation is not available any more.</p>
        <Button type="button" variant="secondary" size="sm" onClick={conversation.startNew}>
          <MessageSquarePlus aria-hidden />
          New conversation
        </Button>
      </div>
    ) : (
      <InlineProblem error={thread.error} onRetry={() => void thread.refetch()} />
    );
  }

  if (threadId !== null && thread.isPending && turns.length === 0) {
    return <ConversationSkeleton />;
  }

  if (turns.length === 0 && pendingMessage === null) {
    return (
      <div data-testid="vera-empty" className="flex flex-col gap-5">
        <p className="max-w-prose text-md text-fg-muted">{intro}</p>
        <Suggestions page={page.page} disabled={false} onPick={(message) => void conversation.send(message).catch(() => {})} />
      </div>
    );
  }

  return (
    <div data-testid="vera-conversation" className="flex flex-col gap-10">
      {turns.map((turn) =>
        turn.runId === liveRunId ? (
          <LiveTurn key={turn.runId} runId={turn.runId} question={turn.question} status={status} view={live} fresh={sent?.runId === turn.runId} />
        ) : (
          <StoredTurn key={turn.runId} runId={turn.runId} question={turn.question} answer={turn.answer} status={turn.status} outcome={turn.outcome} />
        ),
      )}
      {pendingMessage !== null && <PendingTurn question={pendingMessage} />}
    </div>
  );
}

interface ConversationComposerProps {
  conversation: Conversation;
  variant: "drawer" | "page";
  autoFocus?: boolean;
}

/** The message box under the conversation, with what went wrong with the last send or stop. */
export function ConversationComposer({ conversation, variant, autoFocus }: ConversationComposerProps) {
  const failure = conversation.sendError ?? conversation.stopError;
  return (
    <div className="flex flex-col gap-3">
      {failure !== null && <InlineProblem error={failure} />}
      <Composer
        variant={variant}
        busy={conversation.busy}
        waiting={conversation.waiting}
        sending={conversation.pendingMessage !== null}
        stopping={conversation.stopping}
        onSend={conversation.send}
        onStop={conversation.stop}
        autoFocus={autoFocus}
      />
    </div>
  );
}
