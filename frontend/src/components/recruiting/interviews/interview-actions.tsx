"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { CalendarClock, CalendarX2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { InterviewView } from "@/lib/recruiting/interviews";

/* The drawer and the dialog load when first opened. */
const InterviewScheduler = dynamic(() => import("./interview-scheduler"), { ssr: false });
const CancelInterviewDialog = dynamic(() => import("./cancel-interview-dialog"), { ssr: false });

interface InterviewActionsProps {
  interview: InterviewView;
  /** The API's clock: the company's date and the time now. */
  today: string;
  now: number;
  /** The id of the words that say which interview the buttons are about, for screen readers. */
  describedBy?: string;
}

/** Moving and cancelling a scheduled interview, for the hiring manager, HR and admins. */
export function InterviewActions({ interview, today, now, describedBy }: InterviewActionsProps) {
  const [open, setOpen] = useState<"move" | "cancel" | null>(null);
  const moveButton = useRef<HTMLButtonElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  return (
    <div className="flex flex-wrap gap-2">
      <Button ref={moveButton} type="button" variant="secondary" size="sm" aria-describedby={describedBy} onClick={() => setOpen("move")}>
        <CalendarClock aria-hidden />
        Move
      </Button>
      <Button ref={cancelButton} type="button" variant="secondary" size="sm" aria-describedby={describedBy} onClick={() => setOpen("cancel")}>
        <CalendarX2 aria-hidden />
        Cancel interview
      </Button>
      {open === "move" && (
        <InterviewScheduler target={{ purpose: "reschedule", interview }} today={today} now={now} onClose={() => setOpen(null)} returnFocus={moveButton} />
      )}
      {open === "cancel" && <CancelInterviewDialog interview={interview} onClose={() => setOpen(null)} returnFocus={cancelButton} />}
    </div>
  );
}
