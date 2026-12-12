"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { LoaderCircle, TrendingUp } from "lucide-react";

import { Button } from "@/components/ui/button";
import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { formatMeasure, formatPercent, parseMeasure } from "@/lib/performance/progress";
import type { KeyResultView } from "@/lib/performance/types";
import { describeFailure } from "@/lib/problem-messages";

import { OkrBar } from "./okr-bar";

interface KeyResultRowProps {
  keyResult: KeyResultView;
  /** Offers "Check in" when given; settles once the API has the new value (rejects when it refused it). */
  onCheckIn?: (keyResult: KeyResultView, current: number) => Promise<unknown>;
  /** The row's place in its list, so the bars grow one after another. */
  stagger?: number;
}

/**
 * One key result: where it stands against its target, as words and a bar,
 * and (for the people who may) a check-in that records today's value. The
 * bar moves as soon as the value is sent; the page puts it back if the API
 * refuses it.
 */
export function KeyResultRow({ keyResult, onCheckIn, stagger = 0 }: KeyResultRowProps) {
  const id = useId();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | undefined>(undefined);
  const [pending, setPending] = useState(false);
  const checkInButton = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const wasEditing = useRef(false);
  const { title, start, target, current, unit, progress } = keyResult;

  useEffect(() => {
    // Focus follows the editor: into the box when it opens, back to "Check in" when it closes.
    if (editing) {
      input.current?.focus();
    } else if (wasEditing.current) {
      checkInButton.current?.focus();
    }
    wasEditing.current = editing;
  }, [editing]);

  function open() {
    setValue(String(current));
    setError(undefined);
    setEditing(true);
  }

  function close() {
    setEditing(false);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!onCheckIn || pending) {
      return;
    }
    const next = parseMeasure(value);
    if (next === null) {
      setError("Enter a number with at most two decimals, such as 12.5.");
      return;
    }
    if (next === current) {
      close();
      return;
    }
    setError(undefined);
    setPending(true);
    try {
      await onCheckIn(keyResult, next);
      close();
    } catch (failure) {
      const { title: headline, detail } = describeFailure(failure);
      setError(`${headline}. ${detail}`);
    } finally {
      setPending(false);
    }
  }

  return (
    <li className="flex flex-col gap-2" data-testid="key-result" data-key-result-id={keyResult.id}>
      <div className="flex items-baseline justify-between gap-3">
        <p className="min-w-0 text-md text-fg">{title}</p>
        <p className="shrink-0 text-md font-medium text-fg tabular-nums">
          <span className="sr-only">Progress </span>
          {formatPercent(progress)}
        </p>
      </div>
      <OkrBar value={progress} size="sm" stagger={stagger} />
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-sm text-fg-muted">
        <p className="tabular-nums">
          <span className="text-fg">{formatMeasure(current, unit)}</span> of {formatMeasure(target, unit)}
          {start !== 0 && <> · started at {formatMeasure(start, unit)}</>}
        </p>
        {onCheckIn && !editing && (
          <Button ref={checkInButton} type="button" variant="ghost" size="sm" className="-mr-2" aria-label={`Check in on ${title}`} onClick={open}>
            <TrendingUp aria-hidden />
            Check in
          </Button>
        )}
      </div>
      {editing && (
        <form noValidate onSubmit={(event) => void handleSubmit(event)} className="flex flex-col gap-2 rounded-tile border border-grout bg-surface-2 p-3">
          <label htmlFor={`${id}-value`} className="text-sm text-fg-muted">
            Where “{title}” stands now
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <input
              id={`${id}-value`}
              ref={input}
              inputMode="decimal"
              autoComplete="off"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  event.stopPropagation();
                  close();
                }
              }}
              aria-invalid={error ? true : undefined}
              aria-describedby={describedBy(`${id}-value`, true, error)}
              className="h-9 w-32 rounded-tile border border-grout-strong bg-surface-1 px-3 text-md text-fg tabular-nums aria-invalid:border-vermilion"
            />
            {unit && <span className="text-sm text-fg-muted">{unit}</span>}
            <span className="ml-auto flex gap-2">
              <Button type="button" variant="secondary" size="sm" onClick={close}>
                Cancel
              </Button>
              <Button type="submit" size="sm" disabled={pending}>
                {pending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
                {pending ? "Saving…" : "Save"}
              </Button>
            </span>
          </div>
          <FieldMessages
            id={`${id}-value`}
            hint={`From ${formatMeasure(start, unit)} toward ${formatMeasure(target, unit)}.`}
            error={error}
          />
        </form>
      )}
    </li>
  );
}
