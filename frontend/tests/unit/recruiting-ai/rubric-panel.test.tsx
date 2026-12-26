import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RubricPanel } from "@/components/recruiting/rubric/rubric-panel";
import RubricView from "@/components/recruiting/rubric/rubric-view";
import type { RubricCriterionIn } from "@/lib/recruiting/rubric";
import type { Viewer } from "@/lib/session/viewer";

import { fakeApi, pageWrapper, problemResponse, testQueryClient, withClock, type FakeApi } from "../../support/talent";
import { JOB_ID, NOW, approvedRubric, recruiter, rubric, rubricView } from "./fixtures";

vi.mock("motion/react", () => import("../../support/motion"));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/navigation", () => ({ useParams: () => ({ id: "6f1c2a8e-0000-4000-8000-000000000001" }), useRouter: () => ({ refresh: vi.fn(), push: vi.fn() }) }));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

const RUBRIC_PATH = new RegExp(`^/recruiting/requisitions/${JOB_ID}/rubric$`);
const HR = recruiter("hr");

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  vi.mocked(toast.success).mockClear();
});

async function openPanel(viewer: Viewer = HR) {
  await act(async () => {
    render(<RubricPanel />, { wrapper: pageWrapper(withClock(testQueryClient()), viewer) });
  });
}

function heading(): HTMLElement {
  return screen.getByRole("heading", { level: 2 });
}

describe("the rubric page", () => {
  it("drafts a rubric with AI when the job has none, and opens it to edit", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView()));
    api.on("POST", /\/rubric\/draft$/, () => Response.json(rubric(), { status: 201 }));
    await openPanel();

    expect((await screen.findByRole("heading", { name: "No rubric yet" })).tagName).toBe("H2");
    fireEvent.click(screen.getByRole("button", { name: "Draft with AI" }));

    expect(await screen.findByRole("heading", { name: "Revision 1" })).toBeTruthy();
    expect(screen.getByTestId("rubric-status").textContent).toBe("Draft");
    expect(screen.getByText("Drafted with AI")).toBeTruthy();
    expect(screen.getAllByTestId("criterion-row")).toHaveLength(5);
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Drafted 5 criteria from the job description", expect.anything());
    await waitFor(() => expect(document.activeElement).toBe(heading()));
    expect(api.sent("POST", /\/rubric\/draft$/)).toHaveLength(1);
  });

  it("saves the changed weights with the draft's version, then sends it for approval with the new one", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView({ open: rubric() })));
    api.on("PUT", /^\/recruiting\/rubrics\/rubric-1$/, async (request) => {
      const body = (await request.json()) as { criteria: RubricCriterionIn[] };
      return Response.json(rubric({ version: 2, criteria: body.criteria.map((criterion, index) => ({ ...criterion, id: criterion.id ?? `c${index + 1}` })) }));
    });
    api.on("POST", /^\/recruiting\/rubrics\/rubric-1\/submit$/, () =>
      Response.json(rubric({ status: "pending_approval", version: 3, approval_id: "approval-1", submitted_at: NOW })),
    );
    await openPanel();

    fireEvent.keyDown(await screen.findByRole("slider", { name: "Weight of Python" }), { key: "ArrowRight" });
    fireEvent.click(screen.getByRole("button", { name: "Send for approval" }));

    await waitFor(() => expect(screen.getByTestId("rubric-status").textContent).toBe("Waiting for approval"));
    const [save] = api.sent("PUT", /rubrics\/rubric-1$/);
    expect(save?.headers.get("If-Match")).toBe('"1"');
    const body = (await save?.json()) as { criteria: RubricCriterionIn[] };
    expect(body.criteria.map((criterion) => [criterion.id, criterion.weight])).toEqual([
      ["c1", 25],
      ["c2", 19],
      ["c3", 19],
      ["c4", 19],
      ["c5", 18],
    ]);
    const [submit] = api.sent("POST", /submit$/);
    expect(submit?.headers.get("If-Match")).toBe('"2"');
    // Waiting for approval, it can no longer be edited.
    expect(screen.queryByTestId("rubric-editor")).toBeNull();
    expect(screen.getAllByTestId("rubric-criterion")).toHaveLength(5);
    expect(screen.getByText(/Another HR person decides it in their Approvals/)).toBeTruthy();
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Sent for approval", expect.anything());
  });

  it("shows a rubric waiting for approval to HR without an editor or ways to start another", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView({ open: rubric({ status: "pending_approval", submitted_at: NOW }) })));
    await openPanel();

    expect(await screen.findByRole("heading", { name: "Revision 1" })).toBeTruthy();
    expect(screen.getByTestId("rubric-status").textContent).toBe("Waiting for approval");
    expect(screen.queryByTestId("rubric-editor")).toBeNull();
    expect(screen.queryByRole("button", { name: "Draft with AI" })).toBeNull();
  });

  it("lets a hiring manager read the approved rubric, and change nothing", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView({ approved: approvedRubric() })));
    await openPanel(recruiter("manager", "Arjun Mehta"));

    expect(await screen.findByRole("heading", { name: "Revision 1" })).toBeTruthy();
    expect(screen.getByTestId("rubric-status").textContent).toBe("Approved");
    expect(screen.getByText(/Approved by Rohan Kulkarni/)).toBeTruthy();
    const criteria = screen.getAllByTestId("rubric-criterion");
    expect(criteria).toHaveLength(5);
    expect(within(criteria[0] as HTMLElement).getByText("Python")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("starts a new revision from the approved one, which stays in use until the new one is approved", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView({ approved: approvedRubric() })));
    api.on("POST", RUBRIC_PATH, async (request) => {
      const body = (await request.json()) as { criteria: RubricCriterionIn[] };
      return Response.json(rubric({ id: "rubric-2", revision: 2, drafted_by_ai: false, criteria: body.criteria.map((criterion, index) => ({ ...criterion, id: criterion.id ?? `c${index + 1}` })) }), {
        status: 201,
      });
    });
    await openPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Start a new revision" }));
    expect(screen.getByRole("heading", { name: "A new revision" })).toBeTruthy();
    expect(screen.getByText("Not saved yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("heading", { name: "Revision 2" })).toBeTruthy();
    expect(screen.getByTestId("rubric-status").textContent).toBe("Draft");
    expect(screen.getByText("Revision 1 stays in use for screening until this one is approved.")).toBeTruthy();
    const [create] = api.sent("POST", RUBRIC_PATH);
    const body = (await create?.json()) as { criteria: RubricCriterionIn[] };
    expect(body.criteria.map((criterion) => criterion.name)).toEqual(["Python", "Postgres", "Distributed systems", "Testing", "Communication"]);
  });

  it("writes a rubric by hand, and can leave it unsaved", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView()));
    await openPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Write by hand" }));
    expect(screen.getByRole("heading", { name: "A new rubric" })).toBeTruthy();
    expect(screen.getAllByTestId("weight-input").map((input) => (input as HTMLInputElement).value)).toEqual(["20", "20", "20", "20", "20"]);
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.getByRole("heading", { name: "No rubric yet" })).toBeTruthy();
  });

  it("says why a draft could not be made and reads the rubric again", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView()));
    api.on("POST", /\/rubric\/draft$/, () => problemResponse(409, "rubric-draft-exists", "This job already has a rubric being written."));
    await openPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Draft with AI" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    await waitFor(() => expect(api.sent("GET", RUBRIC_PATH)).toHaveLength(2));
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Draft with AI" }).disabled).toBe(false);
  });

  it("refuses people outside hiring", async () => {
    await act(async () => {
      render(<RubricView />, { wrapper: pageWrapper(testQueryClient(), recruiter("employee", "Kiran Dutta")) });
    });
    expect(screen.getByText("Screening rubrics are for HR, admins and the job's hiring manager.")).toBeTruthy();
    expect(api.requests).toHaveLength(0);
  });
});
