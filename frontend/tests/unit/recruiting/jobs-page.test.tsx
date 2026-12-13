import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Jobs } from "@/components/recruiting/jobs/jobs";
import type { Viewer } from "@/lib/session/viewer";

import { jobSource, requisitionSource } from "../../support/recruiting";
import { fakeApi, pageWrapper, testQueryClient, viewerAs, withClock, type FakeApi } from "../../support/talent";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

const MEERA: Viewer = { ...viewerAs("hr", "Meera Iyer"), permissions: ["recruiting.read", "recruiting.write", "recruiting.manage", "compensation.write"] };
/** Someone who may look at jobs but not open one. */
const LOOKER: Viewer = { ...viewerAs("manager", "Arjun Mehta"), permissions: ["recruiting.read"] };

const DEPARTMENTS = [
  { id: "dept-engineering", name: "Engineering" },
  { id: "dept-design", name: "Design" },
];
const LOCATIONS = [{ id: "loc-bengaluru", name: "Bengaluru office" }];
const ARJUN = { id: "emp-arjun-mehta", name: "Arjun Mehta", code: "VRV-0004", title: "Engineering Manager", tile_color: "#3c8c64" };

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  api.on("GET", /^\/recruiting\/requisitions\?/, (request) => {
    const query = new URL(request.url).searchParams;
    if (query.get("status") === "draft") {
      return Response.json({ items: [jobSource("req-draft", { title: "Product Designer", status: "draft", opened_at: null, allowed_actions: ["update", "submit", "delete"] })], next_cursor: null });
    }
    // Two pages, to show the list reads every one.
    return query.get("cursor") === "page-2"
      ? Response.json({ items: [jobSource("req-data", { title: "Data Engineer" })], next_cursor: null })
      : Response.json({ items: [jobSource("req-backend")], next_cursor: "page-2" });
  });
  api.on("GET", /^\/departments$/, () => Response.json(DEPARTMENTS));
  api.on("GET", /^\/locations$/, () => Response.json(LOCATIONS));
  api.on("GET", /^\/grades$/, () => Response.json([]));
  api.on("GET", /^\/recruiting\/requisitions\/req-backend$/, () => Response.json(requisitionSource()));
});

/** The page as the app shows it; the viewer is a promise the first render waits for. */
async function openPage(viewer: Viewer = MEERA) {
  await act(async () => {
    render(<Jobs />, { wrapper: pageWrapper(withClock(testQueryClient()), viewer) });
  });
}

describe("the jobs page", () => {
  it("lists every job, page after page, as cards", async () => {
    await openPage();

    const list = await screen.findByRole("list", { name: "Jobs" });
    await waitFor(() => expect(within(list).getAllByTestId("job-card").map((card) => card.dataset.jobId)).toEqual(["req-backend", "req-data"]));
    const [first] = api.sent("GET", /^\/recruiting\/requisitions\?/);
    expect(new URL(first?.url ?? "http://web.test").searchParams.get("limit")).toBe("100");
    expect(screen.getByRole("button", { name: "New job" })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Department" })).toBeTruthy();
  });

  it("filters by status", async () => {
    await openPage();
    await screen.findByRole("list", { name: "Jobs" });

    fireEvent.change(screen.getByRole("combobox", { name: "Status" }), { target: { value: "draft" } });

    await waitFor(() => expect(screen.getAllByTestId("job-card").map((card) => card.dataset.jobId)).toEqual(["req-draft"]));
  });

  it("keeps New job and the department filter from those who only look", async () => {
    await openPage(LOOKER);
    await screen.findByRole("list", { name: "Jobs" });

    expect(screen.queryByRole("button", { name: "New job" })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Department" })).toBeNull();
  });

  it("opens a job's drawer: where it stands, its details, and its next steps", async () => {
    api.on("POST", /^\/recruiting\/requisitions\/req-backend\/hold$/, () => Response.json(requisitionSource({ status: "on_hold", allowed_actions: ["update", "reopen", "close"], version: 5 })));
    await openPage();

    fireEvent.click(await screen.findByRole("button", { name: "Details of Senior Backend Engineer" }));

    const drawer = await screen.findByRole("dialog", { name: "Senior Backend Engineer" });
    await within(drawer).findByTestId("requisition-details");
    expect(within(drawer).getByRole("list", { name: "Where the job stands" })).toBeTruthy();
    expect(within(drawer).getByText("L4 to L5")).toBeTruthy();
    expect(within(drawer).getByRole("link", { name: "Open the pipeline" }).getAttribute("href")).toBe("/app/recruiting/jobs/req-backend");
    expect(within(drawer).getByText("Build and run the services behind payroll and hiring.")).toBeTruthy();
    expect(
      within(drawer)
        .getAllByRole("button")
        .map((button) => button.textContent)
        .filter((text) => text !== ""),
    ).toEqual(["Edit", "Put on hold", "Close the job"]);

    fireEvent.click(within(drawer).getByRole("button", { name: "Put on hold" }));

    await waitFor(() => expect(api.sent("POST", /hold$/)).toHaveLength(1));
    expect(api.sent("POST", /hold$/)[0]?.headers.get("If-Match")).toBe('"4"');
  });

  it("closes a job with its reason, rejecting the candidates still open", async () => {
    api.on("POST", /^\/recruiting\/requisitions\/req-backend\/close$/, () => Response.json(requisitionSource({ status: "closed", closed_reason: "cancelled", allowed_actions: [] })));
    await openPage();
    fireEvent.click(await screen.findByRole("button", { name: "Details of Senior Backend Engineer" }));
    const drawer = await screen.findByRole("dialog", { name: "Senior Backend Engineer" });

    fireEvent.click(await within(drawer).findByRole("button", { name: "Close the job" }));
    const dialog = screen.getByRole("dialog", { name: "Close Senior Backend Engineer" });
    fireEvent.click(within(dialog).getByRole("radio", { name: "The hiring is called off" }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Reject the candidates still in the pipeline/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Close the job" }));

    await waitFor(() => expect(api.sent("POST", /close$/)).toHaveLength(1));
    expect(await api.sent("POST", /close$/)[0]?.json()).toEqual({ reason: "cancelled", reject_remaining: true });
  });

  it("checks a new job before saving it as a draft, then offers to submit it", async () => {
    const draft = requisitionSource({ id: "req-new", title: "Platform Engineer", status: "draft", opened_at: null, grade_from: null, grade_to: null, allowed_actions: ["update", "submit", "delete"] });
    api.on("GET", /^\/people\?/, () => Response.json({ items: [ARJUN], next_cursor: null }));
    api.on("POST", /^\/recruiting\/requisitions$/, () => Response.json(draft, { status: 201 }));
    await openPage();
    fireEvent.click(await screen.findByRole("button", { name: "New job" }));
    const drawer = await screen.findByRole("dialog", { name: "New job" });

    fireEvent.click(within(drawer).getByRole("button", { name: "Save draft" }));
    expect(await within(drawer).findByText("Name the job in at least 3 characters.")).toBeTruthy();
    expect(within(drawer).getByText("Choose a department.")).toBeTruthy();
    expect(within(drawer).getByText("Choose the hiring manager.")).toBeTruthy();
    expect(within(drawer).getByText("Describe the job.")).toBeTruthy();
    expect(api.sent("POST", /^\/recruiting\/requisitions$/)).toHaveLength(0);

    fireEvent.change(within(drawer).getByRole("textbox", { name: "Title" }), { target: { value: "Platform Engineer" } });
    await waitFor(() => expect(within(drawer).getAllByRole("option", { name: "Engineering" })).toHaveLength(1));
    fireEvent.change(within(drawer).getByRole("combobox", { name: "Department" }), { target: { value: "dept-engineering" } });
    fireEvent.change(within(drawer).getByRole("combobox", { name: "Office" }), { target: { value: "loc-bengaluru" } });
    fireEvent.change(within(drawer).getByRole("searchbox", { name: "Hiring manager" }), { target: { value: "Arjun" } });
    fireEvent.click(await within(drawer).findByRole("button", { name: /Arjun Mehta/ }));
    fireEvent.change(within(drawer).getByRole("textbox", { name: "Description (Markdown)" }), { target: { value: "Keep the platform **fast**." } });
    fireEvent.click(within(drawer).getByRole("radio", { name: "Preview" }));
    expect(within(drawer).getByTestId("description-preview").querySelector("strong")?.textContent).toBe("fast");
    fireEvent.click(within(drawer).getByRole("button", { name: "Save draft" }));

    await waitFor(() => expect(api.sent("POST", /^\/recruiting\/requisitions$/)).toHaveLength(1));
    const [request] = api.sent("POST", /^\/recruiting\/requisitions$/);
    expect(request?.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(await request?.json()).toEqual({
      title: "Platform Engineer",
      department_id: "dept-engineering",
      location_id: "loc-bengaluru",
      employment_type: "full_time",
      grade_from: null,
      grade_to: null,
      openings: 1,
      hiring_manager_id: "emp-arjun-mehta",
      description_md: "Keep the platform **fast**.",
    });
    const saved = await screen.findByRole("dialog", { name: "Platform Engineer" });
    expect(await within(saved).findByRole("button", { name: "Submit for approval" })).toBeTruthy();
  });
});
