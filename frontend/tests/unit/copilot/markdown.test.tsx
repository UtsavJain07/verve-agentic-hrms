import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { answerMarkdown, citationNumbers, withMarks, withoutMarkers } from "@/lib/copilot/markdown";
import { renderMarkdown } from "@/lib/markdown/render";

const OPEN = "\uE000";
const CLOSE = "\uE001";
const CARET = "\uE002";

describe("putting Vera's sentences back together as Markdown", () => {
  it("joins the sentences of a paragraph with a space and swaps each marker group for a placeholder", () => {
    expect(answerMarkdown([{ text: "Two people are out [2]." }, { text: "The rota needs five [1][2]." }])).toBe(
      `Two people are out${OPEN}2${CLOSE}. The rota needs five${OPEN}1,2${CLOSE}.`,
    );
  });

  it("starts list items on their own lines, and a blank line between a paragraph and a list", () => {
    expect(answerMarkdown([{ text: "Out next week:" }, { text: "- Arjun Mehta" }, { text: "- Kabir Rao" }, { text: "That leaves six." }])).toBe(
      "Out next week:\n\n- Arjun Mehta\n- Kabir Rao\n\nThat leaves six.",
    );
  });

  it("adds a group for sources a sentence cites without writing markers, and the caret while it streams", () => {
    expect(answerMarkdown([{ text: "The policy says so.", citations: [1, 1] }], true)).toBe(`The policy says so.${OPEN}1${CLOSE}${CARET}`);
  });

  it("drops private-use characters a sentence might carry, and skips empty sentences", () => {
    expect(answerMarkdown([{ text: `Sneaky${OPEN}9${CLOSE} text.` }, { text: "  " }])).toBe("Sneaky9 text.");
  });

  it("reads the numbers of a group once each", () => {
    expect(citationNumbers("[1, 2][2][3]")).toEqual([1, 2, 3]);
  });

  it("strips markers for what is read aloud", () => {
    expect(withoutMarkers("Two people are out [2] this   week [1, 2].")).toBe("Two people are out this week.");
  });
});

describe("drawing the chips where the placeholders ended up", () => {
  it("replaces each placeholder in the rendered Markdown, inside lists and emphasis too", () => {
    const source = answerMarkdown([{ text: "Out next week:" }, { text: "- **Arjun Mehta** [2]" }, { text: "- Kabir Rao [1]" }], true);
    const marked = withMarks(renderMarkdown(source), {
      citation: (numbers, key) => (
        <sup key={key} data-testid="chip">
          {numbers.join(",")}
        </sup>
      ),
      caret: (key) => <span key={key} data-testid="caret" />,
    });
    const { container, getAllByTestId, getByTestId } = render(<div>{marked}</div>);
    expect(getAllByTestId("chip").map((chip) => chip.textContent)).toEqual(["2", "1"]);
    expect(container.querySelector("strong")?.textContent).toBe("Arjun Mehta");
    expect(getByTestId("caret")).toBeTruthy();
    expect(container.textContent).not.toMatch(/[\uE000-\uE002]/);
  });
});
