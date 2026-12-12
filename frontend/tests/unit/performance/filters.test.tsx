import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { GoalFilters } from "@/components/performance/goal-filters";
import { OkrBar } from "@/components/performance/okr-bar";
import { PerformanceTabs } from "@/components/performance/performance-tabs";
import { PersonFilter } from "@/components/performance/person-filter";
import { toCycleView, toPersonView } from "@/lib/performance/mappers";

import { cycleSource, employee } from "../../support/talent";

const search = vi.hoisted(() => ({ people: [] as unknown[], searching: false }));

vi.mock("@/lib/people/use-people-search", () => ({
  MIN_SEARCH_LENGTH: 2,
  usePeopleSearch: (text: string) => (text.trim().length >= 2 ? search : { people: [], searching: false }),
}));

const cycles = [
  toCycleView(cycleSource("c-h1-2026", { name: "H1 2026", kind: "h1", status: "closed" })),
  toCycleView(cycleSource("c-h2-2026")),
];

describe("the goal filters", () => {
  it("switch whose goals are shown, when the viewer has a choice", () => {
    const onScopeChange = vi.fn();
    render(<GoalFilters scopes={["mine", "team"]} scope="mine" onScopeChange={onScopeChange} cycles={cycles} cycleId="" onCycleChange={vi.fn()} />);
    const scope = screen.getByRole("group", { name: "Whose goals" });
    expect(within(scope).getAllByRole("radio").map((radio) => radio.closest("label")?.textContent)).toEqual(["My goals", "My team"]);
    fireEvent.click(screen.getByRole("radio", { name: "My team" }));
    expect(onScopeChange).toHaveBeenCalledWith("team");
  });

  it("hide the switch for someone who only has their own goals", () => {
    render(<GoalFilters scopes={["mine"]} scope="mine" onScopeChange={vi.fn()} cycles={cycles} cycleId="" onCycleChange={vi.fn()} />);
    expect(screen.queryByRole("group", { name: "Whose goals" })).toBeNull();
  });

  it("choose a cycle, newest first, or every cycle", () => {
    const onCycleChange = vi.fn();
    render(<GoalFilters scopes={["all"]} scope="all" onScopeChange={vi.fn()} cycles={cycles} cycleId="c-h2-2026" onCycleChange={onCycleChange}>
      <p>More filters</p>
    </GoalFilters>);
    const select = screen.getByLabelText("Review cycle") as HTMLSelectElement;
    expect([...select.options].map((option) => option.textContent)).toEqual(["Every cycle", "H2 2026 (active)", "H1 2026 (closed)"]);
    fireEvent.change(select, { target: { value: "" } });
    expect(onCycleChange).toHaveBeenCalledWith("");
    expect(screen.getByText("More filters")).toBeTruthy();
  });
});

describe("the person filter", () => {
  it("finds people in the directory and narrows to the one chosen", () => {
    search.people = [{ ...employee("Priya Nair"), department: { id: "d-eng", name: "Engineering" } }];
    const onChange = vi.fn();
    render(<PersonFilter value={null} onChange={onChange} />);
    const box = screen.getByLabelText("Person");
    fireEvent.change(box, { target: { value: "pri" } });
    fireEvent.click(within(screen.getByRole("list", { name: "Matching people" })).getByRole("button", { name: /Priya Nair/ }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ id: "emp-priya-nair", name: "Priya Nair" }));
  });

  it("says when no one matches", () => {
    search.people = [];
    render(<PersonFilter value={null} onChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Person"), { target: { value: "zz" } });
    expect(screen.getByRole("status").textContent).toBe("No one matches “zz”.");
  });

  it("shows the chosen person with a button to show everyone again", () => {
    const onChange = vi.fn();
    render(<PersonFilter value={toPersonView(employee("Priya Nair"))} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Show everyone, not only Priya Nair" }));
    expect(onChange).toHaveBeenCalledWith(null);
  });
});

describe("the performance tabs", () => {
  it("link to each section and mark the current one", () => {
    render(<PerformanceTabs current="/app/performance/reviews" showNineBox />);
    const nav = screen.getByRole("navigation", { name: "Performance sections" });
    expect(within(nav).getAllByRole("link").map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Goals", "/app/performance"],
      ["Reviews", "/app/performance/reviews"],
      ["9-box", "/app/performance/ninebox"],
    ]);
    expect(within(nav).getByRole("link", { name: "Reviews" }).getAttribute("aria-current")).toBe("page");
  });

  it("leave the 9-box out for people who do not calibrate", () => {
    render(<PerformanceTabs current="/app/performance" showNineBox={false} />);
    expect(screen.queryByRole("link", { name: "9-box" })).toBeNull();
  });
});

describe("the progress bar", () => {
  it("is decoration, clamped to 0–100, growing by a scale of its fill", () => {
    const { container, rerender } = render(<OkrBar value={140} />);
    const bar = screen.getByTestId("okr-bar");
    expect(bar.getAttribute("aria-hidden")).toBe("true");
    expect(bar.dataset.progress).toBe("100");
    rerender(<OkrBar value={-5} stagger={30} />);
    expect(bar.dataset.progress).toBe("0");
    const fill = container.querySelector<HTMLElement>("[data-testid=okr-bar] > span");
    expect(fill?.style.getPropertyValue("--progress")).toBe("0");
    expect(fill?.style.getPropertyValue("--stagger")).toBe("11");
  });
});
