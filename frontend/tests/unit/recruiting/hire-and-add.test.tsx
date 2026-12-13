import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AddCandidateDrawer from "@/components/recruiting/pipeline/add-candidate-drawer";
import HireDialog from "@/components/recruiting/pipeline/hire-dialog";
import { toApplicationView } from "@/lib/recruiting/mappers";

import { applicationSource } from "../../support/recruiting";
import { fakeApi, problemResponse, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
// The drawer is tested for what it checks and sends; the multipart body itself is tested in forms.test.ts.
const adding = vi.hoisted(() => ({ addApplication: vi.fn() }));
vi.mock("@/lib/recruiting/mutations", async (importOriginal) => ({ ...(await importOriginal<object>()), useAddApplication: () => adding.addApplication }));

const PREVIEW = {
  annual_ctc: "1850000.00",
  department: { id: "dept-engineering", name: "Engineering", hue: 210 },
  employment_type: "full_time",
  first_name: "Kiran",
  grade: "L4",
  last_name: "Dutta",
  location: { id: "loc-bengaluru", name: "Bengaluru office", city: "Bengaluru" },
  manager: { id: "emp-arjun-mehta", name: "Arjun Mehta", code: "VRV-0004" },
  onboarding_tasks: 12,
  onboarding_templates: ["Engineering onboarding"],
  start_date: "2027-01-04",
  title: "Senior Backend Engineer",
  work_email: "kiran.dutta@verve.example.com",
};

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  adding.addApplication.mockReset();
});

function withCache(element: React.ReactElement) {
  return <QueryClientProvider client={testQueryClient()}>{element}</QueryClientProvider>;
}

describe("the hire dialog", () => {
  it("shows what the hire creates, then hires once per work email", async () => {
    api.on("GET", /^\/recruiting\/applications\/app-kiran-dutta\/hire-preview$/, () => Response.json(PREVIEW));
    let attempts = 0;
    api.on("POST", /^\/recruiting\/applications\/app-kiran-dutta\/hire$/, () => {
      attempts += 1;
      return attempts < 3
        ? problemResponse(409, "work-email-taken", "Someone already uses this work email.")
        : Response.json({ application: applicationSource(), checklist_id: "chk-kiran", employee_code: "VRV-0042", employee_id: "emp-kiran-dutta" }, { status: 201 });
    });
    render(withCache(<HireDialog applicationId="app-kiran-dutta" version={7} name="Kiran Dutta" onClose={vi.fn()} />));

    const dialog = screen.getByRole("dialog", { name: "Hire Kiran Dutta" });
    expect(await within(dialog).findByText("₹18,50,000")).toBeTruthy();
    expect(within(dialog).getByText("4 Jan 2027")).toBeTruthy();
    expect(within(dialog).getByText("12 tasks from Engineering onboarding")).toBeTruthy();
    const email = within(dialog).getByRole("textbox", { name: "Work email" });
    expect((email as HTMLInputElement).value).toBe("kiran.dutta@verve.example.com");

    fireEvent.change(email, { target: { value: "kiran" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Hire Kiran Dutta" }));
    expect(within(dialog).getByText("Enter a full work email address.")).toBeTruthy();
    expect(api.sent("POST", /hire$/)).toHaveLength(0);

    fireEvent.change(email, { target: { value: "kiran.dutta@verve.example.com" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Hire Kiran Dutta" }));
    expect(await within(dialog).findByText("Someone already has this work email. Choose another.")).toBeTruthy();
    // The same email again is the same request: its key is reused.
    fireEvent.click(within(dialog).getByRole("button", { name: "Hire Kiran Dutta" }));
    await waitFor(() => expect(api.sent("POST", /hire$/)).toHaveLength(2));
    fireEvent.change(email, { target: { value: "kiran.d@verve.example.com" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Hire Kiran Dutta" }));

    const hired = await screen.findByRole("dialog", { name: "Kiran Dutta is hired" });
    const [first, second, third] = api.sent("POST", /hire$/);
    expect(first?.headers.get("If-Match")).toBe('"7"');
    expect(first?.headers.get("Idempotency-Key")).toBe(second?.headers.get("Idempotency-Key"));
    expect(third?.headers.get("Idempotency-Key")).not.toBe(first?.headers.get("Idempotency-Key"));
    expect(await third?.json()).toEqual({ work_email: "kiran.d@verve.example.com" });
    expect(within(hired).getByText("Their employee code is VRV-0042. They are in People now.")).toBeTruthy();
    expect(within(hired).getByRole("link", { name: "Open Kiran Dutta's profile" }).getAttribute("href")).toBe("/app/people/emp-kiran-dutta");
    expect(within(hired).getByRole("link", { name: "Open the onboarding checklist" }).getAttribute("href")).toBe("/app/onboarding/chk-kiran");
  });
});

describe("the add-candidate drawer", () => {
  function openDrawer(onAdded = vi.fn()) {
    render(withCache(<AddCandidateDrawer job={{ id: "req-backend", title: "Senior Backend Engineer" }} onAdded={onAdded} onClose={vi.fn()} />));
    return screen.getByRole("dialog", { name: "Add a candidate" });
  }

  it("checks the form and the file before sending anything", async () => {
    const drawer = openDrawer();

    fireEvent.click(within(drawer).getByRole("button", { name: "Add candidate" }));
    expect(within(drawer).getByText("Give their first name.")).toBeTruthy();
    expect(within(drawer).getByText("Give their email address.")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(within(drawer).getByRole("textbox", { name: "First name" })));

    fireEvent.change(within(drawer).getByRole("textbox", { name: "First name" }), { target: { value: "Ira" } });
    fireEvent.change(within(drawer).getByRole("textbox", { name: "Last name" }), { target: { value: "Kulkarni" } });
    fireEvent.change(within(drawer).getByRole("textbox", { name: "Email" }), { target: { value: "ira.kulkarni@mail.example.com" } });
    fireEvent.change(within(drawer).getByLabelText("Resume (optional)"), { target: { files: [new File(["notes"], "notes.txt", { type: "text/plain" })] } });
    fireEvent.click(within(drawer).getByRole("button", { name: "Add candidate" }));

    expect(within(drawer).getByText("Choose a PDF or a Word (.docx) file.")).toBeTruthy();
    expect(adding.addApplication).not.toHaveBeenCalled();
  });

  it("sends the candidate with their resume, and lands them in Applied", async () => {
    const application = toApplicationView(applicationSource({ stage: "applied" }));
    adding.addApplication.mockResolvedValue(application);
    const onAdded = vi.fn();
    const drawer = openDrawer(onAdded);
    const resume = new File(["%PDF-1.7"], "ira-kulkarni.pdf", { type: "application/pdf" });

    fireEvent.change(within(drawer).getByRole("textbox", { name: "First name" }), { target: { value: "Ira" } });
    fireEvent.change(within(drawer).getByRole("textbox", { name: "Last name" }), { target: { value: "Kulkarni" } });
    fireEvent.change(within(drawer).getByRole("textbox", { name: "Email" }), { target: { value: "ira.kulkarni@mail.example.com" } });
    fireEvent.change(within(drawer).getByRole("combobox", { name: "How they came to us" }), { target: { value: "agency" } });
    fireEvent.change(within(drawer).getByLabelText("Resume (optional)"), { target: { files: [resume] } });
    fireEvent.click(within(drawer).getByRole("button", { name: "Add candidate" }));

    await waitFor(() => expect(onAdded).toHaveBeenCalledWith(application));
    expect(adding.addApplication).toHaveBeenCalledWith(
      { first_name: "Ira", last_name: "Kulkarni", email: "ira.kulkarni@mail.example.com", location: null, source: "agency", referred_by: null, cover_note: null },
      resume,
    );
  });

  it("says when the candidate has applied already, and when the API refuses the file", async () => {
    const { ProblemError } = await import("@/lib/problem");
    adding.addApplication
      .mockRejectedValueOnce(new ProblemError({ type: "urn:verve:problem:already-applied", title: "Already applied", status: 409 }))
      .mockRejectedValueOnce(new ProblemError({ type: "urn:verve:problem:file-too-large", title: "File too large", status: 413 }));
    const drawer = openDrawer();
    fireEvent.change(within(drawer).getByRole("textbox", { name: "First name" }), { target: { value: "Ira" } });
    fireEvent.change(within(drawer).getByRole("textbox", { name: "Last name" }), { target: { value: "Kulkarni" } });
    fireEvent.change(within(drawer).getByRole("textbox", { name: "Email" }), { target: { value: "ira.kulkarni@mail.example.com" } });

    fireEvent.click(within(drawer).getByRole("button", { name: "Add candidate" }));
    expect(await within(drawer).findByText("This person has already applied to this job.")).toBeTruthy();

    fireEvent.click(within(drawer).getByRole("button", { name: "Add candidate" }));
    expect(await within(drawer).findByText("The file is larger than 5 MB. Choose a smaller one.")).toBeTruthy();
  });
});
