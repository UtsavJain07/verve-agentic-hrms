"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { DirectorySkeleton } from "./directory-skeleton";

/*
 * The directory is interactive from top to bottom (filters in the URL,
 * infinite scrolling, a virtualized table), so it runs in the browser. Its
 * code loads once the page has loaded, behind a skeleton of the same shape.
 */
const PeopleView = dynamic(() => afterPageLoad().then(() => import("./people-view")), {
  ssr: false,
  loading: () => <DirectorySkeleton />,
});

export function PeopleDirectory() {
  return <PeopleView />;
}
