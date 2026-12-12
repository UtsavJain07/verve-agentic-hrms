import { describe, expect, it } from "vitest";

import { queryKeys } from "@/lib/api/query-keys";
import { TOPICS, parsePayrollProgress, parseStreamNotification } from "@/lib/notifications/events";
import { formatRelativeTime } from "@/lib/notifications/format";
import { RESYNC_KEYS, invalidationsFor, payrollProgressInvalidation } from "@/lib/notifications/invalidation";
import { TOPIC_LABELS } from "@/lib/notifications/topics";
import { badgeText, useNotificationStore } from "@/lib/notifications/unread-store";

const EVENT = { id: "n1", kind: "leave.decided", title: "Your leave was approved", link: "/app/leave", created_at: "2026-12-10T04:30:00Z", unread: 2 };

describe("stream events", () => {
  it("are read into typed notifications", () => {
    expect(parseStreamNotification(JSON.stringify(EVENT))).toEqual(EVENT);
    expect(parseStreamNotification(JSON.stringify({ ...EVENT, link: null }))?.link).toBeNull();
  });

  it("are refused when they are not notifications this version knows", () => {
    expect(parseStreamNotification("not json")).toBeNull();
    expect(parseStreamNotification(JSON.stringify({ ...EVENT, kind: "payroll.finalized" }))).toBeNull();
    expect(parseStreamNotification(JSON.stringify({ ...EVENT, unread: "2" }))).toBeNull();
  });

  it("each have words for every kind", () => {
    for (const topic of TOPICS) {
      expect(TOPIC_LABELS[topic]).toMatch(/^[A-Z]/);
    }
  });

  it("read a payroll run's progress as its id only", () => {
    expect(parsePayrollProgress(JSON.stringify({ run_id: "r1" }))).toEqual({ run_id: "r1" });
    expect(parsePayrollProgress(JSON.stringify({ run: "r1" }))).toBeNull();
    expect(parsePayrollProgress("not json")).toBeNull();
  });
});

describe("what a notification makes stale", () => {
  it("always includes the notifications themselves", () => {
    for (const topic of TOPICS) {
      expect(invalidationsFor(topic)[0]).toEqual(queryKeys.notifications.all);
    }
  });

  it("refreshes leave, who is out and the inbox after leave news", () => {
    expect(invalidationsFor("leave.requested")).toEqual([queryKeys.notifications.all, queryKeys.leave.all, ["availability"], queryKeys.approvals.all]);
    expect(invalidationsFor("leave.decided")).toContainEqual(queryKeys.leave.all);
  });

  it("refreshes attendance after correction news, and only the inbox after a reminder", () => {
    expect(invalidationsFor("regularisation.decided")).toEqual([queryKeys.notifications.all, queryKeys.attendance.all, queryKeys.approvals.all]);
    expect(invalidationsFor("approval.reminder")).toEqual([queryKeys.notifications.all, queryKeys.approvals.all]);
  });

  it("refreshes the directory when someone leaves", () => {
    expect(invalidationsFor("employee.exited")).toEqual([queryKeys.notifications.all, queryKeys.people.all, queryKeys.org.all, queryKeys.approvals.all]);
  });

  it("refreshes payroll and the approvals inbox after payroll news", () => {
    for (const topic of ["payroll.computed", "payroll.review_requested", "payroll.decided"] as const) {
      expect(invalidationsFor(topic)).toEqual([queryKeys.notifications.all, queryKeys.payroll.all, queryKeys.approvals.all]);
    }
    expect(invalidationsFor("payslip.released")).toEqual([queryKeys.notifications.all, queryKeys.payslips.all]);
  });

  it("refreshes the inbox and the requests after bank account news", () => {
    for (const topic of ["bank_change.requested", "bank_change.decided"] as const) {
      expect(invalidationsFor(topic)).toEqual([queryKeys.notifications.all, queryKeys.approvals.all, queryKeys.bankChanges]);
    }
  });

  it("refreshes every review after review news, and the feed after an announcement", () => {
    for (const topic of ["review.self_submitted", "review.completed"] as const) {
      expect(invalidationsFor(topic)).toEqual([queryKeys.notifications.all, queryKeys.performance.allReviews]);
    }
    expect(invalidationsFor("announcement.published")).toEqual([queryKeys.notifications.all, queryKeys.announcements.all]);
  });

  it("covers every review list and review with one key", () => {
    const reviews = queryKeys.performance.allReviews;
    expect(queryKeys.performance.reviews("c1", "to_write").slice(0, reviews.length)).toEqual(reviews);
    expect(queryKeys.performance.review("v1").slice(0, reviews.length)).toEqual(reviews);
  });

  it("refreshes a payroll run, with its summary and lists, as it moves on", () => {
    const run = payrollProgressInvalidation("r1");
    expect(run).toEqual(queryKeys.payroll.run("r1"));
    for (const key of [queryKeys.payroll.summary("r1"), queryKeys.payroll.anomalies("r1", {}), queryKeys.payroll.runPayslips("r1", {})]) {
      expect(key.slice(0, run.length)).toEqual(run);
    }
    expect(queryKeys.payroll.run("r2")).not.toEqual(run);
  });

  it("refreshes everything that may have changed after a reconnection", () => {
    expect(RESYNC_KEYS).toEqual([
      queryKeys.notifications.all,
      queryKeys.approvals.all,
      queryKeys.leave.all,
      ["availability"],
      queryKeys.attendance.all,
      queryKeys.payroll.all,
      queryKeys.payslips.all,
      queryKeys.bankChanges,
      queryKeys.performance.allReviews,
      queryKeys.announcements.all,
    ]);
  });
});

describe("the badge", () => {
  it("keeps its size past 99", () => {
    expect(badgeText(7)).toBe("7");
    expect(badgeText(99)).toBe("99");
    expect(badgeText(140)).toBe("99+");
  });

  it("never counts below zero", () => {
    useNotificationStore.getState().setUnread(-3);
    expect(useNotificationStore.getState().unread).toBe(0);
  });
});

describe("formatRelativeTime", () => {
  const now = Date.parse("2026-12-10T12:00:00Z");

  it("says how long ago something happened", () => {
    expect(formatRelativeTime("2026-12-10T11:59:30Z", now)).toBe("just now");
    expect(formatRelativeTime("2026-12-10T11:55:00Z", now)).toBe("5 min ago");
    expect(formatRelativeTime("2026-12-10T09:00:00Z", now)).toBe("3 h ago");
    expect(formatRelativeTime("2026-12-09T09:00:00Z", now)).toBe("yesterday");
    expect(formatRelativeTime("2026-12-04T12:00:00Z", now)).toBe("4 Dec");
  });

  it("treats a clock running behind as just now, and an unreadable time as nothing", () => {
    expect(formatRelativeTime("2026-12-10T12:01:00Z", now)).toBe("just now");
    expect(formatRelativeTime("soon", now)).toBe("");
  });
});
