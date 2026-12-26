import { describe, expect, it } from "vitest";

import { queryKeys } from "@/lib/api/query-keys";
import { TOPICS, parseKnowledgeProgress, parsePayrollProgress, parseStreamNotification } from "@/lib/notifications/events";
import { formatRelativeTime } from "@/lib/notifications/format";
import { RESYNC_KEYS, invalidationsFor, knowledgeProgressInvalidation, payrollProgressInvalidation } from "@/lib/notifications/invalidation";
import { TOPIC_LABELS } from "@/lib/notifications/topics";
import { badgeText, useNotificationStore } from "@/lib/notifications/unread-store";

const EVENT = { id: "n1", kind: "leave.decided", title: "Your leave was approved", link: "/app/leave", created_at: "2026-12-10T04:30:00Z", unread: 2 };

/** Refreshing `group` refreshes each of `keys`: every one starts with the group's key. */
function expectWithin(group: readonly unknown[], ...keys: (readonly unknown[])[]) {
  for (const key of keys) {
    expect(key.slice(0, group.length)).toEqual(group);
  }
}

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

  it("include hiring and onboarding news", () => {
    const received = { ...EVENT, kind: "application.received", title: "Asha Rao applied for Senior Backend Engineer" };
    expect(parseStreamNotification(JSON.stringify(received))).toEqual(received);
    expect(TOPICS).toHaveLength(34);
    expect(TOPICS.slice(-16, -4)).toEqual([
      "requisition.requested",
      "requisition.decided",
      "application.received",
      "interview.scheduled",
      "interview.cancelled",
      "scorecard.submitted",
      "resume.uploaded",
      "offer.sent",
      "offer.decided",
      "application.hired",
      "checklist.created",
      "checklist.task_overdue",
    ]);
  });

  it("include news of a policy that was read, which links to its version", () => {
    const ingested = {
      ...EVENT,
      kind: "document.ingested",
      title: "Volunteering leave v1 is ready to publish (6 passages)",
      link: "/app/knowledge/d1?version=v1",
    };
    expect(parseStreamNotification(JSON.stringify(ingested))).toEqual(ingested);
    expect(TOPICS.slice(-4, -2)).toEqual(["document.uploaded", "document.ingested"]);
  });

  it("end with the screening and audit topics, which only start jobs", () => {
    expect(TOPICS.slice(-2)).toEqual(["screening.requested", "fairness_audit.requested"]);
  });

  it("each have words for every kind", () => {
    for (const topic of TOPICS) {
      expect(TOPIC_LABELS[topic]).toMatch(/^[A-Z]/);
    }
    expect(new Set(TOPICS.map((topic) => TOPIC_LABELS[topic])).size).toBe(TOPICS.length);
  });

  it("read a payroll run's progress as its id only", () => {
    expect(parsePayrollProgress(JSON.stringify({ run_id: "r1" }))).toEqual({ run_id: "r1" });
    expect(parsePayrollProgress(JSON.stringify({ run: "r1" }))).toBeNull();
    expect(parsePayrollProgress("not json")).toBeNull();
  });

  it("read a policy version's progress as its id only", () => {
    expect(parseKnowledgeProgress(JSON.stringify({ version_id: "v1" }))).toEqual({ version_id: "v1" });
    expect(parseKnowledgeProgress(JSON.stringify({ version_id: "v1", stage: "chunking" }))).toEqual({ version_id: "v1" });
    expect(parseKnowledgeProgress(JSON.stringify({ run_id: "v1" }))).toBeNull();
    expect(parseKnowledgeProgress(JSON.stringify({ version_id: 7 }))).toBeNull();
    expect(parseKnowledgeProgress("not json")).toBeNull();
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

  it("refreshes the approvals inbox and the jobs after news of a job opening", () => {
    for (const topic of ["requisition.requested", "requisition.decided"] as const) {
      expect(invalidationsFor(topic)).toEqual([queryKeys.notifications.all, queryKeys.approvals.all, queryKeys.recruiting.allRequisitions]);
    }
  });

  it("brings a new application onto the open board, and its count onto the jobs list", () => {
    expect(invalidationsFor("application.received")).toEqual([
      queryKeys.notifications.all,
      queryKeys.recruiting.allRequisitions,
      queryKeys.recruiting.allPipelines,
    ]);
  });

  it("refreshes every interview list and interview after interview news, each application's included", () => {
    for (const topic of ["interview.scheduled", "interview.cancelled"] as const) {
      expect(invalidationsFor(topic)).toEqual([queryKeys.notifications.all, queryKeys.recruiting.allInterviews]);
    }
  });

  it("refreshes the scorecards and the board after a scorecard, and the offers and the board after offer news", () => {
    const { allOffers, allPipelines, allScorecards } = queryKeys.recruiting;
    expect(invalidationsFor("scorecard.submitted")).toEqual([queryKeys.notifications.all, allScorecards, allPipelines]);
    for (const topic of ["offer.sent", "offer.decided"] as const) {
      expect(invalidationsFor(topic)).toEqual([queryKeys.notifications.all, allOffers, allPipelines]);
    }
  });

  it("refreshes the board, the jobs, the directory and onboarding after a hire", () => {
    expect(invalidationsFor("application.hired")).toEqual([
      queryKeys.notifications.all,
      queryKeys.recruiting.allPipelines,
      queryKeys.recruiting.allRequisitions,
      queryKeys.people.all,
      queryKeys.onboarding.all,
    ]);
  });

  it("refreshes onboarding after checklist news, and nothing for a resume's text being read", () => {
    for (const topic of ["checklist.created", "checklist.task_overdue"] as const) {
      expect(invalidationsFor(topic)).toEqual([queryKeys.notifications.all, queryKeys.onboarding.all]);
    }
    expect(invalidationsFor("resume.uploaded")).toEqual([queryKeys.notifications.all]);
  });

  it("refreshes the library and the versions once a policy is read, and nothing when it is uploaded", () => {
    expect(invalidationsFor("document.ingested")).toEqual([
      queryKeys.notifications.all,
      queryKeys.knowledge.allDocuments,
      queryKeys.knowledge.allVersions,
    ]);
    expect(invalidationsFor("document.uploaded")).toEqual([queryKeys.notifications.all]);
    expect(invalidationsFor("screening.requested")).toEqual([queryKeys.notifications.all]);
    expect(invalidationsFor("fairness_audit.requested")).toEqual([queryKeys.notifications.all]);
  });

  it("covers each group of policy data with one key", () => {
    const { knowledge } = queryKeys;
    expectWithin(knowledge.allDocuments, knowledge.documents({ category: "leave", include: "drafts" }), knowledge.document("d1"));
    expectWithin(knowledge.allVersions, knowledge.version("v1"), knowledge.versionContent("v1"), knowledge.versionChunks("v1"));
    expectWithin(knowledge.version("v1"), knowledge.versionContent("v1"), knowledge.versionChunks("v1"));
    expectWithin(knowledge.all, knowledge.allDocuments, knowledge.allVersions, knowledge.answer("a1"), knowledge.search("sick leave"));
    // A document's key never covers a version's: they are refreshed apart.
    expect(knowledge.version("v1").slice(0, knowledge.allDocuments.length)).not.toEqual(knowledge.allDocuments);
  });

  it("covers each group of hiring and onboarding data with one key", () => {
    const { recruiting, onboarding } = queryKeys;
    expectWithin(recruiting.allRequisitions, recruiting.requisitions({ status: "open" }), recruiting.requisition("r1"));
    expectWithin(recruiting.allPipelines, recruiting.pipeline("r1"));
    expectWithin(recruiting.application("a1"), recruiting.timeline("a1"));
    expectWithin(recruiting.allInterviews, recruiting.interviews({ scope: "mine" }), recruiting.interview("i1"), recruiting.applicationInterviews("a1"));
    expectWithin(recruiting.allScorecards, recruiting.scorecards("a1"));
    expectWithin(recruiting.allOffers, recruiting.offers({ application_id: "a1" }), recruiting.offer("o1"));
    expectWithin(recruiting.all, recruiting.resume("a1"), recruiting.offerTemplates, recruiting.hirePreview("a1"));
    expectWithin(onboarding.all, onboarding.checklists({ kind: "onboarding" }), onboarding.checklist("c1"), onboarding.myTasks, onboarding.templates);
  });

  it("refreshes a payroll run, with its summary and lists, as it moves on", () => {
    const run = payrollProgressInvalidation("r1");
    expect(run).toEqual(queryKeys.payroll.run("r1"));
    for (const key of [queryKeys.payroll.summary("r1"), queryKeys.payroll.anomalies("r1", {}), queryKeys.payroll.runPayslips("r1", {})]) {
      expect(key.slice(0, run.length)).toEqual(run);
    }
    expect(queryKeys.payroll.run("r2")).not.toEqual(run);
  });

  it("refreshes a policy version, with its text and passages, as it is read", () => {
    const version = knowledgeProgressInvalidation("v1");
    expect(version).toEqual(queryKeys.knowledge.version("v1"));
    expectWithin(version, queryKeys.knowledge.versionContent("v1"), queryKeys.knowledge.versionChunks("v1"));
    expect(queryKeys.knowledge.versionChunks("v2").slice(0, version.length)).not.toEqual(version);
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
      queryKeys.recruiting.all,
      queryKeys.onboarding.all,
      queryKeys.knowledge.allDocuments,
      queryKeys.knowledge.allVersions,
    ]);
    // A search spends model calls: it runs again only when the person asks.
    expect(RESYNC_KEYS).not.toContainEqual(queryKeys.knowledge.all);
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
