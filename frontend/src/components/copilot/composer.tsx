"use client";

import { useId, useState, type FormEvent, type KeyboardEvent } from "react";
import { ArrowUp, LoaderCircle, Square } from "lucide-react";

import { Button } from "@/components/ui/button";
import { MESSAGE_MAX } from "@/lib/copilot/actions";
import { COMPOSER_ATTRIBUTE } from "@/lib/copilot/shortcut";
import { cn } from "@/lib/utils";

/** Below this many characters left, the box says how many remain. */
const COUNTDOWN_FROM = 100;

interface ComposerProps {
  /** Where it sits: ⌘J finds the page's box by this. */
  variant: "drawer" | "page";
  /** The conversation's last run is still open: nothing can be sent until it ends, and it can be stopped. */
  busy: boolean;
  /** The open run waits for a decision: stopping it cancels the proposal. */
  waiting: boolean;
  /** A message is on its way. */
  sending: boolean;
  stopping: boolean;
  /** Sends the message; when it fails, the text comes back into the box. */
  onSend: (message: string) => Promise<unknown>;
  onStop: () => void;
  /** Takes focus when it appears (the drawer's box, as the drawer opens). */
  autoFocus?: boolean;
}

/**
 * The message box. Enter sends and Shift+Enter starts a new line; while
 * Vera works on the last message the Send button becomes Stop (the same
 * place, so focus stays on it), and the next message can be typed
 * meanwhile. 1 to 1,000 characters.
 */
export function Composer({ variant, busy, waiting, sending, stopping, onSend, onStop, autoFocus = false }: ComposerProps) {
  const [message, setMessage] = useState("");
  const boxId = useId();
  const hintId = useId();
  const ready = !busy && !sending && message.trim().length > 0;
  const left = MESSAGE_MAX - message.length;

  function send() {
    if (!ready) {
      return;
    }
    const text = message.trim();
    setMessage("");
    onSend(text).catch(() => setMessage((current) => (current === "" ? text : current)));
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

  const stop = busy && !sending;
  return (
    <form data-testid={`vera-composer-${variant}`} onSubmit={handleSubmit} className="flex flex-col gap-2">
      <label htmlFor={boxId} className="sr-only">
        Message Vera
      </label>
      <div className={cn("flex items-end gap-2 rounded-card border border-grout-strong bg-surface-1 p-2 shadow-glaze", "focus-within:border-lapis/60")}>
        <textarea
          id={boxId}
          {...{ [COMPOSER_ATTRIBUTE]: variant }}
          rows={2}
          maxLength={MESSAGE_MAX}
          value={message}
          // The drawer exists to be typed into: focus goes straight to its box.
          autoFocus={autoFocus}
          onChange={(event) => setMessage(event.target.value)}
          onKeyDown={handleKeyDown}
          aria-describedby={hintId}
          placeholder="Ask about leave, your team, pay or policies…"
          className="max-h-48 min-h-12 flex-1 resize-none bg-transparent px-2 py-1.5 text-md text-fg outline-none placeholder:text-fg-muted"
        />
        {stop ? (
          <Button type="button" variant="secondary" size="sm" onClick={onStop} disabled={stopping} data-testid="vera-stop">
            {stopping ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Square aria-hidden className="fill-current" />}
            Stop
          </Button>
        ) : (
          <Button type="submit" size="sm" disabled={!ready} data-testid="vera-send">
            {sending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <ArrowUp aria-hidden />}
            Send
          </Button>
        )}
      </div>
      <p id={hintId} className="px-1 text-xs text-fg-muted">
        {stop && waiting ? "Vera waits for your decision above. Stop cancels the proposal." : stop ? "Vera is answering. Stop ends the answer here." : "Enter sends, Shift+Enter starts a new line."}
        {left <= COUNTDOWN_FROM && ` ${left === 1 ? "1 character" : `${left} characters`} left.`}
      </p>
    </form>
  );
}
