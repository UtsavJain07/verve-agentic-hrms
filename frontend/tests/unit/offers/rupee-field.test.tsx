import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RupeeField } from "@/components/recruiting/offers/rupee-field";

function Harness({ initial = "", error }: { initial?: string; error?: string }) {
  const [value, setValue] = useState(initial);
  return <RupeeField label="Annual CTC" value={value} onChange={setValue} error={error} field="annualCtc" />;
}

function hintOf(input: HTMLElement): string {
  const [hintId] = (input.getAttribute("aria-describedby") ?? "").split(" ");
  return document.getElementById(hintId ?? "")?.textContent ?? "";
}

describe("the CTC box", () => {
  it("takes rupees typed any way and regroups them on leaving the box", () => {
    render(<Harness />);
    const input = screen.getByLabelText<HTMLInputElement>("Annual CTC");
    expect(input.inputMode).toBe("decimal");
    expect(input.dataset.field).toBe("annualCtc");
    expect(hintOf(input)).toBe("Rupees a year, such as 18,50,000.");

    fireEvent.change(input, { target: { value: "1850000" } });
    expect(hintOf(input)).toBe("₹18,50,000 a year, about ₹1,54,167 a month.");
    fireEvent.blur(input);
    expect(input.value).toBe("18,50,000");

    fireEvent.change(input, { target: { value: "₹ 1,850,000.5" } });
    fireEvent.blur(input);
    expect(input.value).toBe("18,50,000.50");
  });

  it("leaves what is not an amount as it was typed", () => {
    render(<Harness />);
    const input = screen.getByLabelText<HTMLInputElement>("Annual CTC");
    fireEvent.change(input, { target: { value: "18 lakh" } });
    fireEvent.blur(input);
    expect(input.value).toBe("18 lakh");
    expect(hintOf(input)).toBe("Rupees a year, such as 18,50,000.");
  });

  it("shows its problem", () => {
    render(<Harness initial="0" error="The CTC must be more than zero." />);
    const input = screen.getByLabelText<HTMLInputElement>("Annual CTC");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    screen.getByText("The CTC must be more than zero.");
    expect(input.getAttribute("aria-describedby")).toContain("-error");
  });

  it("keeps the rupee sign out of what screen readers read", () => {
    render(<Harness />);
    expect(screen.getByText("₹").getAttribute("aria-hidden")).toBe("true");
  });
});
