import { useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { NineBoxBoard } from "@/components/performance/ninebox-board";
import { NineBoxFilters } from "@/components/performance/ninebox-filters";
import { toCycleView, toNineBoxBoard } from "@/lib/performance/mappers";
import { moveOnBoard, type Cell } from "@/lib/performance/ninebox";
import type { NineBoxBoard as Board, PersonView } from "@/lib/performance/types";

import { candidateSource, cycleSource, dragTo, placementSource } from "../../support/talent";

vi.mock("motion/react", async () => (await import("../../support/talent")).motionMock);

const board = toNineBoxBoard({
  placements: [placementSource("Priya Nair", 2, 2), placementSource("Meera Iyer", 2, 2), placementSource("Arjun Mehta", 3, 3)],
  unplaced: [candidateSource("Rohan Das", 3), candidateSource("Kabir Shah")],
});

/** The board as a page holds it: moves change it at once. */
function Page({ initial = board, onMove }: { initial?: Board; onMove: (person: PersonView, to: Cell) => void }) {
  const [current, setCurrent] = useState(initial);
  return (
    <NineBoxBoard
      board={current}
      onMove={(person, to) => {
        onMove(person, to);
        setCurrent((previous) => moveOnBoard(previous, person.id, to));
      }}
    />
  );
}

function tile(name: string): HTMLElement {
  return screen.getByRole("button", { name });
}

function cell(key: string): HTMLElement {
  const found = screen.getAllByTestId("ninebox-cell").find((section) => section.dataset.cell === key);
  if (!found) {
    throw new Error(`No cell ${key}`);
  }
  return found;
}

/** Gives the cells boxes as a 3 × 3 grid of 200 × 150 (jsdom lays nothing out). */
function layOutCells() {
  screen.getAllByTestId("ninebox-cell").forEach((section, index) => {
    const left = (index % 3) * 200;
    const top = Math.floor(index / 3) * 150;
    section.getBoundingClientRect = () => ({ left, top, right: left + 190, bottom: top + 140, width: 190, height: 140, x: left, y: top, toJSON: () => ({}) });
  });
}

/** The middle of the cell at `index` in reading order, in the boxes above. */
function centreOf(index: number) {
  return { x: (index % 3) * 200 + 95, y: Math.floor(index / 3) * 150 + 70 };
}

describe("the 9-box", () => {
  it("draws nine cells named in words, high potential first, with who is in each", () => {
    render(<Page onMove={vi.fn()} />);
    const cells = screen.getAllByTestId("ninebox-cell");
    expect(cells.map((section) => section.dataset.cell)).toEqual(["1-3", "2-3", "3-3", "1-2", "2-2", "3-2", "1-1", "2-1", "3-1"]);

    const core = screen.getByRole("region", { name: "Core player Moderate performer, moderate potential" });
    expect(within(core).getAllByTestId("ninebox-person").map((person) => person.textContent)).toEqual(["MIMeera Iyer", "PNPriya Nair"]);
    expect(within(core).getByText("people")).toBeTruthy();
    const star = screen.getByRole("region", { name: "Star High performer, high potential" });
    expect(within(star).getByRole("button", { name: "Arjun Mehta" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: /^Needs support/ })).queryByTestId("ninebox-person")).toBeNull();
  });

  it("lists the unplaced, with what their review suggests", () => {
    render(<Page onMove={vi.fn()} />);
    const tray = screen.getByRole("region", { name: "Unplaced (2)" });
    const rohan = within(tray).getByRole("button", { name: "Rohan Das" });
    expect(document.getElementById(rohan.getAttribute("aria-describedby") ?? "")?.textContent).toBe(
      "Not placed; review suggests high performance. Press Enter to move.",
    );
    const priya = tile("Priya Nair");
    expect(document.getElementById(priya.getAttribute("aria-describedby") ?? "")?.textContent).toBe(
      "In Moderate performer, moderate potential. Press Enter to move.",
    );
  });

  it("says when everyone has a place", () => {
    render(<Page initial={{ placed: board.placed, unplaced: [] }} onMove={vi.fn()} />);
    expect(screen.getByText("Everyone here has a place.")).toBeTruthy();
  });

  it("moves someone with the keyboard through the list of cells, says so, and gives focus back to their tile", async () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);

    fireEvent.click(tile("Priya Nair"));
    const dialog = screen.getByRole("dialog", { name: "Move Priya Nair" });
    expect(within(dialog).getByText(/Now: Moderate performer, moderate potential\./)).toBeTruthy();
    const choices = within(within(dialog).getByRole("list", { name: "Cells" })).getAllByRole("button");
    expect(choices).toHaveLength(9);
    const current = within(dialog).getByRole("button", { name: "Core player: Moderate performer, moderate potential" });
    expect((current as HTMLButtonElement).disabled).toBe(true);
    expect(current.getAttribute("aria-current")).toBe("true");

    fireEvent.click(within(dialog).getByRole("button", { name: "Star: High performer, high potential" }));
    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "emp-priya-nair" }), { performance: 3, potential: 3 });
    expect(screen.getByRole("status").textContent).toBe("Moved Priya Nair to High performer, high potential.");
    expect(screen.queryByRole("dialog")).toBeNull();

    const star = screen.getByRole("region", { name: /^Star/ });
    await waitFor(() => expect(document.activeElement).toBe(within(star).getByRole("button", { name: "Priya Nair" })));
  });

  it("places someone from the tray with the keyboard", () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);
    fireEvent.click(tile("Rohan Das"));
    const dialog = screen.getByRole("dialog", { name: "Move Rohan Das" });
    expect(within(dialog).getByText(/Not placed yet\. Their completed review suggests high performance\./)).toBeTruthy();
    expect(within(dialog).getAllByRole("button").filter((button) => (button as HTMLButtonElement).disabled)).toHaveLength(0);

    fireEvent.click(within(dialog).getByRole("button", { name: "Key player: High performer, moderate potential" }));
    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ name: "Rohan Das" }), { performance: 3, potential: 2 });
    expect(screen.getByRole("region", { name: "Unplaced (1)" })).toBeTruthy();
  });

  it("moves nobody when the list is closed", () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);
    fireEvent.click(tile("Priya Nair"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onMove).not.toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("lights the cell under a drag and moves the person where they are dropped", () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);
    layOutCells();
    const priya = tile("Priya Nair");

    act(() => {
      priya.dispatchEvent(new CustomEvent("motion-dragstart", { detail: { point: centreOf(4) } }));
      priya.dispatchEvent(new CustomEvent("motion-drag", { detail: { point: centreOf(2) } }));
    });
    expect(cell("3-3").getAttribute("data-over")).toBe("true");
    expect(cell("2-2").hasAttribute("data-over")).toBe(false);

    act(() => {
      priya.dispatchEvent(new CustomEvent("motion-drag", { detail: { point: centreOf(5) } }));
    });
    expect(cell("3-3").hasAttribute("data-over")).toBe(false);
    expect(cell("3-2").getAttribute("data-over")).toBe("true");

    act(() => {
      priya.dispatchEvent(new CustomEvent("motion-dragend", { detail: { point: centreOf(5) } }));
    });
    expect(screen.getAllByTestId("ninebox-cell").some((section) => section.hasAttribute("data-over"))).toBe(false);
    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ name: "Priya Nair" }), { performance: 3, potential: 2 });
    expect(screen.getByRole("status").textContent).toBe("Moved Priya Nair to High performer, moderate potential.");
    expect(within(cell("3-2")).getByRole("button", { name: "Priya Nair" })).toBeTruthy();
  });

  it("places someone dragged from the tray", () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);
    layOutCells();
    act(() => dragTo(tile("Kabir Shah"), centreOf(8)));
    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ name: "Kabir Shah" }), { performance: 3, potential: 1 });
    expect(within(cell("3-1")).getByRole("button", { name: "Kabir Shah" })).toBeTruthy();
  });

  it("leaves someone where they were when dropped outside the cells or on their own cell", () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);
    layOutCells();
    act(() => dragTo(tile("Priya Nair"), { x: 900, y: 900 }));
    act(() => dragTo(tile("Priya Nair"), centreOf(4)));
    expect(onMove).not.toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toBe("");
    expect(within(cell("2-2")).getByRole("button", { name: "Priya Nair" })).toBeTruthy();
  });

  it("does not open the list for the click that ends a drag", () => {
    render(<Page onMove={vi.fn()} />);
    layOutCells();
    const priya = tile("Priya Nair");
    fireEvent.pointerDown(priya);
    act(() => dragTo(priya, { x: 900, y: 900 }));
    fireEvent.click(priya);
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.pointerDown(priya);
    fireEvent.click(priya);
    expect(screen.getByRole("dialog", { name: "Move Priya Nair" })).toBeTruthy();
  });

  it("shows the people the viewer may not move without controls, as the API says", () => {
    const lookOnly = toNineBoxBoard({
      placements: [placementSource("Priya Nair", 2, 2, 1, false), placementSource("Arjun Mehta", 3, 3)],
      unplaced: [candidateSource("Kabir Shah", null, false)],
    });
    render(<Page initial={lookOnly} onMove={vi.fn()} />);
    expect(screen.getAllByTestId("ninebox-person")).toHaveLength(3);
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual(["AMArjun Mehta"]);
    expect(within(cell("2-2")).getByText("Priya Nair").closest("button")).toBeNull();
    expect(screen.queryByText("Drag someone onto a cell, or choose them and press Enter.")).toBeNull();
  });

  it("shows nobody with controls when the viewer may move no one", () => {
    const lookOnly = toNineBoxBoard({ placements: [placementSource("Priya Nair", 2, 2, 1, false)], unplaced: [candidateSource("Kabir Shah", 3, false)] });
    render(<Page initial={lookOnly} onMove={vi.fn()} />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("the 9-box filters", () => {
  const cycles = [
    toCycleView(cycleSource("c-h2-2026")),
    toCycleView(cycleSource("c-h1-2026", { name: "H1 2026", kind: "h1", status: "closed" })),
    toCycleView(cycleSource("c-h1-2027", { name: "H1 2027", kind: "h1", year: 2027, status: "draft" })),
  ];

  it("offers the cycles that have reviews, newest first", () => {
    const onCycleChange = vi.fn();
    render(<NineBoxFilters cycles={cycles} cycleId="c-h1-2026" onCycleChange={onCycleChange} />);
    const select = screen.getByLabelText("Review cycle") as HTMLSelectElement;
    expect([...select.options].map((option) => option.textContent)).toEqual(["H2 2026 (active)", "H1 2026 (closed)"]);
    expect(select.value).toBe("c-h1-2026");
    fireEvent.change(select, { target: { value: "c-h2-2026" } });
    expect(onCycleChange).toHaveBeenCalledWith("c-h2-2026");
    expect(screen.queryByLabelText("Department")).toBeNull();
  });

  it("gives HR a department filter in name order", () => {
    const onDepartmentChange = vi.fn();
    render(
      <NineBoxFilters
        cycles={cycles}
        cycleId="c-h2-2026"
        onCycleChange={vi.fn()}
        departments={[
          { id: "d-sales", name: "Sales" },
          { id: "d-eng", name: "Engineering" },
        ]}
        onDepartmentChange={onDepartmentChange}
      />,
    );
    const select = screen.getByLabelText("Department") as HTMLSelectElement;
    expect([...select.options].map((option) => option.textContent)).toEqual(["Every department", "Engineering", "Sales"]);
    fireEvent.change(select, { target: { value: "d-eng" } });
    expect(onDepartmentChange).toHaveBeenCalledWith("d-eng");
  });
});
