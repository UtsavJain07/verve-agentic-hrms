import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { NotificationBell } from "@/components/notifications/notification-bell";
import NotificationDrawer from "@/components/notifications/notification-drawer";
import { useNotificationStore } from "@/lib/notifications/unread-store";
import { getQueryClient } from "@/lib/query-client";

// The live connection waits for an idle page, which never comes here: these tests drive the store directly.
vi.mock("@/lib/browser/after-load", () => ({ afterPageIdle: () => new Promise(() => {}), afterPageLoad: () => new Promise(() => {}) }));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown) {
  return Promise.resolve({ data, error: undefined, response: { ok: true, status: 200 } });
}

const ITEMS = [
  {
    id: "n2",
    kind: "leave.decided",
    title: "Your leave was approved",
    body: "Arjun Mehta approved Mon 14 Dec to Tue 15 Dec.",
    link: "/app/leave",
    created_at: new Date(Date.now() - 5 * 60_000).toISOString(),
    read_at: null,
  },
  {
    id: "n1",
    kind: "leave.requested",
    title: "Priya Nair asked for leave",
    body: "Casual leave, 2 days.",
    link: null,
    created_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
    read_at: "2026-12-10T05:00:00Z",
  },
];

beforeEach(() => {
  useNotificationStore.setState({ unread: null, announcement: "" });
  getQueryClient().clear();
  api.GET.mockImplementation(() => answer({ items: ITEMS, next_cursor: null, unread: 1 }));
  api.POST.mockImplementation(() => answer(null));
});

describe("the notification bell", () => {
  it("names the unread count and shows it on a badge that keeps its size, past 99 as the badge shows it", () => {
    render(<NotificationBell />);
    const bell = screen.getByRole("button", { name: "Notifications" });
    expect(bell.textContent).toBe("");

    act(() => useNotificationStore.getState().setUnread(5));
    expect(screen.getByRole("button", { name: "Notifications, 5 unread" }).textContent).toBe("5");

    act(() => useNotificationStore.getState().setUnread(120));
    expect(screen.getByRole("button", { name: "Notifications, 99+ unread" }).textContent).toBe("99+");
  });

  it("reads new arrivals out without moving the focus", () => {
    render(<NotificationBell />);
    act(() => useNotificationStore.getState().announce("New notification: Priya Nair asked for leave"));
    expect(screen.getByText("New notification: Priya Nair asked for leave").getAttribute("aria-live")).toBe("polite");
  });
});

describe("the notifications drawer", () => {
  function renderDrawer() {
    const onClose = vi.fn();
    render(<NotificationDrawer onClose={onClose} returnFocus={{ current: null }} />);
    return screen.getByRole("dialog", { name: "Notifications" });
  }

  it("lists notifications newest first, marks the unread ones and syncs the badge", async () => {
    const drawer = renderDrawer();
    const rows = await within(drawer).findAllByTestId("notification");

    expect(rows.map((row) => row.getAttribute("data-unread"))).toEqual(["true", "false"]);
    expect(rows[0]!.textContent).toContain("Your leave was approved (unread)");
    // The clock in the drawer reads to the minute, so "5 min ago" may still read "4 min ago".
    expect(rows[0]!.textContent).toMatch(/[45] min ago/);
    expect(rows[1]!.textContent).toMatch(/[23] h ago/);
    expect(within(drawer).getByText("1 unread")).toBeTruthy();
    expect(useNotificationStore.getState().unread).toBe(1);
  });

  it("marks one notification as read", async () => {
    const drawer = renderDrawer();
    fireEvent.click(await within(drawer).findByRole("button", { name: 'Mark "Your leave was approved" as read' }));
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith("/notifications/{notification_id}/read", { params: { path: { notification_id: "n2" } } }),
    );
  });

  it("marks everything as read and clears the badge", async () => {
    const drawer = renderDrawer();
    fireEvent.click(await within(drawer).findByRole("button", { name: "Mark all as read" }));
    await waitFor(() => expect(api.POST).toHaveBeenCalledWith("/notifications/read-all"));
    await waitFor(() => expect(useNotificationStore.getState().unread).toBe(0));
  });
});
