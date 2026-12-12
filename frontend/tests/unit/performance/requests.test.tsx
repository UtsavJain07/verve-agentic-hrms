import type { ReactNode } from "react";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { queryKeys } from "@/lib/api/query-keys";
import { toCycleView, toGoalView, toNineBoxBoard, toReviewView } from "@/lib/performance/mappers";
import { useCheckIn, useCycleRequests, useGoalRequests, useNineBoxMove, useReviewRequests } from "@/lib/performance/mutations";
import { goalsOptions, nineBoxOptions, reviewsOptions, type GoalsData } from "@/lib/performance/queries";

import {
  candidateSource,
  cycleSource,
  fakeApi,
  goalSource,
  keyResultSource,
  placementSource,
  problemResponse,
  reviewSource,
  testQueryClient,
  type FakeApi,
} from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

let fake: FakeApi;

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
});

/** An answer the test releases when it is ready, so the optimistic state can be seen first. */
function held() {
  let release: (response: Response) => void = () => undefined;
  const answer = new Promise<Response>((resolve) => {
    release = resolve;
  });
  return { answer: () => answer, release };
}

function hookWith<T>(client: QueryClient, hook: () => T) {
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderHook(hook, { wrapper }).result;
}

describe("checking in on a key result", () => {
  const checked = keyResultSource("kr-1", { start_value: "0.00", target_value: "20.00", current_value: "5.00", progress: "25.0", version: 3 });
  const goal = toGoalView(goalSource("g1", { key_results: [checked] }));
  const listKey = goalsOptions({ scope: "mine" }).queryKey;

  function seeded() {
    const client = testQueryClient();
    client.setQueryData<GoalsData>(listKey, { pages: [{ items: [goal], next_cursor: null }], pageParams: [null] });
    const cached = () => client.getQueryData<GoalsData>(listKey)?.pages[0]?.items[0];
    return { client, cached };
  }

  it("moves both bars at once, sends the value with the version it was read at, and keeps the API's answer", async () => {
    const { client, cached } = seeded();
    const patch = held();
    fake.on("PATCH", /^\/performance\/key-results\/kr-1$/, patch.answer);
    const result = hookWith(client, () => useCheckIn());
    const keyResult = goal.keyResults[0]!;

    act(() => result.current.mutate({ goal, keyResult, current: 10 }));

    await vi.waitFor(() => expect(fake.sent("PATCH", /key-results/)).toHaveLength(1));
    expect(cached()?.keyResults[0]).toMatchObject({ current: 10, progress: 50 });
    expect(cached()?.progress).toBe(50);
    const [request] = fake.sent("PATCH", /key-results/);
    expect(request?.headers.get("if-match")).toBe('"3"');
    expect(await request?.json()).toEqual({ current_value: "10" });

    await act(async () =>
      patch.release(Response.json({ ...keyResultSource("kr-1", { current_value: "10.00", progress: "50.0", version: 4 }), goal_id: "g1" })),
    );
    await vi.waitFor(() => expect(cached()?.keyResults[0]?.version).toBe(4));
    expect(client.getQueryState(listKey)?.isInvalidated).toBe(true);
  });

  it("puts the bars back when the API refuses the check-in", async () => {
    const { client, cached } = seeded();
    fake.on("PATCH", /^\/performance\/key-results\/kr-1$/, () => problemResponse(412, "version-mismatch"));
    const result = hookWith(client, () => useCheckIn());

    await act(async () => {
      await result.current.mutateAsync({ goal, keyResult: goal.keyResults[0]!, current: 18 }).catch(() => undefined);
    });

    expect(cached()?.keyResults[0]).toMatchObject({ current: 5, progress: 25 });
    expect(cached()?.progress).toBe(25);
  });
});

describe("the goal drawer's requests", () => {
  const fields = { title: "Make payroll questions rare", description: null, cycle_id: null, due_on: null, employee_id: "emp-priya-nair" };

  it("sends a retried goal with the same Idempotency-Key, and a later identical one with a new key", async () => {
    let fail = true;
    fake.on("POST", /^\/performance\/goals$/, () => {
      if (fail) {
        fail = false;
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      return Response.json(goalSource("g-new", { version: 1 }), { status: 201 });
    });
    const result = hookWith(testQueryClient(), () => useGoalRequests());

    await expect(result.current.createGoal(fields)).rejects.toThrow();
    await expect(result.current.createGoal(fields)).resolves.toEqual({ id: "g-new", version: 1 });
    await result.current.createGoal(fields);

    const keys = fake.sent("POST", /^\/performance\/goals$/).map((request) => request.headers.get("idempotency-key"));
    expect(keys).toHaveLength(3);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
  });

  it("edits with If-Match and adds key results one by one with their own keys", async () => {
    fake.on("PATCH", /^\/performance\/goals\/g1$/, () => Response.json(goalSource("g1", { version: 3 })));
    fake.on("POST", /^\/performance\/goals\/g1\/key-results$/, () => Response.json(keyResultSource("kr-9", { version: 1 }), { status: 201 }));
    fake.on("PATCH", /^\/performance\/key-results\/kr-1$/, () => Response.json(keyResultSource("kr-1", { version: 6 })));
    const result = hookWith(testQueryClient(), () => useGoalRequests());

    await expect(result.current.updateGoal("g1", 2, { title: "Fewer payroll questions" })).resolves.toEqual({ id: "g1", version: 3 });
    const fields = { title: "Answered within a day", start_value: "0", target_value: "20", unit: null };
    await expect(result.current.createKeyResult("g1", fields)).resolves.toEqual({ id: "kr-9", version: 1 });
    await expect(result.current.updateKeyResult("kr-1", 5, { target_value: "25" })).resolves.toEqual({ id: "kr-1", version: 6 });

    expect(fake.sent("PATCH", /goals\/g1$/)[0]?.headers.get("if-match")).toBe('"2"');
    expect(fake.sent("POST", /key-results$/)[0]?.headers.get("idempotency-key")).toBeTruthy();
    expect(await fake.sent("PATCH", /key-results\/kr-1$/)[0]?.json()).toEqual({ target_value: "25" });
  });
});

describe("review cycles", () => {
  const draft = toCycleView(cycleSource("c-h1", { name: "H1 2027", kind: "h1", year: 2027, status: "draft", version: 2 }));

  it("creates a draft from the half and year, with an Idempotency-Key, and reads the cycles again", async () => {
    const client = testQueryClient();
    client.setQueryData(queryKeys.performance.cycles, []);
    fake.on("POST", /^\/performance\/cycles$/, () => Response.json(cycleSource("c-h1", { status: "draft" }), { status: 201 }));
    const result = hookWith(client, () => useCycleRequests());

    await act(async () => {
      await result.current.create({ name: "H1 2027", kind: "h1", year: 2027, self_due: "2027-06-15", manager_due: "2027-06-30" });
    });

    const [request] = fake.sent("POST", /^\/performance\/cycles$/);
    expect(request?.headers.get("idempotency-key")).toBeTruthy();
    expect(await request?.json()).toEqual({ kind: "h1", year: 2027, name: "H1 2027", self_due: "2027-06-15", manager_due: "2027-06-30" });
    expect(client.getQueryState(queryKeys.performance.cycles)?.isInvalidated).toBe(true);
  });

  it("edits a draft with If-Match, and starts it without one, refreshing every performance list", async () => {
    const client = testQueryClient();
    const reviewsKey = reviewsOptions("c-h1", "mine").queryKey;
    client.setQueryData(reviewsKey, []);
    fake.on("PATCH", /^\/performance\/cycles\/c-h1$/, () => Response.json(cycleSource("c-h1", { status: "draft", version: 3 })));
    fake.on("POST", /^\/performance\/cycles\/c-h1\/activate$/, () => Response.json(cycleSource("c-h1", { status: "active", version: 4 })));
    const result = hookWith(client, () => useCycleRequests());

    await act(async () => {
      await result.current.update(draft, { self_due: "2027-06-20" });
    });
    expect(fake.sent("PATCH", /cycles\/c-h1$/)[0]?.headers.get("if-match")).toBe('"2"');
    expect(client.getQueryState(reviewsKey)?.isInvalidated).toBe(false);

    let started = draft;
    await act(async () => {
      started = await result.current.activate(draft);
    });
    expect(started.status).toBe("active");
    expect(fake.sent("POST", /activate$/)[0]?.headers.get("if-match")).toBeNull();
    expect(client.getQueryState(reviewsKey)?.isInvalidated).toBe(true);
  });
});

describe("submitting a review", () => {
  it("sends the rating and text, and shows the review moved on in every list at once", async () => {
    const client = testQueryClient();
    const review = toReviewView(reviewSource("r1", { can_submit_self: true }));
    const key = reviewsOptions("cycle-h2-2026", "mine").queryKey;
    client.setQueryData(key, [review]);
    fake.on("POST", /^\/performance\/reviews\/r1\/self$/, () =>
      Response.json(
        reviewSource("r1", {
          status: "manager_pending",
          self_rating: 4,
          self_text: "A steady half year of work.",
          self_submitted_at: "2026-12-10T05:00:00Z",
          version: 2,
        }),
      ),
    );
    const result = hookWith(client, () => useReviewRequests());

    await act(async () => {
      await result.current.submitSelf(review, { rating: 4, text: "A steady half year of work." });
    });

    expect(await fake.sent("POST", /self$/)[0]?.json()).toEqual({ rating: 4, text: "A steady half year of work." });
    expect(client.getQueryData<ReturnType<typeof toReviewView>[]>(key)?.[0]).toMatchObject({ status: "manager_pending", self: { rating: 4 } });
  });
});

describe("moving someone on the 9-box", () => {
  const key = nineBoxOptions("c-h1", null).queryKey;

  function seeded() {
    const client = testQueryClient();
    client.setQueryData(
      key,
      toNineBoxBoard({ placements: [placementSource("Priya Nair", 2, 2, 3)], unplaced: [candidateSource("Arjun Mehta", 3)] }),
    );
    const board = () => client.getQueryData(key);
    return { client, board };
  }

  it("moves them at once and sends If-Match with the placement's version", async () => {
    const { client, board } = seeded();
    const put = held();
    fake.on("PUT", /^\/performance\/ninebox\/c-h1\/emp-priya-nair$/, put.answer);
    const result = hookWith(client, () => useNineBoxMove("c-h1", null));

    act(() => result.current.mutate({ person: board()!.placed[0]!.person, to: { performance: 3, potential: 3 } }));

    await vi.waitFor(() => expect(fake.sent("PUT", /ninebox/)).toHaveLength(1));
    expect(board()?.placed[0]).toMatchObject({ performance: 3, potential: 3, version: 3 });
    const [request] = fake.sent("PUT", /ninebox/);
    expect(request?.headers.get("if-match")).toBe('"3"');
    expect(await request?.json()).toEqual({ performance: 3, potential: 3 });

    const placed = { ...placementSource("Priya Nair", 3, 3, 4), id: "p1", cycle_id: "c-h1", note: null, placed_at: "2026-12-10T05:00:00Z" };
    await act(async () => put.release(Response.json(placed)));
    await vi.waitFor(() => expect(board()?.placed[0]?.version).toBe(4));
  });

  it("places someone for the first time without If-Match", async () => {
    const { client, board } = seeded();
    fake.on("PUT", /^\/performance\/ninebox\/c-h1\/emp-arjun-mehta$/, () =>
      Response.json({ ...placementSource("Arjun Mehta", 3, 1, 1), id: "p2", cycle_id: "c-h1", note: null, placed_at: "2026-12-10T05:00:00Z" }),
    );
    const result = hookWith(client, () => useNineBoxMove("c-h1", null));

    await act(async () => {
      await result.current.mutateAsync({ person: board()!.unplaced[0]!.person, to: { performance: 3, potential: 1 } });
    });

    expect(fake.sent("PUT", /ninebox/)[0]?.headers.get("if-match")).toBeNull();
    expect(board()?.unplaced).toEqual([]);
    expect(board()?.placed.find((placement) => placement.person.name === "Arjun Mehta")).toMatchObject({ performance: 3, potential: 1, version: 1 });
  });

  it("puts them back and reads the board again when someone else moved them first", async () => {
    const { client, board } = seeded();
    fake.on("PUT", /ninebox/, () => problemResponse(412, "version-mismatch"));
    const result = hookWith(client, () => useNineBoxMove("c-h1", null));

    await act(async () => {
      await result.current.mutateAsync({ person: board()!.placed[0]!.person, to: { performance: 1, potential: 1 } }).catch(() => undefined);
    });

    expect(board()?.placed[0]).toMatchObject({ performance: 2, potential: 2, version: 3 });
    expect(client.getQueryState(key)?.isInvalidated).toBe(true);
  });
});
