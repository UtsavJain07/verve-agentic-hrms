import { STATUS_LOOK, type DayStatus } from "@/lib/time/attendance";
import { cn } from "@/lib/utils";

/** A status as a small tile with its mark, then its name: the heatmap's legend and the records' badge. */
export function StatusMark({ status, className }: { status: DayStatus; className?: string }) {
  const look = STATUS_LOOK[status];
  return (
    <span className={cn("inline-flex items-center gap-2 text-md text-fg", className)}>
      <span aria-hidden className={cn("grid size-5 shrink-0 place-items-center rounded-[5px] border text-[0.6875rem] font-semibold", look.tile)}>
        {look.mark}
      </span>
      {look.label}
    </span>
  );
}
