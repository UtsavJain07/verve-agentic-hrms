"use client";

import { useId } from "react";
import { Monitor, Moon, Sun, type LucideIcon } from "lucide-react";

import type { ThemePreference } from "@/lib/theme";
import { cn } from "@/lib/utils";

import { useTheme } from "./theme-provider";

const OPTIONS: ReadonlyArray<{ value: ThemePreference; label: string; icon: LucideIcon }> = [
  { value: "dark", label: "Dark", icon: Moon },
  { value: "light", label: "Light", icon: Sun },
  { value: "system", label: "System", icon: Monitor },
];

/**
 * A three-way theme switch built on native radio buttons, so arrow keys,
 * focus and screen-reader announcements work the way the browser does them.
 * A pill slides under the active option.
 */
export function ThemeToggle({ className }: { className?: string }) {
  const { preference, setPreference } = useTheme();
  const groupName = useId();
  const activeIndex = OPTIONS.findIndex((option) => option.value === preference);

  return (
    <fieldset
      className={cn(
        "relative inline-flex items-center rounded-chip border border-grout bg-surface-1 p-0.5",
        className,
      )}
    >
      <legend className="sr-only">Theme</legend>
      {activeIndex >= 0 && (
        <span
          aria-hidden
          className="absolute top-0.5 left-0.5 size-8 rounded-chip bg-surface-3 shadow-glaze transition-transform duration-ui ease-snappy motion-reduce:transition-none"
          style={{ transform: `translateX(${activeIndex * 100}%)` }}
        />
      )}
      {OPTIONS.map(({ value, label, icon: Icon }) => (
        <label
          key={value}
          className={cn(
            "relative grid size-8 cursor-pointer place-items-center rounded-chip text-fg-muted",
            "hover:text-fg has-checked:text-fg",
            "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
          )}
        >
          <input
            type="radio"
            name={groupName}
            value={value}
            checked={preference === value}
            onChange={() => setPreference(value)}
            className="sr-only"
          />
          <Icon aria-hidden className="size-4" strokeWidth={1.75} />
          <span className="sr-only">{label}</span>
        </label>
      ))}
    </fieldset>
  );
}
