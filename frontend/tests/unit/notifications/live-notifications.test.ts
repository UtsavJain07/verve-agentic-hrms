import type { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";

import { queryKeys } from "@/lib/api/query-keys";
import type { ResumableEventSourceOptions } from "@/lib/notifications/resumable-event-source";
import { subscribe } from "@/lib/notifications/stream-bus";
import { useNotificationStore } from "@/lib/notifications/unread-store";
import { getQueryClient } from "@/lib/query-client";

const stream = vi.hoisted(() => ({
  options: null as ResumableEventSourceOptions | null,
  start: vi.fn(),
  close: vi.fn(),
}));

vi.mock("@/lib/notifications/resumable-event-source", () => ({
  ResumableEventSource: class {
    constructor(options: ResumableEventSourceOptions) {
      stream.options = options;
    }
    start = stream.start;
    close = stream.close;
  },
}));

const api = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const { startLiveNotifications } = await import("@/components/notifications/live-notifications");

function notificationEvent(kind: string, unread: number, title = "Priya Nair asked for leave", link = "/app/approvals") {
  return {
    event: "notification",
    id: "n1",
    data: JSON.stringify({ id: "n1", kind, title, link, created_at: "2026-12-10T04:30:00Z", unread }),
  };
}

type InvalidateSpy = MockInstance<QueryClient["invalidateQueries"]>;

/** The query keys refetched since the spy was set, in order. */
function invalidatedKeys(spy: InvalidateSpy): unknown[] {
  return spy.mock.calls.map(([filters]) => filters?.queryKey);
}

let invalidate: InvalidateSpy;
let stop: () => void;

beforeEach(() => {
  useNotificationStore.setState({ unread: null, announcement: "", stream: "idle" });
  api.GET.mockResolvedValue({ data: { items: [], next_cursor: null, unread: 4 } });
  invalidate = vi.spyOn(getQueryClient(), "invalidateQueries").mockResolvedValue();
  stop = startLiveNotifications();
});

afterEach(() => {
  stop();
});

describe("live notifications", () => {
  it("open one stream through the web app's own route", () => {
    expect(stream.start).toHaveBeenCalledTimes(1);
    expect(stream.options?.url).toBe("/api/stream");
  });

  it("set the badge, read the title out and refetch what the notification is about", () => {
    stream.options!.onMessage(notificationEvent("leave.requested", 3));
    const state = useNotificationStore.getState();
    expect(state.unread).toBe(3);
    expect(state.announcement).toBe("New notification: Priya Nair asked for leave");
    expect(invalidatedKeys(invalidate)).toEqual([queryKeys.notifications.all, queryKeys.leave.all, ["availability"], queryKeys.approvals.all]);
  });

  it("refetch the balances when a decision arrives", () => {
    stream.options!.onMessage(notificationEvent("leave.decided", 1, "Your leave was approved"));
    expect(invalidatedKeys(invalidate)).toContainEqual(queryKeys.leave.all);
  });

  it("bring a new application onto the open board", () => {
    stream.options!.onMessage(notificationEvent("application.received", 1, "Asha Rao applied for Senior Backend Engineer"));
    expect(useNotificationStore.getState().announcement).toBe("New notification: Asha Rao applied for Senior Backend Engineer");
    expect(invalidatedKeys(invalidate)).toEqual([
      queryKeys.notifications.all,
      queryKeys.recruiting.allRequisitions,
      queryKeys.recruiting.allPipelines,
    ]);
  });

  it("bring a policy that was read into the library, and refresh the version on screen", () => {
    stream.options!.onMessage(
      notificationEvent("document.ingested", 1, "Volunteering leave v1 is ready to publish (6 passages)", "/app/knowledge/d1?version=v1"),
    );
    expect(useNotificationStore.getState().announcement).toBe("New notification: Volunteering leave v1 is ready to publish (6 passages)");
    expect(invalidatedKeys(invalidate)).toEqual([queryKeys.notifications.all, queryKeys.knowledge.allDocuments, queryKeys.knowledge.allVersions]);
  });

  it("ignore events that are not notifications", () => {
    stream.options!.onMessage({ event: "message", id: null, data: "{}" });
    expect(invalidate).not.toHaveBeenCalled();
    expect(useNotificationStore.getState().unread).toBeNull();
  });

  it("refetch a payroll run as it moves on, and tell the pages that follow it", () => {
    const followed: unknown[] = [];
    const unsubscribe = subscribe("payroll.progress", (progress) => followed.push(progress));

    stream.options!.onMessage({ event: "payroll.progress", id: "n1", data: JSON.stringify({ run_id: "r1" }) });
    unsubscribe();

    expect(invalidatedKeys(invalidate)).toEqual([queryKeys.payroll.run("r1")]);
    expect(followed).toEqual([{ run_id: "r1" }]);
    // Progress is not a notification: the badge and the screen reader hear nothing.
    expect(useNotificationStore.getState().unread).toBeNull();
    expect(useNotificationStore.getState().announcement).toBe("");
  });

  it("pass over payroll progress they cannot read", () => {
    const followed: unknown[] = [];
    const unsubscribe = subscribe("payroll.progress", (progress) => followed.push(progress));

    stream.options!.onMessage({ event: "payroll.progress", id: null, data: "{broken" });
    unsubscribe();

    expect(invalidate).not.toHaveBeenCalled();
    expect(followed).toEqual([]);
  });

  it("refetch a policy version as it is read, and tell the pages that follow it", () => {
    const followed: unknown[] = [];
    const unsubscribe = subscribe("knowledge.progress", (progress) => followed.push(progress));

    stream.options!.onMessage({ event: "knowledge.progress", id: "n1", data: JSON.stringify({ version_id: "v1" }) });
    unsubscribe();

    expect(invalidatedKeys(invalidate)).toEqual([queryKeys.knowledge.version("v1")]);
    expect(followed).toEqual([{ version_id: "v1" }]);
    // Progress is not a notification: the badge and the screen reader hear nothing.
    expect(useNotificationStore.getState().unread).toBeNull();
    expect(useNotificationStore.getState().announcement).toBe("");
  });

  it("pass over policy progress they cannot read", () => {
    const followed: unknown[] = [];
    const unsubscribe = subscribe("knowledge.progress", (progress) => followed.push(progress));

    stream.options!.onMessage({ event: "knowledge.progress", id: null, data: JSON.stringify({ run_id: "r1" }) });
    unsubscribe();

    expect(invalidate).not.toHaveBeenCalled();
    expect(followed).toEqual([]);
  });

  it("ask for the count instead when an event cannot be read", async () => {
    stream.options!.onMessage({ event: "notification", id: "n2", data: "{broken" });
    await vi.waitFor(() => expect(useNotificationStore.getState().unread).toBe(4));
    expect(api.GET).toHaveBeenCalledWith("/notifications", { params: { query: { unread: true, limit: 1 } } });
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("catch up on the count when connected, and on everything after a reconnection", async () => {
    stream.options!.onOpen!();
    await vi.waitFor(() => expect(useNotificationStore.getState().unread).toBe(4));
    expect(invalidate).not.toHaveBeenCalled();

    stream.options!.onOpen!();
    expect(invalidatedKeys(invalidate)).toEqual([
      queryKeys.notifications.all,
      queryKeys.approvals.all,
      queryKeys.leave.all,
      ["availability"],
      queryKeys.attendance.all,
      queryKeys.payroll.all,
      queryKeys.payslips.all,
      queryKeys.bankChanges,
      queryKeys.performance.allReviews,
      queryKeys.announcements.all,
      queryKeys.recruiting.all,
      queryKeys.onboarding.all,
      queryKeys.knowledge.allDocuments,
      queryKeys.knowledge.allVersions,
    ]);
  });

  it("show the connection's state on the bell", () => {
    stream.options!.onStateChange!("open");
    expect(useNotificationStore.getState().stream).toBe("open");
    stream.options!.onStateChange!("waiting");
    expect(useNotificationStore.getState().stream).toBe("waiting");
  });

  it("close the stream when stopped", () => {
    stop();
    expect(stream.close).toHaveBeenCalled();
  });
});
