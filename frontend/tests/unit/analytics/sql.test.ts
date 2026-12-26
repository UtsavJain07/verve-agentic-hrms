import { describe, expect, it } from "vitest";

import { layoutSql, tokenizeSql } from "@/lib/analytics/sql";

/** The attrition question's statement, as the API renders it on one line. */
const ATTRITION_SQL =
  "SELECT department, SUM(leavers) AS leavers FROM analytics.attrition_monthly WHERE month >= DATE '2026-04-01' AND month < DATE '2026-10-01' GROUP BY department ORDER BY leavers DESC, department LIMIT 1000";

function kinds(sql: string) {
  return tokenizeSql(sql)
    .filter((token) => token.kind !== "space")
    .map((token) => [token.kind, token.text]);
}

describe("tokenizing SQL", () => {
  it("never changes a character: the tokens join back to the statement", () => {
    for (const sql of [ATTRITION_SQL, "select 1;\n-- a note\n/* block */ select 'it''s' as \"Name\"", "SELECT ¤ FROM x", "select 'open"]) {
      expect(
        tokenizeSql(sql)
          .map((token) => token.text)
          .join(""),
      ).toBe(sql);
    }
  });

  it("tells keywords, functions, names, strings and numbers apart", () => {
    expect(kinds("SELECT count (DISTINCT employee_id), round(1.5e2, 1) FROM analytics.headcount_monthly WHERE x <> 'a'")).toEqual([
      ["keyword", "SELECT"],
      ["function", "count"],
      ["punctuation", "("],
      ["keyword", "DISTINCT"],
      ["identifier", "employee_id"],
      ["punctuation", ")"],
      ["punctuation", ","],
      ["function", "round"],
      ["punctuation", "("],
      ["number", "1.5e2"],
      ["punctuation", ","],
      ["number", "1"],
      ["punctuation", ")"],
      ["keyword", "FROM"],
      ["identifier", "analytics"],
      ["punctuation", "."],
      ["identifier", "headcount_monthly"],
      ["keyword", "WHERE"],
      ["identifier", "x"],
      ["operator", "<>"],
      ["string", "'a'"],
    ]);
  });

  it("reads keywords in any case, quoted names as names, and comments as comments", () => {
    expect(kinds('select "Order" -- why\nfrom t')).toEqual([
      ["keyword", "select"],
      ["identifier", '"Order"'],
      ["comment", "-- why"],
      ["keyword", "from"],
      ["identifier", "t"],
    ]);
    expect(kinds("x::date")).toEqual([
      ["identifier", "x"],
      ["operator", "::"],
      ["keyword", "date"],
    ]);
  });
});

describe("laying SQL out", () => {
  const laid = (sql: string) =>
    layoutSql(tokenizeSql(sql))
      .map((token) => token.text)
      .join("");

  it("starts each top-level clause on a line of its own", () => {
    expect(laid(ATTRITION_SQL)).toBe(
      [
        "SELECT department, SUM(leavers) AS leavers",
        "FROM analytics.attrition_monthly",
        "WHERE month >= DATE '2026-04-01' AND month < DATE '2026-10-01'",
        "GROUP BY department",
        "ORDER BY leavers DESC, department",
        "LIMIT 1000",
      ].join("\n"),
    );
  });

  it("keeps subqueries and window clauses on their line, and joins whole", () => {
    expect(laid("select a from (select a from t where b in (select c from u)) s left outer join v on v.a = s.a")).toBe(
      ["select a", "from (select a from t where b in (select c from u)) s", "left outer join v on v.a = s.a"].join("\n"),
    );
    expect(laid("select rank() over (partition by d order by n desc) from t")).toBe(["select rank() over (partition by d order by n desc)", "from t"].join("\n"));
  });

  it("ends a line after a line comment, so the comment never swallows the next words", () => {
    expect(laid("select a -- why\n  , b from t")).toBe("select a -- why\n, b\nfrom t");
    expect(laid("select a -- why\nfrom t")).toBe("select a -- why\nfrom t");
  });

  it("collapses runs of spaces and keeps every word", () => {
    const sql = "SELECT  a ,\n\n b   FROM t  ";
    const text = laid(sql);
    expect(text).toBe("SELECT a , b\nFROM t");
    expect(text.replace(/\s+/g, "")).toBe(sql.replace(/\s+/g, ""));
  });
});
