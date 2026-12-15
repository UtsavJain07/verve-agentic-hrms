"use client";

// React Flow's structural styles; Verve's look is layered on top in agent-graph.module.css.
import "@xyflow/react/dist/base.css";

import { useEffect, useId, useRef } from "react";
import { MarkerType, ReactFlow, ReactFlowProvider, useReactFlow, type Edge } from "@xyflow/react";

import { useReducedMotion } from "@/components/motion/reduced-motion";
import { GEOMETRY, MAX_TASKS, stepPosition, type GraphEdge, type GraphVariant, type GraphView } from "@/lib/copilot/graph";
import { cn } from "@/lib/utils";

import styles from "./agent-graph.module.css";
import { StepNodeCard, stepHandles, type StepNode } from "./step-node";

/* Defined once: React Flow re-mounts every node if this object changes between renders. */
const NODE_TYPES = { step: StepNodeCard };

/* React Flow's corner credit is shown under the full graph instead (see the Inspector). */
const PRO_OPTIONS = { hideAttribution: true };

/* A little room round the graph when it is fitted to its box. */
const FIT_PADDING: Record<GraphVariant, number> = { full: 0.04, mini: 0.08 };

const EDGE_COLOURS: Record<GraphEdge["state"], string> = {
  idle: "var(--grout-strong)",
  taken: "var(--jade)",
  active: "var(--terracotta)",
};

export interface GraphCanvasProps {
  view: GraphView;
  variant: GraphVariant;
}

function nodesOf(view: GraphView, variant: GraphVariant): StepNode[] {
  const { nodeWidth, nodeHeight } = GEOMETRY[variant];
  const handles = stepHandles(variant);
  return view.steps.map((step) => ({
    id: step.id,
    type: "step",
    position: stepPosition(step, variant),
    width: nodeWidth,
    height: nodeHeight,
    handles,
    // The first card of a stack lies on top; the later tasks peek out beneath it.
    zIndex: MAX_TASKS - step.stack,
    data: { step, phase: view.phase, variant },
    draggable: false,
    selectable: false,
    focusable: false,
  }));
}

function edgesOf(view: GraphView, variant: GraphVariant, reducedMotion: boolean): Edge[] {
  return view.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    sourceHandle: `source-${edge.from}`,
    targetHandle: `target-${edge.to}`,
    type: "smoothstep",
    pathOptions: { borderRadius: variant === "full" ? 10 : 6 },
    className: edge.state,
    // The way the run is going now flows, unless the person asked for less motion.
    animated: edge.state === "active" && !reducedMotion,
    // The way the run went is drawn over the ways it did not take.
    zIndex: edge.state === "idle" ? 0 : 1,
    markerEnd: variant === "full" ? { type: MarkerType.ArrowClosed, width: 14, height: 14, color: EDGE_COLOURS[edge.state] } : undefined,
    focusable: false,
    selectable: false,
  }));
}

function Canvas({ view, variant }: GraphCanvasProps) {
  const flow = useReactFlow();
  const reducedMotion = useReducedMotion();
  const frame = useRef<HTMLDivElement>(null);
  // Each graph on a page keeps React Flow's own element ids apart.
  const id = useId();

  // The whole graph always fits its box, which can change size (a drawer opening, a window resized).
  useEffect(() => {
    const element = frame.current;
    if (element === null) {
      return;
    }
    const observer = new ResizeObserver(() => void flow.fitView({ padding: FIT_PADDING[variant] }));
    observer.observe(element);
    return () => observer.disconnect();
  }, [flow, variant]);

  return (
    <div ref={frame} className={cn(styles.canvas, "size-full")}>
      <ReactFlow
        id={`agent-graph-${id}`}
        nodes={nodesOf(view, variant)}
        edges={edgesOf(view, variant, reducedMotion)}
        nodeTypes={NODE_TYPES}
        fitView
        fitViewOptions={{ padding: FIT_PADDING[variant] }}
        minZoom={0.1}
        maxZoom={1.5}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        panOnDrag={false}
        panOnScroll={false}
        zoomOnScroll={false}
        zoomOnPinch={false}
        zoomOnDoubleClick={false}
        preventScrolling={false}
        proOptions={PRO_OPTIONS}
      />
    </div>
  );
}

/** The graph drawn with React Flow: the only module that loads it, after the rest of the page. */
export default function GraphCanvas(props: GraphCanvasProps) {
  return (
    <ReactFlowProvider>
      <Canvas {...props} />
    </ReactFlowProvider>
  );
}
