import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuditRow } from "@/components/admin/audit/audit-row";
import { VerifyChain } from "@/components/admin/audit/verify-chain";
import { MotionProvider } from "@/components/motion/motion-provider";
import type { AuditEvent, AuditVerifyResult } from "@/lib/api/types";

import { setMediaQuery } from "../../support/media";

/** What the fake network answers, per proxy path. */
const network = vi.hoisted(() => ({ answers: new Map<string, () => Response>() }));

vi.mock("@/lib/api/client", async () => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    api: createClient({
      baseUrl: "http://web.test/api/proxy",
      fetch: (request: Request) =>
        Promise.resolve(network.answers.get(new URL(request.url).pathname)?.() ?? new Response(null, { status: 404 })),
    }),
  };
});

const json = (body: unknown, status = 200, contentType = "application/json") => () =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": contentType } });

function renderWithQueries(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MotionProvider>{ui}</MotionProvider>
    </QueryClientProvider>,
  );
}

function verified(overrides: Partial<AuditVerifyResult> = {}): AuditVerifyResult {
  return { ok: true, checked: 17, first_broken_seq: null, reason: null, verified_at: "2026-12-09T22:52:53.183Z", ...overrides };
}

beforeEach(() => {
  network.answers.clear();
});

describe("VerifyChain", () => {
  it("says nothing has been checked until asked", () => {
    renderWithQueries(<VerifyChain />);
    expect(screen.getByRole("status").textContent).toContain("Not checked since this page opened.");
  });

  it("announces an intact chain", async () => {
    network.answers.set("/api/proxy/audit/verify", json(verified()));
    renderWithQueries(<VerifyChain />);

    fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));

    await vi.waitFor(() => expect(screen.getByRole("status").textContent).toContain("Chain intact"));
    expect(screen.getByRole("status").textContent).toContain("All 17 events are unchanged and linked in order.");
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Verify again" }).disabled).toBe(false);
  });

  it("names the first broken event and why, with reduced motion too", async () => {
    setMediaQuery("(prefers-reduced-motion: reduce)", true);
    network.answers.set("/api/proxy/audit/verify", json(verified({ ok: false, first_broken_seq: 9, reason: "broken link" })));
    renderWithQueries(<VerifyChain />);

    fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));

    await vi.waitFor(() => expect(screen.getByRole("status").textContent).toContain("Chain broken"));
    expect(screen.getByRole("status").textContent).toContain("Event #9 fails the check.");
    expect(screen.getByRole("status").textContent).toContain("The event before it was changed or replaced");
  });

  it("explains a check that could not run", async () => {
    const down = { type: "urn:verve:problem:service-unavailable", title: "Service unavailable", status: 503, detail: "The database is unavailable. Try again shortly." };
    network.answers.set("/api/proxy/audit/verify", json(down, 503, "application/problem+json"));
    renderWithQueries(<VerifyChain />);

    fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));

    await vi.waitFor(() => expect(screen.getByRole("status").textContent).toContain("The check did not run."));
    expect(screen.getByRole("status").textContent).toContain("The database is unavailable.");
  });
});

describe("AuditRow", () => {
  const event: AuditEvent = {
    seq: 14,
    chain_seq: 14,
    at: "2026-12-09T22:49:34.140Z",
    actor: { user_id: "01a25e37-1fa5-71a3-84bf-fa6f4e819ee5", name: "Meera Iyer" },
    channel: "ui",
    action: "employee.updated",
    entity_type: "employee",
    entity_id: "01a25cff-7014-74dd-8323-b0fe7defec5a",
    before: { title: "Data Analyst" },
    after: { title: "Senior Data Analyst" },
    request_id: "e71a5743336b4c87b69648917397ffab",
  };

  it("opens and closes what the event changed", () => {
    render(
      <table>
        <tbody>
          <AuditRow event={event} />
        </tbody>
      </table>,
    );
    const toggle = screen.getByRole("button", { name: "Show 1 field of event 14, employee.updated" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.hasAttribute("aria-controls")).toBe(false);

    fireEvent.click(toggle);

    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const details = screen.getByRole("table", { name: "What event 14 (employee.updated) recorded" });
    expect(details.textContent).toContain("Data Analyst");
    expect(details.textContent).toContain("Senior Data Analyst");
    expect(toggle.getAttribute("aria-controls")).toBe(details.closest("tr")?.id);

    fireEvent.click(toggle);
    expect(screen.queryByRole("table", { name: /What event 14/ })).toBeNull();
  });

  it("links events about a person to their profile, and names the system when no one acted", () => {
    render(
      <table>
        <tbody>
          <AuditRow event={{ ...event, actor: null, channel: "system" }} />
        </tbody>
      </table>,
    );
    expect(screen.getByRole("link", { name: /open this person's profile/ }).getAttribute("href")).toBe(`/app/people/${event.entity_id}`);
    expect(screen.getAllByText("System").length).toBeGreaterThan(0);
  });
});
