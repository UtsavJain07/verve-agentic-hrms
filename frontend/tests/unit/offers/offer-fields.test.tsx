import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { focusField } from "@/components/recruiting/interviews/focus-field";
import { OfferFields } from "@/components/recruiting/offers/offer-fields";
import type { GradeOption } from "@/lib/performance/grades";
import { gradesInBand, type OfferField, type OfferForm } from "@/lib/recruiting/offers";

import { person } from "../../support/approvals";
import { DEPARTMENTS, LADDER, OFFICES, TEMPLATES, TODAY, offerForm } from "../../support/interviews";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

beforeEach(() => {
  api.GET.mockImplementation((path: string) =>
    Promise.resolve(
      path === "/people"
        ? { data: { items: [person("Kabir Shah", { title: "Engineering Manager" })] }, error: undefined, response: { ok: true, status: 200 } }
        : { data: undefined, error: { status: 404 }, response: { ok: false, status: 404 } },
    ),
  );
});

interface HarnessProps {
  initial?: OfferForm;
  errors?: Partial<Record<OfferField, string>>;
  grades?: readonly GradeOption[];
  onForm?: (form: OfferForm) => void;
}

function Harness({ initial = offerForm(), errors = {}, grades = gradesInBand(LADDER, "L2", "L3"), onForm }: HarnessProps) {
  const [form, setForm] = useState(initial);
  return (
    <OfferFields
      form={form}
      onChange={(patch) => {
        const next = { ...form, ...patch };
        setForm(next);
        onForm?.(next);
      }}
      errors={errors}
      templates={TEMPLATES}
      departments={DEPARTMENTS}
      offices={OFFICES}
      grades={grades}
      today={TODAY}
    />
  );
}

function control(label: string): HTMLInputElement | HTMLSelectElement {
  return screen.getByLabelText<HTMLInputElement | HTMLSelectElement>(label);
}

function options(label: string): string[] {
  return within(control(label)).getAllByRole("option").map((option) => option.textContent ?? "");
}

describe("the offer's terms", () => {
  it("shows the job's terms, the CTC and the dates", () => {
    render(<Harness />);
    expect(control("Letter template").value).toBe("tpl-standard");
    expect(options("Letter template")).toEqual(["Choose a template", "Standard offer", "Internship offer"]);

    const role = screen.getByRole("group", { name: "The role" });
    expect(within(role).getByLabelText<HTMLInputElement>("Job title").value).toBe("Backend Engineer");
    expect(control("Department").value).toBe("dept-eng");
    expect(control("Office").value).toBe("loc-blr");
    expect(control("Employment").value).toBe("full_time");
    expect(options("Employment")).toEqual(["Full time", "Part time", "Fixed-term contract", "Intern"]);
    expect(role.textContent).toContain("Meera Iyer");

    const pay = screen.getByRole("group", { name: "Pay and dates" });
    expect(within(pay).getByLabelText<HTMLInputElement>("Annual CTC").value).toBe("18,50,000");
    expect(control("Start date").value).toBe("2027-01-11");
    const answerBy = control("Answer by") as HTMLInputElement;
    expect(answerBy.value).toBe("2026-12-17");
    expect(answerBy.min).toBe(TODAY);
    expect(answerBy.max).toBe("2027-01-11");
  });

  it("offers only the grades within the job's range", () => {
    render(<Harness />);
    expect(control("Grade").value).toBe("L3");
    expect(options("Grade")).toEqual(["Choose", "L2 · Professional", "L3 · Senior"]);
  });

  it("takes a typed grade while the ladder has none", () => {
    render(<Harness grades={[]} initial={offerForm({ grade: "" })} />);
    const grade = control("Grade") as HTMLInputElement;
    expect(grade.tagName).toBe("INPUT");
    expect(grade.maxLength).toBe(20);
    screen.getByText("Such as L3.");
  });

  it("hands each change to the parent", () => {
    const onForm = vi.fn<(form: OfferForm) => void>();
    render(<Harness onForm={onForm} />);
    fireEvent.change(control("Job title"), { target: { value: "Senior Backend Engineer" } });
    expect(onForm).toHaveBeenLastCalledWith(offerForm({ title: "Senior Backend Engineer" }));
    fireEvent.change(control("Employment"), { target: { value: "contract" } });
    expect(onForm).toHaveBeenLastCalledWith(offerForm({ title: "Senior Backend Engineer", employmentType: "contract" }));
    fireEvent.change(control("Answer by"), { target: { value: "2026-12-24" } });
    expect(onForm).toHaveBeenLastCalledWith(offerForm({ title: "Senior Backend Engineer", employmentType: "contract", expiresOn: "2026-12-24" }));
  });

  it("lets someone else be the manager, or nobody yet", async () => {
    const onForm = vi.fn<(form: OfferForm) => void>();
    render(<Harness onForm={onForm} />);
    fireEvent.click(screen.getByRole("button", { name: "Choose someone other than Meera Iyer" }));
    expect(onForm).toHaveBeenLastCalledWith(offerForm({ manager: null }));

    fireEvent.change(screen.getByLabelText("Reports to (optional)"), { target: { value: "Kab" } });
    fireEvent.click(await screen.findByRole("button", { name: /Kabir Shah/ }));
    expect(onForm.mock.lastCall?.[0].manager).toMatchObject({ name: "Kabir Shah", title: "Engineering Manager" });
    screen.getByRole("button", { name: "Choose someone other than Kabir Shah" });
  });

  it("shows each problem beside its field", () => {
    render(
      <Harness
        initial={offerForm({ templateId: "", annualCtc: "0" })}
        errors={{
          templateId: "Choose the letter template.",
          annualCtc: "The CTC must be more than zero.",
          expiresOn: "The offer must expire on or before the start date.",
          manager: "That person has left.",
        }}
      />,
    );
    for (const [label, message] of [
      ["Letter template", "Choose the letter template."],
      ["Annual CTC", "The CTC must be more than zero."],
      ["Answer by", "The offer must expire on or before the start date."],
    ] as const) {
      expect(control(label).getAttribute("aria-invalid")).toBe("true");
      screen.getByText(message);
    }
    screen.getByText("That person has left.");
  });

  it("marks every field, so the composer can take focus to the first problem", () => {
    const { container } = render(<Harness />);
    const fields: OfferField[] = [
      "templateId",
      "title",
      "grade",
      "departmentId",
      "locationId",
      "manager",
      "employmentType",
      "annualCtc",
      "startDate",
      "expiresOn",
    ];
    for (const field of fields) {
      focusField(container, field);
      expect(document.activeElement?.closest(`[data-field="${field}"]`), field).not.toBeNull();
    }
    focusField(container, "annualCtc");
    expect(document.activeElement).toBe(control("Annual CTC"));
    focusField(container, "manager");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Choose someone other than Meera Iyer" }));
  });
});
