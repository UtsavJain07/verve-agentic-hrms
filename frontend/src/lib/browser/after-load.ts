/*
 * Heavy page parts (the people table, the org chart, the audit viewer) are
 * loaded only after the page itself has finished loading: the browser shows
 * the page, its skeletons and its navigation first, and the first download
 * stays small. This promise is what they wait for.
 */

let loaded: Promise<void> | null = null;

/** Resolves once the window's load event has fired (at once if it already has). Never on the server. */
export function afterPageLoad(): Promise<void> {
  if (typeof window === "undefined") {
    return new Promise<void>(() => {});
  }
  loaded ??= new Promise<void>((resolve) => {
    if (document.readyState === "complete") {
      resolve();
    } else {
      window.addEventListener("load", () => resolve(), { once: true });
    }
  });
  return loaded;
}

/** Like afterPageLoad, then also waits for a quiet moment, for work nobody is waiting on. */
export function afterPageIdle(): Promise<void> {
  return afterPageLoad().then(
    () =>
      new Promise<void>((resolve) => {
        if (typeof window.requestIdleCallback === "function") {
          window.requestIdleCallback(() => resolve(), { timeout: 1500 });
        } else {
          setTimeout(resolve, 200);
        }
      }),
  );
}
