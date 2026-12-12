import { describe, expect, it } from "vitest";

import { daysAgo, formatDate, localDateIso, tenure, todayIso, wholeMonthsBetween } from "@/lib/people/dates";
import { hueBackground, hueColor, hueFill } from "@/lib/people/department-hue";
import { formatMoney, percentChange } from "@/lib/people/money";
import { firstNameOf, initialsOf } from "@/lib/people/names";
import { PROFILE_TABS, parseProfileTab, profileTabHref } from "@/lib/people/profile-tabs";
import { MAX_SKILLS, parseSkills, skillsField } from "@/lib/people/skills";
import { contrastRatio, inkOn, safeTileColor } from "@/lib/people/tile-color";
import { eventKind, eventTitle, formatCompanyTime } from "@/lib/people/timeline";

describe("names", () => {
  it.each([
    ["Priya Nair", "PN"],
    ["  meera   iyer  ", "MI"],
    ["Kabir", "K"],
    ["Anvi Rao Konda", "AK"],
    ["", ""],
  ])("initialsOf(%j) is %j", (name, initials) => {
    expect(initialsOf(name)).toBe(initials);
  });

  it("greets people by the name they go by", () => {
    expect(firstNameOf("Priya Nair")).toBe("Priya");
    expect(firstNameOf("Priya Nair", "Pri")).toBe("Pri");
    expect(firstNameOf("Priya Nair", "   ")).toBe("Priya");
  });
});

describe("dates", () => {
  it("formats calendar dates without shifting them by time zone", () => {
    expect(formatDate("2024-03-04")).toBe("4 Mar 2024");
    expect(daysAgo("2026-12-09", "2026-12-10")).toBe("yesterday");
    expect(daysAgo("2026-12-10", "2026-12-10")).toBe("today");
    expect(daysAgo("2026-12-12", "2026-12-10")).toBe("in 2 days");
  });

  it("counts whole calendar months, not 30-day blocks", () => {
    expect(wholeMonthsBetween("2026-01-31", "2026-02-28")).toBe(0);
    expect(wholeMonthsBetween("2026-01-10", "2026-03-09")).toBe(1);
    expect(wholeMonthsBetween("2026-01-10", "2026-03-10")).toBe(2);
    expect(wholeMonthsBetween("2020-12-11", "2026-12-10")).toBe(71);
  });

  it.each([
    ["2026-12-01", "Less than a month"],
    ["2026-07-10", "5 mos"],
    ["2025-12-10", "1 yr"],
    ["2024-09-10", "2 yrs 3 mos"],
  ])("tenure from %s to 10 Dec 2026 is %j", (joined, expected) => {
    expect(tenure(joined, "2026-12-10")).toBe(expected);
  });

  it("gives today in UTC, and the local calendar date for date fields", () => {
    expect(todayIso(Date.UTC(2026, 11, 10, 23, 59))).toBe("2026-12-10");
    // A local date object: the browser's own calendar day, whatever the UTC date is.
    expect(localDateIso(new Date(2026, 0, 5, 23, 30))).toBe("2026-01-05");
  });
});

describe("money", () => {
  it("shows rupees with Indian digit grouping and no paise", () => {
    expect(formatMoney("1850000.00", "INR")).toBe("₹18,50,000");
    expect(formatMoney("743000.49", "INR")).toBe("₹7,43,000");
  });

  it("keeps unreadable amounts and unknown currencies legible", () => {
    expect(formatMoney("n/a", "INR")).toBe("n/a INR");
    expect(formatMoney("1000", "XYZ1")).toBe("1,000 XYZ1");
  });

  it("works out a signed percentage change", () => {
    expect(percentChange("1300000.00", "1412000.00")).toBe("+8.6%");
    expect(percentChange("1000", "900")).toBe("−10.0%");
    expect(percentChange("1000", "1000")).toBe("0.0%");
    expect(percentChange("0", "1000")).toBeNull();
  });
});

describe("timeline", () => {
  it("names known events in plain words and still reads unknown ones", () => {
    expect(eventTitle("employee.transferred")).toBe("Moved to a new role");
    expect(eventTitle("compensation.break_glass_read")).toBe("Pay read by an admin, with a reason");
    expect(eventTitle("employee.badge_printed")).toBe("Badge printed");
    expect(eventTitle("employee.bank_changed")).toBe("Bank account changed");
    expect(eventTitle("payslip.break_glass_read")).toBe("Payslip read by an admin, with a reason");
  });

  it("sorts events into the kinds that pick their icons", () => {
    expect(eventKind("employee.created")).toBe("job");
    expect(eventKind("employee.updated")).toBe("record");
    expect(eventKind("employee_private.updated")).toBe("record");
    expect(eventKind("compensation.break_glass_read")).toBe("pay");
    expect(eventKind("auth.login")).toBe("access");
    expect(eventKind("employee.exit_completed")).toBe("job");
    expect(eventKind("employee.bank_changed")).toBe("pay");
    expect(eventKind("payslip.break_glass_read")).toBe("pay");
    expect(eventKind("leave_balance.adjusted")).toBe("record");
  });

  it("shows times in the company's time zone", () => {
    expect(formatCompanyTime("2026-12-09T22:16:00Z")).toMatch(/^10 Dec 2026, 3:46\s?am IST$/i);
    expect(formatCompanyTime("not a time")).toBe("not a time");
  });
});

describe("skills", () => {
  it("splits a typed line into distinct, trimmed skills", () => {
    expect(parseSkills("React, SQL , react,, Hiring ")).toEqual(["React", "SQL", "Hiring"]);
    expect(parseSkills("  ")).toEqual([]);
  });

  it("checks the API's limits", () => {
    const field = skillsField();
    expect(field.safeParse("Python, SQL").success).toBe(true);
    const tooMany = Array.from({ length: MAX_SKILLS + 1 }, (_, index) => `Skill ${index}`).join(", ");
    expect(field.safeParse(tooMany).success).toBe(false);
    expect(field.safeParse("x".repeat(51)).success).toBe(false);
  });
});

describe("profile tabs", () => {
  it("reads the tab from the address and falls back to the overview", () => {
    expect(parseProfileTab("job")).toBe("job");
    expect(parseProfileTab(["timeline", "job"])).toBe("timeline");
    expect(parseProfileTab("payslips")).toBe("overview");
    expect(parseProfileTab(undefined)).toBe("overview");
  });

  it("links each tab, with the overview as the bare profile", () => {
    expect(PROFILE_TABS.map((tab) => tab.id)).toEqual(["overview", "job", "private", "timeline"]);
    expect(profileTabHref("abc", "overview")).toBe("/app/people/abc");
    expect(profileTabHref("abc", "private")).toBe("/app/people/abc?tab=private");
  });
});

describe("department colours and tile ink", () => {
  it("maps any hue number onto the eight department colours", () => {
    expect(hueBackground(0)).toBe("bg-dept-1");
    expect(hueBackground(7)).toBe("bg-dept-8");
    expect(hueBackground(9)).toBe("bg-dept-2");
    expect(hueBackground(-1)).toBe("bg-dept-8");
    expect(hueFill(3)).toBe("fill-dept-4");
    expect(hueColor(2)).toBe("var(--dept-3)");
  });

  it("picks black or white initials, whichever reads better", () => {
    expect(inkOn("#f2b441")).toBe("#000000");
    expect(inkOn("#1f232c")).toBe("#ffffff");
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(safeTileColor("javascript:alert(1)")).toBe("#8c9bb0");
    expect(safeTileColor("#AbCdEf")).toBe("#AbCdEf");
  });
});
