"use client";

import { useParams } from "next/navigation";

import { QueryProvider } from "@/components/providers/query-provider";

import { RunInspector } from "./run-inspector";

/** The run named in the address, with its query cache. The API decides who may see it (its user and admins). */
export default function InspectorView() {
  const { id } = useParams<{ id: string }>();
  return (
    <QueryProvider>
      <RunInspector id={id} />
    </QueryProvider>
  );
}
