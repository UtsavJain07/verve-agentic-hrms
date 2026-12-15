import type { ReactNode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import VeraView from "@/components/copilot/vera-view";
import { MEMORY_KEY, forgetRestore } from "@/lib/copilot/memory";
import { COMPOSER_ATTRIBUTE } from "@/lib/copilot/shortcut";
import { useCopilotStore } from "@/lib/copilot/store";

import { LEAVE_QUESTION, OTHER_THREAD_ID, RUN_ID, THREAD_ID, fakeRunStreams, json, run, thread, threadSummary } from "../../support/copilot";
import { fakeApi, testQueryClient, type FakeApi } from "../../support/talent";

vi.mock("motion/react", () => import("../../support/motion"));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
const address = vi.hoisted(() => ({ search: "" }));
const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ usePathname: () => "/app/vera", useSearchParams: () => new URLSearchParams(address.search), useRouter: () => router }));
vi.mock("@/components/providers/query-provider", () => ({ QueryProvider: ({ children }: { children: ReactNode }) => children }));
vi.mock("@/components/copilot/mini-graph-slot", () => ({ MiniGraphSlot: () => <div data-testid="mini-graph-slot" /> }));

let api: FakeApi;
let replaced: string[];

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  fakeRunStreams();
  window.sessionStorage.clear();
  forgetRestore();
  useCopilotStore.setState({ isOpen: false, used: false, threadId: null, lastRunId: null, waiting: false, returnFocus: null });
  address.search = "";
  window.history.replaceState(null, "", "/app/vera");
  replaced = [];
  router.replace.mockClear();
  router.push.mockClear();
  // The address follows the conversation through the history API, never through a navigation.
  const replaceState = window.history.replaceState.bind(window.history);
  vi.spyOn(window.history, "replaceState").mockImplementation((state: unknown, unused: string, url?: string | URL | null) => {
    replaced.push(String(url));
    replaceState(state, unused, url);
  });
  api.on("GET", /^\/copilot\/threads\?limit=30$/, () =>
    json({
      items: [threadSummary({ open_run_id: RUN_ID }), threadSummary({ id: OTHER_THREAD_ID, title: "Who is out next week", open_run_id: null })],
      next_cursor: null,
    }),
  );
  api.on("GET", /^\/copilot\/suggestions/, () => json({ prompts: [{ label: "Apply for leave", message: LEAVE_QUESTION }] }));
  api.on("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`), () => json(thread()));
});

function renderView() {
  return render(
    <QueryClientProvider client={testQueryClient()}>
      <VeraView />
    </QueryClientProvider>,
  );
}

describe("the Vera page", () => {
  it("lists the asker's conversations as links, the one still going marked", async () => {
    renderView();
    const list = screen.getByRole("navigation", { name: "Conversations" });
    const links = await within(list).findAllByRole("link");
    expect(links.map((link) => [link.textContent?.split("In progress")[0]?.replace(/(Mon|Tue|Wed|Thu|Fri|Sat|Sun) .*$/, ""), link.getAttribute("href")])).toEqual([
      ["Casual leave next week", `/app/vera?thread=${THREAD_ID}`],
      ["Who is out next week", `/app/vera?thread=${OTHER_THREAD_ID}`],
    ]);
    expect(links[0]?.textContent).toContain("In progress");
    expect(links.some((link) => link.hasAttribute("aria-current"))).toBe(false);
  });

  it("starts empty: what Vera does, prompts for this page, and the page's own message box", async () => {
    renderView();
    expect(await screen.findByRole("heading", { level: 2, name: "New conversation" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Apply for leave" })).toBeTruthy();
    expect(api.sent("GET", /^\/copilot\/suggestions\?page=%2Fapp%2Fvera$/)).toHaveLength(1);
    expect(screen.getByRole("textbox", { name: "Message Vera" }).getAttribute(COMPOSER_ATTRIBUTE)).toBe("page");
    expect(screen.getByRole("button", { name: "New conversation" }).hasAttribute("disabled")).toBe(true);
  });

  it("opens the conversation ?thread= names, marked current in the list", async () => {
    address.search = `thread=${THREAD_ID}`;
    window.history.replaceState(null, "", `/app/vera?thread=${THREAD_ID}`);
    replaced = [];
    renderView();
    expect(await screen.findByRole("heading", { level: 2, name: "Casual leave next week" })).toBeTruthy();
    expect(useCopilotStore.getState().threadId).toBe(THREAD_ID);
    expect(await screen.findByRole("heading", { level: 3, name: LEAVE_QUESTION })).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("link", { current: "page" }).getAttribute("href")).toBe(`/app/vera?thread=${THREAD_ID}`));
    expect(replaced).toEqual([]);
  });

  it("opens the conversation the tab remembers, and puts it in the address", async () => {
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify({ threadId: THREAD_ID, lastRunId: RUN_ID }));
    renderView();
    expect(await screen.findByRole("heading", { level: 2, name: "Casual leave next week" })).toBeTruthy();
    expect(replaced).toEqual([`/app/vera?thread=${THREAD_ID}`]);
  });

  it("starts a new conversation, and its address drops the old one", async () => {
    address.search = `thread=${THREAD_ID}`;
    window.history.replaceState(null, "", `/app/vera?thread=${THREAD_ID}`);
    replaced = [];
    renderView();
    await screen.findByRole("heading", { level: 2, name: "Casual leave next week" });
    fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    expect(useCopilotStore.getState().threadId).toBeNull();
    expect(replaced).toEqual(["/app/vera"]);
    expect(await screen.findByRole("heading", { level: 2, name: "New conversation" })).toBeTruthy();
  });

  it("sends the first message from the page, with the page as its context, and the new conversation reaches the address", async () => {
    api.on("POST", /^\/copilot\/threads$/, () => json({ thread: threadSummary({ open_run_id: RUN_ID }), run: run() }, 201));
    renderView();
    const box = screen.getByRole("textbox", { name: "Message Vera" });
    fireEvent.change(box, { target: { value: LEAVE_QUESTION } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.sent("POST", /^\/copilot\/threads$/)).toHaveLength(1));
    expect(await api.sent("POST", /^\/copilot\/threads$/)[0]!.json()).toEqual({ message: LEAVE_QUESTION, page: { page: "/app/vera" } });
    await waitFor(() => expect(replaced).toEqual([`/app/vera?thread=${THREAD_ID}`]));
    expect(window.location.search).toBe(`?thread=${THREAD_ID}`);
    expect(router.replace).not.toHaveBeenCalled();
    expect(router.push).not.toHaveBeenCalled();
  });
});
