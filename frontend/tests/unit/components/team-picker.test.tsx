import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TeamPicker } from "@/components/org/team-picker";

const LEADS = [
  { id: "01a25e37-1d54-73de-a310-dedb1d2fdc6e", name: "Arjun Mehta", title: "Engineering Manager" },
  { id: "01a25e37-1d51-7081-9883-50a065430d02", name: "Isha Kapoor", title: "Head of People" },
];

function form(): HTMLFormElement {
  const found = document.querySelector("form");
  if (!found) {
    throw new Error("no form");
  }
  return found;
}

describe("TeamPicker", () => {
  it("offers your own team first, then every team by its lead", () => {
    render(<TeamPicker action="/app/attendance/team" name="manager" leads={LEADS} value={undefined} ownLabel="Your direct reports" />);

    const select = screen.getByLabelText("Team") as HTMLSelectElement;
    expect([...select.options].map((option) => option.text)).toEqual([
      "Your direct reports",
      "Arjun Mehta, Engineering Manager",
      "Isha Kapoor, Head of People",
    ]);
    expect(select.value).toBe("");
    expect(select.name).toBe("manager");
  });

  it("reloads the same page by its address, keeping the day or month on show", () => {
    render(<TeamPicker action="/app/leave/calendar" name="team" leads={LEADS} value={LEADS[1]?.id} ownLabel="Your team" keep={{ month: "2027-01", other: undefined }} />);

    expect(form().getAttribute("method")).toBe("get");
    expect(form().getAttribute("action")).toBe("/app/leave/calendar");
    expect((screen.getByLabelText("Team") as HTMLSelectElement).value).toBe(LEADS[1]?.id);
    const kept = [...form().querySelectorAll<HTMLInputElement>('input[type="hidden"]')].map((input) => `${input.name}=${input.value}`);
    expect(kept).toEqual(["month=2027-01"]);
    expect(screen.getByRole("button", { name: "Show" }).getAttribute("type")).toBe("submit");
  });
});
