"use client";

import { useId } from "react";
import type { UseFormRegisterReturn } from "react-hook-form";
import { useQuery } from "@tanstack/react-query";

import { SelectField } from "@/components/ui/select-field";
import { TextField } from "@/components/ui/text-field";
import { gradesOptions } from "@/lib/performance/grade-query";
import { GRADE_SUGGESTIONS, gradeChoices, type GradeOption } from "@/lib/performance/grades";

interface GradeFieldProps {
  /** The ladder from GET /grades; null while it loads. */
  grades: readonly GradeOption[] | null;
  /** The ladder could not be read: the text box is offered, and the API still checks the grade. */
  failed?: boolean;
  /** The grade the record has now, kept on offer even when it is not on the ladder. */
  current?: string;
  error?: string;
  /** react-hook-form's register("grade"). */
  registration: UseFormRegisterReturn;
  className?: string;
}

/**
 * A person's grade: a list of the ladder's grades while it has any (the API
 * then accepts nothing else), or a text box with the usual grades suggested
 * when it is empty.
 */
export function GradeField({ grades, failed = false, current = "", error, registration, className }: GradeFieldProps) {
  const id = useId();
  if (failed || (grades !== null && grades.length === 0)) {
    return (
      <>
        <TextField label="Grade" autoComplete="off" list={`${id}-grades`} placeholder="L3" error={error} className={className} {...registration} />
        <datalist id={`${id}-grades`}>
          {GRADE_SUGGESTIONS.map((grade) => (
            <option key={grade} value={grade} />
          ))}
        </datalist>
      </>
    );
  }
  // While the ladder loads, the current grade stays selectable as it is.
  const choices = grades === null ? (current.trim() === "" ? [] : [{ value: current.trim(), label: current.trim() }]) : gradeChoices(grades, current);
  return (
    <SelectField label="Grade" error={error} className={className} data-testid="grade-select" {...registration}>
      <option value="">{grades === null ? "Loading grades…" : "Choose a grade"}</option>
      {choices.map((choice) => (
        <option key={choice.value} value={choice.value}>
          {choice.label}
        </option>
      ))}
    </SelectField>
  );
}

/**
 * The grade field with the ladder read from the API (GET /grades), for the
 * hire and edit forms. Until the ladder arrives the list says it is loading;
 * if it cannot be read, the text box is offered instead.
 */
export function LadderGradeField(props: Omit<GradeFieldProps, "grades" | "failed">) {
  const grades = useQuery(gradesOptions());
  return <GradeField {...props} grades={grades.data ?? null} failed={grades.isError} />;
}
