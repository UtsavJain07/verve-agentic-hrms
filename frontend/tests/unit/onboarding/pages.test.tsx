import type { ReactElement } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ChecklistPage, { metadata as checklistMetadata } from "@/app/(app)/app/onboarding/[id]/page";
import OnboardingPage, { metadata as boardMetadata } from "@/app/(app)/app/onboarding/page";
import TemplatesPage, { metadata as templatesMetadata } from "@/app/(app)/app/onboarding/templates/page";
import { ChecklistDetail } from "@/components/onboarding/checklist-detail";
import { OnboardingBoard } from "@/components/onboarding/onboarding-board";
import { TemplateEditor } from "@/components/onboarding/template-editor";
import TemplatesView from "@/components/onboarding/templates-view";
import type { Viewer } from "@/lib/session/viewer";

import {
  CHECKLIST_ID,
  checklistCardSource,
  checklistSource,
  departmentSources,
  joinerTemplateSource,
  LEAVER,
  LEAVER_CHECKLIST_ID,
  leaverTemplateSource,
  myTaskSource,
  onboardingViewer,
  taskSource,
  TODAY,
} from "../../support/onboarding";
import { fakeApi, pageWrapper, problemResponse, testQueryClient, withClock, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
const route = vi.hoisted(() => ({ id: "" }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/navigation", () => ({ useParams: () => ({ id: route.id }), usePathname: () => "/app/onboarding", useRouter: () => ({ refresh: vi.fn() }) }));
// The page shells are tested around stand-ins for the parts that load after them.
vi.mock("@/components/onboarding/board-loader", () => ({ BoardLoader: () => <div data-testid="board-loader" /> }));
vi.mock("@/components/onboarding/checklist-loader", () => ({ ChecklistLoader: () => <div data-testid="checklist-loader" /> }));
vi.mock("@/components/onboarding/templates-loader", () => ({ TemplatesLoader: () => <div data-testid="templates-loader" /> }));

let fake: FakeApi;

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
});

async function renderView(view: ReactElement, viewer: Viewer = onboardingViewer("hr")) {
  await act(async () => {
    render(view, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), viewer) });
  });
}

function searchOf(request: Request | undefined): URLSearchParams {
  return new URL(request?.url ?? "http://web.test/").searchParams;
}

const leaverCard = checklistCardSource({
  id: LEAVER_CHECKLIST_ID,
  kind: "offboarding",
  employee: LEAVER,
  anchor_date: "2027-01-08",
  done: 0,
  total: 3,
  overdue: 0,
  next_task: taskSource({ title: "Return the laptop", due_on: "2027-01-08" }),
});

describe("the onboarding pages' prerendered shells", () => {
  it("give each page its heading and static title, with the part that loads after it", () => {
    const { unmount } = render(<OnboardingPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Onboarding" })).toBeTruthy();
    expect(screen.getByTestId("board-loader")).toBeTruthy();
    expect(boardMetadata.title).toBe("Onboarding");
    unmount();

    render(<ChecklistPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Checklist" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Onboarding board" }).getAttribute("href")).toBe("/app/onboarding");
    expect(screen.getByTestId("checklist-loader")).toBeTruthy();
    expect(checklistMetadata.title).toBe("Checklist");
  });

  it("give the template editor its own page", () => {
    render(<TemplatesPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Checklist templates" })).toBeTruthy();
    expect(screen.getByTestId("templates-loader")).toBeTruthy();
    expect(templatesMetadata.title).toBe("Checklist templates");
  });
});

describe("the onboarding board", () => {
  beforeEach(() => {
    fake.on("GET", /^\/onboarding\/tasks$/, () => Response.json([myTaskSource()]));
    fake.on("GET", /^\/onboarding\/checklists\?/, (request) =>
      Response.json({ items: searchOf(request).get("kind") === "offboarding" ? [leaverCard] : [checklistCardSource(), leaverCard], next_cursor: null }),
    );
  });

  it("puts the viewer's open tasks above a tile per checklist in progress", async () => {
    await renderView(<OnboardingBoard />);

    const tiles = await screen.findAllByTestId("checklist-tile");
    expect(tiles.map((tile) => tile.dataset.checklistId)).toEqual([CHECKLIST_ID, LEAVER_CHECKLIST_ID]);
    const myTasks = screen.getByRole("region", { name: "My tasks" });
    expect(within(myTasks).getByRole("link", { name: "Collect the signed documents" }).getAttribute("href")).toBe(`/app/onboarding/${CHECKLIST_ID}`);
    // My tasks come first on the page.
    expect(myTasks.compareDocumentPosition(tiles[0]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const [list] = fake.sent("GET", /^\/onboarding\/checklists\?/);
    expect(searchOf(list).get("status")).toBe("active");
    expect(searchOf(list).has("kind")).toBe(false);
    expect(searchOf(list).get("limit")).toBe("25");
  });

  it("asks again for the kind chosen", async () => {
    await renderView(<OnboardingBoard />);
    await screen.findAllByTestId("checklist-tile");

    await act(async () => {
      fireEvent.click(screen.getByRole("radio", { name: "Leaving" }));
    });
    await waitFor(() => expect(screen.getAllByTestId("checklist-tile")).toHaveLength(1));
    expect(searchOf(fake.sent("GET", /^\/onboarding\/checklists\?/).at(-1)).get("kind")).toBe("offboarding");
  });

  it("offers the template editor to HR and admins only", async () => {
    await renderView(<OnboardingBoard />);
    await screen.findAllByTestId("checklist-tile");
    expect(screen.getByRole("link", { name: "Edit the templates checklists are made from" }).getAttribute("href")).toBe("/app/onboarding/templates");
  });

  it("shows no template link to anyone else, and reads more checklists on request", async () => {
    fake.on("GET", /^\/onboarding\/checklists\?/, (request) =>
      Response.json(searchOf(request).get("cursor") === "page-2" ? { items: [leaverCard], next_cursor: null } : { items: [checklistCardSource()], next_cursor: "page-2" }),
    );
    await renderView(<OnboardingBoard />, onboardingViewer("employee"));
    await screen.findAllByTestId("checklist-tile");
    expect(screen.queryByRole("link", { name: /Edit the templates/ })).toBeNull();

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Show more checklists" }));
    });
    await waitFor(() => expect(screen.getAllByTestId("checklist-tile")).toHaveLength(2));
    expect(screen.queryByRole("button", { name: "Show more checklists" })).toBeNull();
  });

  it("keeps the board when the viewer's tasks cannot be read", async () => {
    fake.on("GET", /^\/onboarding\/tasks$/, () => problemResponse(500, "internal"));
    await renderView(<OnboardingBoard />);
    expect(await screen.findAllByTestId("checklist-tile")).toHaveLength(2);
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("a checklist page", () => {
  const checklistPath = new RegExp(`^/onboarding/checklists/${CHECKLIST_ID}$`);

  beforeEach(() => {
    route.id = CHECKLIST_ID;
    fake.on("GET", checklistPath, () => Response.json(checklistSource()));
  });

  it("shows whose checklist it is and its tasks by owner", async () => {
    await renderView(<ChecklistDetail />);
    expect(await screen.findByRole("heading", { level: 2, name: "Nikhil Rao" })).toBeTruthy();
    expect(screen.getAllByTestId("task-group").map((group) => group.dataset.owner)).toEqual(["hr", "it", "manager", "employee"]);
  });

  it("completes a task with a note, sending the version it showed", async () => {
    await renderView(<ChecklistDetail />);
    fireEvent.click(await screen.findByRole("button", { name: "Complete “Collect the signed documents”" }));
    const dialog = await screen.findByRole("dialog", { name: "Complete this task" });

    const task = checklistSource().tasks[1]!;
    fake.on("POST", /^\/onboarding\/tasks\/[^/]+\/complete$/, () => Response.json({ ...task, status: "done", version: 2 }));
    fireEvent.change(within(dialog).getByLabelText("Note (optional)"), { target: { value: "Scanned and filed." } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Complete task" }));
    });

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Task completed"));
    const [sent] = fake.sent("POST", /complete$/);
    expect(new URL(sent!.url).pathname).toMatch(/\/onboarding\/tasks\/[^/]+\/complete$/);
    expect(sent!.headers.get("if-match")).toBe('"1"');
    expect(await sent!.json()).toEqual({ note: "Scanned and filed." });
    // The checklist is read again, and the dialog has gone.
    expect(fake.sent("GET", checklistPath).length).toBeGreaterThan(1);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("skips a task only with a note saying why", async () => {
    await renderView(<ChecklistDetail />);
    fireEvent.click(await screen.findByRole("button", { name: "Skip “Thirty-day check-in”" }));
    const dialog = await screen.findByRole("dialog", { name: "Skip this task" });
    fake.on("POST", /^\/onboarding\/tasks\/[^/]+\/skip$/, () => Response.json({ ...checklistSource().tasks[6]!, status: "skipped", version: 2 }));

    fireEvent.click(within(dialog).getByRole("button", { name: "Skip task" }));
    expect(await within(dialog).findByText("Say why this task is not needed.")).toBeTruthy();
    expect(fake.sent("POST", /skip$/)).toHaveLength(0);

    fireEvent.change(within(dialog).getByLabelText("Why it is not needed"), { target: { value: "They joined from another office of ours." } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Skip task" }));
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Task skipped"));
    expect(await fake.sent("POST", /skip$/)[0]!.json()).toEqual({ note: "They joined from another office of ours." });
  });

  it("reopens a closed task, and says so when someone changed it first", async () => {
    fake.on("POST", /^\/onboarding\/tasks\/[^/]+\/reopen$/, () => problemResponse(412, "precondition-failed", "This task changed since you opened the checklist."));
    await renderView(<ChecklistDetail />);
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Reopen “Send the welcome email”" }));
    });

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toMatch(/^“Send the welcome email” was not reopened: /);
    const [sent] = fake.sent("POST", /reopen$/);
    expect(sent!.headers.get("if-match")).toBe('"1"');
    await waitFor(() => expect(fake.sent("GET", checklistPath).length).toBeGreaterThan(1));
  });

  it("says plainly when the checklist is not there, and never asks about an address that cannot be one", async () => {
    fake.on("GET", checklistPath, () => problemResponse(404, "not-found"));
    const { unmount } = render(<ChecklistDetail />, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), onboardingViewer("employee")) });
    expect(await screen.findByText("This checklist is not there, or it is not one you may see.")).toBeTruthy();
    unmount();

    route.id = "templates-old";
    const before = fake.requests.length;
    await renderView(<ChecklistDetail />);
    expect(screen.getByTestId("checklist-missing")).toBeTruthy();
    expect(fake.requests.length).toBe(before);
  });
});

describe("the template editor", () => {
  beforeEach(() => {
    fake.on("GET", /^\/onboarding\/templates$/, () => Response.json([leaverTemplateSource(), joinerTemplateSource()]));
    fake.on("GET", /^\/departments$/, () => Response.json(departmentSources()));
  });

  it("is refused to anyone but HR and admins", async () => {
    await renderView(<TemplatesView />, onboardingViewer("manager"));
    expect(screen.getByText("Checklist templates are kept by HR and admins.")).toBeTruthy();
    expect(fake.requests).toHaveLength(0);
  });

  it("lists onboarding templates, then offboarding ones", async () => {
    await renderView(<TemplateEditor />);
    const joining = await screen.findByTestId("templates-onboarding");
    const leaving = screen.getByTestId("templates-offboarding");
    expect(within(joining).getByRole("heading", { level: 2, name: "Engineering joiners" })).toBeTruthy();
    expect(within(leaving).getByRole("heading", { level: 2, name: "Everyone leaving" })).toBeTruthy();
  });

  it("makes a template once, however often the request is retried", async () => {
    const created = { ...joinerTemplateSource(), id: "0193a7c2-0000-7000-8000-00000000d009", name: "Everyone joining", department: null, employment_type: null, tasks: [] };
    fake.on("POST", /^\/onboarding\/templates$/, () => Response.json(created, { status: 201 }));
    await renderView(<TemplateEditor />);
    fireEvent.click(await screen.findByRole("button", { name: "New onboarding template" }));
    const dialog = await screen.findByRole("dialog", { name: "New template" });

    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Everyone joining" } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Create template" }));
    });

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Created “Everyone joining”"));
    const [sent] = fake.sent("POST", /^\/onboarding\/templates$/);
    expect(sent!.headers.get("idempotency-key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(await sent!.json()).toEqual({ name: "Everyone joining", kind: "onboarding", department_id: null, employment_type: null });
  });

  it("switches a template off with the version it showed", async () => {
    fake.on("PATCH", /^\/onboarding\/templates\/[^/]+$/, () => Response.json({ ...joinerTemplateSource(), active: false, version: 2 }));
    await renderView(<TemplateEditor />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit template “Engineering joiners”" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Engineering joiners" });

    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Use for new checklists" }));
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    });

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Saved “Engineering joiners”"));
    const [sent] = fake.sent("PATCH", /^\/onboarding\/templates\//);
    expect(new URL(sent!.url).pathname).toBe(`/api/proxy/onboarding/templates/${joinerTemplateSource().id}`);
    expect(sent!.headers.get("if-match")).toBe('"1"');
    expect(await sent!.json()).toEqual({ active: false });
  });

  it("adds a task to a template", async () => {
    const template = leaverTemplateSource();
    const added = { ...template.tasks[0]!, id: "0193a7c2-0000-7000-8000-00000000d199", title: "Collect the badge" };
    fake.on("POST", /^\/onboarding\/templates\/[^/]+\/tasks$/, () => Response.json(added, { status: 201 }));
    await renderView(<TemplateEditor />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a task to “Everyone leaving”" }));
    const dialog = await screen.findByRole("dialog", { name: "New task" });

    fireEvent.change(within(dialog).getByLabelText("Title"), { target: { value: "Collect the badge" } });
    fireEvent.change(within(dialog).getByLabelText("Whose task"), { target: { value: "hr" } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Add task" }));
    });

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Added “Collect the badge” to Everyone leaving"));
    const [sent] = fake.sent("POST", /\/tasks$/);
    expect(new URL(sent!.url).pathname).toBe(`/api/proxy/onboarding/templates/${template.id}/tasks`);
    expect(sent!.headers.get("idempotency-key")).toBeTruthy();
    expect(await sent!.json()).toEqual({ title: "Collect the badge", description: null, owner_role: "hr", due_offset_days: 0, action: null });
  });

  it("edits and removes a template's tasks", async () => {
    const template = leaverTemplateSource();
    const settlement = template.tasks[0]!;
    fake.on("PATCH", /^\/onboarding\/template-tasks\/[^/]+$/, () => Response.json({ ...settlement, due_offset_days: 45, version: 2 }));
    fake.on("DELETE", /^\/onboarding\/template-tasks\/[^/]+$/, () => new Response(null, { status: 204 }));
    await renderView(<TemplateEditor />);

    fireEvent.click(await screen.findByRole("button", { name: "Edit task “Final settlement”" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit task" });
    fireEvent.change(within(dialog).getByLabelText("Days"), { target: { value: "45" } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Saved “Final settlement”"));
    const [patch] = fake.sent("PATCH", /template-tasks/);
    expect(new URL(patch!.url).pathname).toBe(`/api/proxy/onboarding/template-tasks/${settlement.id}`);
    expect(patch!.headers.get("if-match")).toBe('"1"');
    expect(await patch!.json()).toEqual({ due_offset_days: 45 });

    fireEvent.click(screen.getByRole("button", { name: "Remove task “Final settlement”" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Remove “Final settlement”?" });
    await act(async () => {
      fireEvent.click(within(confirm).getByRole("button", { name: "Remove task" }));
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Removed “Final settlement” from Everyone leaving"));
    expect(new URL(fake.sent("DELETE", /template-tasks/)[0]!.url).pathname).toBe(`/api/proxy/onboarding/template-tasks/${settlement.id}`);
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
});
