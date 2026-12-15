import type { ReactNode } from "react";
import Link from "next/link";
import {
  Activity,
  ArrowRight,
  Banknote,
  BookOpenCheck,
  Briefcase,
  CalendarDays,
  CircleCheck,
  ClipboardCheck,
  FlaskConical,
  Layers,
  Megaphone,
  Palette,
  Plug,
  ScrollText,
  ShieldCheck,
  Target,
  Users,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { AgentMark } from "@/components/verve/agent-mark";
import { GLYPH_TILES } from "@/components/verve/glyph";
import { Tile, type TileAccent } from "@/components/verve/tile";
import { cn } from "@/lib/utils";

/*
 * The landing page's honest bento. Lit (glazed) tiles are things that run in
 * this release; outlined tiles are still being built. No numbers anywhere:
 * measured results arrive with the releases that measure them.
 *
 * The grid fills row by row, so the spans below are chosen to leave no empty
 * cell: at four columns the tiles cover 32 cells (Policy answers and Vera
 * take two by two each, side by side), at two columns 28 (single tiles come
 * in pairs). A tile added or widened has to keep both counts whole.
 */

interface LiveItem {
  title: string;
  description: string;
  icon: LucideIcon;
  accent: TileAccent;
  /** Grid classes for tiles wider than one column. */
  span?: string;
  link?: { href: string; label: string };
}

interface ComingItem {
  title: string;
  description: string;
  icon: LucideIcon;
  span?: string;
}

const LIVE: readonly LiveItem[] = [
  {
    title: "People and org",
    description:
      "A searchable directory, the whole company as a mosaic, profiles that keep pay private, and an org chart you can fly through.",
    icon: Users,
    accent: "terracotta",
    span: "sm:col-span-2",
    link: { href: "/app/people", label: "Meet the people" },
  },
  {
    title: "Sign-in and roles",
    description: "Demo roles or a password. Each role sees only what it may, and the database itself enforces it, row by row.",
    icon: ShieldCheck,
    accent: "jade",
  },
  {
    title: "Tamper-evident audit",
    description: "Every change is written to a hash-chained log that can be verified link by link.",
    icon: ScrollText,
    accent: "marigold",
  },
  {
    title: "Foundations",
    description:
      "The workspace shell, a typed API behind this app's own proxy, and readable errors with a reference to quote.",
    icon: Layers,
    accent: "terracotta",
    span: "sm:col-span-2",
  },
  {
    title: "Live system status",
    description: "The web app, API, database, migrations, Redis and the background worker, checked while you watch.",
    icon: Activity,
    accent: "jade",
    link: { href: "/status", label: "Open the status page" },
  },
  {
    title: "Design system",
    description: "Glazed tiles, obsidian and porcelain themes, and motion that respects reduced-motion settings.",
    icon: Palette,
    accent: "marigold",
  },
  {
    title: "Time and leave",
    description:
      "Clock in from the office or home, plan leave with a live preview, and approve it from an inbox that updates as requests arrive.",
    icon: CalendarDays,
    accent: "jade",
    span: "sm:col-span-2",
    link: { href: "/app/leave", label: "Plan some leave" },
  },
  {
    title: "Payroll",
    description:
      "Pay worked out from cited statutory rules. A second HR user finalizes each run, and then the database refuses any change to it.",
    icon: Banknote,
    accent: "marigold",
    span: "sm:col-span-2",
    link: { href: "/app/payslips", label: "Read a payslip" },
  },
  {
    title: "Performance",
    description:
      "Goals with key results and check-ins, self and manager reviews each cycle, and a nine-box grid where nobody sees their own placement.",
    icon: Target,
    accent: "terracotta",
    span: "sm:col-span-2",
    link: { href: "/app/performance", label: "Check in on a goal" },
  },
  {
    title: "Announcements",
    description:
      "Posts for the whole company, a department or an office, with drafts, scheduled publishing, a pinned post and reactions.",
    icon: Megaphone,
    accent: "jade",
    span: "sm:col-span-2",
  },
  {
    title: "Recruiting",
    description:
      "A careers page anyone can apply through, a hiring pipeline worked by drag or by keyboard, private scorecards, offers, and a hire in one step.",
    icon: Briefcase,
    accent: "marigold",
    span: "sm:col-span-2",
    link: { href: "/careers", label: "See the open jobs" },
  },
  {
    title: "Onboarding",
    description:
      "A checklist for every joiner and leaver, with tasks for HR, IT, the manager and the person, and a reminder when one runs late.",
    icon: ClipboardCheck,
    accent: "terracotta",
    span: "sm:col-span-2",
    link: { href: "/app/onboarding", label: "Follow a checklist" },
  },
];

const COMING: readonly ComingItem[] = [
  {
    title: "MCP server",
    description: "Verve's tools for other AI clients, behind personal access tokens.",
    icon: Plug,
    span: "sm:col-span-2",
  },
  {
    title: "VerveBench evaluations",
    description: "A suite of graded tasks that checks the AI before each release ships.",
    icon: FlaskConical,
    span: "sm:col-span-2",
  },
];

const POLICY_POINTS = [
  "Every sentence cites the passage it rests on",
  "Answers only from what each person may read",
  "Says so plainly when no policy covers it",
] as const;

const VERA_POINTS = [
  "Proposes changes, never makes them alone",
  "Answers from your data and policies, with sources",
  "Every step on record, open to inspect",
] as const;

function TileHeader({ icon, badge }: { icon: ReactNode; badge: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3">
      {icon}
      {badge}
    </div>
  );
}

function LiveTile({ item, stagger }: { item: LiveItem; stagger: number }) {
  const Icon = item.icon;
  return (
    <li className={cn("reveal-on-scroll", item.span)} style={{ "--stagger": stagger }}>
      <Tile accent={item.accent} className="h-full">
        <TileHeader
          icon={
            <span className="grid size-10 place-items-center rounded-tile border border-grout bg-surface-2 text-fg">
              <Icon aria-hidden className="size-5" strokeWidth={1.75} />
            </span>
          }
          badge={
            <Badge tone="success">
              <CircleCheck aria-hidden />
              Live
            </Badge>
          }
        />
        <h3 className="mt-6 text-lg text-fg">{item.title}</h3>
        <p className="mt-2 text-md text-fg-muted">{item.description}</p>
        {item.link && (
          <div className="mt-auto pt-5">
            {/* The ::after layer stretches the link over the whole tile, so the tile is one big target. */}
            <Link
              href={item.link.href}
              className="inline-flex items-center gap-1.5 rounded-tile text-md font-medium text-fg after:absolute after:inset-0 after:rounded-card hover:text-terracotta"
            >
              {item.link.label}
              <ArrowRight aria-hidden className="size-4" />
            </Link>
          </div>
        )}
      </Tile>
    </li>
  );
}

function ComingTile({ item, stagger }: { item: ComingItem; stagger: number }) {
  const Icon = item.icon;
  return (
    <li className={cn("reveal-on-scroll", item.span)} style={{ "--stagger": stagger }}>
      <Tile variant="outline" className="h-full">
        <TileHeader
          icon={
            <span className="grid size-10 place-items-center rounded-tile border border-dashed border-grout-strong text-fg-muted">
              <Icon aria-hidden className="size-5" strokeWidth={1.75} />
            </span>
          }
          badge={<Badge tone="upcoming">Coming</Badge>}
        />
        <h3 className="mt-6 text-lg text-fg">{item.title}</h3>
        <p className="mt-2 text-md text-fg-muted">{item.description}</p>
      </Tile>
    </li>
  );
}

/** Lines of an answer, each ending on a lapis citation tile. Decorative. */
function CitedAnswerSketch() {
  return (
    <div aria-hidden className="my-auto hidden flex-col gap-3 py-6 lg:flex">
      {["w-11/12", "w-8/12", "w-10/12", "w-6/12"].map((width) => (
        <span key={width} className="flex items-center gap-2">
          <span className={cn("h-2 rounded-chip bg-grout-strong", width)} />
          <span className="size-3 shrink-0 rounded-[3px] bg-lapis shadow-[0_0_12px_var(--lapis-glow)]" />
        </span>
      ))}
    </div>
  );
}

/** Policy answers, lit and as big as Vera beside it: lapis, since the answers come from the AI. */
function PolicyAnswersTile({ stagger }: { stagger: number }) {
  return (
    <li className="reveal-on-scroll sm:col-span-2 lg:row-span-2" style={{ "--stagger": stagger }}>
      <Tile accent="lapis" className="h-full">
        <TileHeader
          icon={
            <span className="grid size-10 place-items-center rounded-tile border border-grout bg-surface-2 text-fg">
              <BookOpenCheck aria-hidden className="size-5" strokeWidth={1.75} />
            </span>
          }
          badge={
            <Badge tone="success">
              <CircleCheck aria-hidden />
              Live
            </Badge>
          }
        />
        <h3 className="mt-6 text-2xl text-fg">Policy answers</h3>
        <p className="mt-3 max-w-md text-base text-fg-muted">
          Ask about leave, travel or any other policy and get a short answer in plain words, with its sources. Open a source and the
          sentence it rests on is marked in the policy itself.
        </p>
        <CitedAnswerSketch />
        <ul className="mt-auto flex flex-col gap-2.5 pt-8 text-md text-fg">
          {POLICY_POINTS.map((point) => (
            <li key={point} className="flex items-center gap-3">
              <span aria-hidden className="size-1.5 shrink-0 rotate-45 rounded-[1px] bg-lapis" />
              {point}
            </li>
          ))}
        </ul>
        <div className="pt-5">
          <Link
            href="/app/knowledge"
            className="inline-flex items-center gap-1.5 rounded-tile text-md font-medium text-fg after:absolute after:inset-0 after:rounded-card hover:text-terracotta"
          >
            Read the policies
            <ArrowRight aria-hidden className="size-4" />
          </Link>
        </div>
      </Tile>
    </li>
  );
}

/** The glyph with only the agent's tile laid: the rest of the whole is still to come. Decorative. */
function VeraGlyph() {
  return (
    <div aria-hidden className="mx-auto my-auto hidden grid-cols-3 gap-2 py-6 lg:grid">
      {GLYPH_TILES.map((tile) => (
        <span
          key={`${tile.row}-${tile.col}`}
          className={cn(
            "size-10 rounded-[9px]",
            tile.agent
              ? "translate-x-1.5 -translate-y-1.5 rotate-3 bg-lapis shadow-[0_0_28px_var(--lapis-glow)]"
              : "border border-dashed border-grout-strong",
          )}
        />
      ))}
    </div>
  );
}

/** Vera, lit and as big as Policy answers beside it: lapis, the colour that only ever marks the AI. */
function VeraTile({ stagger }: { stagger: number }) {
  return (
    <li className="reveal-on-scroll sm:col-span-2 lg:row-span-2" style={{ "--stagger": stagger }}>
      <Tile accent="lapis" className="h-full">
        <TileHeader
          icon={
            <span className="grid size-10 place-items-center rounded-tile border border-grout bg-surface-2">
              <AgentMark className="size-4" />
            </span>
          }
          badge={
            <Badge tone="success">
              <CircleCheck aria-hidden />
              Live
            </Badge>
          }
        />
        <h3 className="mt-6 text-2xl text-fg">Vera, the AI copilot</h3>
        <p className="mt-3 max-w-md text-base text-fg-muted">
          Ask in plain words and Vera prepares the work: a leave request, an attendance correction, a decision in your
          inbox. It shows its reasons and its sources, then waits for you.
        </p>
        <VeraGlyph />
        <ul className="mt-auto flex flex-col gap-2.5 pt-8 text-md text-fg">
          {VERA_POINTS.map((point) => (
            <li key={point} className="flex items-center gap-3">
              <span aria-hidden className="size-1.5 shrink-0 rotate-45 rounded-[1px] bg-lapis" />
              {point}
            </li>
          ))}
        </ul>
        <div className="pt-5">
          <Link
            href="/app/vera"
            className="inline-flex items-center gap-1.5 rounded-tile text-md font-medium text-fg after:absolute after:inset-0 after:rounded-card hover:text-terracotta"
          >
            Ask Vera
            <ArrowRight aria-hidden className="size-4" />
          </Link>
        </div>
      </Tile>
    </li>
  );
}

export function Bento() {
  return (
    <section aria-labelledby="bento-heading" className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
      <div className="mb-10 flex max-w-2xl flex-col gap-3">
        <p className="eyebrow">Built in the open</p>
        <h2 id="bento-heading" className="text-2xl text-fg sm:text-3xl">
          One piece at a time
        </h2>
        <p className="text-lg text-fg-muted">
          Lit tiles run in this release. Outlined tiles are the pieces being laid next.
        </p>
      </div>
      <ul className="grid gap-grout sm:grid-cols-2 lg:auto-rows-fr lg:grid-cols-4">
        {LIVE.map((item, index) => (
          <LiveTile key={item.title} item={item} stagger={index} />
        ))}
        <PolicyAnswersTile stagger={LIVE.length} />
        <VeraTile stagger={LIVE.length + 1} />
        {COMING.map((item, index) => (
          <ComingTile key={item.title} item={item} stagger={LIVE.length + 2 + index} />
        ))}
      </ul>
    </section>
  );
}
