"use client";

import { useReactFlow } from "@xyflow/react";
import { ChevronsDownUp, ChevronsUpDown, House, Maximize, Minus, Plus, type LucideIcon } from "lucide-react";

import { Button } from "@/components/ui/button";

interface OrgControlsProps {
  reducedMotion: boolean;
  onHome: () => void;
  onCollapseAll: () => void;
  onExpandAll: () => void;
}

function ControlButton({ label, icon: Icon, onClick }: { label: string; icon: LucideIcon; onClick: () => void }) {
  return (
    <Button variant="secondary" size="icon" aria-label={label} title={label} onClick={onClick}>
      <Icon aria-hidden />
    </Button>
  );
}

/** Zoom, fit, and open or close every team at once. */
export function OrgControls({ reducedMotion, onHome, onCollapseAll, onExpandAll }: OrgControlsProps) {
  const flow = useReactFlow();
  const duration = reducedMotion ? 0 : 300;
  return (
    <div role="group" aria-label="Chart controls" className="flex flex-wrap gap-1.5">
      <ControlButton label="Zoom in" icon={Plus} onClick={() => void flow.zoomIn({ duration })} />
      <ControlButton label="Zoom out" icon={Minus} onClick={() => void flow.zoomOut({ duration })} />
      <ControlButton label="Back to the top of the company" icon={House} onClick={onHome} />
      <ControlButton label="Fit the whole chart" icon={Maximize} onClick={() => void flow.fitView({ duration, padding: 0.08 })} />
      <ControlButton label="Close every team" icon={ChevronsDownUp} onClick={onCollapseAll} />
      <ControlButton label="Open every team" icon={ChevronsUpDown} onClick={onExpandAll} />
    </div>
  );
}
