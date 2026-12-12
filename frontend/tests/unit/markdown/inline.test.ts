import { describe, expect, it } from "vitest";

import { inlineText, parseInline, safeHref, type Inline } from "@/lib/markdown/inline";

const text = (value: string): Inline => ({ kind: "text", text: value });
const em = (...children: Inline[]): Inline => ({ kind: "emphasis", children });
const strong = (...children: Inline[]): Inline => ({ kind: "strong", children });
const code = (value: string): Inline => ({ kind: "code", text: value });

describe("emphasis", () => {
  it("reads bold and italic with either marker", () => {
    expect(parseInline("**bold** and *italic*")).toEqual([strong(text("bold")), text(" and "), em(text("italic"))]);
    expect(parseInline("__bold__ and _italic_")).toEqual([strong(text("bold")), text(" and "), em(text("italic"))]);
  });

  it("nests emphasis inside strong and strong inside emphasis", () => {
    expect(parseInline("**bold *and italic* text**")).toEqual([strong(text("bold "), em(text("and italic")), text(" text"))]);
    expect(parseInline("*italic **and bold** text*")).toEqual([em(text("italic "), strong(text("and bold")), text(" text"))]);
    expect(parseInline("***both***")).toEqual([em(strong(text("both")))]);
  });

  it("keeps underscores inside words as text", () => {
    expect(parseInline("snake_case_name and __init__")).toEqual([text("snake_case_name and "), strong(text("init"))]);
  });

  it("keeps markers that are never closed, or that face a space, as text", () => {
    expect(parseInline("**not closed")).toEqual([text("**not closed")]);
    expect(parseInline("a * b * c")).toEqual([text("a * b * c")]);
    expect(parseInline("*one **two")).toEqual([text("*one **two")]);
    expect(parseInline("2 * 3 = 6 and 5*")).toEqual([text("2 * 3 = 6 and 5*")]);
  });

  it("follows the rule of three, so mismatched runs do not pair", () => {
    expect(inlineText(parseInline("*foo**bar*"))).toBe("foo**bar");
    expect(parseInline("*foo**bar*")).toEqual([em(text("foo**bar"))]);
  });

  it("takes an escaped marker literally", () => {
    expect(parseInline("\\*not italic\\*")).toEqual([text("*not italic*")]);
    expect(parseInline("a \\ b")).toEqual([text("a \\ b")]);
  });
});

describe("inline code", () => {
  it("shows its contents literally", () => {
    expect(parseInline("run `**not bold**` now")).toEqual([text("run "), code("**not bold**"), text(" now")]);
    expect(parseInline("`` a ` b ``")).toEqual([code("a ` b")]);
  });

  it("leaves an unclosed backtick as text", () => {
    expect(parseInline("a `b c")).toEqual([text("a `b c")]);
    expect(parseInline("``a`")).toEqual([text("``a`")]);
  });

  it("wins over links and emphasis that cross it", () => {
    expect(parseInline("*a `*` b*")).toEqual([em(text("a "), code("*"), text(" b"))]);
    expect(parseInline("[a `](x)` b")).toEqual([text("[a "), code("](x)"), text(" b")]);
  });
});

describe("links", () => {
  it("links https and mailto addresses", () => {
    expect(parseInline("See [the policy](https://example.com/policy).")).toEqual([
      text("See "),
      { kind: "link", href: "https://example.com/policy", children: [text("the policy")] },
      text("."),
    ]);
    expect(parseInline("[Write to HR](mailto:hr@example.com)")).toEqual([
      { kind: "link", href: "mailto:hr@example.com", children: [text("Write to HR")] },
    ]);
  });

  it("allows emphasis inside link text and balanced brackets in the address", () => {
    expect(parseInline("[**Big** news](https://example.com/a_(b))")).toEqual([
      { kind: "link", href: "https://example.com/a_(b)", children: [strong(text("Big")), text(" news")] },
    ]);
  });

  it("shows links to anything else exactly as written", () => {
    for (const source of [
      "[click](javascript:alert(1))",
      "[click](JavaScript:alert(1))",
      "[click](data:text/html;base64,PHNjcmlwdD4=)",
      "[click](http://example.com)",
      "[click](/app/people)",
      "[click](//evil.example.com)",
      "[click](&#106;avascript:alert(1))",
      "[click](vbscript:msgbox(1))",
      "[](https://example.com)",
      "![chart](https://example.com/chart.png)",
    ]) {
      const parsed = parseInline(source);
      expect(parsed.some((inline) => inline.kind === "link"), source).toBe(false);
      expect(inlineText(parsed)).toBe(source);
    }
  });

  it("never nests a link inside another", () => {
    const parsed = parseInline("[a [b](https://example.com/b) c](https://example.com/c)");
    expect(parsed.filter((inline) => inline.kind === "link")).toHaveLength(1);
    expect(inlineText(parsed)).toBe("[a b c](https://example.com/c)");
  });

  it("leaves brackets without an address as text", () => {
    expect(parseInline("[not a link] and [also](not closed")).toEqual([text("[not a link] and [also](not closed")]);
  });
});

describe("safeHref", () => {
  it("lets through absolute https and mailto addresses, normalised", () => {
    expect(safeHref("https://example.com")).toBe("https://example.com/");
    expect(safeHref("HTTPS://Example.com/a?b=c#d")).toBe("https://example.com/a?b=c#d");
    expect(safeHref("mailto:people@example.com")).toBe("mailto:people@example.com");
  });

  it("refuses every other scheme, relative addresses and hidden characters", () => {
    for (const url of [
      "javascript:alert(1)",
      " javascript:alert(1)",
      "java\tscript:alert(1)",
      "java\nscript:alert(1)",
      "data:text/html,<script>alert(1)</script>",
      "http://example.com",
      "ftp://example.com",
      "/relative",
      "//example.com",
      "https://exa mple.com",
      "https:\u0000//example.com",
      "",
    ]) {
      expect(safeHref(url), url).toBeNull();
    }
  });
});

describe("hostile and very long input", () => {
  it("handles 20,000 stray markers quickly and keeps every character", () => {
    for (const source of ["*".repeat(20_000), "_".repeat(20_000), "[".repeat(20_000), "`".repeat(19_999), "](".repeat(10_000), "*a ".repeat(6_000)]) {
      const started = performance.now();
      const parsed = parseInline(source);
      expect(performance.now() - started, source.slice(0, 12)).toBeLessThan(1_000);
      expect(inlineText(parsed).replaceAll("*", "").length).toBe(source.replaceAll("*", "").length);
    }
  });

  it("handles thousands of nested and alternating runs in linear time", () => {
    const nested = `${"*a ".repeat(3_000)}b${" c*".repeat(3_000)}`;
    const alternating = "**a* ".repeat(4_000);
    for (const source of [nested, alternating, "[a](".repeat(5_000)]) {
      const started = performance.now();
      const words = inlineText(parseInline(source));
      expect(performance.now() - started).toBeLessThan(1_000);
      expect(words.replace(/[*\s]/g, "")).toBe(source.replace(/[*\s]/g, ""));
    }
  });
});
