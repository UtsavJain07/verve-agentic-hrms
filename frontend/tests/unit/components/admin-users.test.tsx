import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useUpdateUser } from "@/components/admin/users/use-update-user";
import { adminUsersOptions } from "@/lib/admin/queries";
import type { AdminUser } from "@/lib/api/types";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

/** The fake network: a PATCH waits until the test releases it, so the optimistic state can be seen. */
const network = vi.hoisted(() => ({
  patch: null as null | { request: Request; respond: (response: Response) => void },
}));

vi.mock("@/lib/api/client", async () => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    api: createClient({
      baseUrl: "http://web.test/api/proxy",
      fetch: (request: Request) => {
        if (request.method === "PATCH") {
          return new Promise<Response>((resolve) => {
            network.patch = { request, respond: resolve };
          });
        }
        return Promise.resolve(Response.json({ items: [], next_cursor: null }));
      },
    }),
  };
});

const USER: AdminUser = {
  id: "01a25e37-21da-7420-8651-9394f08b834f",
  email: "aadi.naik@example.com",
  role: "employee",
  is_active: true,
  employee: null,
  last_login_at: null,
  version: 4,
};

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  const { queryKey } = adminUsersOptions({});
  client.setQueryData(queryKey, { pages: [{ items: [USER], next_cursor: null }], pageParams: [null] });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const hook = renderHook(() => useUpdateUser({}), { wrapper });
  const cached = () => client.getQueryData(queryKey)?.pages[0]?.items[0];
  const invalidated = () => client.getQueryState(queryKey)?.isInvalidated;
  return { hook, cached, invalidated };
}

beforeEach(() => {
  network.patch = null;
});

describe("useUpdateUser", () => {
  it("shows the change at once, sends the version it was made against, and keeps the API's answer", async () => {
    const { hook, cached } = setup();

    act(() => hook.result.current.mutate({ user: USER, change: { role: "hr" } }));

    await vi.waitFor(() => expect(network.patch).not.toBeNull());
    expect(cached()?.role).toBe("hr");
    expect(network.patch?.request.headers.get("if-match")).toBe('"4"');
    expect(await network.patch?.request.json()).toEqual({ role: "hr" });

    await act(async () => network.patch?.respond(Response.json({ ...USER, role: "hr", version: 5 })));

    await vi.waitFor(() => expect(cached()?.version).toBe(5));
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("aadi.naik@example.com now has the HR role.");
  });

  it("puts the row back and explains when someone else changed the user first", async () => {
    const { hook, cached, invalidated } = setup();

    act(() => hook.result.current.mutate({ user: USER, change: { is_active: false } }));
    await vi.waitFor(() => expect(cached()?.is_active).toBe(false));

    const stale = { type: "urn:verve:problem:precondition-failed", title: "Precondition failed", status: 412 };
    await act(async () =>
      network.patch?.respond(new Response(JSON.stringify(stale), { status: 412, headers: { "content-type": "application/problem+json" } })),
    );

    await vi.waitFor(() => expect(vi.mocked(toast.error)).toHaveBeenCalled());
    expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toMatch(/^Someone changed aadi\.naik@example\.com just now/);
    // Back to what the server last said, and marked to be read again.
    expect(cached()?.is_active).toBe(true);
    await vi.waitFor(() => expect(invalidated()).toBe(true));
  });
});
