"use client";

import dynamic from "next/dynamic";

/*
 * The two buttons the server-rendered parts of Analytics hand to the
 * browser, each in a chunk of its own: Copy beside a statement and Unpin on
 * an opened pin. A page loads them only when it shows one, so neither is
 * part of the page's first load. The import has to happen here, in browser
 * code: only there does it split the code off.
 */
export const LazyCopyButton = dynamic(() => import("./copy-sql-button").then((chunk) => chunk.CopyButton), {
  loading: () => <div aria-hidden className="h-8" />,
});

export const LazyUnpinButton = dynamic(() => import("./unpin-button").then((chunk) => chunk.UnpinButton));
