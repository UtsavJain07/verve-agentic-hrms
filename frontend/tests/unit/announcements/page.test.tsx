import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AnnouncementViews } from "@/components/announcements/announcement-views";
import { Announcements } from "@/components/announcements/announcements";
import type { Viewer } from "@/lib/session/viewer";

import { announcementSource, fakeApi, pageWrapper, testQueryClient, viewerAs, withClock, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
const address = vi.hoisted(() => ({ search: "" }));
const session = vi.hoisted(() => ({ viewer: null as Viewer | null }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(address.search) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/lib/server/viewer", () => ({ getViewer: () => Promise.resolve(session.viewer) }));

let fake: FakeApi;

const PINNED = announcementSource("a-pin", { title: "Welcome to the new office", pinned: true, priority: "important" });
const LATEST = announcementSource("a1", { title: "Payroll runs early this month", reactions: [{ kind: "party", count: 2, mine: false }] });
const DRAFT = announcementSource("a-draft", { title: "Holiday list for next year", status: "draft", published_at: null });

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
  address.search = "";
  fake.on("GET", /^\/announcements\?limit=20$/, () => Response.json({ items: [PINNED, LATEST], next_cursor: null }));
  fake.on("GET", /^\/announcements\?status=draft&limit=20$/, () => Response.json({ items: [DRAFT], next_cursor: null }));
  fake.on("GET", /^\/(departments|locations)$/, () => Response.json([]));
});

async function renderPage(viewer: Viewer) {
  await act(async () => {
    render(<Announcements />, { wrapper: pageWrapper(withClock(testQueryClient()), viewer) });
  });
}

describe("the announcements page", () => {
  it("shows everyone the feed with the pinned post first, and takes reactions", async () => {
    fake.on("PUT", /^\/announcements\/a1\/reactions\/party$/, () => Response.json([{ kind: "party", count: 3, mine: true }]));
    await renderPage(viewerAs("employee"));

    const hero = await screen.findByTestId("pinned-hero");
    expect(within(hero).getByText("Welcome to the new office")).toBeTruthy();
    const card = screen.getByTestId("post-card");
    expect(within(card).getByText("Payroll runs early this month")).toBeTruthy();
    // Only the people who manage posts write them.
    expect(screen.queryByRole("button", { name: "New post" })).toBeNull();

    await act(async () => {
      fireEvent.click(within(card).getByRole("button", { name: "Celebrate 2" }));
    });

    expect(fake.sent("PUT", /reactions\/party$/)).toHaveLength(1);
    expect((await within(card).findByRole("button", { name: "Celebrate 3" })).getAttribute("aria-pressed")).toBe("true");
  });

  it("keeps anyone else on the feed whatever the address asks for", async () => {
    address.search = "view=drafts";
    await renderPage(viewerAs("employee"));

    expect(await screen.findByTestId("announcement-feed")).toBeTruthy();
    expect(fake.sent("GET", /status=draft/)).toHaveLength(0);
  });

  it("gives the people who manage posts their drafts and the composer", async () => {
    address.search = "view=drafts";
    await renderPage(viewerAs("hr", "Meera Iyer"));

    const list = await screen.findByRole("region", { name: "Drafts" });
    const row = within(list).getByTestId("post-row");
    expect(within(row).getByText("Holiday list for next year")).toBeTruthy();
    expect(within(row).getByRole("button", { name: "Delete “Holiday list for next year”" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "New post" })).toBeTruthy();
  });
});

describe("the views tabs, drawn on the server", () => {
  it("mark the view the address asks for, for the people who manage posts", async () => {
    session.viewer = viewerAs("hr", "Meera Iyer");
    render(await AnnouncementViews({ searchParams: Promise.resolve({ view: "drafts" }) }));

    const views = screen.getByRole("navigation", { name: "Announcement views" });
    expect(within(views).getByRole("link", { name: "Drafts" }).getAttribute("aria-current")).toBe("page");
    expect(within(views).getByRole("link", { name: "Feed" }).getAttribute("aria-current")).toBeNull();
  });

  it("mark the feed when the address asks for nothing known", async () => {
    session.viewer = viewerAs("admin", null);
    render(await AnnouncementViews({ searchParams: Promise.resolve({ view: ["drafts", "archived"] }) }));

    const views = screen.getByRole("navigation", { name: "Announcement views" });
    expect(within(views).getByRole("link", { name: "Feed" }).getAttribute("aria-current")).toBe("page");
  });

  it("are not there for anyone else, or without a session", async () => {
    session.viewer = viewerAs("employee");
    expect(await AnnouncementViews({ searchParams: Promise.resolve({ view: "drafts" }) })).toBeNull();
    session.viewer = null;
    expect(await AnnouncementViews({ searchParams: Promise.resolve({}) })).toBeNull();
  });
});
