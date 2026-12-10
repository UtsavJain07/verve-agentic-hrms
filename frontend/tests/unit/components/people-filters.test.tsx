import { act, renderHook } from "@testing-library/react";
import { withNuqsTestingAdapter, type UrlUpdateEvent } from "nuqs/adapters/testing";
import { describe, expect, it, vi } from "vitest";

import { hasActiveFilters, toPeopleListParams, usePeopleFilters } from "@/components/people/people-filters";

const DEPARTMENT = "0193a7c2-0000-7000-8000-000000009001";

function renderFilters(searchParams: string) {
  const onUrlUpdate = vi.fn<(event: UrlUpdateEvent) => void>();
  const hook = renderHook(() => usePeopleFilters(), { wrapper: withNuqsTestingAdapter({ searchParams, onUrlUpdate }) });
  return { hook, onUrlUpdate };
}

describe("usePeopleFilters: URL to filters", () => {
  it("reads every filter from the address", () => {
    const { hook } = renderFilters(`?q=priya&department=${DEPARTMENT}&status=notice&sort=join_date&view=grid&add=true`);
    expect(hook.result.current[0]).toEqual({
      q: "priya",
      department: DEPARTMENT,
      location: null,
      status: "notice",
      sort: "join_date",
      view: "grid",
      add: true,
    });
  });

  it("falls back to the defaults for missing or unknown values", () => {
    const { hook } = renderFilters("?status=retired&sort=salary&view=cards&add=1");
    expect(hook.result.current[0]).toEqual({
      q: "",
      department: null,
      location: null,
      status: null,
      sort: "name",
      view: "table",
      // Only "true" opens the dialog, so links must say ?add=true.
      add: false,
    });
  });
});

describe("usePeopleFilters: filters to URL", () => {
  it("writes a change into the address, replacing the history entry", async () => {
    const { hook, onUrlUpdate } = renderFilters("?q=priya");
    await act(() => hook.result.current[1]({ status: "notice", view: "grid" }));
    const update = onUrlUpdate.mock.calls.at(-1)?.[0];
    expect(update?.searchParams.get("q")).toBe("priya");
    expect(update?.searchParams.get("status")).toBe("notice");
    expect(update?.searchParams.get("view")).toBe("grid");
    expect(update?.options.history).toBe("replace");
  });

  it("drops a filter from the address when it goes back to its default", async () => {
    const { hook, onUrlUpdate } = renderFilters("?q=priya&view=grid");
    await act(() => hook.result.current[1]({ q: "", view: "table" }));
    expect(onUrlUpdate.mock.calls.at(-1)?.[0].queryString).toBe("");
  });
});

describe("toPeopleListParams", () => {
  const blank = { q: "", department: null, location: null, status: null, sort: "name" } as const;

  it("sends only what narrows the list, with the search trimmed", () => {
    expect(toPeopleListParams(blank)).toEqual({ sort: "name" });
    expect(toPeopleListParams({ ...blank, q: "  data analyst ", department: DEPARTMENT, status: "active" })).toEqual({
      q: "data analyst",
      department_id: DEPARTMENT,
      status: "active",
      sort: "name",
    });
  });

  it("ignores what a hand-edited link got wrong instead of sending it", () => {
    expect(toPeopleListParams({ ...blank, q: "   ", department: "not-an-id", location: "42" })).toEqual({ sort: "name" });
    expect(toPeopleListParams({ ...blank, q: "x".repeat(150) }).q).toHaveLength(100);
  });

  it("knows when anything narrows the list", () => {
    expect(hasActiveFilters(blank)).toBe(false);
    expect(hasActiveFilters({ ...blank, q: " " })).toBe(false);
    expect(hasActiveFilters({ ...blank, status: "exited" })).toBe(true);
  });
});
