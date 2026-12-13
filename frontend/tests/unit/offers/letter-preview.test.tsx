import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LetterPreview } from "@/components/recruiting/offers/letter-preview";

import { escapeMarkdown, offerLetter } from "../../support/interviews";

function renderLetter(letter: string, sent = false) {
  render(<LetterPreview letter={letter} sent={sent} />);
  return screen.getByRole("article", { name: "Offer letter" });
}

/** The letter's paragraph that starts with "Dear". */
function greeting(article: HTMLElement): string {
  return within(article).getByText(/^Dear /).textContent ?? "";
}

describe("the offer letter preview", () => {
  it("shows the letter as the API wrote it, with its merged values as plain text", () => {
    const article = renderLetter(offerLetter("Devika Rao"));
    expect(within(article).getByRole("heading", { level: 3 }).textContent).toBe("Offer of employment");
    expect(greeting(article)).toBe("Dear Devika Rao,");
    expect(article.querySelector("strong")?.textContent).toBe("Backend Engineer");
    expect(within(article).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Annual CTC: ₹18,50,000", "Office: Bengaluru"]);
    within(article).getByText("Please let us know by 17 December 2026.");
    expect(article.textContent).not.toContain("\\");
  });

  it("says whether the letter can still change", () => {
    expect(renderLetter(offerLetter("Devika Rao"), true).textContent).toContain("The letter as sent. A sent letter never changes.");
  });

  it("says a draft's letter is the one last saved", () => {
    expect(renderLetter(offerLetter("Devika Rao")).textContent).toContain("The letter as last saved. Save your changes to see them here.");
  });

  it("shows a name holding a link as the text it is", () => {
    const article = renderLetter(offerLetter("[x](javascript:alert(1))"));
    expect(greeting(article)).toBe("Dear [x](javascript:alert(1)),");
    expect(article.querySelectorAll("a")).toHaveLength(0);
  });

  it("never links anywhere but https: and mailto:, even should a value arrive unescaped", () => {
    const article = renderLetter("Dear [x](javascript:alert(1)) and [y](data:text/html,hi), see [the handbook](https://example.com/handbook).");
    const links = article.querySelectorAll("a");
    expect([...links].map((link) => link.getAttribute("href"))).toEqual(["https://example.com/handbook"]);
    expect(article.textContent).toContain("[x](javascript:alert(1))");
  });

  it("shows raw HTML as text, never as elements", () => {
    const article = renderLetter(offerLetter('<b>Devika</b> <img src="x" onerror="alert(1)">'));
    expect(greeting(article)).toBe('Dear <b>Devika</b> <img src="x" onerror="alert(1)">,');
    expect(article.querySelector("b")).toBeNull();
    expect(article.querySelector("img")).toBeNull();
  });

  it("has no raw HTML at all, even should a value arrive unescaped", () => {
    const article = renderLetter("<script>alert(1)</script>");
    expect(article.querySelector("script")).toBeNull();
    expect(article.textContent).toContain("<script>alert(1)</script>");
  });

  it("shows Markdown and merge fields in a value as written", () => {
    const article = renderLetter(offerLetter("**Devika** {{company_name}} _Rao_ `code`"));
    expect(greeting(article)).toBe("Dear **Devika** {{company_name}} _Rao_ `code`,");
    expect([...article.querySelectorAll("strong")].map((bold) => bold.textContent)).toEqual(["Backend Engineer"]);
    expect(article.querySelector("em")).toBeNull();
    expect(article.querySelector("code")).toBeNull();
  });

  it("keeps a value on its own line, so it cannot start a heading, list or quote", () => {
    const article = renderLetter(offerLetter("Devika\n### Rao\n- one\n> two"));
    expect(greeting(article)).toBe("Dear Devika ### Rao - one > two,");
    expect(within(article).getAllByRole("heading").map((heading) => heading.textContent)).toEqual(["Offer of employment"]);
    expect(article.querySelector("blockquote")).toBeNull();
    expect(within(article).getAllByRole("listitem")).toHaveLength(2);
  });

  it("escapes as the API does: a backslash before punctuation, newlines as spaces", () => {
    expect(escapeMarkdown("[x](y)\n<b>")).toBe("\\[x\\]\\(y\\) \\<b\\>");
    expect(escapeMarkdown("Devika Rao")).toBe("Devika Rao");
  });
});
