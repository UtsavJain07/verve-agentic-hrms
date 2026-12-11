"use client";

import { useEffect, type RefObject } from "react";
import Link from "next/link";
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, CheckCheck, LoaderCircle } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { QueryProvider } from "@/components/providers/query-provider";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { NotificationItem } from "@/lib/api/types";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { formatRelativeTime } from "@/lib/notifications/format";
import { notificationsOptions } from "@/lib/notifications/queries";
import { useNotificationStore } from "@/lib/notifications/unread-store";
import { cn } from "@/lib/utils";

interface NotificationDrawerProps {
  onClose: () => void;
  returnFocus: RefObject<HTMLElement | null>;
}

/** The drawer behind the bell. It loads only when first opened. */
export default function NotificationDrawer({ onClose, returnFocus }: NotificationDrawerProps) {
  return (
    <QueryProvider>
      <Drawer
        eyebrow="Inbox"
        title="Notifications"
        description="What happened that concerns you, newest first."
        onClose={onClose}
        returnFocus={returnFocus}
      >
        <NotificationList onNavigate={onClose} />
      </Drawer>
    </QueryProvider>
  );
}

function useMarkRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/notifications/{notification_id}/read", { params: { path: { notification_id: id } } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.notifications.all }),
  });
}

function useMarkAllRead() {
  const queryClient = useQueryClient();
  const setUnread = useNotificationStore((state) => state.setUnread);
  return useMutation({
    mutationFn: () => unwrap(api.POST("/notifications/read-all")),
    onSuccess: () => setUnread(0),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.notifications.all }),
  });
}

function NotificationList({ onNavigate }: { onNavigate: () => void }) {
  const query = useInfiniteQuery(notificationsOptions());
  const setUnread = useNotificationStore((state) => state.setUnread);
  const markRead = useMarkRead();
  const markAll = useMarkAllRead();
  const now = useMinuteClock();

  // The list carries the true unread count: the badge follows it whenever the list is read.
  const unread = query.data?.pages[0]?.unread;
  useEffect(() => {
    if (unread !== undefined) {
      setUnread(unread);
    }
  }, [unread, setUnread]);

  if (query.isPending) {
    return (
      <div role="status" className="flex flex-col gap-2">
        <span className="sr-only">Loading notifications</span>
        {Array.from({ length: 5 }, (_, index) => (
          <Skeleton key={index} className="h-20" />
        ))}
      </div>
    );
  }
  if (query.isError) {
    return <InlineProblem error={query.error} onRetry={() => void query.refetch()} />;
  }

  const items = query.data.pages.flatMap((page) => page.items);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-3">
        <p className="text-md text-fg-muted">{unread ? `${unread} unread` : "All caught up"}</p>
        <Button type="button" variant="secondary" size="sm" disabled={!unread || markAll.isPending} onClick={() => markAll.mutate()}>
          <CheckCheck aria-hidden />
          Mark all as read
        </Button>
      </div>

      {items.length === 0 ? (
        <p className="rounded-tile border border-dashed border-grout-strong px-4 py-8 text-center text-md text-fg-muted">
          Nothing yet. Leave requests, decisions and reminders arrive here as they happen.
        </p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {items.map((item) => (
            <NotificationRow
              key={item.id}
              item={item}
              now={now}
              onOpen={() => {
                if (item.read_at === null) {
                  markRead.mutate(item.id);
                }
                onNavigate();
              }}
              onMarkRead={() => markRead.mutate(item.id)}
              marking={markRead.isPending && markRead.variables === item.id}
            />
          ))}
        </ul>
      )}

      {query.hasNextPage && (
        <Button type="button" variant="ghost" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
          {query.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          Show older notifications
        </Button>
      )}
    </div>
  );
}

interface NotificationRowProps {
  item: NotificationItem;
  now: number;
  onOpen: () => void;
  onMarkRead: () => void;
  marking: boolean;
}

function NotificationRow({ item, now, onOpen, onMarkRead, marking }: NotificationRowProps) {
  const unread = item.read_at === null;
  return (
    <li
      data-testid="notification"
      data-unread={unread}
      className={cn("flex items-start gap-3 rounded-tile border px-3 py-3", unread ? "border-grout-strong bg-surface-1" : "border-grout")}
    >
      <span aria-hidden className={cn("mt-2 size-2 shrink-0 rounded-chip", unread ? "bg-terracotta" : "bg-transparent")} />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        {item.link ? (
          <Link href={item.link} onClick={onOpen} className="text-md font-medium text-fg underline-offset-4 hover:underline">
            {item.title}
            {unread && <span className="sr-only"> (unread)</span>}
          </Link>
        ) : (
          <p className="text-md font-medium text-fg">
            {item.title}
            {unread && <span className="sr-only"> (unread)</span>}
          </p>
        )}
        <p className="text-sm text-fg-muted">{item.body}</p>
        <p className="text-xs text-fg-muted">{formatRelativeTime(item.created_at, now)}</p>
      </div>
      {unread && (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={`Mark "${item.title}" as read`}
          className="-my-1 shrink-0"
          disabled={marking}
          onClick={onMarkRead}
        >
          <Check aria-hidden />
        </Button>
      )}
    </li>
  );
}
