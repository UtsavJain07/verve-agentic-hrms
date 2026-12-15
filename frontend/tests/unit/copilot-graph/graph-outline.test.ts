// @vitest-environment node
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { GRAPH_EDGES, GRAPH_NODES, TASK_NODES, edgePairs } from "@/lib/copilot/graph";

/*
 * The web draws Vera's graph from its own list of steps and edges, at fixed
 * places. These tests hold that list to the API's graph, so the two cannot
 * drift apart unnoticed. The backend's tests write the API's graph as an
 * outline; until that file exists, a copy of the same shape stands in.
 */

interface GraphOutline {
  entry: string;
  end: string;
  nodes: string[];
  task_nodes: string[];
  edges: { source: string; target: string; conditional: boolean }[];
}

const API_OUTLINE = fileURLToPath(new URL("../../../../backend/tests/fixtures/copilot_graph.json", import.meta.url));
const LOCAL_OUTLINE = fileURLToPath(new URL("./graph-outline.json", import.meta.url));

function read(path: string): GraphOutline {
  return JSON.parse(readFileSync(path, "utf8")) as GraphOutline;
}

function expectSameGraph(outline: GraphOutline) {
  const steps = outline.nodes.filter((node) => node !== outline.end);
  expect(new Set(GRAPH_NODES)).toEqual(new Set(steps));
  expect(new Set(TASK_NODES)).toEqual(new Set(outline.task_nodes));
  // The drawing starts at its left edge with the graph's entry.
  expect(GRAPH_NODES[0]).toBe(outline.entry);

  // The end is not drawn: a step whose only way on is the end simply has no edge out.
  const drawn = outline.edges.filter((edge) => edge.target !== outline.end);
  expect(edgePairs(GRAPH_EDGES)).toEqual(edgePairs(drawn));
  const leadsOn = new Set(GRAPH_EDGES.map((edge) => edge.source));
  const ends = new Set(outline.edges.filter((edge) => edge.target === outline.end).map((edge) => edge.source));
  for (const node of GRAPH_NODES.filter((step) => !leadsOn.has(step))) {
    expect(ends, `${node} has no edge out, so it must end the run`).toContain(node);
  }
}

describe("the graph the web draws, against the API's", () => {
  it("has the steps, the tasks' steps and the edges of an outline in the API's shape", () => {
    expectSameGraph(read(LOCAL_OUTLINE));
  });

  it.runIf(existsSync(API_OUTLINE))("has the steps, the tasks' steps and the edges of the API's own graph", () => {
    expectSameGraph(read(API_OUTLINE));
  });

  it("draws only one way into execute: from the approval gate", () => {
    expect(GRAPH_EDGES.filter((edge) => edge.target === "execute").map((edge) => edge.source)).toEqual(["approval_gate"]);
  });
});
