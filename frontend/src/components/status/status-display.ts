import {
  CircleCheck,
  CircleHelp,
  CircleMinus,
  CircleX,
  Database,
  GitCommitHorizontal,
  Globe,
  Hourglass,
  ListChecks,
  LoaderCircle,
  Server,
  TriangleAlert,
  Unplug,
  WifiOff,
  Zap,
  type LucideIcon,
} from "lucide-react";

import type { TileAccent } from "@/components/verve/tile";
import type { CheckStatus, ComponentId, OverallState } from "@/lib/system/types";

/*
 * How each status looks. Every state has its own icon and words; colour only
 * reinforces them, so the page reads the same without colour vision.
 */

interface Display {
  icon: LucideIcon;
  /** Colour class for the icon. */
  iconClass: string;
  /** Accent for the tile that shows this state, if any. */
  accent?: TileAccent;
}

export const CHECK_STATUS_DISPLAY: Record<CheckStatus, Display> = {
  ok: { icon: CircleCheck, iconClass: "text-jade", accent: "jade" },
  error: { icon: CircleX, iconClass: "text-vermilion", accent: "vermilion" },
  pending: { icon: Hourglass, iconClass: "text-marigold", accent: "marigold" },
  disabled: { icon: CircleMinus, iconClass: "text-fg-muted" },
  unknown: { icon: CircleHelp, iconClass: "text-fg-muted" },
  // Degraded is not down: Verve keeps serving, so it gets a warning, never the failure colour.
  degraded: { icon: TriangleAlert, iconClass: "text-marigold", accent: "marigold" },
};

export const OVERALL_DISPLAY: Record<OverallState, Display> = {
  checking: { icon: LoaderCircle, iconClass: "text-fg-muted animate-spin motion-reduce:animate-none" },
  operational: { icon: CircleCheck, iconClass: "text-jade", accent: "jade" },
  degraded: { icon: TriangleAlert, iconClass: "text-marigold", accent: "marigold" },
  not_ready: { icon: CircleX, iconClass: "text-vermilion", accent: "vermilion" },
  unreachable: { icon: Unplug, iconClass: "text-vermilion", accent: "vermilion" },
  offline: { icon: WifiOff, iconClass: "text-vermilion", accent: "vermilion" },
};

/** Each part of the system: its icon, and one line on what it does. */
export const COMPONENT_DISPLAY: Record<ComponentId, { icon: LucideIcon; role: string }> = {
  web: { icon: Globe, role: "Serves these pages and relays their calls to the API." },
  api: { icon: Server, role: "Answers every request the web app makes." },
  database: { icon: Database, role: "PostgreSQL, where every record lives." },
  migrations: { icon: GitCommitHorizontal, role: "Keeps the database schema in step with the code." },
  redis: { icon: Zap, role: "An optional cache. Verve keeps working without it." },
  jobs: { icon: ListChecks, role: "The background worker that sends notifications and emails. Work waits safely until it runs." },
};

/** Where each tile sits in the status grid: two columns on small screens, and three across on large ones. */
export const TILE_SPAN: Record<ComponentId, string> = {
  web: "lg:col-span-2",
  api: "lg:col-span-2",
  database: "lg:col-span-2",
  migrations: "lg:col-span-2",
  redis: "lg:col-span-2",
  jobs: "lg:col-span-2",
};

/** The tiles in display order, for skeletons drawn before the first answer. */
export const COMPONENT_ORDER: readonly ComponentId[] = ["web", "api", "database", "migrations", "redis", "jobs"];

/** A check counts as settled when it passes, or is switched off on purpose. */
export function isSettled(status: CheckStatus): boolean {
  return status === "ok" || status === "disabled";
}
