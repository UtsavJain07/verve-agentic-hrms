"use client";

import { useRef, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Building2, CircleAlert, House, LoaderCircle } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { newIdempotencyKey, unwrap } from "@/lib/api/request";
import type { AttendanceDay, RegularisationCreate, WorkMode } from "@/lib/api/types";
import { describeFailure } from "@/lib/problem-messages";
import { ProblemError } from "@/lib/problem";
import { formatClock, validateRegularisation, type RegularisationErrors, type RegularisationInput } from "@/lib/time/attendance";
import { formatDayLong } from "@/lib/time/calendar";

const MODES = [
  { value: "office", label: "Office", icon: Building2 },
  { value: "wfh", label: "Home", icon: House },
] as const;

/** Where the API's field errors belong in this form. */
const FIELD_FOR_POINTER: Record<string, keyof RegularisationInput> = {
  "/body/check_in": "checkIn",
  "/body/check_out": "checkOut",
  "/body/reason": "reason",
};

interface RegularisationDrawerProps {
  day: AttendanceDay;
  timeZone: string;
  onClose: () => void;
}

/**
 * Asking for a correction of one day: the real clock-in and clock-out times,
 * where you worked, and why the record is wrong. The approver decides it in
 * their inbox. Loaded only when someone first asks for a correction.
 */
export default function RegularisationDrawer({ day, timeZone, onClose }: RegularisationDrawerProps) {
  const queryClient = useQueryClient();
  const [input, setInput] = useState<RegularisationInput>({
    checkIn: day.check_in ? formatClock(day.check_in, timeZone) : "",
    checkOut: day.check_out ? formatClock(day.check_out, timeZone) : "",
    reason: "",
  });
  const [mode, setMode] = useState<WorkMode>(day.mode ?? "office");
  const [errors, setErrors] = useState<RegularisationErrors>({});
  // One key per attempt at this exact correction, so a retried send is saved once.
  const idempotencyKey = useRef(newIdempotencyKey());

  const send = useMutation({
    mutationFn: (body: RegularisationCreate) =>
      unwrap(api.POST("/attendance/regularisations", { params: { header: { "Idempotency-Key": idempotencyKey.current } }, body })),
    onSuccess: () => {
      toast.success(`Correction for ${formatDayLong(day.date)} sent for approval.`);
      onClose();
    },
    onError: (error) => {
      if (error instanceof ProblemError && error.problem.status === 422) {
        const fieldErrors: RegularisationErrors = {};
        for (const item of error.problem.errors ?? []) {
          const field = FIELD_FOR_POINTER[item.pointer];
          if (field) {
            fieldErrors[field] = item.detail;
          }
        }
        setErrors(fieldErrors);
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.attendance.all }),
  });

  function update(field: keyof RegularisationInput, value: string) {
    setInput((current) => ({ ...current, [field]: value }));
    setErrors((current) => ({ ...current, [field]: undefined }));
    idempotencyKey.current = newIdempotencyKey();
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = validateRegularisation(input);
    setErrors(found);
    if (Object.keys(found).length > 0) {
      return;
    }
    send.mutate({ work_date: day.date, check_in: input.checkIn, check_out: input.checkOut, mode, reason: input.reason.trim() });
  }

  const failure = send.isError && !(send.error instanceof ProblemError && send.error.problem.status === 422) ? describeFailure(send.error) : null;

  return (
    <Drawer
      eyebrow="Attendance"
      title="Request a correction"
      description={`For ${formatDayLong(day.date)}. Your approver sees it in their inbox.`}
      onClose={onClose}
      onSubmit={handleSubmit}
      holdsInput
      footer={
        <>
          {failure && (
            <div role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5">
              <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
              <p className="text-md text-fg">
                <span className="font-medium">{failure.title}.</span> {failure.detail}
              </p>
            </div>
          )}
          <div className="flex justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={send.isPending}>
              {send.isPending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
              {send.isPending ? "Sending…" : "Send for approval"}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-5">
        <div className="grid grid-cols-2 gap-4">
          <TextField label="Clocked in" type="time" value={input.checkIn} onChange={(event) => update("checkIn", event.target.value)} error={errors.checkIn} required />
          <TextField label="Clocked out" type="time" value={input.checkOut} onChange={(event) => update("checkOut", event.target.value)} error={errors.checkOut} required />
        </div>
        <SegmentedChoice legend="Where you worked" choices={MODES} value={mode} onChange={setMode} />
        <TextAreaField
          label="Why the record is wrong"
          hint="For example: forgot to clock out after a client call."
          value={input.reason}
          onChange={(event) => update("reason", event.target.value)}
          error={errors.reason}
          maxLength={500}
          required
        />
      </div>
    </Drawer>
  );
}
