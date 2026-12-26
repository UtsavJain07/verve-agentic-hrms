import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CopyButton } from "@/components/analytics/copy-sql-button";
import { SqlView } from "@/components/analytics/sql-view";

const SQL = "SELECT department, sum(leavers) AS leavers FROM analytics.attrition_monthly WHERE month >= DATE '2026-04-01' LIMIT 1000";

function stubClipboard(writeText: (text: string) => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
}

afterEach(() => {
  Reflect.deleteProperty(navigator, "clipboard");
  vi.useRealTimers();
});

describe("SqlView", () => {
  it("hides the statement behind Show SQL, laid out a clause per line, every word kept", () => {
    render(<SqlView sql={SQL} />);
    const details = screen.getByTestId("sql-view");
    expect(details.hasAttribute("open")).toBe(false);
    screen.getByText("Show SQL");
    const text = screen.getByTestId("sql-text").textContent ?? "";
    expect(text.split("\n")).toEqual([
      "SELECT department, sum(leavers) AS leavers",
      "FROM analytics.attrition_monthly",
      "WHERE month >= DATE '2026-04-01'",
      "LIMIT 1000",
    ]);
    expect(text.replace(/\s+/g, " ")).toBe(SQL);
  });

  it("colours keywords, functions and literals apart", () => {
    render(<SqlView sql={SQL} defaultOpen />);
    expect(screen.getByTestId("sql-view").hasAttribute("open")).toBe(true);
    expect(screen.getByText("SELECT").className).toContain("text-terracotta");
    expect(screen.getByText("sum").className).toContain("text-jade");
    expect(screen.getByText("'2026-04-01'").className).toContain("text-marigold");
  });

  it("brings its Copy button in a chunk of its own", async () => {
    render(<SqlView sql={SQL} defaultOpen />);
    expect((await screen.findByTestId("sql-copy")).textContent).toBe("Copy");
  });

  it("copies the statement as the API sent it, then says so for two seconds", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn(() => Promise.resolve());
    stubClipboard(writeText);
    render(<CopyButton text={SQL} />);
    await act(async () => {
      fireEvent.click(screen.getByTestId("sql-copy"));
    });
    expect(writeText).toHaveBeenCalledWith(SQL);
    expect(screen.getByTestId("sql-copy").textContent).toBe("Copied");
    screen.getByText("SQL copied");
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(screen.getByTestId("sql-copy").textContent).toBe("Copy");
  });

  it("says how to copy by hand when the browser refuses", async () => {
    stubClipboard(() => Promise.reject(new Error("denied")));
    render(<CopyButton text={SQL} />);
    await act(async () => {
      fireEvent.click(screen.getByTestId("sql-copy"));
    });
    screen.getByText("Copying is blocked here: select the text instead.");
  });
});
