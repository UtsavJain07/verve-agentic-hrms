import { Activity, LayoutGrid, Palette, type LucideIcon } from "lucide-react";

import { Tile } from "@/components/verve/tile";

const IN_THIS_RELEASE: ReadonlyArray<{ icon: LucideIcon; title: string; description: string }> = [
  {
    icon: LayoutGrid,
    title: "This workspace",
    description: "Navigation, themes and the page frame every part of Verve will use.",
  },
  {
    icon: Activity,
    title: "Live system status",
    description: "The health of the web app, API, database, migrations and Redis.",
  },
  {
    icon: Palette,
    title: "The design system",
    description: "Glazed tiles, colour tokens and motion, in an obsidian and a porcelain theme.",
  },
];

/** What the current release contains, on the overview page. */
export function ReleaseSummary() {
  return (
    <Tile accent="terracotta" className="h-full">
      <h2 className="eyebrow">In this release</h2>
      <ul className="mt-6 flex flex-col gap-6">
        {IN_THIS_RELEASE.map(({ icon: Icon, title, description }) => (
          <li key={title} className="flex gap-4">
            <span className="grid size-10 shrink-0 place-items-center rounded-tile border border-grout bg-surface-2 text-fg">
              <Icon aria-hidden className="size-5" strokeWidth={1.75} />
            </span>
            <div className="flex flex-col gap-0.5">
              <p className="text-base font-medium text-fg">{title}</p>
              <p className="text-md text-fg-muted">{description}</p>
            </div>
          </li>
        ))}
      </ul>
    </Tile>
  );
}
