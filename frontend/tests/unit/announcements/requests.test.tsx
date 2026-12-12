import type { ReactNode } from "react";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { toPostView } from "@/lib/announcements/mappers";
import { usePostRequests, useReaction } from "@/lib/announcements/mutations";
import { postsOptions, type PostsData } from "@/lib/announcements/queries";
import { queryKeys } from "@/lib/api/query-keys";

import { announcementSource, fakeApi, problemResponse, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

let fake: FakeApi;

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
});

function hookWith<T>(client: QueryClient, hook: () => T) {
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderHook(hook, { wrapper }).result;
}

describe("reacting to a post", () => {
  const post = toPostView(announcementSource("a1", { reactions: [{ kind: "thumbs_up", count: 3, mine: false }] }));
  const feedKey = postsOptions(null).queryKey;

  function seeded() {
    const client = testQueryClient();
    client.setQueryData<PostsData>(feedKey, { pages: [{ items: [post], next_cursor: null }], pageParams: [null] });
    const like = () => client.getQueryData<PostsData>(feedKey)?.pages[0]?.items[0]?.reactions.find((reaction) => reaction.kind === "thumbs_up");
    return { client, like };
  }

  it("counts the reaction at once, then shows everyone's latest counts from the API", async () => {
    const { client, like } = seeded();
    let release: (response: Response) => void = () => undefined;
    fake.on("PUT", /^\/announcements\/a1\/reactions\/thumbs_up$/, () => new Promise((resolve) => (release = resolve)));
    const result = hookWith(client, () => useReaction());

    act(() => result.current.mutate({ post, kind: "thumbs_up" }));

    await vi.waitFor(() => expect(fake.sent("PUT", /reactions/)).toHaveLength(1));
    expect(like()).toEqual({ kind: "thumbs_up", count: 4, mine: true });

    await act(async () => release(Response.json([{ kind: "thumbs_up", count: 5, mine: true }])));
    await vi.waitFor(() => expect(like()).toEqual({ kind: "thumbs_up", count: 5, mine: true }));
  });

  it("takes a reaction back with DELETE, and restores the bar when the API refuses", async () => {
    const { client, like } = seeded();
    const mine = { ...post, reactions: post.reactions.map((reaction) => (reaction.kind === "thumbs_up" ? { ...reaction, mine: true } : reaction)) };
    client.setQueryData<PostsData>(feedKey, { pages: [{ items: [mine], next_cursor: null }], pageParams: [null] });
    fake.on("DELETE", /^\/announcements\/a1\/reactions\/thumbs_up$/, () => problemResponse(404, "not-found"));
    const result = hookWith(client, () => useReaction());

    await act(async () => {
      await result.current.mutateAsync({ post: mine, kind: "thumbs_up" }).catch(() => undefined);
    });

    expect(fake.sent("DELETE", /reactions/)).toHaveLength(1);
    expect(like()).toEqual({ kind: "thumbs_up", count: 3, mine: true });
  });
});

describe("the composer's and post actions' requests", () => {
  const fields = {
    title: "Office closed on Friday",
    body_md: "The office is closed.",
    priority: "normal" as const,
    audience: "everyone" as const,
    audience_ids: [],
  };

  it("creates a draft with an Idempotency-Key and answers with the post as the page shows it", async () => {
    fake.on("POST", /^\/announcements$/, () => Response.json(announcementSource("a9", { status: "draft", published_at: null }), { status: 201 }));
    const result = hookWith(testQueryClient(), () => usePostRequests());

    const created = await result.current.create(fields);

    expect(created).toMatchObject({ id: "a9", status: "draft" });
    const [request] = fake.sent("POST", /^\/announcements$/);
    expect(request?.headers.get("idempotency-key")).toBeTruthy();
    expect(await request?.json()).toEqual(fields);
  });

  it("edits with If-Match, and publishes with the pin and no If-Match", async () => {
    const draft = toPostView(announcementSource("a9", { status: "draft", published_at: null, version: 2 }));
    fake.on("PATCH", /^\/announcements\/a9$/, () => Response.json(announcementSource("a9", { status: "draft", version: 3 })));
    fake.on("POST", /^\/announcements\/a9\/publish$/, () => Response.json(announcementSource("a9", { pinned: true, version: 4 })));
    const result = hookWith(testQueryClient(), () => usePostRequests());

    await result.current.update(draft, { title: "Office closed on Friday 12th" });
    const published = await result.current.publish(draft, { pinned: true });

    expect(fake.sent("PATCH", /a9$/)[0]?.headers.get("if-match")).toBe('"2"');
    const [publish] = fake.sent("POST", /publish$/);
    expect(publish?.headers.get("if-match")).toBeNull();
    expect(await publish?.json()).toEqual({ pinned: true });
    expect(published).toMatchObject({ status: "published", pinned: true, version: 4 });
  });

  it("archives and deletes, then reads every list again", async () => {
    const client = testQueryClient();
    const draftsKey = postsOptions("draft").queryKey;
    client.setQueryData<PostsData>(draftsKey, { pages: [{ items: [], next_cursor: null }], pageParams: [null] });
    fake.on("POST", /^\/announcements\/a1\/archive$/, () => Response.json(announcementSource("a1", { status: "archived" })));
    fake.on("DELETE", /^\/announcements\/a2$/, () => new Response(null, { status: 204 }));
    const result = hookWith(client, () => usePostRequests());

    await act(async () => {
      await result.current.archive(toPostView(announcementSource("a1")));
    });
    expect(client.getQueryState(draftsKey)?.isInvalidated).toBe(true);

    client.setQueryData<PostsData>(draftsKey, { pages: [{ items: [], next_cursor: null }], pageParams: [null] });
    await act(async () => {
      await result.current.remove(toPostView(announcementSource("a2", { status: "draft" })));
    });
    expect(fake.sent("DELETE", /a2$/)).toHaveLength(1);
    expect(client.getQueryState(queryKeys.announcements.list({ status: "draft" }))?.isInvalidated).toBe(true);
  });
});
