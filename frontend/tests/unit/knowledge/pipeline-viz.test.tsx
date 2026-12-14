import { act, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PipelineViz } from "@/components/knowledge/pipeline/pipeline-viz";
import { useStageQueue } from "@/components/knowledge/pipeline/use-stage-queue";
import { REDUCED_MOTION_QUERY } from "@/components/motion/reduced-motion";
import type { IngestSnapshot } from "@/lib/knowledge/pipeline";
import { MIN_DWELL_MS } from "@/lib/knowledge/stage-queue";

import { snapshot } from "../../support/knowledge";
import { setMediaQuery } from "../../support/media";

/** The pipeline as the upload drawer shows it: fed the latest update, playing the stages in turn. */
function Reading({ latest }: { latest: IngestSnapshot | null }) {
  const step = useStageQueue(latest);
  return step === null ? <p>Uploading…</p> : <PipelineViz step={step} label="Reading Desk booking policy" />;
}

function stageStates(): Record<string, string | null> {
  const list = screen.getByRole("list", { name: "Reading Desk booking policy" });
  return Object.fromEntries(within(list).getAllByRole("listitem").map((item) => [item.dataset.stage, item.dataset.state ?? null]));
}

describe("PipelineViz", () => {
  it("shows four stages with their counts, times and states", () => {
    render(<PipelineViz step={{ snapshot: snapshot("indexed"), failedAt: null }} label="Reading Desk booking policy" />);
    expect(stageStates()).toEqual({ parse: "done", chunk: "done", embed: "done", index: "done" });
    expect(screen.getByText("3 pages · 41 blocks")).toBeTruthy();
    expect(screen.getByText("14 passages · 362 tokens on average")).toBeTruthy();
    expect(screen.getByText("14 of 14 embedded")).toBeTruthy();
    expect(screen.getByText("Ready")).toBeTruthy();
    expect(screen.getByText("· 2.4 s")).toBeTruthy();
    expect(screen.queryByTestId("keyword-only")).toBeNull();
  });

  it("says a version is ready for keyword search only while vectors are missing", () => {
    render(<PipelineViz step={{ snapshot: snapshot("indexed", { embeddedCount: 9 }), failedAt: null }} label="Reading Desk booking policy" />);
    expect(stageStates().embed).toBe("partial");
    expect(screen.getByTestId("keyword-only").textContent).toContain("Keyword search only until the embeddings finish.");
  });

  it("shows a failure's reason on the stage it stopped at", () => {
    render(<PipelineViz step={{ snapshot: snapshot("failed", { error: "The PDF is a scan with no text in it." }), failedAt: "parse" }} label="Reading Desk booking policy" />);
    expect(stageStates()).toEqual({ parse: "failed", chunk: "waiting", embed: "waiting", index: "waiting" });
    expect(screen.getByText("The PDF is a scan with no text in it.")).toBeTruthy();
    expect(screen.getByTestId("pipeline-announcement").textContent).toContain("Failed: The PDF is a scan with no text in it.");
  });

  it("flows small tiles from the running stage, and none with reduced motion", () => {
    const step = { snapshot: snapshot("chunking"), failedAt: null };
    const { container, rerender } = render(<PipelineViz step={step} label="Reading Desk booking policy" />);
    expect(container.querySelectorAll('[data-flowing="true"]')).toHaveLength(1);
    act(() => setMediaQuery(REDUCED_MOTION_QUERY, true));
    rerender(<PipelineViz step={step} label="Reading Desk booking policy" />);
    expect(container.querySelectorAll('[data-flowing="true"]')).toHaveLength(0);
    expect(screen.getByText("Cutting it into passages…")).toBeTruthy();
  });
});

describe("the stages in turn", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("plays every stage for its minimum time, announcing each one once", () => {
    const { rerender } = render(<Reading latest={null} />);
    expect(screen.getByText("Uploading…")).toBeTruthy();

    rerender(<Reading latest={snapshot("queued")} />);
    expect(screen.getByTestId("pipeline").getAttribute("data-status")).toBe("queued");

    // The whole file is read before the next poll: the page still plays each stage.
    rerender(<Reading latest={snapshot("indexed")} />);
    const heard: string[] = [];
    for (const status of ["parsing", "chunking", "embedding", "indexed"]) {
      act(() => {
        vi.advanceTimersByTime(MIN_DWELL_MS - 1);
      });
      expect(screen.getByTestId("pipeline").getAttribute("data-status")).not.toBe(status);
      act(() => {
        vi.advanceTimersByTime(1);
      });
      expect(screen.getByTestId("pipeline").getAttribute("data-status")).toBe(status);
      heard.push(screen.getByTestId("pipeline-announcement").textContent ?? "");
    }
    expect(heard).toEqual([
      "Parse: reading the file.",
      "Chunk: cutting the text into passages.",
      "Embed: turning the passages into vectors.",
      "Index: ready, 14 passages.",
    ]);
  });

  it("updates counts within a stage without announcing it again", () => {
    const { rerender } = render(<Reading latest={snapshot("embedding", { embeddedCount: 2 })} />);
    const announcement = screen.getByTestId("pipeline-announcement").textContent;
    rerender(<Reading latest={snapshot("embedding", { embeddedCount: 11 })} />);
    expect(screen.getByText("11 of 14 embedded")).toBeTruthy();
    expect(screen.getByTestId("pipeline-announcement").textContent).toBe(announcement);
  });

  it("ignores a late poll older than the live update", () => {
    const { rerender } = render(<Reading latest={snapshot("embedding")} />);
    rerender(<Reading latest={snapshot("parsing")} />);
    act(() => {
      vi.advanceTimersByTime(MIN_DWELL_MS * 3);
    });
    expect(screen.getByTestId("pipeline").getAttribute("data-status")).toBe("embedding");
  });
});
