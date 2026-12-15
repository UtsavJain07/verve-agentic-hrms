import { useCallback, useSyncExternalStore } from "react";

import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import type { StreamState } from "@/lib/notifications/resumable-event-source";

import { emptyTurn, isFinished, reduceTurn, type TurnState } from "./reducer";
import { openRunStream, type RunStream } from "./run-stream";

/*
 * One live view per run, shared by everything on the page that shows it: the
 * drawer, the Vera page and the launcher's dot read the same turn from one
 * stream. The stream opens when the first reader arrives and closes when the
 * last one leaves (or after the run's last event); what was read stays, so a
 * reader that comes back sees the turn at once and the stream resumes after
 * the last event it had.
 */

export interface RunView {
  turn: TurnState;
  /** How the connection is doing: "waiting" means it is about to try again. */
  stream: StreamState;
  /** True when the API says the run is not there (or not this person's). */
  missing: boolean;
}

interface Session {
  view: RunView;
  readers: Set<() => void>;
  source: RunStream | null;
}

const sessions = new Map<string, Session>();

/** Things that open streams, swapped in tests. */
export const runStreamDeps = { openRunStream, onUnauthorized: redirectToSignIn };

const IDLE_VIEW: RunView = { turn: emptyTurn(), stream: "closed", missing: false };

function sessionOf(runId: string): Session {
  let session = sessions.get(runId);
  if (!session) {
    session = { view: { turn: emptyTurn(), stream: "connecting", missing: false }, readers: new Set(), source: null };
    sessions.set(runId, session);
  }
  return session;
}

function update(session: Session, change: Partial<RunView>) {
  session.view = { ...session.view, ...change };
  session.readers.forEach((reader) => reader());
}

/**
 * Opens the run's stream unless it is open already or there is nothing more
 * to read; `resumed` reads on past the end of an interrupted run.
 */
function connect(runId: string, session: Session, resumed = false) {
  if (session.source !== null || session.view.missing || (!resumed && isFinished(session.view.turn.status))) {
    return;
  }
  session.source = runStreamDeps.openRunStream({
    runId,
    after: session.view.turn.lastSeq,
    onEvent: (event) => update(session, { turn: reduceTurn(session.view.turn, event) }),
    onStateChange: (stream) => {
      if (stream === "closed") {
        session.source = null;
      }
      update(session, { stream });
    },
    onUnauthorized: () => runStreamDeps.onUnauthorized(),
    onMissing: () => update(session, { missing: true }),
  });
}

function disconnect(session: Session) {
  const source = session.source;
  session.source = null;
  source?.close();
}

/** Starts reading `runId` for `reader`; the returned function stops. */
export function watchRun(runId: string, reader: () => void): () => void {
  const session = sessionOf(runId);
  session.readers.add(reader);
  connect(runId, session);
  return () => {
    session.readers.delete(reader);
    if (session.readers.size === 0) {
      disconnect(session);
    }
  };
}

/**
 * Reads the run again after it resumed (an interrupted run the asker
 * resumed): its stream ended at `run.interrupted`, and new events follow now.
 */
export function reconnectRun(runId: string) {
  const session = sessions.get(runId);
  if (!session || session.readers.size === 0) {
    return;
  }
  disconnect(session);
  connect(runId, session, true);
}

/** The run's view now, without reading it. */
export function runView(runId: string): RunView {
  return sessions.get(runId)?.view ?? IDLE_VIEW;
}

/** Forgets every run: for tests. */
export function resetRunSessions() {
  sessions.forEach(disconnect);
  sessions.clear();
}

/** The live view of `runId` (an idle, empty one for null), kept up to date while the component is mounted. */
export function useRunView(runId: string | null): RunView {
  const subscribe = useCallback((reader: () => void) => (runId === null ? () => {} : watchRun(runId, reader)), [runId]);
  const read = useCallback(() => (runId === null ? IDLE_VIEW : sessionOf(runId).view), [runId]);
  return useSyncExternalStore(subscribe, read, () => IDLE_VIEW);
}
