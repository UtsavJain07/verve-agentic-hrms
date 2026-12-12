import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PayDonut } from "@/components/payslips/pay-donut";
import { donutGeometry } from "@/lib/payroll/donut";
import { grossParts } from "@/lib/payroll/payslip";

import { payslip } from "../../support/payroll";

const sum = (values: readonly number[]) => values.reduce((total, value) => total + value, 0);

describe("donutGeometry", () => {
  it("splits the ring in proportion, with a gap between segments", () => {
    const { total, arcs } = donutGeometry([
      { id: "net", value: 75 },
      { id: "tax", value: 25 },
    ]);
    expect(total).toBe(100);
    expect(arcs.map((arc) => arc.id)).toEqual(["net", "tax"]);
    expect(arcs[0]!.start).toBeCloseTo(0.8);
    expect(arcs[0]!.sweep).toBeCloseTo(270 - 1.6);
    expect(arcs[1]!.start).toBeCloseTo(270.8);
    expect(arcs[0]!.fraction).toBe(0.75);
    // Segments and gaps make the whole ring.
    expect(sum(arcs.map((arc) => arc.sweep)) + arcs.length * 1.6).toBeCloseTo(360);
  });

  it("draws one segment as the whole ring, and nothing for nothing", () => {
    const { arcs } = donutGeometry([{ id: "net", value: 10 }]);
    expect(arcs).toEqual([{ id: "net", start: 0, sweep: 360, fraction: 1 }]);
    expect(donutGeometry([{ id: "net", value: 0 }])).toEqual({ total: 0, arcs: [], pieces: [] });
  });

  it("keeps a tiny segment visible", () => {
    const { arcs } = donutGeometry([
      { id: "net", value: 100_000 },
      { id: "pt", value: 200 },
    ]);
    expect(arcs[1]!.sweep).toBeGreaterThanOrEqual(2.5 - 1e-9);
  });

  it("cuts the sweep into pieces of at most half a turn, played one after another", () => {
    const { pieces } = donutGeometry([
      { id: "net", value: 75 },
      { id: "tax", value: 25 },
    ]);
    expect(pieces.map((piece) => piece.id)).toEqual(["net", "net", "tax"]);
    pieces.forEach((piece) => expect(piece.to - piece.from).toBeLessThanOrEqual(180 + 1e-9));
    expect(pieces[1]!.clipStart).toBeCloseTo(pieces[0]!.clipStart + 180);
    expect(pieces[1]!.startShare).toBeCloseTo(pieces[0]!.startShare + pieces[0]!.durationShare);
    // Each arc starts hidden behind its clip and turns until it reaches the piece's end.
    expect(pieces[0]!.from).toBeCloseTo(pieces[0]!.clipStart - 180);
    expect(pieces.map((piece) => piece.last)).toEqual([false, false, true]);
  });
});

describe("PayDonut", () => {
  it("draws the parts for the eye and lists them for screen readers", () => {
    const { container } = render(
      <PayDonut parts={grossParts(payslip())} wholeLabel="Gross pay" caption="Where October 2026's gross pay went">
        <span>Net pay</span>
      </PayDonut>,
    );
    expect(container.querySelector("svg")!.getAttribute("aria-hidden")).toBe("true");
    expect([...container.querySelectorAll("circle[data-part]")].map((circle) => circle.getAttribute("data-part"))).toEqual(["net", "TDS", "PF_EE", "PT"]);
    expect(container.querySelector('circle[data-part="TDS"]')!.getAttribute("stroke")).toBe("var(--pay-tax)");
    const ids = [...container.querySelectorAll("clipPath")].map((clip) => clip.id);
    expect(new Set(ids).size).toBe(ids.length);

    const table = screen.getByRole("table", { name: "Where October 2026's gross pay went" });
    const rows = within(table).getAllByRole("row");
    expect(rows.map((row) => row.textContent)).toEqual([
      "PartAmountShare of gross pay",
      "Net pay₹1,00,449.0091%",
      "Income tax (TDS)₹7,692.007%",
      "Provident fund₹1,800.002%",
      "Professional tax₹200.000%",
      "Gross pay₹1,10,141.00100%",
    ]);
  });

  it("shows an empty track when there is nothing to split", () => {
    const { container } = render(<PayDonut parts={[]} wholeLabel="Gross pay" caption="Nothing" />);
    expect(container.querySelectorAll("circle")).toHaveLength(1);
  });
});
