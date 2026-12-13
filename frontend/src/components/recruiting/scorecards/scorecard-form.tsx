"use client";

import { useState, type FormEvent } from "react";
import { Send } from "lucide-react";

import { FailureAlert } from "@/components/performance/failure-alert";
import { focusField } from "@/components/recruiting/interviews/focus-field";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { TextAreaField } from "@/components/ui/text-area-field";
import { describeFailure, type ProblemMessage } from "@/lib/problem-messages";
import {
  COMPETENCIES,
  NOTES_MAX,
  emptyScorecard,
  firstScorecardProblem,
  scorecardBody,
  scorecardProblems,
  type Competency,
  type Score,
  type ScorecardBody,
  type ScorecardDraft,
} from "@/lib/recruiting/scorecards";

import { RecommendationChoice } from "./recommendation-choice";
import { ScoreScale } from "./score-scale";

interface ScorecardFormProps {
  /** Whose interview it was, for the confirmation. */
  candidateName: string;
  /** Sends the scorecard; settles once the API has it, and rejects with its problem when it refused it. */
  onSubmit: (body: ScorecardBody) => Promise<unknown>;
}

/**
 * A panelist's scorecard: the five competencies rated 1 to 4, a
 * recommendation and notes. Nothing is saved until it is submitted, and a
 * confirmation says first that a submitted scorecard is final.
 */
export function ScorecardForm({ candidateName, onSubmit }: ScorecardFormProps) {
  const [draft, setDraft] = useState<ScorecardDraft>(emptyScorecard);
  const [checked, setChecked] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<ProblemMessage | null>(null);

  const problems = scorecardProblems(draft);
  const shown = checked ? problems : {};
  const length = draft.notes.trim().length;

  function rate(competency: Competency, score: Score) {
    setDraft((current) => ({ ...current, ratings: { ...current.ratings, [competency]: score } }));
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    const first = firstScorecardProblem(problems);
    if (first !== null) {
      // A group takes focus on its first choice; the notes box takes it itself.
      focusField(event.currentTarget, first);
      return;
    }
    setFailure(null);
    setConfirming(true);
  }

  async function send() {
    const body = scorecardBody(draft);
    if (body === null) {
      return;
    }
    setPending(true);
    try {
      await onSubmit(body);
      setConfirming(false);
    } catch (error) {
      setFailure(describeFailure(error));
      setConfirming(false);
    } finally {
      setPending(false);
    }
  }

  return (
    <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-7" data-testid="scorecard-form">
      <div className="flex flex-col gap-5">
        {COMPETENCIES.map(({ key, label, description }) => (
          <ScoreScale
            key={key}
            field={key}
            label={label}
            description={description}
            value={draft.ratings[key]}
            onChange={(score) => rate(key, score)}
            error={shown[key]}
          />
        ))}
      </div>
      <RecommendationChoice
        field="recommendation"
        value={draft.recommendation}
        onChange={(recommendation) => setDraft((current) => ({ ...current, recommendation }))}
        error={shown.recommendation}
      />
      <TextAreaField
        data-field="notes"
        label="Notes"
        rows={6}
        maxLength={NOTES_MAX}
        value={draft.notes}
        onChange={(event) => setDraft((current) => ({ ...current, notes: event.target.value }))}
        hint={`What you saw that supports your ratings. ${length.toLocaleString("en-IN")} of ${NOTES_MAX.toLocaleString("en-IN")} characters.`}
        error={shown.notes}
      />
      {failure && <FailureAlert title={failure.title} detail={failure.detail} />}
      <div className="flex flex-wrap items-center justify-end gap-3">
        <p className="mr-auto text-sm text-fg-muted">Nothing is saved until you submit, and a submitted scorecard is final.</p>
        <Button type="submit">
          <Send aria-hidden />
          Submit scorecard
        </Button>
      </div>
      {confirming && (
        <ConfirmDialog
          title={`Submit your scorecard for ${candidateName}?`}
          description="A submitted scorecard is final: you cannot change it afterwards. Once yours is in, you see the rest of the panel's scorecards."
          confirmLabel="Submit scorecard"
          pendingLabel="Submitting…"
          cancelLabel="Keep editing"
          pending={pending}
          onConfirm={() => void send()}
          onCancel={() => setConfirming(false)}
        />
      )}
    </form>
  );
}
