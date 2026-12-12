import { cleanup, configure } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";

import { matchMedia, resetMediaQueries } from "./support/media";

/*
 * How long `findBy…` and `waitFor` keep trying. Drawers and dialogs load their
 * code when first opened, and on a busy machine (CI, or every test file at once)
 * that can take longer than the default second. A real failure still fails,
 * only later.
 */
configure({ asyncUtilTimeout: 5000 });

/*
 * Browser features jsdom lacks, replaced with small fakes. Only the jsdom
 * environment needs them; tests running in plain Node skip this block.
 */
if (typeof window !== "undefined") {
  window.matchMedia = matchMedia;

  class FakeIntersectionObserver {
    private readonly callback: IntersectionObserverCallback;
    constructor(callback: IntersectionObserverCallback) {
      this.callback = callback;
    }
    observe(target: Element) {
      // Report every observed element as on screen right away.
      this.callback([{ isIntersecting: true, target } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
    }
    unobserve() {}
    disconnect() {}
    takeRecords() {
      return [];
    }
  }

  class FakeResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  window.IntersectionObserver = FakeIntersectionObserver as unknown as typeof IntersectionObserver;
  window.ResizeObserver = FakeResizeObserver;

  // A 2D context that accepts every drawing call and draws nothing.
  const gradient = { addColorStop: () => {} };
  const context = new Proxy(
    { createRadialGradient: () => gradient },
    { get: (target, property) => (property in target ? target[property as keyof typeof target] : () => {}) },
  );
  HTMLCanvasElement.prototype.getContext = (() => context) as unknown as HTMLCanvasElement["getContext"];

  beforeEach(() => {
    resetMediaQueries();
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  afterEach(() => {
    cleanup();
  });
}
