import type { EmployeeCard, OrgNode } from "@/lib/api/types";

/*
 * Small questions about the org tree the API sends: who is whose manager,
 * who sits above someone, and how to splice in a branch that was loaded
 * later. All of them work on the tree as given and never change it.
 */

export interface OrgIndex {
  /** Every person in the tree, by employee id. */
  people: Map<string, EmployeeCard>;
  /** Each person's manager within the tree (absent for the top). */
  managerOf: Map<string, string>;
}

export function indexTree(root: OrgNode): OrgIndex {
  const people = new Map<string, EmployeeCard>();
  const managerOf = new Map<string, string>();
  const stack: OrgNode[] = [root];
  for (let node = stack.pop(); node !== undefined; node = stack.pop()) {
    people.set(node.employee.id, node.employee);
    for (const child of node.children) {
      managerOf.set(child.employee.id, node.employee.id);
      stack.push(child);
    }
  }
  return { people, managerOf };
}

/** The people above `id`, nearest first: their manager, their manager's manager, and so on. */
export function ancestorsOf(index: OrgIndex, id: string): string[] {
  const chain: string[] = [];
  for (let manager = index.managerOf.get(id); manager !== undefined; manager = index.managerOf.get(manager)) {
    if (chain.includes(manager)) {
      break; // A cycle would be a data bug; never loop forever over it.
    }
    chain.push(manager);
  }
  return chain;
}

/**
 * The tree with later-loaded branches spliced in. The API stops at a depth
 * and marks people with more reports below it as `has_more`; when one of
 * those branches is fetched on its own, its children replace the gap.
 */
export function graftBranches(root: OrgNode, branches: ReadonlyMap<string, OrgNode>): OrgNode {
  if (branches.size === 0) {
    return root;
  }
  function graft(node: OrgNode): OrgNode {
    const branch = node.has_more ? branches.get(node.employee.id) : undefined;
    const children = (branch ?? node).children.map(graft);
    return { employee: node.employee, children, has_more: branch ? branch.has_more : node.has_more };
  }
  return graft(root);
}

/** How many people report to `node`, directly or through others, in the loaded tree. */
export function countBelow(node: OrgNode): number {
  return node.children.reduce((total, child) => total + 1 + countBelow(child), 0);
}

/**
 * Up to `limit` people in the tree whose name, title, code or department
 * contains `query` (any case). Names that start with it come first, then
 * other name matches, then the rest, each group in name order.
 */
export function findPeople(index: OrgIndex, query: string, limit = 8): EmployeeCard[] {
  const needle = query.trim().toLowerCase();
  if (needle === "") {
    return [];
  }
  const rank = (person: EmployeeCard): number => {
    const name = person.name.toLowerCase();
    if (name.startsWith(needle) || name.includes(` ${needle}`)) {
      return 0;
    }
    if (name.includes(needle)) {
      return 1;
    }
    const other = `${person.title} ${person.code} ${person.department.name}`.toLowerCase();
    return other.includes(needle) ? 2 : -1;
  };
  return [...index.people.values()]
    .map((person) => ({ person, rank: rank(person) }))
    .filter((match) => match.rank >= 0)
    .sort((a, b) => a.rank - b.rank || a.person.name.localeCompare(b.person.name))
    .slice(0, limit)
    .map((match) => match.person);
}
