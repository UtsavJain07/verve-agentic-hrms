import { describe, expect, it } from "vitest";

import { toChunkViews, toContentView, toDocumentView, toVersionView } from "@/lib/knowledge/mappers";
import {
  documentFieldFor,
  documentFileProblem,
  documentFormSchema,
  emptyDocumentForm,
  emptyVersionForm,
  titleFromFileName,
  toDocumentFields,
  toVersionFields,
  uploadFormData,
  versionFormSchema,
} from "@/lib/knowledge/upload-form";

import { chunkSource, contentSource, documentSource, versionSource } from "../../support/knowledge";

const TODAY = "2026-10-26";

function file(name: string, size = 120): File {
  return new File(["x".repeat(size)], name, { type: "text/markdown" });
}

describe("the file", () => {
  it("must be a PDF, a Word file, Markdown or text, not empty and at most 5 MB", () => {
    expect(documentFileProblem(file("policy.md"))).toBeNull();
    expect(documentFileProblem(file("POLICY.PDF"))).toBeNull();
    expect(documentFileProblem(null)).toBe("Choose the file to upload.");
    expect(documentFileProblem(file("policy.doc"))).toMatch(/^Choose a PDF/);
    expect(documentFileProblem(file("policy.txt", 0))).toMatch(/empty/);
    expect(documentFileProblem(file("policy.txt", 5 * 1024 * 1024 + 1))).toMatch(/larger than 5 MB/);
  });

  it("gives the policy a title from its name", () => {
    expect(titleFromFileName("desk_booking-policy.md")).toBe("Desk booking policy");
    expect(titleFromFileName("parking.v2.docx")).toBe("Parking v2");
    expect(titleFromFileName("notes")).toBe("Notes");
    expect(titleFromFileName(`${"a".repeat(200)}.txt`)).toHaveLength(160);
  });
});

describe("the new policy form", () => {
  it("starts with everyone as the audience and today as the date", () => {
    expect(emptyDocumentForm(TODAY)).toMatchObject({ roles: [], department_ids: [], location_ids: [], effective_from: TODAY, category: "general" });
  });

  it("checks the title, the date and the note", () => {
    const result = documentFormSchema.safeParse({ ...emptyDocumentForm(TODAY), title: "ab", effective_from: "2026-02-30", change_note: "x".repeat(501) });
    expect(result.success).toBe(false);
    const fields = result.success ? [] : result.error.issues.map((issue) => issue.path.join("."));
    expect(fields.sort()).toEqual(["change_note", "effective_from", "title"]);
  });

  it("sends the audience as repeated fields, the roles in order, and the file last", () => {
    const values = documentFormSchema.parse({
      ...emptyDocumentForm(TODAY),
      title: " Desk booking policy ",
      category: "office",
      roles: ["hr", "manager"],
      department_ids: ["dept-eng", "dept-ops"],
      owner: { id: "emp-meera-iyer", name: "Meera Iyer", code: "VRV-0003", title: "HR Lead", tile_color: "#3c8c64" },
    });
    const fields = toDocumentFields(values);
    expect(fields).toMatchObject({ title: "Desk booking policy", audience_roles: ["manager", "hr"], change_note: null, owner_id: "emp-meera-iyer" });
    const form = uploadFormData(fields, file("desk.md"));
    expect(form.getAll("audience_roles")).toEqual(["manager", "hr"]);
    expect(form.getAll("audience_department_ids")).toEqual(["dept-eng", "dept-ops"]);
    expect(form.has("audience_location_ids")).toBe(false);
    expect(form.has("change_note")).toBe(false);
    expect((form.get("file") as File).name).toBe("desk.md");
    expect([...form.keys()].at(-1)).toBe("file");
  });

  it("finds the form field an API problem names", () => {
    expect(documentFieldFor("audience_roles")).toBe("roles");
    expect(documentFieldFor("owner_id")).toBe("owner");
    expect(documentFieldFor("file")).toBe("file");
    expect(documentFieldFor("doc_key")).toBeNull();
  });
});

describe("the new version form", () => {
  it("takes effect today or later, and after the version in force", () => {
    const schema = versionFormSchema(TODAY, "2026-10-26");
    expect(schema.safeParse({ ...emptyVersionForm(TODAY), effective_from: "2026-11-01" }).success).toBe(true);
    const early = schema.safeParse({ ...emptyVersionForm(TODAY), effective_from: "2026-10-01" });
    expect(early.success ? [] : early.error.issues.map((issue) => issue.message)).toContain("Choose today or a later date.");
    const sameDay = schema.safeParse(emptyVersionForm(TODAY));
    expect(sameDay.success ? [] : sameDay.error.issues.map((issue) => issue.message)).toEqual([
      "Choose a date after 26 October 2026, when the version in force took effect.",
    ]);
    expect(versionFormSchema(TODAY, null).safeParse(emptyVersionForm(TODAY)).success).toBe(true);
  });

  it("keeps the title unless it is changed", () => {
    const values = versionFormSchema(TODAY, null).parse({ title: "", effective_from: "2026-11-01", change_note: "Adds visitor desks." });
    expect(toVersionFields(values)).toEqual({ effective_from: "2026-11-01", change_note: "Adds visitor desks.", title: null });
    const form = uploadFormData(toVersionFields(values), file("desk-v2.md"));
    expect(form.has("title")).toBe(false);
    expect(form.get("change_note")).toBe("Adds visitor desks.");
  });
});

describe("the API's answers", () => {
  it("become the pages' views", () => {
    const document = toDocumentView(documentSource({ archived_at: "2026-10-01T00:00:00Z" }));
    expect(document).toMatchObject({ docKey: "desk-booking-policy", archived: true, owner: { name: "Meera Iyer" }, version: 3 });
    const version = toVersionView(versionSource({ ingest_counts: { blocks: 9 } }));
    expect(version.counts).toEqual({ blocks: 9, chunks: null, embedded: null, tokens: null, parseMs: null, chunkMs: null, embedMs: null });
  });

  it("put passages in reading order with their offsets as string indices", () => {
    const content = toContentView(contentSource([{ kind: "paragraph", text: "Mugs ☕ and bottles 🥤 stay at the desk. Bags go in the lockers." }]));
    const second = chunkSource(content.text, 1, "Bags", "lockers.");
    // The API counts the bottle as one character, one fewer than the string index.
    const fromApi = { ...second, char_start: second.char_start - 1, char_end: second.char_end - 1 };
    const first = chunkSource(content.text, 0, "Mugs", "desk.");
    const [a, b] = toChunkViews([fromApi, first], content.text);
    expect(a?.ordinal).toBe(0);
    expect(b && content.text.slice(b.start, b.end)).toBe("Bags go in the lockers.");
  });
});
