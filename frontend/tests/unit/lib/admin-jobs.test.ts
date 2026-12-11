import { describe, expect, it } from "vitest";

import { JOB_FILTERS, JOB_FILTER_LABELS, JOB_STATUS_LABELS, jobFilterOf, taskName } from "@/lib/admin/jobs";

describe("jobFilterOf", () => {
  it("reads each filter the page offers from the query string", () => {
    for (const filter of JOB_FILTERS) {
      expect(jobFilterOf(filter)).toBe(filter);
    }
  });

  it("shows failed jobs when the query names no filter, an unknown one or several", () => {
    expect(jobFilterOf(undefined)).toBe("failed");
    expect(jobFilterOf("")).toBe("failed");
    expect(jobFilterOf("cancelled")).toBe("failed");
    expect(jobFilterOf(["todo", "doing"])).toBe("failed");
  });

  it("starts with failed jobs, the ones an admin acts on", () => {
    expect(JOB_FILTERS[0]).toBe("failed");
  });
});

describe("taskName", () => {
  it("keeps the last part of a dotted task name", () => {
    expect(taskName("verve.jobs.deliver_email")).toBe("deliver_email");
  });

  it("leaves a name without dots as it is", () => {
    expect(taskName("prune")).toBe("prune");
  });
});

describe("labels", () => {
  it("names every filter and job status in plain words", () => {
    for (const filter of JOB_FILTERS) {
      expect(JOB_FILTER_LABELS[filter]).toMatch(/^[A-Z][a-z]+$/);
    }
    expect(JOB_STATUS_LABELS.failed).toBe("Failed");
    expect(JOB_STATUS_LABELS.todo).toBe(JOB_FILTER_LABELS.todo);
  });
});
