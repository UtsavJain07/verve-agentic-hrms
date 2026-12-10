"use client";

import { useEffect, useRef, useState } from "react";
import { Background, BackgroundVariant, MiniMap, ReactFlow, useReactFlow, type Edge } from "@xyflow/react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { parseAsString, useQueryState } from "nuqs";

import { ProblemView } from "@/components/feedback/problem-view";
import { useReducedMotion } from "@/components/motion/reduced-motion";
import { Button } from "@/components/ui/button";
import type { OrgNode } from "@/lib/api/types";
import { NODE_HEIGHT, NODE_WIDTH, layoutOrg } from "@/lib/org/layout";
import { orgTreeOptions } from "@/lib/org/queries";
import { ancestorsOf, graftBranches, indexTree } from "@/lib/org/tree";
import { hueFill } from "@/lib/people/department-hue";
import { toDisplayProblem } from "@/lib/problem";

import styles from "./org-chart.module.css";
import { OrgControls } from "./org-controls";
import { OrgList } from "./org-list";
import { OrgSearch } from "./org-search";
import { OrgSkeleton } from "./org-skeleton";
import { CARD_HANDLES, PersonNodeCard, type PersonNode } from "./person-node";

/* Defined once: React Flow re-mounts every card if this object changes between renders. */
const NODE_TYPES = { person: PersonNodeCard };

/*
 * Nothing clickable sits on the chart itself, where a card could slide under it: the search and
 * the controls are in a toolbar above, and React Flow's corner credit moves below the chart.
 */
const PRO_OPTIONS = { hideAttribution: true };

/*
 * The zoom the chart opens at: full size, so every card's text is readable and its link and
 * button are at least 24px on screen (WCAG 2.5.8). Zoom out to see more of the company.
 */
const HOME_ZOOM = 1;

/* The name the render time carries in the browser's performance panel. */
const RENDER_MEASURE = "verve:org:render";

/** Everyone with reports below the top person: closing them all leaves the top two levels. */
function managersBelowTop(root: OrgNode): Set<string> {
  const managers = new Set<string>();
  const visit = (node: OrgNode) => {
    for (const child of node.children) {
      if (child.children.length > 0) {
        managers.add(child.employee.id);
      }
      visit(child);
    }
  };
  visit(root);
  return managers;
}

interface ChartProps {
  root: OrgNode;
  /** When the tree was in hand, on the performance clock: the start of the render time. */
  dataReadyAt: number;
  /** People whose deeper branch is being fetched. */
  growing: ReadonlySet<string>;
  /** Fetches the branch below someone the API stopped short of. */
  onGrow: (id: string) => void;
}

function Chart({ root, dataReadyAt, growing, onGrow }: ChartProps) {
  const flow = useReactFlow<PersonNode>();
  const reducedMotion = useReducedMotion();
  const frame = useRef<HTMLDivElement>(null);
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(() => new Set());
  // ?focus=<employee id> flies to that person; the search sets it too, so the view can be shared.
  const [focus, setFocus] = useQueryState("focus", parseAsString.withOptions({ history: "replace" }));
  const [startedFocused] = useState(focus !== null);

  // Each search pick is a new flight, even to the person already in focus.
  const [flights, setFlights] = useState(0);
  const flown = useRef<string | null>(null);

  const index = indexTree(root);
  // When the focus moves to someone inside a closed branch, the branches above them open first.
  // (Only then: closing a branch later is the viewer's choice and stays closed.)
  const [openedFor, setOpenedFor] = useState<string | null>(null);
  if (focus !== openedFor) {
    setOpenedFor(focus);
    const closedAbove = focus ? ancestorsOf(index, focus).filter((id) => collapsed.has(id)) : [];
    if (closedAbove.length > 0) {
      setCollapsed((current) => new Set([...current].filter((id) => !closedAbove.includes(id))));
    }
  }

  const layout = layoutOrg(root, collapsed);
  const target = focus ? layout.people.find((placed) => placed.person.id === focus) : undefined;

  function toggle(id: string) {
    setCollapsed((current) => {
      const next = new Set(current);
      if (!next.delete(id)) {
        next.add(id);
      }
      return next;
    });
  }

  const nodes: PersonNode[] = layout.people.map((placed) => ({
    id: placed.person.id,
    type: "person",
    position: { x: placed.x, y: placed.y },
    width: NODE_WIDTH,
    height: NODE_HEIGHT,
    // Cards have a fixed size and fixed attachment points, so nothing has to be measured first.
    measured: { width: NODE_WIDTH, height: NODE_HEIGHT },
    handles: CARD_HANDLES,
    draggable: false,
    connectable: false,
    ariaLabel: `${placed.person.name}, ${placed.person.title}`,
    data: {
      person: placed.person,
      depth: placed.depth,
      reports: placed.reports,
      collapsed: placed.collapsed,
      hasMore: placed.hasMore,
      loadingMore: growing.has(placed.person.id),
      highlighted: placed.person.id === focus,
      onToggle: toggle,
      onLoadMore: onGrow,
    },
  }));

  const edges: Edge[] = layout.people.flatMap((placed) =>
    placed.managerId === null
      ? []
      : [
          {
            // Named after both ends, so tests and tools can find the line between a manager and a report.
            id: `e-${placed.managerId}-${placed.person.id}`,
            source: placed.managerId,
            target: placed.person.id,
            sourceHandle: placed.arrival === "left" ? "stack" : "row",
            targetHandle: placed.arrival,
            type: "smoothstep",
            pathOptions: { borderRadius: 10 },
            focusable: false,
          },
        ],
  );

  /** Shows the top of the company: the first card 32px below the top edge, centred, at a readable size. */
  function goHome(duration: number) {
    const top = layout.people[0];
    const height = frame.current?.clientHeight ?? 600;
    if (top) {
      void flow.setCenter(top.x + NODE_WIDTH / 2, top.y + (height / 2 - 32) / HOME_ZOOM, { zoom: HOME_ZOOM, duration });
    }
  }

  // React Flow can only move the view once its pan-and-zoom has started (onInit below).
  const [viewportReady, setViewportReady] = useState(false);

  // Without someone to focus on, the chart opens at the top of the company.
  const homed = useRef(startedFocused);
  useEffect(() => {
    if (viewportReady && !homed.current) {
      homed.current = true;
      goHome(0);
    }
  });

  // Glide to the focused person once their card is placed: once per pick, so opening or closing
  // other teams afterwards does not yank the view back.
  const targetX = target?.x;
  const targetY = target?.y;
  useEffect(() => {
    const flight = `${focus}#${flights}`;
    if (!viewportReady || targetX === undefined || targetY === undefined || flown.current === flight) {
      return;
    }
    flown.current = flight;
    void flow.setCenter(targetX + NODE_WIDTH / 2, targetY + NODE_HEIGHT / 2, {
      zoom: 1,
      duration: reducedMotion ? 0 : 800,
    });
  }, [flow, viewportReady, focus, flights, targetX, targetY, reducedMotion]);

  // How long the cards took to reach the screen: from data in hand until every card is in the
  // page and a frame has been painted with them. Measured once, on the first drawing.
  const cardCount = nodes.length;
  const timed = useRef(false);
  useEffect(() => {
    if (timed.current) {
      return;
    }
    let request = 0;
    const startedAt = performance.now();
    const check = () => {
      const drawn = frame.current?.querySelectorAll(".react-flow__node").length ?? 0;
      if (drawn < cardCount && performance.now() - startedAt < 10_000) {
        request = requestAnimationFrame(check);
        return;
      }
      // One more frame, so the cards have been painted, not just added.
      request = requestAnimationFrame(() => {
        timed.current = true;
        const drawnAt = performance.now();
        performance.measure(RENDER_MEASURE, { start: dataReadyAt, end: drawnAt });
        frame.current?.setAttribute("data-render-ms", String(Math.round(drawnAt - dataReadyAt)));
      });
    };
    request = requestAnimationFrame(check);
    return () => cancelAnimationFrame(request);
  }, [cardCount, dataReadyAt]);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <OrgSearch
          index={index}
          onPick={(id) => {
            setFlights((count) => count + 1);
            void setFocus(id);
          }}
        />
        <OrgControls
          reducedMotion={reducedMotion}
          onHome={() => goHome(reducedMotion ? 0 : 600)}
          onCollapseAll={() => {
            // Nobody stays in focus inside a closed branch.
            void setFocus(null);
            setCollapsed(managersBelowTop(root));
          }}
          onExpandAll={() => setCollapsed(new Set())}
        />
      </div>
      <div
        ref={frame}
        data-testid="org-chart"
        data-node-count={nodes.length}
        className={`${styles.chart} relative h-[calc(100dvh-18.5rem)] min-h-[30rem] overflow-hidden rounded-card border border-grout bg-surface-1`}
      >
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={NODE_TYPES}
          nodesDraggable={false}
          nodesConnectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          elementsSelectable={false}
          minZoom={0.08}
          maxZoom={1.75}
          proOptions={PRO_OPTIONS}
          onInit={() => setViewportReady(true)}
        >
          <Background variant={BackgroundVariant.Dots} gap={22} size={1.2} />
          <MiniMap
            pannable
            zoomable
            ariaLabel="Overview of the whole chart"
            nodeClassName={(node) => hueFill((node as PersonNode).data.person.department.hue)}
            nodeBorderRadius={6}
            className="max-md:!hidden"
          />
        </ReactFlow>
      </div>
      <p className="-mt-2 text-right text-xs text-fg-muted">
        Chart drawn with{" "}
        <a href="https://reactflow.dev" className="underline underline-offset-2 hover:text-fg">
          React Flow
        </a>
      </p>
      <OrgList root={root} />
    </div>
  );
}

/**
 * The org chart page's interactive part: loads the tree (and any deeper
 * branches asked for), then draws it with React Flow.
 */
export function OrgExplorer() {
  const tree = useQuery(orgTreeOptions());
  const [branchRoots, setBranchRoots] = useState<string[]>([]);
  const branches = useQueries({ queries: branchRoots.map((id) => orgTreeOptions(id)) });
  // When this page opened, on the performance clock.
  const [openedAt] = useState(() => performance.now());

  if (tree.isPending) {
    return <OrgSkeleton />;
  }
  if (tree.isError) {
    return (
      <ProblemView
        problem={toDisplayProblem(tree.error)}
        headingLevel="h2"
        actions={<Button onClick={() => void tree.refetch()}>Try again</Button>}
      />
    );
  }
  const grown = new Map<string, OrgNode>();
  const growing = new Set<string>();
  branchRoots.forEach((id, position) => {
    const branch = branches[position];
    if (branch?.data) {
      grown.set(id, branch.data);
    } else if (branch?.isPending) {
      growing.add(id);
    }
  });
  return (
    <Chart
      root={graftBranches(tree.data, grown)}
      // The tree arrived now, or was already in the cache when the page opened.
      dataReadyAt={Math.max(openedAt, tree.dataUpdatedAt - performance.timeOrigin)}
      growing={growing}
      onGrow={(id) => setBranchRoots((current) => (current.includes(id) ? current : [...current, id]))}
    />
  );
}
