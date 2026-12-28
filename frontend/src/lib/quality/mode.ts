import type { RunMode } from "@/lib/api/types";

/*
 * How a run reached the models, as a badge whose words say what that means
 * for its numbers. A run the fake answered, directly or through recordings
 * the fake made, checks the plumbing and says nothing about model quality,
 * however good its numbers look.
 */

export type ModeKind = "live" | "replay" | "fake_sourced";

export interface ModeLook {
  kind: ModeKind;
  /** The badge's label: "Live", "Replay" or "Fake-sourced". */
  label: string;
  /** What the label means, written beside it. */
  meaning: string;
  tone: "brand" | "ai" | "warning";
}

/** The notice a fake-sourced report opens with, as the evaluation reports write it. */
export const FAKE_NOTICE = "Fake provider: checks the pipeline, measures nothing about the models";

const LIVE: ModeLook = { kind: "live", label: "Live", meaning: "The models answered while the run went on", tone: "brand" };
const REPLAY: ModeLook = { kind: "replay", label: "Replay", meaning: "Replay of recordings of the models' own answers", tone: "ai" };
const FAKE_REPLAY: ModeLook = {
  kind: "fake_sourced",
  label: "Fake-sourced",
  meaning: "Replay of fake-sourced recordings: a plumbing check, not model quality",
  tone: "warning",
};
const FAKE_DIRECT: ModeLook = {
  kind: "fake_sourced",
  label: "Fake-sourced",
  meaning: "Answered by the stand-in models: a plumbing check, not model quality",
  tone: "warning",
};

/** The badge for a run's mode and whether the fake answered any of it. */
export function modeLook(mode: RunMode, fakeSourced: boolean): ModeLook {
  if (mode === "fake" || fakeSourced) {
    // A replay played the fake's recordings; any other mode had the fake answer there and then.
    return mode === "replay" ? FAKE_REPLAY : FAKE_DIRECT;
  }
  return mode === "replay" ? REPLAY : LIVE;
}
