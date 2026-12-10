"use client";

import { createContext, use, type ReactNode } from "react";

import type { Viewer } from "@/lib/session/viewer";

/*
 * Who is signed in, for client components. The app layout reads the session
 * cookie on the server and passes the result down as a promise, without
 * waiting for it, so everything that does not depend on the viewer renders
 * at once. Components that do call useViewer() inside a <Suspense> boundary;
 * by the time the page is interactive the promise has long settled.
 */

const ViewerContext = createContext<Promise<Viewer | null> | null>(null);

export function ViewerProvider({ viewer, children }: { viewer: Promise<Viewer | null>; children: ReactNode }) {
  return <ViewerContext value={viewer}>{children}</ViewerContext>;
}

/**
 * The signed-in viewer. Suspends until known. Inside /app it is always
 * present (the request proxy sends visitors without a session to sign in);
 * a null here means the session vanished mid-render, which is treated as an
 * error so the page shows its error view rather than half an interface.
 */
export function useViewer(): Viewer {
  const promise = use(ViewerContext);
  if (promise === null) {
    throw new Error("useViewer must be used inside <ViewerProvider>.");
  }
  const viewer = use(promise);
  if (viewer === null) {
    throw new Error("There is no signed-in viewer.");
  }
  return viewer;
}
