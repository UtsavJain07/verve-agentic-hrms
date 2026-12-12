import { describe, expect, it } from "vitest";

import { allocate } from "@/lib/payroll/allocate";
import { addMoney } from "@/lib/payroll/money";
import { onTopOfCtc, runFlows } from "@/lib/payroll/pay-flows";
import { inChartOrder, roleOfLine } from "@/lib/payroll/roles";
import { DEFAULT_SANKEY_SIZE, layoutSankey, spreadLabels, type SankeyLayout, type SankeyLinkInput } from "@/lib/payroll/sankey";
import type { ComponentTotalView, RunTotals } from "@/lib/payroll/views";

import { RUN_COMPONENTS, RUN_TOTALS } from "../../support/payroll";

const sum = (values: readonly number[]) => values.reduce((total, value) => total + value, 0);

describe("allocate", () => {
  it("splits in proportion when nothing is small", () => {
    expect(allocate([1, 3], 100, 2)).toEqual([25, 75]);
  });

  it("raises small values to the minimum, taken from the large ones, and keeps the total", () => {
    const widths = allocate([1, 1000, 2000], 300, 4);
    expect(widths[0]).toBe(4);
    expect(sum(widths)).toBeCloseTo(300);
    expect(widths[2]! / widths[1]!).toBeCloseTo(2);
  });

  it("keeps raising until no value is left below the minimum", () => {
    const widths = allocate([1, 2, 1000], 20, 5);
    expect(widths.slice(0, 2)).toEqual([5, 5]);
    expect(sum(widths)).toBeCloseTo(20);
  });

  it("leaves zeros at zero, and splits plainly when the minimums do not fit", () => {
    expect(allocate([0, 5, 5], 10, 1)).toEqual([0, 5, 5]);
    expect(allocate([1, 1, 1], 2, 1)).toEqual([2 / 3, 2 / 3, 2 / 3]);
    expect(allocate([0, 0], 10, 1)).toEqual([0, 0]);
  });
});

describe("spreadLabels", () => {
  it("pushes close labels apart and keeps them inside", () => {
    expect(spreadLabels([50, 55, 60], 20, 10, 200)).toEqual([50, 70, 90]);
    expect(spreadLabels([5], 20, 10, 200)).toEqual([10]);
    expect(spreadLabels([190, 195], 20, 10, 200)).toEqual([180, 200]);
  });
});

describe("layoutSankey", () => {
  const nodes = [
    { id: "a", label: "A", column: 0, role: "neutral" },
    { id: "b", label: "B", column: 1, role: "net" },
    { id: "c", label: "C", column: 1, role: "tax" },
    { id: "d", label: "D", column: 1, role: "pf" },
  ];

  function layout(values: [number, number, number]): SankeyLayout {
    return layoutSankey(nodes, [
      { source: "a", target: "b", value: values[0] },
      { source: "a", target: "c", value: values[1] },
      { source: "a", target: "d", value: values[2] },
    ]);
  }

  it("uses one scale for every column, so equal amounts are equally tall", () => {
    const { nodes: laid } = layout([60, 30, 10]);
    const byId = new Map(laid.map((node) => [node.id, node]));
    const scale = byId.get("a")!.height / 100;
    expect(byId.get("b")!.height).toBeCloseTo(60 * scale);
    expect(byId.get("c")!.height).toBeCloseTo(30 * scale);
    // The fuller column (three nodes and two gaps) fills the height exactly.
    expect(sum(laid.filter((node) => node.column === 1).map((node) => node.height)) + 2 * DEFAULT_SANKEY_SIZE.nodeGap).toBeCloseTo(DEFAULT_SANKEY_SIZE.height);
  });

  it("stacks flows inside a node in the order of their ends, without gaps or overlaps", () => {
    const { nodes: laid, links } = layout([60, 30, 10]);
    const source = laid.find((node) => node.id === "a")!;
    const leaving = links.filter((link) => link.source === "a");
    expect(leaving.map((link) => link.target)).toEqual(["b", "c", "d"]);
    expect(leaving[0]!.sourceTop).toBeCloseTo(source.y);
    leaving.slice(1).forEach((link, index) => expect(link.sourceTop).toBeCloseTo(leaving[index]!.sourceBottom));
    expect(leaving.at(-1)!.sourceBottom).toBeCloseTo(source.y + source.height);
  });

  it("keeps a tiny flow visible", () => {
    const { links } = layout([1_000_000, 200, 50_000]);
    const tiny = links.find((link) => link.target === "c")!;
    expect(tiny.sourceBottom - tiny.sourceTop).toBeGreaterThanOrEqual(DEFAULT_SANKEY_SIZE.minThickness - 1e-9);
  });

  it("drops flows of nothing and the nodes they leave empty", () => {
    const { nodes: laid, links } = layout([60, 0, 10]);
    expect(laid.map((node) => node.id)).toEqual(["a", "b", "d"]);
    expect(links).toHaveLength(2);
    expect(layoutSankey(nodes, []).nodes).toEqual([]);
  });

  it("puts the first column's labels on its left and the rest on their right, and draws closed bands", () => {
    const { nodes: laid, links } = layout([60, 30, 10]);
    expect(laid.find((node) => node.id === "a")!.labelSide).toBe("left");
    expect(laid.find((node) => node.id === "b")!.labelSide).toBe("right");
    expect(links[0]!.path).toMatch(/^M[\d.]+,[\d.]+C.+L.+C.+Z$/);
    expect(links[0]!.sourceLabel).toBe("A");
    expect(links[0]!.targetRole).toBe("net");
  });

  it("grows taller when labels need more room than the nodes", () => {
    const many = Array.from({ length: 12 }, (_, index) => ({ id: `n${index}`, label: `N${index}`, column: 1, role: "other" }));
    const result = layoutSankey(
      [{ id: "root", label: "Root", column: 0, role: "neutral" }, ...many],
      many.map((node) => ({ source: "root", target: node.id, value: 1 })),
    );
    expect(result.height).toBeGreaterThan(DEFAULT_SANKEY_SIZE.height);
  });
});

describe("a run's flows", () => {
  /** A run where some people are covered by ESI: the employer's ESI share is paid on top of the cost to company. */
  const WITH_ESI: { totals: RunTotals; components: ComponentTotalView[] } = {
    totals: { ...RUN_TOTALS, ctc: "29750000.00", employer: "2109750.00", deductions: "4902250.00", net: "22747750.00" },
    components: [
      ...RUN_COMPONENTS,
      { kind: "deduction", code: "ESI_EE", label: "Employee State Insurance", amount: "2250.00" },
      { kind: "employer", code: "ESI_ER", label: "Employer State Insurance", amount: "9750.00" },
    ],
  };

  /** A run whose structure pays the employer's provident fund on top: the cost to company is gross pay alone. */
  const PF_ON_TOP: { totals: RunTotals; components: ComponentTotalView[] } = {
    totals: { ...RUN_TOTALS, ctc: "27650000.00" },
    components: RUN_COMPONENTS,
  };

  const total = (links: readonly SankeyLinkInput[]) => addMoney(...links.map((link) => link.amount ?? link.value));

  it("pays on top what the cost to company leaves out: every employer contribution less those inside it", () => {
    expect(onTopOfCtc(RUN_TOTALS)).toBe("0.00");
    expect(onTopOfCtc(WITH_ESI.totals)).toBe("9750.00");
    expect(onTopOfCtc(PF_ON_TOP.totals)).toBe("2100000.00");
    // A summary that does not add up draws no negative flow.
    expect(onTopOfCtc({ ctc: "101.00", gross: "100.00", employer: "0.00" })).toBe("0.00");
  });

  for (const [name, { totals, components }] of [
    ["with an ESI share", WITH_ESI],
    ["with the provident fund on top", PF_ON_TOP],
  ] as const) {
    it(`accounts for every rupee ${name}`, () => {
      const { links } = runFlows(totals, components);
      const from = (source: string) => links.filter((link) => link.source === source);
      const inside = from("ctc").filter((link) => link.target === "employer");
      // The cost to company is gross pay and the employer contributions inside it.
      expect(total(from("ctc"))).toBe(totals.ctc);
      // The employer's contributions are those inside the cost to company and those on top.
      expect(total([...from("on-top"), ...inside])).toBe(totals.employer);
      // The employer lines add up to the employer's contributions.
      expect(total(from("employer"))).toBe(totals.employer);
      // What leaves gross pay is all of it: net pay and the deductions.
      expect(total(from("gross"))).toBe(totals.gross);
      expect(addMoney(totals.net, totals.deductions)).toBe(totals.gross);
    });
  }

  it("keeps the employer's ESI share and a provident fund paid on top out of the cost to company", () => {
    const esi = runFlows(WITH_ESI.totals, WITH_ESI.components);
    expect(esi.nodes.find((node) => node.id === "line-ESI_EE")!.role).toBe("esi");
    expect(esi.links.filter((link) => link.source === "on-top").map((link) => `${link.target}:${link.amount}`)).toEqual(["employer:9750.00"]);
    expect(esi.links.find((link) => link.source === "ctc" && link.target === "employer")!.amount).toBe("2100000.00");

    const pf = runFlows(PF_ON_TOP.totals, PF_ON_TOP.components);
    expect(pf.links.filter((link) => link.source === "on-top").map((link) => `${link.target}:${link.amount}`)).toEqual(["employer:2100000.00"]);
    expect(pf.links.find((link) => link.source === "ctc" && link.target === "employer")!.amount).toBe("0.00");
  });

  it("runs from the cost to company through gross pay into net pay and each deduction", () => {
    const { nodes, links } = runFlows(RUN_TOTALS, RUN_COMPONENTS);
    expect(nodes.map((node) => node.id)).toEqual(["ctc", "on-top", "gross", "employer", "net", "line-TDS", "line-PF_EE", "line-PT", "line-PF_ER"]);
    expect(links.map((link) => `${link.source}>${link.target}`)).toEqual([
      "ctc>gross",
      "ctc>employer",
      "on-top>employer",
      "gross>net",
      "gross>line-TDS",
      "gross>line-PF_EE",
      "gross>line-PT",
      "employer>line-PF_ER",
    ]);
    expect(links.find((link) => link.target === "net")!.amount).toBe("22750000.00");
  });

  it("gives each line a role and keeps deductions in their fixed order", () => {
    expect(roleOfLine("deduction", "TDS")).toBe("tax");
    expect(roleOfLine("deduction", "LWF")).toBe("other");
    expect(roleOfLine("employer", "PF_ER")).toBe("employer");
    expect(roleOfLine("earning", "BASIC")).toBe("neutral");
    expect(inChartOrder([{ code: "ZZ" }, { code: "PT" }, { code: "AA" }, { code: "TDS" }]).map((line) => line.code)).toEqual(["TDS", "PT", "AA", "ZZ"]);
  });
});
