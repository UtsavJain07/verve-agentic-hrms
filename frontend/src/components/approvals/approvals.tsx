"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Tabs } from "radix-ui";

import { inboxOptions } from "@/lib/approvals/queries";

import { History } from "./history";
import { Inbox } from "./inbox";
import { InboxCount } from "./inbox-count";

type Tab = "inbox" | "history";

const TRIGGER =
  "relative inline-flex h-11 cursor-pointer items-center gap-2 px-4 text-md text-fg-muted hover:text-fg data-[state=active]:text-fg after:absolute after:inset-x-3 after:-bottom-px after:h-0.5 after:rounded-full after:bg-terracotta after:opacity-0 data-[state=active]:after:opacity-100";

/** The inbox and the history, as two tabs. The inbox stays mounted, so a note in progress survives a look at the history. */
export function Approvals() {
  const [tab, setTab] = useState<Tab>("inbox");
  const inbox = useQuery(inboxOptions());

  return (
    <Tabs.Root value={tab} onValueChange={(value) => setTab(value as Tab)} className="flex flex-col gap-6">
      <Tabs.List aria-label="Approvals" className="flex gap-1 border-b border-grout">
        <Tabs.Trigger value="inbox" className={TRIGGER}>
          Waiting for you
          <InboxCount value={inbox.data?.items.length} />
        </Tabs.Trigger>
        <Tabs.Trigger value="history" className={TRIGGER}>
          History
        </Tabs.Trigger>
      </Tabs.List>
      <Tabs.Content value="inbox" forceMount className="data-[state=inactive]:hidden">
        <Inbox active={tab === "inbox"} />
      </Tabs.Content>
      <Tabs.Content value="history">
        <History />
      </Tabs.Content>
    </Tabs.Root>
  );
}
