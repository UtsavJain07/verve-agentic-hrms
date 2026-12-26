import type { Screening } from "./screening";

/*
 * Blind mode, per job: screenings of the job never see who the applicants
 * are, and the screening pages show labels such as "Candidate 07", the
 * redacted resume and no file. The API applies it; these pages only show
 * what it returns. The pipeline board and the candidate drawer stay named,
 * because moves, interviews and offers need to know who someone is.
 */

/** The switch's label, word for word. */
export const BLIND_LABEL = "Blind mode: hide names, contact details, colleges and gendered words";

/** Under the switch while blind mode is on. */
export const BLIND_ON_NOTE =
  "Applicants show as labels such as “Candidate 07”, resumes show without names, contact details, colleges or gendered words, and the files are hidden. The next screening never sees who they are.";

/** Under the switch while blind mode is off. */
export const BLIND_OFF_NOTE = "Turn it on before screening to keep who applicants are out of the AI's view and yours.";

/** "Blind mode turned on" or "… off", for the toast after a change. */
export function blindChangedText(blind: boolean): string {
  return `Blind mode turned ${blind ? "on" : "off"}`;
}

/** Whether `name` is a blind label such as "Candidate 07" rather than a person's name. */
export function isCandidateLabel(name: string): boolean {
  return /^Candidate \d+$/.test(name);
}

/**
 * Whether a scorecard is shown blind: the API leaves out the resume (and so
 * its file) whenever the job screens blind.
 */
export function shownBlind(screening: Pick<Screening, "resume_id">): boolean {
  return screening.resume_id === null;
}
