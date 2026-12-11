"use client";

import { useReducer, useRef, useState, type FormEvent, type RefObject } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, LoaderCircle, Send } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { newIdempotencyKey, unwrap } from "@/lib/api/request";
import type { Balance, Holiday, LeaveApplication, LeaveRange } from "@/lib/api/types";
import { useDebouncedValue } from "@/lib/browser/use-debounced-value";
import { leaveTypesOptions, previewOptions } from "@/lib/leave/queries";
import { describeFailure } from "@/lib/problem-messages";
import { addMonths, formatDayShort, monthStart } from "@/lib/time/calendar";
import { applyFormReducer, emptyApplyForm, formatDays, formatSpan, reasonProblem, toLeaveRange, type DayPart } from "@/lib/time/leave";

import { PreviewPanel } from "./preview-panel";
import { RangePicker } from "./range-picker";

/** The preview waits this long after the last change before asking the API. */
const PREVIEW_DEBOUNCE_MS = 250;
/** How far back and ahead the picker goes, in months. */
const MONTHS_BACK = 2;
const MONTHS_AHEAD = 11;

const DAY_PARTS = [
  { value: "full", label: "Full day" },
  { value: "first", label: "Morning" },
  { value: "second", label: "Afternoon" },
] as const;

interface ApplyDrawerProps {
  today: string;
  holidays: ReadonlyMap<string, Holiday>;
  balances: readonly Balance[];
  onClose: () => void;
  returnFocus: RefObject<HTMLElement | null>;
}

/** The leave type to start with: the first one with days free to ask for. */
function firstWithDays(balances: readonly Balance[]): string {
  return balances.find((item) => Number(item.annual_quota) > 0 && Number(item.available) > 0)?.leave_type_id ?? "";
}

/**
 * Applying for leave: the type, the dates (weekends and holidays greyed), the
 * halves of the first and last day, and a reason. A live preview from the
 * API shows what the dates cost before anything is sent. Loaded only when
 * someone first opens it.
 */
export default function ApplyDrawer({ today, holidays, balances, onClose, returnFocus }: ApplyDrawerProps) {
  const queryClient = useQueryClient();
  const types = useQuery(leaveTypesOptions());
  const [form, dispatch] = useReducer(applyFormReducer, emptyApplyForm(firstWithDays(balances)));
  const [month, setMonth] = useState(monthStart(today));
  const [submitted, setSubmitted] = useState(false);

  const leaveTypeId = form.leaveTypeId || types.data?.find((type) => type.active)?.id || "";
  const range = toLeaveRange({ ...form, leaveTypeId });
  const rangeKey = range === null ? null : JSON.stringify(range);
  const settledKey = useDebouncedValue(rangeKey, PREVIEW_DEBOUNCE_MS);
  const settledRange = settledKey === null ? null : (JSON.parse(settledKey) as LeaveRange);
  const preview = useQuery(previewOptions(settledRange));
  // The preview on screen describes the dates as they are now, not as they were a moment ago.
  const previewIsCurrent = rangeKey !== null && settledKey === rangeKey && preview.data !== undefined && !preview.isPlaceholderData;

  // A new key whenever the request changes, so a resend of the same request is saved once.
  const idempotency = useRef({ key: newIdempotencyKey(), for: "" });
  const reasonError = reasonProblem(form.reason);

  const apply = useMutation({
    mutationFn: (body: LeaveApplication) => {
      const signature = JSON.stringify(body);
      if (idempotency.current.for !== signature) {
        idempotency.current = { key: newIdempotencyKey(), for: signature };
      }
      return unwrap(api.POST("/leave/requests", { params: { header: { "Idempotency-Key": idempotency.current.key } }, body }));
    },
    onSuccess: (request) => {
      toast.success(`Leave requested for ${formatSpan(request)}: ${formatDays(request.days)}. Your approver has been told.`);
      onClose();
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.leave.all }),
        queryClient.invalidateQueries({ queryKey: ["availability"] }),
      ]),
  });

  // Sending waits for a preview of exactly these dates that allows them; a missing reason is pointed out on send.
  const canSend = previewIsCurrent && preview.data?.can_apply === true && !apply.isPending;
  const reasonField = useRef<HTMLTextAreaElement>(null);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitted(true);
    if (range === null || !canSend) {
      return;
    }
    if (reasonError !== null) {
      reasonField.current?.focus();
      return;
    }
    apply.mutate({ ...range, reason: form.reason.trim() });
  }

  const holidayNames = new Map([...holidays.values()].map((holiday) => [holiday.date, holiday.name]));
  const failure = apply.isError ? describeFailure(apply.error) : null;
  const firstMonth = addMonths(today, -MONTHS_BACK);
  const lastMonth = addMonths(today, MONTHS_AHEAD);
  const singleDay = form.start !== null && (form.end === null || form.end === form.start);

  return (
    <Drawer
      eyebrow="Leave"
      title="Apply for leave"
      description="Pick a type and your dates. The preview shows what they cost before you send anything."
      onClose={onClose}
      returnFocus={returnFocus}
      onSubmit={handleSubmit}
      holdsInput
      className="md:w-[min(36rem,100vw)]"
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
            <Button type="submit" disabled={!canSend} data-testid="send-leave-request">
              {apply.isPending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Send aria-hidden />}
              {apply.isPending ? "Sending…" : previewIsCurrent && preview.data ? `Send request (${formatDays(preview.data.days)})` : "Send request"}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-6">
        <SelectField label="Type of leave" value={leaveTypeId} onChange={(event) => dispatch({ type: "chooseType", leaveTypeId: event.target.value })}>
          {(types.data ?? [])
            .filter((type) => type.active)
            .map((type) => {
              const balance = balances.find((item) => item.leave_type_id === type.id);
              return (
                <option key={type.id} value={type.id}>
                  {balance && Number(type.annual_quota) > 0 ? `${type.name} (${formatDays(balance.available)} free)` : type.name}
                </option>
              );
            })}
        </SelectField>

        <fieldset className="flex flex-col gap-3">
          <legend className="mb-1 text-sm text-fg-muted">
            Dates:{" "}
            <span className="text-fg" aria-live="polite">
              {form.start === null
                ? "pick the first day"
                : form.end === null
                  ? `${formatDayShort(form.start)}, pick the last day (or keep one day)`
                  : `${formatDayShort(form.start)} to ${formatDayShort(form.end)}`}
            </span>
          </legend>
          <RangePicker
            month={month}
            canGoBack={month > firstMonth}
            canGoForward={month < lastMonth}
            onMonthChange={(step) => setMonth(addMonths(month, step))}
            form={form}
            holidays={holidays}
            today={today}
            onPick={(date) => dispatch({ type: "pickDate", date })}
          />
        </fieldset>

        {form.start !== null &&
          (singleDay ? (
            <SegmentedChoice
              legend="How much of the day"
              choices={DAY_PARTS}
              value={form.dayPart}
              onChange={(dayPart: DayPart) => dispatch({ type: "setDayPart", dayPart })}
            />
          ) : (
            <div className="grid gap-4 sm:grid-cols-2">
              <SegmentedChoice
                legend={`First day, ${formatDayShort(form.start)}`}
                choices={[
                  { value: "full", label: "Full day" },
                  { value: "afternoon", label: "From lunch" },
                ]}
                value={form.startAfternoon ? "afternoon" : "full"}
                onChange={(value) => dispatch({ type: "setStartAfternoon", value: value === "afternoon" })}
              />
              <SegmentedChoice
                legend={`Last day, ${formatDayShort(form.end ?? form.start)}`}
                choices={[
                  { value: "full", label: "Full day" },
                  { value: "morning", label: "Until lunch" },
                ]}
                value={form.endMorning ? "morning" : "full"}
                onChange={(value) => dispatch({ type: "setEndMorning", value: value === "morning" })}
              />
            </div>
          ))}

        <PreviewPanel
          preview={preview.data}
          updating={preview.isFetching || rangeKey !== settledKey}
          error={preview.error}
          empty={range === null}
          holidayNames={holidayNames}
        />

        <TextAreaField
          ref={reasonField}
          label="Reason"
          hint="Your approver sees this. Your colleagues never do."
          value={form.reason}
          onChange={(event) => dispatch({ type: "setReason", reason: event.target.value })}
          error={submitted && reasonError ? reasonError : undefined}
          maxLength={500}
          required
        />
      </div>
    </Drawer>
  );
}
