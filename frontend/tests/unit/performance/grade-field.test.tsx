import { useState } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useForm } from "react-hook-form";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GradeField, LadderGradeField } from "@/components/people/grade-field";
import type { GradeOption } from "@/lib/performance/grades";

import { fakeApi, problemResponse, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

let fake: FakeApi;

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
});

const LADDER: GradeOption[] = [
  { code: "L3", name: "Senior engineer", rank: 3 },
  { code: "L1", name: "L1", rank: 1 },
  { code: "L2", name: "Engineer", rank: 2 },
];

interface FormProps {
  grades: readonly GradeOption[] | null;
  failed?: boolean;
  current?: string;
  error?: string;
  onSave?: (values: { grade: string }) => void;
}

/** The field inside a form, as the hire and edit forms hold it. */
function Form({ grades, failed, current = "", error, onSave = () => {} }: FormProps) {
  const form = useForm<{ grade: string }>({ defaultValues: { grade: current } });
  return (
    <form onSubmit={(event) => void form.handleSubmit(onSave)(event)}>
      <GradeField grades={grades} failed={failed} current={current} error={error} registration={form.register("grade")} />
      <button type="submit">Save</button>
    </form>
  );
}

function optionsOf(select: HTMLElement): string[] {
  return [...(select as HTMLSelectElement).options].map((option) => option.textContent ?? "");
}

describe("the grade field", () => {
  it("offers the ladder's grades, lowest first, and sends the chosen code", async () => {
    const onSave = vi.fn();
    render(<Form grades={LADDER} onSave={onSave} />);
    const select = screen.getByLabelText("Grade");
    expect(select.tagName).toBe("SELECT");
    expect(optionsOf(select)).toEqual(["Choose a grade", "L1", "L2 · Engineer", "L3 · Senior engineer"]);

    fireEvent.change(select, { target: { value: "L2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(onSave.mock.calls[0]?.[0]).toEqual({ grade: "L2" });
  });

  it("keeps a grade from before the ladder, marked, so saving other changes leaves it alone", async () => {
    const onSave = vi.fn();
    render(<Form grades={LADDER} current="Contractor" onSave={onSave} />);
    const select = screen.getByLabelText("Grade") as HTMLSelectElement;
    expect(optionsOf(select).at(-1)).toBe("Contractor (not on the ladder)");
    expect(select.value).toBe("Contractor");

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(onSave.mock.calls[0]?.[0]).toEqual({ grade: "Contractor" });
  });

  it("keeps the current grade chosen while the ladder loads", () => {
    render(<Form grades={null} current="L3" />);
    const select = screen.getByLabelText("Grade") as HTMLSelectElement;
    expect(optionsOf(select)).toEqual(["Loading grades…", "L3"]);
    expect(select.value).toBe("L3");
  });

  it("is a text box with the usual grades suggested while the ladder is empty", async () => {
    const onSave = vi.fn();
    render(<Form grades={[]} onSave={onSave} />);
    const input = screen.getByLabelText("Grade") as HTMLInputElement;
    expect(input.tagName).toBe("INPUT");
    const suggestions = document.getElementById(input.getAttribute("list") ?? "");
    expect([...(suggestions?.querySelectorAll("option") ?? [])].map((option) => option.value)).toEqual(["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9"]);

    fireEvent.change(input, { target: { value: "L4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(onSave.mock.calls[0]?.[0]).toEqual({ grade: "L4" });
  });

  it("falls back to the text box when the ladder cannot be read", () => {
    render(<Form grades={null} failed current="L2" />);
    const input = screen.getByLabelText("Grade") as HTMLInputElement;
    expect(input.tagName).toBe("INPUT");
    expect(input.value).toBe("L2");
  });

  it("shows what is wrong with the grade", () => {
    render(<Form grades={LADDER} error="Give their grade, such as L3." />);
    const select = screen.getByLabelText("Grade");
    expect(select.getAttribute("aria-invalid")).toBe("true");
    expect(document.getElementById(select.getAttribute("aria-describedby") ?? "")?.textContent).toBe("Give their grade, such as L3.");
  });
});

/** The field as the hire and edit forms hold it, reading the ladder itself. */
function LadderForm({ current = "" }: { current?: string }) {
  const form = useForm<{ grade: string }>({ defaultValues: { grade: current } });
  const [client] = useState(testQueryClient);
  return (
    <QueryClientProvider client={client}>
      <LadderGradeField current={current} registration={form.register("grade")} />
    </QueryClientProvider>
  );
}

describe("the grade field in the hire and edit forms", () => {
  it("reads the ladder from the API and offers it as a list", async () => {
    fake.on("GET", /^\/grades$/, () => Response.json(LADDER));
    render(<LadderForm current="L2" />);

    expect(await screen.findByRole("option", { name: "L3 · Senior engineer" })).toBeTruthy();
    expect((screen.getByLabelText("Grade") as HTMLSelectElement).value).toBe("L2");
    expect(fake.sent("GET", /^\/grades$/)).toHaveLength(1);
  });

  it("offers the text box when the ladder cannot be read", async () => {
    fake.on("GET", /^\/grades$/, () => problemResponse(503, "upstream-unavailable"));
    render(<LadderForm current="L4" />);

    await waitFor(() => expect(screen.getByLabelText("Grade").tagName).toBe("INPUT"));
    expect((screen.getByLabelText("Grade") as HTMLInputElement).value).toBe("L4");
  });
});
