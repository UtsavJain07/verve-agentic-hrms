"use client";

import { useEffect } from "react";
import { useSearchParams } from "next/navigation";

import { QueryProvider } from "@/components/providers/query-provider";
import { useConversationMemory } from "@/lib/copilot/memory";
import { pageContextFor } from "@/lib/copilot/page-context";
import { VERA_PAGE } from "@/lib/copilot/shortcut";
import { useCopilotStore } from "@/lib/copilot/store";

import { ConversationComposer, ConversationTurns, useConversation } from "./conversation";
import { ThreadList, threadHref } from "./thread-list";

/** What a new conversation on the Vera page says first. */
const INTRO =
  "Ask about your team, your leave, your pay or a policy, or ask for something to be done. Vera looks it up, shows its sources, and proposes changes for you to approve; nothing changes until you do.";

const THREAD_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The conversation on screen follows `?thread=`, and the address follows the conversation. The
 * address changes through the history API, which Next.js's router follows (`useSearchParams`
 * included) without a navigation: a navigation in the middle of a send would tear down the
 * conversation's requests and stream while they are on their way.
 */
function useThreadParameter() {
  const parameter = useSearchParams().get("thread");

  // Registered before the conversation is restored, so a restored conversation reaches the address too.
  useEffect(
    () =>
      useCopilotStore.subscribe((state, previous) => {
        if (state.threadId === previous.threadId) {
          return;
        }
        const shown = new URLSearchParams(window.location.search).get("thread");
        if (shown !== state.threadId) {
          window.history.replaceState(null, "", state.threadId ? threadHref(state.threadId) : VERA_PAGE);
        }
      }),
    [],
  );

  useEffect(() => {
    if (parameter !== null && THREAD_ID.test(parameter) && parameter !== useCopilotStore.getState().threadId) {
      useCopilotStore.setState({ threadId: parameter, lastRunId: null });
    }
  }, [parameter]);
}

function VeraWorkspace() {
  useThreadParameter();
  const restored = useConversationMemory();
  const conversation = useConversation(pageContextFor(VERA_PAGE));
  const title = conversation.threadId === null ? "New conversation" : (conversation.thread.data?.title ?? "Conversation");

  return (
    <div className="grid gap-8 lg:grid-cols-[18rem_minmax(0,1fr)]">
      <div className="order-last lg:order-first">
        <ThreadList selectedId={conversation.threadId} onNew={conversation.startNew} />
      </div>
      <section aria-labelledby="vera-conversation-title" data-testid="vera-page-conversation" className="flex min-h-[28rem] min-w-0 flex-col gap-6">
        <h2 id="vera-conversation-title" className="text-xl text-fg [overflow-wrap:anywhere]">
          {title}
        </h2>
        {restored && <ConversationTurns conversation={conversation} intro={INTRO} />}
        <div className="sticky bottom-4 mt-auto">
          <ConversationComposer conversation={conversation} variant="page" />
        </div>
      </section>
    </div>
  );
}

/**
 * The Vera page's working part: the asker's conversations on the left (on
 * phones, below), the conversation on screen and its message box on the
 * right. It shows the same conversation as the ⌘J drawer, and `?thread=`
 * opens one.
 */
export default function VeraView() {
  return (
    <QueryProvider>
      <VeraWorkspace />
    </QueryProvider>
  );
}
