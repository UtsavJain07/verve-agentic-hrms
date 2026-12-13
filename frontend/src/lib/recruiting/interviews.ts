import { queryOptions, type QueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys, type InterviewsParams } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { Absence, Interview, InterviewKind, InterviewMode, InterviewStatus } from "@/lib/api/types";
import type { Tone } from "@/lib/performance/labels";
import type { PersonView } from "@/lib/performance/types";
import { addDays, formatDayShort, isIsoDate, isWeekend, yearOf } from "@/lib/time/calendar";
import { HALF_DAY_BOUNDARY_HOUR } from "@/lib/time/slots";

/*
 * Interviews as the scheduler, the interviews list and the interview page
 * handle them. Every time is entered and shown in company time (India
 * Standard Time, the zone of every office) whatever the browser's own zone
 * is, and travels to the API as an instant in UTC. Nothing here reads the
 * browser's clock: callers pass the API's "now", which the demo can freeze.
 */

export const COMPANY_TIME_ZONE = "Asia/Kolkata";
/** The zone's short name, written after every time. */
export const COMPANY_ZONE = "IST";
export const COMPANY_ZONE_NAME = "India Standard Time";

export type { InterviewKind, InterviewMode, InterviewStatus };

export const INTERVIEW_KINDS: readonly { value: InterviewKind; label: string }[] = [
  { value: "screening_call", label: "Screening call" },
  { value: "technical", label: "Technical interview" },
  { value: "case_study", label: "Case study" },
  { value: "hiring_manager", label: "Hiring manager interview" },
  { value: "final", label: "Final interview" },
];

export const INTERVIEW_MODES: readonly { value: InterviewMode; label: string }[] = [
  { value: "video", label: "Video call" },
  { value: "onsite", label: "At the office" },
];

export function kindLabel(kind: InterviewKind): string {
  return INTERVIEW_KINDS.find((item) => item.value === kind)?.label ?? kind;
}

export function modeLabel(mode: InterviewMode): string {
  return INTERVIEW_MODES.find((item) => item.value === mode)?.label ?? mode;
}

/* ---------------------------------------------------------------- company time */

const MINUTE_MS = 60_000;
const DAY_MINUTES = 24 * 60;

const COMPANY_PARTS = new Intl.DateTimeFormat("en-CA", {
  timeZone: COMPANY_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** A moment as the company's calendars and clocks show it. */
export interface WallTime {
  /** "2026-12-17". */
  date: string;
  /** "10:30", on a 24-hour clock. */
  time: string;
}

/** The company's date and clock time at an instant (an ISO string or milliseconds). */
export function companyWallTime(instant: string | number): WallTime {
  const parts = COMPANY_PARTS.formatToParts(new Date(instant));
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? "00";
  return { date: `${part("year")}-${part("month")}-${part("day")}`, time: `${part("hour")}:${part("minute")}` };
}

/** The company's date at an instant. */
export function companyDateOf(instant: string | number): string {
  return companyWallTime(instant).date;
}

/** Minutes since midnight of an "HH:MM" clock time, or null when it is not one. */
export function minutesOf(time: string): number | null {
  const match = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(time);
  return match ? Number(match[1]) * 60 + Number(match[2]) : null;
}

/** The "HH:MM" clock time `minutes` after midnight (past midnight, the next day's). */
export function clockTime(minutes: number): string {
  const inDay = ((minutes % DAY_MINUTES) + DAY_MINUTES) % DAY_MINUTES;
  return `${String(Math.floor(inDay / 60)).padStart(2, "0")}:${String(inDay % 60).padStart(2, "0")}`;
}

/** How far the company's clocks are ahead of UTC at `instant`, in milliseconds (5 h 30 min in India). */
function companyOffsetMs(instant: number): number {
  const wall = companyWallTime(instant);
  return Date.parse(`${wall.date}T${wall.time}:00Z`) - Math.floor(instant / MINUTE_MS) * MINUTE_MS;
}

/**
 * The instant, in milliseconds, at which the company's clocks show `time` on
 * `date`; null when either is not one. The browser's own zone plays no part.
 */
export function companyInstant(date: string, time: string): number | null {
  if (!isIsoDate(date) || minutesOf(time) === null) {
    return null;
  }
  const asIfUtc = Date.parse(`${date}T${time}:00Z`);
  const guess = asIfUtc - companyOffsetMs(asIfUtc);
  // Should the zone ever change its offset between the two, a second look lands on the right side of it.
  return asIfUtc - companyOffsetMs(guess);
}

/** An interview's start and end, as the API takes and sends them. */
export interface Slot {
  startsAt: string;
  endsAt: string;
}

/** The slot that starts at `start` on `date`, company time, and lasts `minutes`; null when the day or time is not one. */
export function slotOf(date: string, start: string, minutes: number): Slot | null {
  const startMs = companyInstant(date, start);
  if (startMs === null || !Number.isFinite(minutes) || minutes <= 0) {
    return null;
  }
  return { startsAt: new Date(startMs).toISOString(), endsAt: new Date(startMs + minutes * MINUTE_MS).toISOString() };
}

/** Whole minutes from `startsAt` to `endsAt`. */
export function minutesBetween(startsAt: string, endsAt: string): number {
  return Math.round((Date.parse(endsAt) - Date.parse(startsAt)) / MINUTE_MS);
}

/** "10:30–11:30", company time. */
export function formatTimeRange(startsAt: string, endsAt: string): string {
  return `${companyWallTime(startsAt).time}–${companyWallTime(endsAt).time}`;
}

/** "Thu 17 Dec, 10:30–11:30 IST": an interview's day and times as everyone reads them. */
export function formatSlot(startsAt: string, endsAt: string): string {
  return `${formatDayShort(companyDateOf(startsAt))}, ${formatTimeRange(startsAt, endsAt)} ${COMPANY_ZONE}`;
}

/* ---------------------------------------------------------------- lengths and start times */

/** An interview lasts at most four hours, as the API allows. */
export const MAX_INTERVIEW_MINUTES = 240;
export const DURATIONS: readonly number[] = [30, 45, 60, 90, 120, 180, 240];

/** "45 minutes", "1 hour", "1 hour 30 minutes", "2 hours". */
export function formatDuration(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const hourText = hours === 0 ? "" : `${hours} ${hours === 1 ? "hour" : "hours"}`;
  const minuteText = rest === 0 ? "" : `${rest} ${rest === 1 ? "minute" : "minutes"}`;
  return [hourText, minuteText].filter(Boolean).join(" ") || "0 minutes";
}

/** The lengths on offer: the usual ones, and `current` (an interview being moved) when it is another allowed length. */
export function durationChoices(current?: number): number[] {
  const allowed = current !== undefined && Number.isInteger(current) && current > 0 && current <= MAX_INTERVIEW_MINUTES;
  return allowed && !DURATIONS.includes(current) ? [...DURATIONS, current].sort((a, b) => a - b) : [...DURATIONS];
}

/** Start times run every quarter hour from the first to the last, so even a four-hour interview ends the same day. */
const FIRST_START = 7 * 60;
const LAST_START = 19 * 60 + 30;
const START_STEP = 15;

/** "07:00" to "19:30" every 15 minutes, and `current` (an interview being moved) when it falls between them. */
export function startTimeChoices(current?: string): string[] {
  const times: string[] = [];
  for (let minutes = FIRST_START; minutes <= LAST_START; minutes += START_STEP) {
    times.push(clockTime(minutes));
  }
  if (current !== undefined && minutesOf(current) !== null && !times.includes(current)) {
    times.push(current);
    times.sort();
  }
  return times;
}

/* ---------------------------------------------------------------- the scheduler's form */

/** At most this many people sit on one panel. */
export const MAX_PANEL = 5;

export interface SchedulerForm {
  kind: InterviewKind;
  /** The day, company time ("2026-12-17"). */
  date: string;
  /** The start, company time ("10:30"). */
  start: string;
  minutes: number;
  mode: InterviewMode;
  /** The office for an interview there. Kept while a video call is chosen, so switching back keeps the choice. */
  locationId: string;
  panel: PersonView[];
}

export type SchedulerField = "kind" | "date" | "start" | "minutes" | "mode" | "locationId" | "panel";

/** The fields in the order the form shows them, so the first problem takes focus. */
const FIELD_ORDER: readonly SchedulerField[] = ["kind", "date", "start", "minutes", "mode", "locationId", "panel"];

/** The first working day after `today`: the scheduler's first guess at a day. */
export function nextWorkingDay(today: string): string {
  let day = addDays(today, 1);
  while (isWeekend(day)) {
    day = addDays(day, 1);
  }
  return day;
}

/** A new interview's form: the next working day at 10:00 for an hour, by video, with nobody on the panel yet. */
export function newSchedulerForm(options: { today: string; kind: InterviewKind; locationId: string }): SchedulerForm {
  return {
    kind: options.kind,
    date: nextWorkingDay(options.today),
    start: "10:00",
    minutes: 60,
    mode: "video",
    locationId: options.locationId,
    panel: [],
  };
}

/** The form for moving an interview: its own day, time, length, mode, office and panel. */
export function schedulerFormFor(interview: InterviewView, fallbackLocationId: string): SchedulerForm {
  const { date, time } = companyWallTime(interview.startsAt);
  return {
    kind: interview.kind,
    date,
    start: time,
    minutes: minutesBetween(interview.startsAt, interview.endsAt),
    mode: interview.mode,
    locationId: interview.locationId ?? fallbackLocationId,
    panel: interview.panel.map((seat) => seat.person),
  };
}

/** The problems the API would refuse the slot for, found before asking it. */
function slotProblems(form: SchedulerForm, now: number): Partial<Record<SchedulerField, string>> {
  if (!isIsoDate(form.date)) {
    return { date: "Choose the day." };
  }
  if (minutesOf(form.start) === null) {
    return { start: "Choose the start time." };
  }
  if (!(form.minutes > 0 && form.minutes <= MAX_INTERVIEW_MINUTES)) {
    return { minutes: "Choose how long it lasts: at most 4 hours." };
  }
  const startMs = companyInstant(form.date, form.start)!;
  if (startMs > now) {
    return {};
  }
  return form.date < companyDateOf(now) ? { date: "Choose today or a later day." } : { start: "That time has passed. Choose a later one." };
}

/**
 * What is wrong with the form, field by field; empty when it can go. `now`
 * is the API's clock (an interview starts in the future by it).
 */
export function schedulerProblems(form: SchedulerForm, now: number): Partial<Record<SchedulerField, string>> {
  const problems = slotProblems(form, now);
  if (form.mode === "onsite" && form.locationId === "") {
    problems.locationId = "Choose the office for an interview there.";
  }
  if (form.panel.length === 0) {
    problems.panel = "Add at least one person to the panel.";
  } else if (form.panel.length > MAX_PANEL) {
    problems.panel = `A panel has at most ${MAX_PANEL} people.`;
  }
  return problems;
}

/** The field the first problem is about, in the form's order, or null when there is none. */
export function firstSchedulerProblem(problems: Partial<Record<SchedulerField, string>>): SchedulerField | null {
  return FIELD_ORDER.find((field) => problems[field] !== undefined) ?? null;
}

/** The slot, mode, office and panel as the API takes them (the body of a reschedule). */
export interface InterviewSlotBody {
  starts_at: string;
  ends_at: string;
  mode: InterviewMode;
  /** Only for an interview at the office; a video call gets its link from the API. */
  location_id: string | null;
  panel: string[];
}

/** A new interview as the API takes it. */
export interface InterviewCreateBody extends InterviewSlotBody {
  kind: InterviewKind;
}

/** The form's slot, mode, office and panel as the API takes them; null when the slot is not a real one. */
export function interviewSlotBody(form: SchedulerForm): InterviewSlotBody | null {
  const slot = slotOf(form.date, form.start, form.minutes);
  if (slot === null) {
    return null;
  }
  return {
    starts_at: slot.startsAt,
    ends_at: slot.endsAt,
    mode: form.mode,
    location_id: form.mode === "onsite" ? form.locationId : null,
    panel: form.panel.map((person) => person.id),
  };
}

/** The form as a new interview for the API; null when the slot is not a real one. */
export function interviewCreateBody(form: SchedulerForm): InterviewCreateBody | null {
  const body = interviewSlotBody(form);
  return body && { kind: form.kind, ...body };
}

/** Who stays on the panel when the interview moves: everyone whose scorecard is in (the API refuses to drop them). */
export function lockedPanel(interview: InterviewView): string[] {
  return interview.panel.filter((seat) => seat.submittedAt !== null).map((seat) => seat.person.id);
}

/* ---------------------------------------------------------------- the panel's leave */

/** Which part of the day someone is away. */
export type LeavePart = "day" | "morning" | "afternoon";

export interface PanelLeave {
  part: LeavePart;
  /** Asked for but not approved yet. */
  pending: boolean;
  /** Whether the time away overlaps the interview. */
  clashes: boolean;
}

/** The halves of `date` an absence takes: the morning ends at the office's half-day boundary. */
function halvesOff(absence: Absence, date: string): { morning: boolean; afternoon: boolean } {
  if (date < absence.starts_on || date > absence.ends_on) {
    return { morning: false, afternoon: false };
  }
  return {
    morning: !(date === absence.starts_on && absence.half_day_start),
    afternoon: !(date === absence.ends_on && absence.half_day_end),
  };
}

/** Whether a slot from `start` for `minutes` (company time) overlaps the part of the day someone is away. */
function overlaps(part: LeavePart, start: number, minutes: number): boolean {
  const boundary = HALF_DAY_BOUNDARY_HOUR * 60;
  if (part === "morning") {
    return start < boundary;
  }
  return part === "day" || start + minutes > boundary;
}

/**
 * Who is away on `date`, from the public availability (dates and status
 * only, never the kind of leave), by employee id: the part of the day, whether
 * it is approved yet, and whether it overlaps a slot from `start` lasting
 * `minutes`. Several requests on one day add up.
 */
export function leaveOnDay(absences: readonly Absence[], date: string, start: string, minutes: number): Map<string, PanelLeave> {
  const halves = new Map<string, { morning: boolean; afternoon: boolean; approved: boolean }>();
  for (const absence of absences) {
    const off = halvesOff(absence, date);
    if (!off.morning && !off.afternoon) {
      continue;
    }
    const known = halves.get(absence.employee.id) ?? { morning: false, afternoon: false, approved: false };
    halves.set(absence.employee.id, {
      morning: known.morning || off.morning,
      afternoon: known.afternoon || off.afternoon,
      approved: known.approved || absence.status === "approved",
    });
  }
  const startMinutes = minutesOf(start);
  const leave = new Map<string, PanelLeave>();
  for (const [id, off] of halves) {
    const part: LeavePart = off.morning && off.afternoon ? "day" : off.morning ? "morning" : "afternoon";
    const clashes = startMinutes !== null && overlaps(part, startMinutes, minutes);
    leave.set(id, { part, pending: !off.approved, clashes });
  }
  return leave;
}

const LEAVE_PART_TEXT: Record<LeavePart, string> = {
  day: "On leave all day",
  morning: "On leave in the morning",
  afternoon: "On leave in the afternoon",
};

/** "On leave in the morning, not approved yet. Overlaps this interview." */
export function leaveText(leave: PanelLeave): string {
  const status = leave.pending ? ", not approved yet." : ".";
  return `${LEAVE_PART_TEXT[leave.part]}${status}${leave.clashes ? " Overlaps this interview." : ""}`;
}

/* ---------------------------------------------------------------- interviews as the pages show them */

/** One seat on a panel: who sits on it and whether their scorecard is in. */
export interface PanelSeatView {
  person: PersonView;
  /** When their scorecard went in; null while it is still to write. */
  submittedAt: string | null;
}

/** The viewer's own seat: a scorecard still to write, one submitted, or none (not on the panel). */
export type MySeat = "open" | "submitted" | null;

export interface InterviewView {
  id: string;
  applicationId: string;
  requisitionId: string;
  candidateId: string;
  candidateName: string;
  jobTitle: string;
  kind: InterviewKind;
  startsAt: string;
  endsAt: string;
  mode: InterviewMode;
  /** The office of an interview there; null for a video call. */
  locationId: string | null;
  location: string | null;
  meetingLink: string | null;
  status: InterviewStatus;
  cancelReason: string | null;
  /** Who sits on the panel. A panelist sees only their own seat's submitted time: the others read null. */
  panel: PanelSeatView[];
  mySeat: MySeat;
  /** Who scheduled it. */
  scheduledBy: string;
  version: number;
}

/** An interview as the API sends it, as the pages show it. Panel seats carry no tile colour, so their tiles are neutral. */
export function toInterviewView(source: Interview): InterviewView {
  return {
    id: source.id,
    applicationId: source.application_id,
    requisitionId: source.requisition_id,
    candidateId: source.candidate_id,
    candidateName: source.candidate_name,
    jobTitle: source.job_title,
    kind: source.kind,
    startsAt: source.starts_at,
    endsAt: source.ends_at,
    mode: source.mode,
    locationId: source.location?.id ?? null,
    location: source.location?.name ?? null,
    meetingLink: source.meeting_link,
    status: source.status,
    cancelReason: source.cancel_reason,
    panel: source.panel.map((seat) => ({
      person: { id: seat.employee_id, name: seat.name, tileColor: "", title: seat.title, department: null },
      submittedAt: seat.submitted_at,
    })),
    mySeat: source.my_seat,
    scheduledBy: source.scheduled_by.name,
    version: source.version,
  };
}

/** The interviews of one company day. */
export interface InterviewDay {
  date: string;
  interviews: InterviewView[];
}

function byDay(interviews: readonly InterviewView[]): InterviewDay[] {
  const days: InterviewDay[] = [];
  for (const interview of interviews) {
    const date = companyDateOf(interview.startsAt);
    const last = days.at(-1);
    if (last?.date === date) {
      last.interviews.push(interview);
    } else {
      days.push({ date, interviews: [interview] });
    }
  }
  return days;
}

function soonestFirst(a: InterviewView, b: InterviewView): number {
  return Date.parse(a.startsAt) - Date.parse(b.startsAt) || a.candidateName.localeCompare(b.candidateName);
}

function latestFirst(a: InterviewView, b: InterviewView): number {
  return Date.parse(b.startsAt) - Date.parse(a.startsAt) || a.candidateName.localeCompare(b.candidateName);
}

/**
 * Interviews by company day: those not over yet (the one under way
 * included) soonest first, then those that are over, latest first.
 */
export function groupInterviews(interviews: readonly InterviewView[], now: number): { upcoming: InterviewDay[]; past: InterviewDay[] } {
  const isOver = (interview: InterviewView) => Date.parse(interview.endsAt) <= now;
  const upcoming = interviews.filter((interview) => !isOver(interview)).sort(soonestFirst);
  const past = interviews.filter(isOver).sort(latestFirst);
  return { upcoming: byDay(upcoming), past: byDay(past) };
}

/** "Today, Thu 10 Dec", "Tomorrow, Fri 11 Dec", "Mon 14 Dec", or "Mon 4 Jan 2027" in another year. */
export function dayHeading(date: string, today: string): string {
  const relative = date === today ? "Today" : date === addDays(today, 1) ? "Tomorrow" : date === addDays(today, -1) ? "Yesterday" : null;
  const day = yearOf(date) === yearOf(today) ? formatDayShort(date) : `${formatDayShort(date)} ${yearOf(date)}`;
  return relative ? `${relative}, ${day}` : day;
}

/** A word about where an interview stands for the viewer. */
export interface InterviewBadge {
  label: string;
  tone: Tone;
}

/**
 * Cancelled; under way now; the viewer's scorecard due (the interview is
 * over and their seat is open) or in; completed. Null for an upcoming
 * interview with nothing to say yet.
 */
export function interviewBadge(interview: InterviewView, now: number): InterviewBadge | null {
  if (interview.status === "cancelled") {
    return { label: "Cancelled", tone: "neutral" };
  }
  if (interview.mySeat === "submitted") {
    return { label: "Scorecard in", tone: "success" };
  }
  const started = Date.parse(interview.startsAt) <= now;
  const over = Date.parse(interview.endsAt) <= now;
  if (interview.mySeat === "open" && over) {
    return { label: "Scorecard due", tone: "warning" };
  }
  if (started && !over) {
    return { label: "Under way", tone: "brand" };
  }
  return interview.status === "completed" ? { label: "Completed", tone: "success" } : null;
}

/** "2 of 3 scorecards in". */
export function scorecardsIn(interview: InterviewView): string {
  const done = interview.panel.filter((seat) => seat.submittedAt !== null).length;
  return `${done} of ${interview.panel.length} ${interview.panel.length === 1 ? "scorecard" : "scorecards"} in`;
}

/* ---------------------------------------------------------------- the API */

/** A reason for cancelling, as the API keeps it. */
export const CANCEL_REASON_MAX = 500;

/** Interviews come in pages of at most this many. */
const PAGE_LIMIT = 100;
/** A list reads at most this many pages: past that, it shows its first part. */
const MAX_PAGES = 10;

/** Every page of a list of interviews from `cursor` on, by start, earliest first. */
async function interviewPages(params: InterviewsParams, cursor: string | null, pagesLeft: number, signal: AbortSignal): Promise<Interview[]> {
  const page = await unwrap(api.GET("/recruiting/interviews", { params: { query: { ...params, cursor, limit: PAGE_LIMIT } }, signal }));
  if (page.next_cursor === null || pagesLeft <= 1) {
    return page.items;
  }
  return [...page.items, ...(await interviewPages(params, page.next_cursor, pagesLeft - 1, signal))];
}

/** The viewer's interviews ("mine") or, with recruiting.read, everyone's ("all"), starting from `from`. */
export function interviewsOptions(params: InterviewsParams) {
  return queryOptions({
    queryKey: queryKeys.recruiting.interviews(params),
    queryFn: async ({ signal }) => (await interviewPages(params, null, MAX_PAGES, signal)).map(toInterviewView),
  });
}

/** One interview, with its panel and the viewer's seat; 404 for anyone who may not see it. */
export function interviewOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.interview(id),
    queryFn: async ({ signal }) =>
      toInterviewView(await unwrap(api.GET("/recruiting/interviews/{interview_id}", { params: { path: { interview_id: id } }, signal }))),
  });
}

/** One application's interviews the viewer may see, earliest first. */
export function applicationInterviewsOptions(applicationId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.applicationInterviews(applicationId),
    queryFn: async ({ signal }) =>
      (
        await unwrap(api.GET("/recruiting/applications/{application_id}/interviews", { params: { path: { application_id: applicationId } }, signal }))
      ).map(toInterviewView),
  });
}

/** Schedules an interview for an application; the panel is invited. */
export async function scheduleInterview(applicationId: string, body: InterviewCreateBody, idempotencyKey: string): Promise<InterviewView> {
  const saved = await unwrap(
    api.POST("/recruiting/applications/{application_id}/interviews", {
      params: { path: { application_id: applicationId }, header: { "Idempotency-Key": idempotencyKey } },
      body,
    }),
  );
  return toInterviewView(saved);
}

/** Moves an interview, or changes its mode, office or panel, against the version the form was opened on. */
export async function rescheduleInterview(interview: Pick<InterviewView, "id" | "version">, body: InterviewSlotBody): Promise<InterviewView> {
  const saved = await unwrap(
    api.PATCH("/recruiting/interviews/{interview_id}", {
      params: { path: { interview_id: interview.id }, header: { "If-Match": ifMatch(interview.version) } },
      body,
    }),
  );
  return toInterviewView(saved);
}

/** Cancels an interview; the panel and the candidate are told why. */
export async function cancelInterview(interview: Pick<InterviewView, "id" | "version">, reason: string): Promise<InterviewView> {
  const saved = await unwrap(
    api.POST("/recruiting/interviews/{interview_id}/cancel", {
      params: { path: { interview_id: interview.id }, header: { "If-Match": ifMatch(interview.version) } },
      body: { reason },
    }),
  );
  return toInterviewView(saved);
}

/** After an interview changed: every interview list and interview, the application (and its timeline) and the boards' cards. */
export async function interviewsChanged(queryClient: QueryClient, applicationId: string): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allInterviews }),
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.application(applicationId) }),
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allPipelines }),
  ]);
}
