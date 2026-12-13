"use client";

import { useState, type RefObject } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { isStale } from "@/lib/forms/save-failure";
import { locationsOptions } from "@/lib/people/queries";
import { idempotencyKeys } from "@/lib/performance/idempotency";
import {
  formatSlot,
  interviewCreateBody,
  interviewOptions,
  interviewSlotBody,
  interviewsChanged,
  lockedPanel,
  newSchedulerForm,
  rescheduleInterview,
  scheduleInterview,
  schedulerFormFor,
  type InterviewKind,
  type InterviewView,
  type SchedulerForm,
} from "@/lib/recruiting/interviews";

import SchedulerDrawer from "./scheduler-drawer";

/** A new interview for an application, or moving one. */
export type SchedulerTarget =
  | { purpose: "schedule"; applicationId: string; candidateName: string; kind: InterviewKind }
  | { purpose: "reschedule"; interview: InterviewView };

export interface InterviewSchedulerProps {
  target: SchedulerTarget;
  /** The API's clock: the company's date and the time now. */
  today: string;
  now: number;
  /** Closing is the parent's job: the drawer is mounted only while it is open. */
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * The scheduler with what it needs from the API: the offices, and the
 * request that schedules or moves the interview. A retried schedule reuses
 * its Idempotency-Key; a move that finds the interview changed reads its
 * version again, so trying once more goes through. Loaded when first opened.
 */
export default function InterviewScheduler({ target, today, now, onClose, returnFocus }: InterviewSchedulerProps) {
  const queryClient = useQueryClient();
  const offices = useQuery({ ...locationsOptions(), select: (locations) => locations.map(({ id, name }) => ({ id, name })) });
  const [keys] = useState(idempotencyKeys);
  const [version, setVersion] = useState(target.purpose === "reschedule" ? target.interview.version : 0);
  const [initial] = useState<SchedulerForm>(() =>
    target.purpose === "schedule" ? newSchedulerForm({ today, kind: target.kind, locationId: "" }) : schedulerFormFor(target.interview, ""),
  );

  async function schedule(applicationId: string, form: SchedulerForm) {
    const body = interviewCreateBody(form);
    if (body === null) {
      return;
    }
    const saved = await scheduleInterview(applicationId, body, keys.keyFor(applicationId, body));
    keys.settled(applicationId, body);
    await interviewsChanged(queryClient, applicationId);
    toast.success(`Interview scheduled for ${formatSlot(saved.startsAt, saved.endsAt)}. The panel has been invited.`);
    onClose();
  }

  async function move(interview: InterviewView, form: SchedulerForm) {
    const body = interviewSlotBody(form);
    if (body === null) {
      return;
    }
    try {
      const saved = await rescheduleInterview({ id: interview.id, version }, body);
      await interviewsChanged(queryClient, interview.applicationId);
      toast.success(`Interview moved to ${formatSlot(saved.startsAt, saved.endsAt)}. The panel has been told.`);
      onClose();
    } catch (error) {
      if (isStale(error)) {
        const fresh = await queryClient.fetchQuery(interviewOptions(interview.id)).catch(() => null);
        if (fresh) {
          setVersion(fresh.version);
        }
      }
      throw error;
    }
  }

  return (
    <SchedulerDrawer
      purpose={target.purpose}
      candidateName={target.purpose === "schedule" ? target.candidateName : target.interview.candidateName}
      initial={initial}
      lockedPanel={target.purpose === "reschedule" ? lockedPanel(target.interview) : undefined}
      offices={offices.data ?? []}
      today={today}
      now={now}
      onSubmit={(form) => (target.purpose === "schedule" ? schedule(target.applicationId, form) : move(target.interview, form))}
      onClose={onClose}
      returnFocus={returnFocus}
    />
  );
}
