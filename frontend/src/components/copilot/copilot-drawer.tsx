"use client";

import { useEffect, useEffectEvent, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ArrowUpRight, MessageSquarePlus } from "lucide-react";

import { QueryProvider } from "@/components/providers/query-provider";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { useConversationMemory } from "@/lib/copilot/memory";
import { pageContextFor } from "@/lib/copilot/page-context";
import { useRunView } from "@/lib/copilot/run-sessions";
import { VERA_PAGE } from "@/lib/copilot/shortcut";
import { useCopilotStore } from "@/lib/copilot/store";

import { ConversationComposer, ConversationTurns, useConversation } from "./conversation";
import { threadHref } from "./thread-list";

/** What the drawer says under its title. */
const DESCRIPTION = "Ask about your team, leave, pay and policies. Vera proposes; nothing changes until you approve.";

/** What a new conversation in the drawer says first. */
const INTRO = "Vera knows the page you are on. Ask a question, or ask for something to be done: Vera shows you what would change and waits for your approval.";

/** Where focus goes when the drawer closes: what had it when the drawer opened, if it is still on the page. */
const RETURN_FOCUS = {
  get current(): HTMLElement | null {
    const element = useCopilotStore.getState().returnFocus;
    return element?.isConnected ? element : null;
  },
};

/**
 * Follows the latest run while the drawer is closed, so the launcher can
 * show a dot when a proposal waits for the asker's approval.
 */
function RunWatcher() {
  const lastRunId = useCopilotStore((state) => state.lastRunId);
  const setWaiting = useCopilotStore((state) => state.setWaiting);
  const { turn } = useRunView(lastRunId);
  const waiting = turn.status === "waiting_approval";
  useEffect(() => {
    setWaiting(waiting);
  }, [waiting, setWaiting]);
  return null;
}

function VeraDrawer() {
  const pathname = usePathname();
  const close = useCopilotStore((state) => state.close);
  const conversation = useConversation(pageContextFor(pathname));
  const [openedAt] = useState(pathname);
  const leave = useEffectEvent(close);

  // A link in the conversation leads to another page: the drawer gets out of its way.
  useEffect(() => {
    if (pathname !== openedAt) {
      leave();
    }
  }, [pathname, openedAt]);

  return (
    <Drawer
      eyebrow="AI copilot"
      title="Vera"
      description={DESCRIPTION}
      onClose={close}
      returnFocus={RETURN_FOCUS}
      holdsInput
      className="md:w-[min(36rem,100vw)]"
      footer={<ConversationComposer conversation={conversation} variant="drawer" autoFocus />}
    >
      <div className="flex flex-col gap-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button type="button" variant="ghost" size="sm" onClick={conversation.startNew} disabled={conversation.threadId === null}>
            <MessageSquarePlus aria-hidden />
            New conversation
          </Button>
          <Link
            href={conversation.threadId ? threadHref(conversation.threadId) : VERA_PAGE}
            className="inline-flex items-center gap-1 text-sm text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline"
          >
            Open on the Vera page
            <ArrowUpRight aria-hidden className="size-3.5" />
          </Link>
        </div>
        <ConversationTurns conversation={conversation} intro={INTRO} />
      </div>
    </Drawer>
  );
}

/**
 * Vera's drawer, loaded the first time someone asks for it and kept on the
 * page from then on: it remembers the conversation across reloads, watches
 * the latest run for the launcher's dot, and shows the drawer while it is
 * open. Esc, the close button and ⌘J close it; focus goes back to where it
 * was.
 */
export default function CopilotDrawer() {
  const restored = useConversationMemory();
  const isOpen = useCopilotStore((state) => state.isOpen);
  return (
    <QueryProvider>
      <RunWatcher />
      {restored && isOpen && <VeraDrawer />}
    </QueryProvider>
  );
}
