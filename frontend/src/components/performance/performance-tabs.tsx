import Link from "next/link";

import { cn } from "@/lib/utils";

const TABS = [
  { href: "/app/performance", label: "Goals" },
  { href: "/app/performance/reviews", label: "Reviews" },
  { href: "/app/performance/ninebox", label: "9-box" },
] as const;

export type PerformanceTab = (typeof TABS)[number]["href"];

/**
 * The performance area's sections as links (each is its own URL), styled as
 * tabs. The 9-box is only listed for people who calibrate (managers and HR).
 */
export function PerformanceTabs({ current, showNineBox }: { current: PerformanceTab; showNineBox: boolean }) {
  const tabs = TABS.filter((tab) => showNineBox || tab.href !== "/app/performance/ninebox");
  return (
    <nav aria-label="Performance sections" className="-mb-px overflow-x-auto border-b border-grout">
      <ul className="flex gap-1">
        {tabs.map((tab) => {
          const active = tab.href === current;
          return (
            <li key={tab.href}>
              <Link
                href={tab.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "relative flex h-11 items-center px-4 text-md whitespace-nowrap text-fg-muted transition-colors duration-hover hover:text-fg",
                  active && "text-fg after:absolute after:inset-x-3 after:-bottom-px after:h-0.5 after:rounded-full after:bg-terracotta",
                )}
              >
                {tab.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
