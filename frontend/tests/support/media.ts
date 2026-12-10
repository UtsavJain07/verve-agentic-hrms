/*
 * jsdom has no matchMedia. This stand-in answers media queries from a table
 * that tests can change, and tells listeners when an answer flips.
 */

type Listener = (event: { matches: boolean; media: string }) => void;

const matching = new Set<string>();
const listeners = new Map<string, Set<Listener>>();

export function setMediaQuery(query: string, matches: boolean): void {
  const changed = matching.has(query) !== matches;
  if (matches) {
    matching.add(query);
  } else {
    matching.delete(query);
  }
  if (changed) {
    listeners.get(query)?.forEach((listener) => listener({ matches, media: query }));
  }
}

export function resetMediaQueries(): void {
  matching.clear();
  listeners.clear();
}

export function matchMedia(query: string): MediaQueryList {
  const queryListeners = listeners.get(query) ?? new Set<Listener>();
  listeners.set(query, queryListeners);
  const list = {
    get matches() {
      return matching.has(query);
    },
    media: query,
    onchange: null,
    addEventListener: (_type: string, listener: Listener) => queryListeners.add(listener),
    removeEventListener: (_type: string, listener: Listener) => queryListeners.delete(listener),
    addListener: (listener: Listener) => queryListeners.add(listener),
    removeListener: (listener: Listener) => queryListeners.delete(listener),
    dispatchEvent: () => true,
  };
  // Only the members above are used by the app; the cast fills in the type's legacy surface.
  return list as unknown as MediaQueryList;
}
