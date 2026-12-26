"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import dynamic from "next/dynamic";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, LoaderCircle } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { DRAWING_STEP, QUESTION_MAX, exampleQuestions, waitingStep } from "@/lib/analytics/answers";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { problemStatus, unwrap } from "@/lib/api/request";

import { AskStepper } from "./ask-stepper";

/* The answer's code, with the charts', is a chunk of its own: asking starts loading it, so it is usually here before the answer. */
const loadAnswerPanel = () => import("./answer-panel");
const AnswerPanel = dynamic(loadAnswerPanel, { ssr: false, loading: () => <AskStepper step={DRAWING_STEP} /> });

/** How often the stepper looks at the clock while it waits. */
const TICK_MS = 200;

/** Milliseconds since `since`, read every few hundred while it is set; 0 when it is not. */
function useElapsed(since: number | null): number {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (since === null) {
      return;
    }
    const timer = window.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => window.clearInterval(timer);
  }, [since]);
  return since === null ? 0 : Math.max(0, now - since);
}

interface AskBarProps {
  /** A question to start from, as when Vera's chart card opens Analytics; asked only when sent. */
  initialQuestion: string;
  /** Put the cursor in the box straight away (Analytics opened with `?ask=1`). */
  focusOnMount: boolean;
}

/**
 * Ask your data: a question in plain words, sent to the API, which writes
 * SQL over the read-only analytics views, checks it and runs it as the
 * asker. While it works a stepper shows the stages; then the answer panel
 * draws the result. A refusal comes back as the problem's headline with the
 * reason in plain words.
 */
export function AskBar({ initialQuestion, focusOnMount }: AskBarProps) {
  const queryClient = useQueryClient();
  const [question, setQuestion] = useState(initialQuestion.slice(0, QUESTION_MAX));
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const box = useRef<HTMLInputElement | null>(null);
  const boxId = useId();
  const hintId = useId();
  const examplesId = useId();

  const catalogue = useQuery({
    queryKey: queryKeys.analytics.catalogue(),
    queryFn: () => unwrap(api.GET("/analytics/catalogue")),
    staleTime: Infinity,
  });
  const ask = useMutation({
    mutationFn: (text: string) => unwrap(api.POST("/analytics/questions", { body: { question: text } })),
    // The stepper's clock starts with the request.
    onMutate: () => setStartedAt(Date.now()),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.analytics.questions() }),
  });
  const elapsed = useElapsed(ask.isPending ? startedAt : null);
  const examples = catalogue.data ? exampleQuestions(catalogue.data) : [];
  const ready = !ask.isPending && question.trim().length > 0;

  useEffect(() => {
    if (focusOnMount) {
      box.current?.focus();
    }
  }, [focusOnMount]);

  function send(text: string) {
    const trimmed = text.trim();
    if (trimmed === "" || ask.isPending) {
      return;
    }
    void loadAnswerPanel();
    // A new question's steps start from the first, not from where the last one's clock stood.
    setStartedAt(null);
    ask.mutate(trimmed);
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    send(question);
  }

  function askExample(example: string) {
    setQuestion(example);
    send(example);
  }

  let status = "";
  if (ask.isPending) {
    status = "Working on your question.";
  } else if (ask.isSuccess) {
    status = `Answer ready: ${ask.data.chart?.title ?? ask.data.question}.`;
  }
  // A refusal reads the same the second time, so only failures that may pass offer to try again.
  const retryable = ask.isError && (problemStatus(ask.error) ?? 500) !== 422;

  return (
    <section aria-labelledby="ask-heading" data-testid="ask-data" className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <h2 id="ask-heading" className="text-xl text-fg">
          Ask your data
        </h2>
        <p className="max-w-prose text-md text-fg-muted">
          Ask about headcount, attrition, leave, attendance, hiring or payroll totals. Verve writes the SQL, checks it and runs it as you, so the answer covers only the people you can see.
        </p>
      </div>
      <form onSubmit={handleSubmit} className="flex flex-col gap-2 rounded-card border border-grout bg-surface-1 p-4 shadow-glaze">
        <label htmlFor={boxId} className="text-sm text-fg-muted">
          Your question
        </label>
        <div className="flex items-center gap-2">
          <input
            ref={box}
            id={boxId}
            type="text"
            maxLength={QUESTION_MAX}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            aria-describedby={hintId}
            autoComplete="off"
            enterKeyHint="send"
            placeholder="Headcount by department"
            className="h-11 min-w-0 flex-1 rounded-tile border border-grout-strong bg-surface-1 px-3 text-md text-fg placeholder:text-fg-muted"
          />
          <Button type="submit" disabled={!ready} data-testid="ask-data-send">
            {ask.isPending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <ArrowUp aria-hidden />}
            Ask
          </Button>
        </div>
        <p id={hintId} className="text-xs text-fg-muted">
          Read-only: a question can count and compare, never change anything.
        </p>
      </form>
      {examples.length > 0 && (
        <div className="flex flex-col gap-2">
          <p id={examplesId} className="text-sm text-fg-muted">
            Or start with one of these
          </p>
          <ul aria-labelledby={examplesId} className="flex flex-wrap gap-2">
            {examples.map((example) => (
              <li key={example}>
                <button
                  type="button"
                  disabled={ask.isPending}
                  onClick={() => askExample(example)}
                  className="rounded-chip border border-grout-strong bg-surface-1 px-3 py-1.5 text-left text-sm text-fg transition-colors duration-hover hover:border-lapis/50 hover:bg-lapis/10 disabled:opacity-50"
                >
                  {example}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {ask.isPending && <AskStepper step={waitingStep(elapsed)} />}
      {ask.isError && <InlineProblem error={ask.error} onRetry={retryable ? () => send(ask.variables ?? question) : undefined} />}
      {ask.isSuccess && <AnswerPanel answer={ask.data} />}
      <p role="status" className="sr-only">
        {status}
      </p>
    </section>
  );
}
