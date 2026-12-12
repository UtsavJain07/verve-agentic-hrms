import { z } from "@/lib/zod";

/*
 * Skills are typed as one comma-separated line ("Python, SQL, Hiring") and
 * stored as a list. The limits match the API's.
 */

export const MAX_SKILLS = 30;
export const MAX_SKILL_LENGTH = 50;

/** "React, SQL , react," → ["React", "SQL"]: trimmed, blanks dropped, repeats (in any case) dropped. */
export function parseSkills(text: string): string[] {
  const seen = new Set<string>();
  const skills: string[] = [];
  for (const piece of text.split(",")) {
    const skill = piece.trim();
    const key = skill.toLowerCase();
    if (skill !== "" && !seen.has(key)) {
      seen.add(key);
      skills.push(skill);
    }
  }
  return skills;
}

/** A form field for a skills line, checked against the API's limits. */
export function skillsField() {
  return z
    .string()
    .refine((text) => parseSkills(text).length <= MAX_SKILLS, `List up to ${MAX_SKILLS} skills.`)
    .refine(
      (text) => parseSkills(text).every((skill) => skill.length <= MAX_SKILL_LENGTH),
      `Keep each skill to ${MAX_SKILL_LENGTH} characters or fewer.`,
    );
}
