import { describe, expect, it, vi } from "vitest";

import {
  DURATIONS,
  clockTime,
  companyInstant,
  companyWallTime,
  durationChoices,
  firstSchedulerProblem,
  formatDuration,
  formatSlot,
  formatTimeRange,
  interviewCreateBody,
  interviewSlotBody,
  lockedPanel,
  minutesOf,
  newSchedulerForm,
  nextWorkingDay,
  schedulerFormFor,
  schedulerProblems,
  slotOf,
  startTimeChoices,
  type SchedulerForm,
} from "@/lib/recruiting/interviews";

import { NOW, TODAY, interview, ist, panelist, seat } from "../../support/interviews";

/** A form that can be sent on `TODAY`: Monday 14 December at 10:30 IST for an hour, by video. */
function form(overrides: Partial<SchedulerForm> = {}): SchedulerForm {
  return {
    kind: "technical",
    date: "2026-12-14",
    start: "10:30",
    minutes: 60,
    mode: "video",
    locationId: "loc-blr",
    panel: [panelist("Priya Nair"), panelist("Arjun Mehta")],
    ...overrides,
  };
}

describe("company time", () => {
  it("reads an instant on the offices' calendar and 24-hour clock", () => {
    expect(companyWallTime("2026-12-14T05:00:00.000Z")).toEqual({ date: "2026-12-14", time: "10:30" });
    expect(companyWallTime("2026-12-14T12:45:00.000Z")).toEqual({ date: "2026-12-14", time: "18:15" });
    // Late evening in UTC is already the next morning in India.
    expect(companyWallTime(Date.parse("2026-12-13T18:45:00.000Z"))).toEqual({ date: "2026-12-14", time: "00:15" });
  });

  it("turns a day and a clock time in the offices into the instant the API takes", () => {
    expect(companyInstant("2026-12-14", "10:30")).toBe(Date.parse("2026-12-14T05:00:00.000Z"));
    expect(companyInstant("2026-12-14", "00:15")).toBe(Date.parse("2026-12-13T18:45:00.000Z"));
    expect(companyInstant("2026-12-14", "23:59")).toBe(Date.parse("2026-12-14T18:29:00.000Z"));
  });

  it("refuses days and times that do not exist", () => {
    expect(companyInstant("2026-02-30", "10:00")).toBeNull();
    expect(companyInstant("14/12/2026", "10:00")).toBeNull();
    expect(companyInstant("2026-12-14", "24:00")).toBeNull();
    expect(companyInstant("2026-12-14", "9:30")).toBeNull();
    expect(companyInstant("2026-12-14", "")).toBeNull();
  });

  it("gives the same instants whatever zone the device is set to", () => {
    const local = new Set<string>();
    for (const zone of ["UTC", "America/Los_Angeles", "Pacific/Kiritimati", "Asia/Kolkata"]) {
      vi.stubEnv("TZ", zone);
      // The device's own idea of 10:30 moves with its zone...
      local.add(new Date(2026, 11, 14, 10, 30).toISOString());
      // ...the offices' does not.
      expect(slotOf("2026-12-14", "10:30", 45)).toEqual({ startsAt: "2026-12-14T05:00:00.000Z", endsAt: "2026-12-14T05:45:00.000Z" });
      expect(companyWallTime("2026-12-13T18:45:00.000Z")).toEqual({ date: "2026-12-14", time: "00:15" });
      expect(formatSlot("2026-12-14T05:00:00.000Z", "2026-12-14T05:45:00.000Z")).toBe("Mon 14 Dec, 10:30–11:15 IST");
    }
    expect(local.size).toBe(4);
  });

  it("builds a slot from a start and a length, and nothing from a broken one", () => {
    expect(slotOf("2026-12-14", "17:00", 240)).toEqual({ startsAt: "2026-12-14T11:30:00.000Z", endsAt: "2026-12-14T15:30:00.000Z" });
    expect(slotOf("2026-12-14", "17:00", 0)).toBeNull();
    expect(slotOf("2026-12-14", "17:00", Number.NaN)).toBeNull();
    expect(slotOf("", "17:00", 60)).toBeNull();
  });

  it("writes times with the zone, on a 24-hour clock", () => {
    expect(formatTimeRange(ist("2026-12-14", "14:00"), ist("2026-12-14", "15:30"))).toBe("14:00–15:30");
    expect(formatSlot(ist("2026-12-11", "09:15"), ist("2026-12-11", "10:00"))).toBe("Fri 11 Dec, 09:15–10:00 IST");
  });

  it("reads and writes clock times", () => {
    expect(minutesOf("00:00")).toBe(0);
    expect(minutesOf("09:05")).toBe(545);
    expect(minutesOf("23:59")).toBe(1439);
    expect(minutesOf("24:00")).toBeNull();
    expect(minutesOf("10:60")).toBeNull();
    expect(clockTime(545)).toBe("09:05");
    expect(clockTime(24 * 60 + 30)).toBe("00:30");
    expect(clockTime(-30)).toBe("23:30");
  });
});

describe("lengths and start times", () => {
  it("names lengths in words", () => {
    expect(formatDuration(30)).toBe("30 minutes");
    expect(formatDuration(60)).toBe("1 hour");
    expect(formatDuration(90)).toBe("1 hour 30 minutes");
    expect(formatDuration(61)).toBe("1 hour 1 minute");
    expect(formatDuration(240)).toBe("4 hours");
  });

  it("offers the usual lengths up to four hours, and keeps a moved interview's own", () => {
    expect(durationChoices()).toEqual([...DURATIONS]);
    expect(Math.max(...durationChoices())).toBe(240);
    expect(durationChoices(50)).toEqual([30, 45, 50, 60, 90, 120, 180, 240]);
    expect(durationChoices(60)).toEqual([...DURATIONS]);
    expect(durationChoices(300)).toEqual([...DURATIONS]);
    expect(durationChoices(12.5)).toEqual([...DURATIONS]);
  });

  it("offers a start every quarter hour from 07:00 to 19:30, and keeps a moved interview's own", () => {
    const times = startTimeChoices();
    expect(times[0]).toBe("07:00");
    expect(times.at(-1)).toBe("19:30");
    expect(times).toHaveLength(51);
    expect(times).toContain("10:45");
    expect(startTimeChoices("06:40").slice(0, 2)).toEqual(["06:40", "07:00"]);
    expect(startTimeChoices("10:10")).toContain("10:10");
    expect(startTimeChoices("10:30")).toEqual(times);
    expect(startTimeChoices("half past ten")).toEqual(times);
  });
});

describe("the scheduler's form", () => {
  it("starts on the next working day at 10:00 for an hour, by video", () => {
    expect(nextWorkingDay("2026-12-10")).toBe("2026-12-11");
    expect(nextWorkingDay("2026-12-11")).toBe("2026-12-14");
    expect(nextWorkingDay("2026-12-12")).toBe("2026-12-14");
    expect(newSchedulerForm({ today: TODAY, kind: "screening_call", locationId: "loc-blr" })).toEqual({
      kind: "screening_call",
      date: "2026-12-11",
      start: "10:00",
      minutes: 60,
      mode: "video",
      locationId: "loc-blr",
      panel: [],
    });
  });

  it("fills in an interview being moved, in company time", () => {
    const onsite = interview("int-1", {
      kind: "final",
      startsAt: ist("2026-12-15", "15:15"),
      endsAt: ist("2026-12-15", "16:00"),
      mode: "onsite",
      locationId: "loc-pune",
      location: "Pune",
    });
    expect(schedulerFormFor(onsite, "loc-blr")).toEqual({
      kind: "final",
      date: "2026-12-15",
      start: "15:15",
      minutes: 45,
      mode: "onsite",
      locationId: "loc-pune",
      panel: [panelist("Priya Nair"), panelist("Arjun Mehta")],
    });
    // A video call has no office: the first one is ready should it move to one.
    expect(schedulerFormFor(interview("int-2"), "loc-blr").locationId).toBe("loc-blr");
  });

  it("keeps everyone whose scorecard is in on the panel of a moved interview", () => {
    const scored = interview("int-1", {
      panel: [seat("Priya Nair", ist("2026-12-14", "12:00")), seat("Arjun Mehta"), seat("Kabir Shah", ist("2026-12-14", "12:30"))],
    });
    expect(lockedPanel(scored)).toEqual([panelist("Priya Nair").id, panelist("Kabir Shah").id]);
    expect(lockedPanel(interview("int-2"))).toEqual([]);
  });

  it("finds nothing wrong with a complete form", () => {
    expect(schedulerProblems(form(), NOW)).toEqual({});
    expect(schedulerProblems(form({ mode: "onsite" }), NOW)).toEqual({});
  });

  it("asks for each part of the slot in turn", () => {
    expect(schedulerProblems(form({ date: "" }), NOW)).toEqual({ date: "Choose the day." });
    expect(schedulerProblems(form({ start: "" }), NOW)).toEqual({ start: "Choose the start time." });
    expect(schedulerProblems(form({ minutes: 0 }), NOW)).toEqual({ minutes: "Choose how long it lasts: at most 4 hours." });
    expect(schedulerProblems(form({ minutes: 241 }), NOW)).toEqual({ minutes: "Choose how long it lasts: at most 4 hours." });
  });

  it("wants a start after the API's clock, not the device's", () => {
    // NOW is 10:00 on Thursday 10 December in the offices.
    expect(schedulerProblems(form({ date: "2026-12-09" }), NOW)).toEqual({ date: "Choose today or a later day." });
    expect(schedulerProblems(form({ date: TODAY, start: "09:30" }), NOW)).toEqual({ start: "That time has passed. Choose a later one." });
    expect(schedulerProblems(form({ date: TODAY, start: "10:00" }), NOW)).toEqual({ start: "That time has passed. Choose a later one." });
    expect(schedulerProblems(form({ date: TODAY, start: "10:15" }), NOW)).toEqual({});
    // The demo's clock can stand still in the past: what counts is its "now".
    expect(schedulerProblems(form({ date: "2026-12-09", start: "10:30" }), Date.parse(ist("2026-12-09", "08:00")))).toEqual({});
  });

  it("wants an office for an interview there, and one to five people on the panel", () => {
    expect(schedulerProblems(form({ mode: "onsite", locationId: "" }), NOW)).toEqual({ locationId: "Choose the office for an interview there." });
    // A video call needs no office.
    expect(schedulerProblems(form({ mode: "video", locationId: "" }), NOW)).toEqual({});
    expect(schedulerProblems(form({ panel: [] }), NOW)).toEqual({ panel: "Add at least one person to the panel." });
    const six = ["Priya Nair", "Arjun Mehta", "Meera Iyer", "Rohan Das", "Kabir Shah", "Tara Bose"].map((name) => panelist(name));
    expect(schedulerProblems(form({ panel: six }), NOW)).toEqual({ panel: "A panel has at most 5 people." });
    expect(schedulerProblems(form({ panel: six.slice(0, 5) }), NOW)).toEqual({});
  });

  it("names the first problem in the order the form shows its fields", () => {
    expect(firstSchedulerProblem(schedulerProblems(form({ panel: [], mode: "onsite", locationId: "", start: "" }), NOW))).toBe("start");
    expect(firstSchedulerProblem(schedulerProblems(form({ panel: [], mode: "onsite", locationId: "" }), NOW))).toBe("locationId");
    expect(firstSchedulerProblem({})).toBeNull();
  });
});

describe("the bodies the API takes", () => {
  it("sends a new interview as UTC instants with the panel's ids and no office for a video call", () => {
    expect(interviewCreateBody(form())).toEqual({
      kind: "technical",
      starts_at: "2026-12-14T05:00:00.000Z",
      ends_at: "2026-12-14T06:00:00.000Z",
      mode: "video",
      location_id: null,
      panel: [panelist("Priya Nair").id, panelist("Arjun Mehta").id],
    });
  });

  it("sends the office of an interview there", () => {
    expect(interviewCreateBody(form({ mode: "onsite", locationId: "loc-pune" }))).toMatchObject({ mode: "onsite", location_id: "loc-pune" });
  });

  it("leaves the kind out of a move, which keeps it", () => {
    const body = interviewSlotBody(form({ start: "16:45", minutes: 45 }));
    expect(body).toEqual({
      starts_at: "2026-12-14T11:15:00.000Z",
      ends_at: "2026-12-14T12:00:00.000Z",
      mode: "video",
      location_id: null,
      panel: [panelist("Priya Nair").id, panelist("Arjun Mehta").id],
    });
    expect(body).not.toHaveProperty("kind");
  });

  it("sends nothing for a slot that is not a real one", () => {
    expect(interviewCreateBody(form({ date: "" }))).toBeNull();
    expect(interviewSlotBody(form({ start: "25:00" }))).toBeNull();
  });
});
