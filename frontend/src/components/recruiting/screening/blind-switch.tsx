"use client";

import { useId } from "react";
import { Switch } from "radix-ui";
import { EyeOff } from "lucide-react";

import { BLIND_LABEL, BLIND_OFF_NOTE, BLIND_ON_NOTE } from "@/lib/recruiting/blind";
import { cn } from "@/lib/utils";

interface BlindSwitchProps {
  blind: boolean;
  onChange: (blind: boolean) => void;
  /** While a change is on its way, or for viewers who may not change it. */
  disabled: boolean;
}

/** The job's blind mode, as a switch with its full label and what it does now. */
export function BlindSwitch({ blind, onChange, disabled }: BlindSwitchProps) {
  const id = useId();
  return (
    <div className="flex items-start gap-3" data-testid="blind-mode">
      <Switch.Root
        id={id}
        checked={blind}
        onCheckedChange={onChange}
        disabled={disabled}
        aria-describedby={`${id}-note`}
        className={cn(
          "relative mt-0.5 inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-chip border border-grout-strong bg-surface-3 transition-colors duration-hover",
          "data-[state=checked]:border-terracotta/60 data-[state=checked]:bg-terracotta disabled:cursor-default disabled:opacity-60 motion-reduce:transition-none",
        )}
      >
        <Switch.Thumb className="block size-4.5 translate-x-0.5 rounded-full bg-fg shadow-glaze transition-transform duration-hover data-[state=checked]:translate-x-[1.35rem] data-[state=checked]:bg-on-accent motion-reduce:transition-none" />
      </Switch.Root>
      <div className="flex min-w-0 flex-col gap-1">
        <label htmlFor={id} className="flex cursor-pointer items-center gap-2 text-md text-fg">
          <EyeOff aria-hidden className="size-4 shrink-0 text-fg-muted" />
          {BLIND_LABEL}
        </label>
        <p id={`${id}-note`} className="max-w-prose text-sm text-fg-muted">
          {blind ? BLIND_ON_NOTE : BLIND_OFF_NOTE}
        </p>
      </div>
    </div>
  );
}
