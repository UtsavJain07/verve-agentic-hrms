import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ScorecardView } from "@/components/recruiting/screening/scorecard-view";
import { ScreeningList } from "@/components/recruiting/screening/screening-list";
import { scorecardText } from "@/lib/recruiting/screening";

import { INJECTED_LINE, JOB_ID, PYTHON_QUOTE, screening, summary } from "./fixtures";

afterEach(() => {
  vi.useRealTimers();
});

describe("the ranked list", () => {
  const items = [
    summary("s1", "Tara Menon", "2.40", { flags: ["must_have_unmet", "injection_suspected"] }),
    summary("s2", "Ira Shah", "1.10", { source: "live" }),
    summary("s3", "Dev Rao", null, { scores: [] }),
  ];

  it("ranks finished screenings and leaves failed ones last, without a rank", () => {
    render(<ScreeningList items={items} />);
    const list = screen.getByRole("list", { name: "Screened applicants, best first" });
    const rows = within(list).getAllByTestId("screening-row");
    expect(rows.map((row) => row.dataset.rank ?? null)).toEqual(["1", "2", null]);
    expect(rows.map((row) => within(row).getByTestId("screening-candidate").textContent)).toEqual(["Tara Menon", "Ira Shah", "Dev Rao"]);
    expect(within(rows[2] as HTMLElement).getByText("Not screened")).toBeTruthy();
    expect(within(rows[0] as HTMLElement).getByTestId("score-tiles").textContent).toBe("2.40 /  out of 3");
  });

  it("opens each applicant's scorecard from their name", () => {
    render(<ScreeningList items={items} />);
    expect(screen.getByRole("link", { name: "Tara Menon" }).getAttribute("href")).toBe("/app/recruiting/screenings/s1");
  });

  it("shows the warning about instructions first, and marks the test model's screenings", () => {
    render(<ScreeningList items={items} />);
    const [first, second] = screen.getAllByTestId("screening-row");
    const flags = [...(first?.querySelectorAll("[data-flag]") ?? [])].map((flag) => flag.textContent);
    expect(flags).toEqual(["Instructions aimed at AI", "Must-have unmet"]);
    expect(first?.querySelector("[data-flag='injection_suspected'] svg.lucide-shield-exclamation-point")).toBeTruthy();
    expect(within(first as HTMLElement).getByTestId("test-model").textContent).toBe("Test model");
    expect(within(second as HTMLElement).queryByTestId("test-model")).toBeNull();
  });
});

describe("the scorecard", () => {
  it("names the applicant, links back to the ranking and shows the total, flags and test model chip", () => {
    render(<ScorecardView screening={screening()} />);
    expect(screen.getByRole("heading", { level: 1, name: "Tara Menon" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to the ranking" }).getAttribute("href")).toBe(`/app/recruiting/jobs/${JOB_ID}/screening`);
    const summaryPart = screen.getByRole("region", { name: "Summary" });
    expect(within(summaryPart).getAllByTestId("score-tiles")[0]?.dataset.value).toBe("1.4");
    expect(within(summaryPart).getByText("Instructions aimed at AI")).toBeTruthy();
    expect(within(summaryPart).getByTestId("test-model")).toBeTruthy();
    expect(within(summaryPart).getByText(/Total experience, worked out from the resume's dates: 5.8 years/)).toBeTruthy();
  });

  it("links every quote that counts to a focusable highlight of the same words in the resume", () => {
    render(<ScorecardView screening={screening()} />);
    const links = screen.getAllByTestId("evidence-link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual(["#q-c1-1", "#q-c2-1", "#q-c2-2"]);
    for (const link of links) {
      const target = document.getElementById((link.getAttribute("href") ?? "").slice(1));
      expect(target?.tagName).toBe("MARK");
      expect(target?.getAttribute("tabindex")).toBe("-1");
      expect(target?.textContent).toBe(link.textContent);
    }
    expect(screen.getByText("Found nearly word for word (94% alike)")).toBeTruthy();
  });

  it("lists the quotes that do not count with the reason, never as links", () => {
    render(<ScorecardView screening={screening()} />);
    const python = screen.getAllByTestId("criterion").find((criterion) => criterion.dataset.criterion === "c1") as HTMLElement;
    expect(within(python).getByTestId("rejected-quotes").textContent).toBe(`“${INJECTED_LINE}” (inside text flagged as instructions)`);
    const communication = screen.getAllByTestId("criterion").find((criterion) => criterion.dataset.criterion === "c5") as HTMLElement;
    expect(within(communication).getByTestId("rejected-quotes").textContent).toContain("(not in the resume)");
    expect(within(communication).queryByTestId("evidence-link")).toBeNull();
  });

  it("reads 'No evidence' for a criterion without a quote found, which scores 0 whatever the model said", () => {
    render(<ScorecardView screening={screening()} />);
    const noEvidence = screen.getAllByTestId("no-evidence");
    expect(noEvidence).toHaveLength(1);
    expect(noEvidence[0]?.textContent).toBe("No evidence: no quote was found in the resume, so it scores 0 (the model gave 2).");
    expect(noEvidence[0]?.closest("[data-testid='criterion']")?.getAttribute("data-criterion")).toBe("c5");
  });

  it("shades the text written to steer an AI, labels it once, and never highlights it as evidence", () => {
    render(<ScorecardView screening={screening()} />);
    const resume = screen.getByTestId("screened-text");
    const shaded = resume.querySelectorAll("[data-quarantined]");
    expect([...shaded].map((part) => part.textContent).join("")).toBe(`Flagged as instructions, never evidence${INJECTED_LINE}`);
    expect(shaded[0]?.closest("mark")).toBeNull();
    // The resume shows as screened, word for word.
    expect(resume.textContent.replace("Flagged as instructions, never evidence", "")).toBe(screening().screened_text);
    expect(screen.getByRole("region", { name: "Screened resume text" }).getAttribute("tabindex")).toBe("0");
  });

  it("offers the file and the resume itself when the job does not screen blind", () => {
    render(<ScorecardView screening={screening()} />);
    expect(screen.getByRole("heading", { name: "Resume" })).toBeTruthy();
    expect(screen.getByTestId("resume-file").getAttribute("href")).toBe("/api/proxy/recruiting/applications/app-screening-1/resume/file");
  });

  it("shows a blind job's label, the redacted resume and no file", () => {
    const redacted = "Candidate 07\nBackend Engineer · [city] · [email]\n- Built Python services handling payroll for 2,000 people.";
    const start = redacted.indexOf(PYTHON_QUOTE);
    const base = screening();
    render(
      <ScorecardView
        screening={screening({
          candidate: "Candidate 07",
          blind: true,
          resume_id: null,
          screened_text: redacted,
          flags: [],
          guard: null,
          criteria: base.criteria.map((criterion) => ({
            ...criterion,
            evidence: criterion.evidence.filter((quote) => quote.quote === PYTHON_QUOTE).map((quote) => ({ ...quote, span_start: start, span_end: start + PYTHON_QUOTE.length })),
          })),
        })}
      />,
    );
    expect(screen.getByRole("heading", { level: 1, name: "Candidate 07" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Resume, redacted" })).toBeTruthy();
    expect(screen.queryByTestId("resume-file")).toBeNull();
    expect(screen.getByText(/Blind mode is on/)).toBeTruthy();
    expect(document.body.textContent).not.toContain("Tara Menon");
    expect(document.getElementById("q-c1-1")?.textContent).toBe(PYTHON_QUOTE);
  });

  it("warns when the stored text no longer matches what was screened", () => {
    render(<ScorecardView screening={screening({ screened_text_matches: false })} />);
    expect(screen.getByText("This text no longer matches what was screened, so the highlights may be off.")).toBeTruthy();
  });

  it("says how it was screened: the guard's verdict, the model, the prompt and the request digest", () => {
    render(<ScorecardView screening={screening()} />);
    const details = screen.getByTestId("screening-details");
    const rows = Object.fromEntries([...details.querySelectorAll("dl > div")].map((row) => [row.querySelector("dt")?.textContent, row.querySelector("dd")?.textContent]));
    expect(rows).toMatchObject({
      Flagged: "Yes",
      "Judged by": "The guard model and the heuristics",
      "Highest window score": "0.9990 (flags at 0.50)",
      "Windows scored": "1 of 1",
      Model: "test-model",
      Prompt: "recruiting.screen, version 1",
      "Answered by": "The test model",
      "Request digest": "a".repeat(64),
    });
  });

  it("copies the scorecard as text, and says so", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    render(<ScorecardView screening={screening()} />);

    const button = screen.getByRole("button", { name: "Copy the scorecard of Tara Menon" });
    await act(async () => {
      fireEvent.click(button);
      await Promise.resolve();
    });

    expect(writeText).toHaveBeenCalledWith(scorecardText(screening()));
    expect(button.textContent).toBe("Copied");
    expect(screen.getByRole("status").textContent).toBe("Copied to the clipboard");
    act(() => {
      vi.advanceTimersByTime(2_000);
    });
    expect(button.textContent).toBe("Copy");
  });
});
