"use client";

import { CopyButton } from "./copy-button";

export interface CopyValueProps {
  value: string;
  /** What is copied, for screen readers: "the MCP URL". */
  what: string;
  testId?: string;
}

/** A Copy button for a value the server rendered, such as the MCP URL. */
export default function CopyValue({ value, what, testId }: CopyValueProps) {
  return <CopyButton text={() => value} what={what} testId={testId} />;
}
