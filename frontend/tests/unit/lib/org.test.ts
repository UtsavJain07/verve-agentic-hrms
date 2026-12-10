import { describe, expect, it } from "vitest";

import { NODE_HEIGHT, NODE_WIDTH, STACK_INDENT, layoutOrg } from "@/lib/org/layout";
import { ancestorsOf, countBelow, findPeople, graftBranches, indexTree } from "@/lib/org/tree";

import { SALES, card, fakeId, node } from "../../support/people";

/*
 * A small company:
 *   Anvi (CEO)
 *   ├── Arjun (manages Priya and Dev, who manage no one: a stack)
 *   └── Farhan (manages Ishaan, who manages Kiran: rows)
 */
const anvi = card({ id: fakeId(1), name: "Anvi Konda", title: "Chief Executive", code: "EMP-1000" });
const arjun = card({ id: fakeId(2), name: "Arjun Mehta", title: "Engineering Manager", code: "EMP-1010" });
const priya = card({ id: fakeId(3), name: "Priya Nair", code: "EMP-1028" });
const dev = card({ id: fakeId(4), name: "Dev Kapoor", code: "EMP-1031" });
const farhan = card({ id: fakeId(5), name: "Farhan Chada", title: "VP Sales", department: SALES, code: "EMP-1002" });
const ishaan = card({ id: fakeId(6), name: "Ishaan Bose", title: "Sales Lead", department: SALES, code: "EMP-1040" });
const kiran = card({ id: fakeId(7), name: "Kiran Shah", title: "Account Executive", department: SALES, code: "EMP-1041" });

const tree = node(anvi, [node(arjun, [node(priya), node(dev)]), node(farhan, [node(ishaan, [node(kiran)])])]);

describe("indexTree, ancestorsOf and countBelow", () => {
  it("knows everyone and who manages whom", () => {
    const index = indexTree(tree);
    expect(index.people.size).toBe(7);
    expect(index.managerOf.get(priya.id)).toBe(arjun.id);
    expect(index.managerOf.has(anvi.id)).toBe(false);
    expect(ancestorsOf(index, kiran.id)).toEqual([ishaan.id, farhan.id, anvi.id]);
    expect(ancestorsOf(index, anvi.id)).toEqual([]);
    expect(countBelow(tree)).toBe(6);
  });

  it("never loops forever over a cycle in bad data", () => {
    const index = indexTree(tree);
    index.managerOf.set(anvi.id, kiran.id);
    // Round the loop once, naming each person at most once, then stop.
    expect(ancestorsOf(index, ishaan.id)).toEqual([farhan.id, anvi.id, kiran.id, ishaan.id]);
  });
});

describe("findPeople", () => {
  const index = indexTree(tree);
  const names = (query: string) => findPeople(index, query).map((person) => person.name);

  it("puts names that start with the query first, then other matches", () => {
    // "Shah" starts a word; "Ishaan" only contains the letters.
    expect(names("sh")).toEqual(["Kiran Shah", "Ishaan Bose"]);
    expect(names("sales")).toEqual(["Farhan Chada", "Ishaan Bose", "Kiran Shah"]);
    expect(names("EMP-1028")).toEqual(["Priya Nair"]);
  });

  it("finds nothing for a blank query and honours the limit", () => {
    expect(names("   ")).toEqual([]);
    expect(findPeople(index, "a", 2)).toHaveLength(2);
  });
});

describe("graftBranches", () => {
  it("splices a later-loaded branch into the gap the API left", () => {
    const cut = node(anvi, [node(arjun, [], true)]);
    const branch = node(arjun, [node(priya), node(dev)]);
    const grown = graftBranches(cut, new Map([[arjun.id, branch]]));
    expect(grown.children[0]?.children.map((child) => child.employee.name)).toEqual(["Priya Nair", "Dev Kapoor"]);
    expect(grown.children[0]?.has_more).toBe(false);
    // The original tree is left as it was.
    expect(cut.children[0]?.children).toEqual([]);
  });
});

describe("layoutOrg", () => {
  it("places managers above their reports and stacks teams of individual contributors", () => {
    const { people } = layoutOrg(tree);
    const at = (id: string) => people.find((placed) => placed.person.id === id)!;
    // Managers come before their reports, so lines are drawn under cards.
    expect(people.map((placed) => placed.person.name)).toEqual([
      "Anvi Konda",
      "Arjun Mehta",
      "Priya Nair",
      "Dev Kapoor",
      "Farhan Chada",
      "Ishaan Bose",
      "Kiran Shah",
    ]);
    // Arjun's reports manage no one: a stack, indented, arriving from the left.
    expect(at(priya.id).arrival).toBe("left");
    expect(at(priya.id).x).toBe(at(arjun.id).x + STACK_INDENT);
    expect(at(dev.id).y).toBeGreaterThan(at(priya.id).y + NODE_HEIGHT);
    // Farhan's report manages someone: a row below, arriving from the top.
    expect(at(farhan.id).arrival).toBe("top");
    expect(at(farhan.id).y).toBeGreaterThan(at(anvi.id).y + NODE_HEIGHT);
    expect(at(kiran.id).depth).toBe(3);
    // The top person is centred over the first and last of their reports.
    expect(at(anvi.id).x).toBe((at(arjun.id).x + at(farhan.id).x) / 2);
  });

  it("never lets two cards overlap", () => {
    const { people } = layoutOrg(tree);
    for (const first of people) {
      for (const second of people) {
        if (first === second) continue;
        const apart =
          first.x + NODE_WIDTH <= second.x ||
          second.x + NODE_WIDTH <= first.x ||
          first.y + NODE_HEIGHT <= second.y ||
          second.y + NODE_HEIGHT <= first.y;
        expect(apart, `${first.person.name} overlaps ${second.person.name}`).toBe(true);
      }
    }
  });

  it("hides everyone below a collapsed manager but keeps their card", () => {
    const { people } = layoutOrg(tree, new Set([farhan.id]));
    expect(people.map((placed) => placed.person.name)).not.toContain("Ishaan Bose");
    const farhanCard = people.find((placed) => placed.person.id === farhan.id);
    expect(farhanCard?.collapsed).toBe(true);
    expect(farhanCard?.reports).toBe(1);
  });
});
