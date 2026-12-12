import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Markdown } from "@/lib/markdown/render";

function show(source: string): HTMLElement {
  const { container } = render(<Markdown source={source} />);
  return container.firstElementChild as HTMLElement;
}

describe("Markdown", () => {
  it("renders the whole subset as elements", () => {
    const root = show(
      [
        "### Office move",
        "#### When",
        "We move on **Monday**, *not* Sunday. Bring `badge` cards.",
        "",
        "- Pack your desk",
        "- Label boxes",
        "",
        "1. Leave",
        "2. Arrive",
        "",
        "> Questions go to [People team](mailto:people@example.com) or [the wiki](https://example.com/move).",
      ].join("\n"),
    );

    expect(screen.getByRole("heading", { level: 3, name: "Office move" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 4, name: "When" })).toBeTruthy();
    expect(root.querySelector("strong")?.textContent).toBe("Monday");
    expect(root.querySelector("em")?.textContent).toBe("not");
    expect(root.querySelector("code")?.textContent).toBe("badge");
    expect([...root.querySelectorAll("ul > li")].map((item) => item.textContent)).toEqual(["Pack your desk", "Label boxes"]);
    expect([...root.querySelectorAll("ol > li")].map((item) => item.textContent)).toEqual(["Leave", "Arrive"]);
    expect(root.querySelector("blockquote")?.textContent).toContain("Questions go to");

    const links = screen.getAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href"), link.getAttribute("rel")])).toEqual([
      ["People team", "mailto:people@example.com", "noopener noreferrer"],
      ["the wiki", "https://example.com/move", "noopener noreferrer"],
    ]);
  });

  it("keeps a numbered list's start and puts tight list text straight into the items", () => {
    const root = show("4. Fourth\n5. Fifth");
    expect(root.querySelector("ol")?.getAttribute("start")).toBe("4");
    expect(root.querySelector("li > p")).toBeNull();
    expect(show("- one\n\n- two").querySelectorAll("li > p")).toHaveLength(2);
  });

  it("shows script tags and raw HTML as text, never as elements", () => {
    const source = '<script>alert("x")</script>\n<img src=x onerror="alert(1)">\n<a href="javascript:alert(1)">click</a>\n<iframe src="https://example.com"></iframe>';
    const root = show(source);

    for (const tag of ["script", "img", "iframe", "a"]) {
      expect(root.querySelector(tag), tag).toBeNull();
    }
    expect(root.textContent).toBe(source);
    expect(root.innerHTML).toContain("&lt;script&gt;");
  });

  it("never links javascript:, data: or other unsafe addresses, and shows them as written", () => {
    const source = "[one](javascript:alert(1)) [two](data:text/html;base64,PHNjcmlwdD4=) [three](JAVASCRIPT:void(0)) [four](http://example.com)";
    const root = show(source);
    expect(root.querySelector("a")).toBeNull();
    expect(root.textContent).toBe(source);
  });

  it("shows images as text", () => {
    const root = show("![logo](https://example.com/logo.png)");
    expect(root.querySelector("img")).toBeNull();
    expect(root.textContent).toBe("![logo](https://example.com/logo.png)");
  });

  it("shows unclosed markers as text and nests emphasis", () => {
    expect(show("**half done and *open").textContent).toBe("**half done and *open");
    const root = show("**Read *every* word**");
    expect(root.querySelector("strong > em")?.textContent).toBe("every");
  });

  it("renders a very long post in one piece", () => {
    const source = `${"Paragraph with **bold**, *italic* and `code`. ".repeat(400)}\n\n${"- item\n".repeat(200)}`;
    const root = show(source);
    expect(root.querySelectorAll("li")).toHaveLength(200);
    expect(root.querySelectorAll("strong")).toHaveLength(400);
  });

  it("never sets raw HTML anywhere in the renderer's code", () => {
    const folder = join(process.cwd(), "src/lib/markdown");
    for (const file of readdirSync(folder)) {
      const code = readFileSync(join(folder, file), "utf8");
      expect(code, file).not.toMatch(/dangerouslySetInnerHTML\s*[=:{]/);
      expect(code, file).not.toMatch(/\.(?:inner|outer)HTML\s*=/);
    }
  });
});
