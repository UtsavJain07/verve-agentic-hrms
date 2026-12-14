"use client";

import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { ArrowUp, Square } from "lucide-react";

import { Button } from "@/components/ui/button";
import { QUESTION_MAX, QUESTION_MIN } from "@/lib/knowledge/ask";
import { cn } from "@/lib/utils";

/** Below this many characters left, the box says how many remain. */
const COUNTDOWN_FROM = 100;

interface AskComposerProps {
  /** Asks about one policy rather than all of them: the label says so. */
  aboutOnePolicy: boolean;
  streaming: boolean;
  onAsk: (question: string) => void;
  onStop: () => void;
  /** Questions to start from, while nothing has been asked yet. */
  suggestions: readonly string[] | null;
  compact: boolean;
}

/**
 * The question box. Enter sends and Shift+Enter starts a new line; while an
 * answer arrives the Ask button becomes Stop (the same button, so focus
 * stays on it), and the next question can be typed meanwhile.
 */
export function AskComposer({ aboutOnePolicy, streaming, onAsk, onStop, suggestions, compact }: AskComposerProps) {
  const [question, setQuestion] = useState("");
  const box = useRef<HTMLTextAreaElement | null>(null);
  const boxId = useId();
  const hintId = useId();
  const suggestionsId = useId();
  const ready = !streaming && question.trim().length >= QUESTION_MIN;
  const left = QUESTION_MAX - question.length;

  function send() {
    if (!ready) {
      return;
    }
    onAsk(question.trim());
    setQuestion("");
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    send();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter while an input method is composing a character belongs to the input method.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      send();
    }
  }

  function askSuggestion(suggestion: string) {
    onAsk(suggestion);
    // The suggestions go once a question is asked: focus goes back to the box.
    box.current?.focus();
  }

  return (
    <div className="flex flex-col gap-4">
      <form data-testid="ask-composer" onSubmit={handleSubmit} className={cn("flex flex-col gap-2 rounded-card border border-grout bg-surface-1 shadow-glaze", compact ? "p-3" : "p-4")}>
        <label htmlFor={boxId} className="text-sm text-fg-muted">
          {aboutOnePolicy ? "Ask about this policy" : "Ask a question about the policies"}
        </label>
        <div className="flex items-end gap-2">
          <textarea
            ref={box}
            id={boxId}
            rows={2}
            maxLength={QUESTION_MAX}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={handleKeyDown}
            aria-describedby={hintId}
            placeholder="Leave, holidays, travel, pay…"
            className="min-h-12 flex-1 resize-none rounded-tile border border-grout-strong bg-surface-1 px-3 py-2.5 text-md text-fg placeholder:text-fg-muted"
          />
          <Button
            type={streaming ? "button" : "submit"}
            variant={streaming ? "secondary" : "primary"}
            onClick={streaming ? onStop : undefined}
            disabled={!streaming && !ready}
            data-testid={streaming ? "ask-stop" : "ask-send"}
          >
            {streaming ? <Square aria-hidden className="fill-current" /> : <ArrowUp aria-hidden />}
            {streaming ? "Stop" : "Ask"}
          </Button>
        </div>
        <p id={hintId} className="text-xs text-fg-muted">
          Enter sends, Shift+Enter starts a new line.
          {left <= COUNTDOWN_FROM && ` ${left === 1 ? "1 character" : `${left} characters`} left.`}
        </p>
      </form>
      {suggestions && suggestions.length > 0 && (
        <div className="flex flex-col gap-2">
          <p id={suggestionsId} className="text-sm text-fg-muted">
            Or start with one of these
          </p>
          <ul aria-labelledby={suggestionsId} className="flex flex-wrap gap-2">
            {suggestions.map((suggestion) => (
              <li key={suggestion}>
                <button
                  type="button"
                  disabled={streaming}
                  onClick={() => askSuggestion(suggestion)}
                  className="rounded-chip border border-grout-strong bg-surface-1 px-3 py-1.5 text-left text-sm text-fg transition-colors duration-hover hover:border-lapis/50 hover:bg-lapis/10 disabled:opacity-50"
                >
                  {suggestion}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
