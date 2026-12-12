import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DepartmentPayBars } from "@/components/payroll/department-pay-bars";
import { PaySankey } from "@/components/payroll/pay-sankey";
import { StateStepper } from "@/components/verve/state-stepper";
import { metricOf, rankDepartments } from "@/lib/payroll/departments";
import { RUN_STEPS, progressText } from "@/lib/payroll/status";

import { RUN_COMPONENTS, RUN_DEPARTMENTS, RUN_TOTALS } from "../../support/payroll";

vi.mock("motion/react", () => import("../../support/motion"));

describe("StateStepper", () => {
  function steps(container: HTMLElement) {
    return [...container.querySelectorAll("li")];
  }

  it("marks the current step for screen readers and in words, and the ones before it as done", () => {
    const { container } = render(<StateStepper steps={RUN_STEPS} current="in_review" label="Status of the October 2026 run" />);
    expect(screen.getByRole("list", { name: "Status of the October 2026 run" })).toBeTruthy();
    const items = steps(container);
    expect(items.map((item) => item.dataset.state)).toEqual(["done", "done", "done", "current", "upcoming", "upcoming"]);
    expect(items[3]!.getAttribute("aria-current")).toBe("step");
    expect(items.filter((item) => item.hasAttribute("aria-current"))).toHaveLength(1);
    expect(items[3]!.textContent).toBe("In review, now");
    expect(items[0]!.textContent).toBe("Draft, done");
    expect(items[5]!.textContent).toBe("Paid, to come");
  });

  it("fills the line up to the current step", () => {
    const { container } = render(<StateStepper steps={RUN_STEPS} current="computed" label="Run status" />);
    const fills = [...container.querySelectorAll("[data-filled]")].map((fill) => fill.getAttribute("data-filled"));
    expect(fills).toEqual(["true", "true", "false", "false", "false"]);
  });

  it("shows how far the running step has got", () => {
    render(<StateStepper steps={RUN_STEPS} current="computing" label="Run status" progress={{ done: 340, total: 1000, text: progressText(340, 1000) }} />);
    expect(screen.getByTestId("stepper-progress").textContent).toBe("340 of 1,000 people");
  });

  it("marks the last step done once the run is complete", () => {
    const { container } = render(<StateStepper steps={RUN_STEPS} current="paid" complete label="Run status" />);
    expect(steps(container).at(-1)!.dataset.state).toBe("done");
    expect(steps(container).at(-1)!.getAttribute("aria-current")).toBe("step");
  });

  it("keeps every label for screen readers in the compact variant, without the progress", () => {
    const { container } = render(
      <StateStepper steps={RUN_STEPS} current="computing" variant="compact" label="Run status" progress={{ done: 1, total: 2, text: "1 of 2 people" }} />,
    );
    expect(container.querySelector("ol")!.dataset.variant).toBe("compact");
    expect(steps(container)[1]!.textContent).toBe("Computing, now");
    expect(screen.queryByTestId("stepper-progress")).toBeNull();
  });

  it("starts at the first step when the current one is unknown", () => {
    const { container } = render(<StateStepper steps={RUN_STEPS} current="lost" label="Run status" />);
    expect(steps(container)[0]!.getAttribute("aria-current")).toBe("step");
  });
});

describe("PaySankey", () => {
  it("draws each flow, hides the drawing from screen readers and gives them a table instead", () => {
    const { container } = render(<PaySankey totals={RUN_TOTALS} components={RUN_COMPONENTS} period="October 2026" />);
    const svg = container.querySelector("svg")!;
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    // Nothing is paid on top of the cost to company here, so that flow (and its node) is left out.
    expect(svg.querySelectorAll("path[data-flow]")).toHaveLength(7);
    const table = screen.getByRole("table", { name: "Where the money went in October 2026" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(7);
    expect(rows[0]!.textContent).toBe("Cost to companyGross pay₹2,76,50,000.00");
    expect(rows[1]!.textContent).toBe("Cost to companyEmployer contributions₹21,00,000.00");
    expect(within(table).queryByText("On top of cost to company")).toBeNull();
  });

  it("draws in once seen, and names each flow on hover", () => {
    const { container } = render(<PaySankey totals={RUN_TOTALS} components={RUN_COMPONENTS} period="October 2026" />);
    expect(container.querySelector("svg")!.getAttribute("data-seen")).toBe("true");
    const net = container.querySelector('path[data-flow="gross:net"]')!;
    expect(net.getAttribute("class")).toContain("grow-bar");
    expect(net.querySelector("title")!.textContent).toBe("Gross pay to Net pay: ₹2,27,50,000");
    expect(net.getAttribute("fill")).toBe("var(--pay-net)");
    // Flows into gross pay take no colour of their own.
    expect(container.querySelector('path[data-flow="ctc:gross"]')!.getAttribute("fill")).toBe("var(--pay-neutral)");
  });

  it("says so when there is nothing to draw", () => {
    const empty = { ...RUN_TOTALS, ctc: "0", gross: "0", employer: "0", deductions: "0", net: "0" };
    render(<PaySankey totals={empty} components={[]} period="October 2026" />);
    expect(screen.getByText(/Nothing to show yet/)).toBeTruthy();
  });
});

describe("department bars", () => {
  it("rank departments for a measure, against the largest", () => {
    const ranked = rankDepartments(RUN_DEPARTMENTS, "gross");
    expect(ranked.map((item) => item.row.name)).toEqual(["Engineering", "Sales", "People"]);
    expect(ranked[0]!.fraction).toBe(1);
    expect(ranked[2]!.fraction).toBeCloseTo(4950000 / 15800000);
    expect(ranked.reduce((sum, item) => sum + item.share, 0)).toBeCloseTo(1);
    expect(metricOf(RUN_DEPARTMENTS[0]!, "cost")).toBe("5340000.00");
  });

  it("switch between gross, net and cost, with every measure in the table", () => {
    const { container } = render(<DepartmentPayBars departments={RUN_DEPARTMENTS} period="October 2026" />);
    const bars = screen.getByTestId("department-bars");
    expect(bars.dataset.metric).toBe("gross");
    expect(container.querySelector("ul")!.getAttribute("aria-hidden")).toBe("true");
    expect(container.querySelector("ul li")!.textContent).toContain("₹1.58\u00a0Cr");

    fireEvent.click(screen.getByRole("radio", { name: "Cost" }));
    expect(bars.dataset.metric).toBe("cost");
    expect(container.querySelector("ul li")!.textContent).toContain("₹1.7\u00a0Cr");

    const table = screen.getByRole("table", { name: "Pay by department in October 2026" });
    const engineering = within(table).getByRole("row", { name: /Engineering/ });
    expect(engineering.textContent).toBe("Engineering120₹1,58,00,000.00₹1,27,50,000.00₹1,69,50,000.00");
  });

  it("say so when there are no departments", () => {
    render(<DepartmentPayBars departments={[]} period="October 2026" />);
    expect(screen.getByText("No departments in this run yet.")).toBeTruthy();
  });
});
