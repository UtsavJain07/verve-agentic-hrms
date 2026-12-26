/*
 * A small SQL highlighter for showing the statement behind an answer. It
 * splits the text into tokens (keywords, functions, names, strings, numbers,
 * comments, punctuation), never changes a character of them, and can lay the
 * statement out one clause per line. It reads SQL; it never runs or checks
 * it (the API's validator does that).
 */

export type SqlTokenKind = "keyword" | "function" | "identifier" | "string" | "number" | "comment" | "operator" | "punctuation" | "space";

export interface SqlToken {
  kind: SqlTokenKind;
  text: string;
}

const KEYWORDS = new Set(
  [
    "all",
    "and",
    "as",
    "asc",
    "between",
    "by",
    "case",
    "cast",
    "cross",
    "date",
    "desc",
    "distinct",
    "else",
    "end",
    "except",
    "false",
    "filter",
    "first",
    "from",
    "full",
    "group",
    "having",
    "ilike",
    "in",
    "inner",
    "intersect",
    "interval",
    "is",
    "join",
    "last",
    "left",
    "like",
    "limit",
    "not",
    "null",
    "nulls",
    "offset",
    "on",
    "or",
    "order",
    "outer",
    "over",
    "partition",
    "right",
    "select",
    "then",
    "true",
    "union",
    "using",
    "when",
    "where",
    "with",
  ].map((word) => word.toUpperCase()),
);

/* Each pattern is anchored with the sticky flag and tried in order at the current position. */
const PATTERNS: readonly [SqlTokenKind, RegExp][] = [
  ["space", /\s+/y],
  ["comment", /--[^\n]*|\/\*[\s\S]*?(?:\*\/|$)/y],
  ["string", /'(?:[^']|'')*(?:'|$)/y],
  ["identifier", /"(?:[^"]|"")*(?:"|$)/y],
  ["number", /\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+/y],
  ["identifier", /[A-Za-z_][A-Za-z0-9_$]*/y],
  ["operator", /::|<>|!=|<=|>=|\|\||[-+*/%<>=]/y],
  ["punctuation", /[(),;.[\]]/y],
];

/** The word after `index`, skipping spaces, so "count (" still reads as a function. */
function nextVisible(text: string, index: number): string {
  const rest = text.slice(index).trimStart();
  return rest.charAt(0);
}

/** `sql` as tokens whose texts, joined, give `sql` back exactly. */
export function tokenizeSql(sql: string): SqlToken[] {
  const tokens: SqlToken[] = [];
  let index = 0;
  while (index < sql.length) {
    let matched = false;
    for (const [kind, pattern] of PATTERNS) {
      pattern.lastIndex = index;
      const found = pattern.exec(sql);
      if (found === null || found[0].length === 0) {
        continue;
      }
      const text = found[0];
      let tokenKind = kind;
      if (kind === "identifier" && !text.startsWith('"')) {
        if (KEYWORDS.has(text.toUpperCase())) {
          tokenKind = "keyword";
        } else if (nextVisible(sql, index + text.length) === "(") {
          tokenKind = "function";
        }
      }
      tokens.push({ kind: tokenKind, text });
      index += text.length;
      matched = true;
      break;
    }
    if (!matched) {
      // A character no pattern knows stays as it is.
      tokens.push({ kind: "punctuation", text: sql.charAt(index) });
      index += 1;
    }
  }
  return tokens;
}

/** The keywords that start a clause on a line of its own when the statement is laid out. */
const CLAUSE_STARTS = new Set(["SELECT", "FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "OFFSET", "UNION", "INTERSECT", "EXCEPT", "WITH"]);
const JOINS = new Set(["JOIN", "LEFT", "RIGHT", "INNER", "FULL", "CROSS"]);
/** Words that continue a join keyword before it: "LEFT OUTER JOIN" stays on one line. */
const JOIN_PARTS = new Set([...JOINS, "OUTER"]);

/** Whether `token` continues the clause keyword before it, as in "GROUP BY" and "LEFT OUTER JOIN". */
function continuesClause(previous: SqlToken | undefined, token: SqlToken): boolean {
  if (previous === undefined) {
    return false;
  }
  const word = previous.text.toUpperCase();
  const next = token.text.toUpperCase();
  return (next === "BY" && (word === "GROUP" || word === "ORDER" || word === "PARTITION")) || (JOIN_PARTS.has(word) && JOIN_PARTS.has(next));
}

function isLineComment(token: SqlToken): boolean {
  return token.kind === "comment" && token.text.startsWith("--");
}

/**
 * The statement laid out for reading: each top-level clause (SELECT, FROM,
 * WHERE, GROUP BY, ...) starts a new line, and runs of spaces become one.
 * Inside brackets nothing moves. Only spaces change, never a word.
 */
export function layoutSql(tokens: readonly SqlToken[]): SqlToken[] {
  const laid: SqlToken[] = [];
  let depth = 0;
  let previousWord: SqlToken | undefined;
  for (const token of tokens) {
    const last = laid[laid.length - 1];
    if (token.kind === "space") {
      if (last !== undefined && last.kind !== "space") {
        // A line comment runs to the end of its line, so the line must still end there.
        laid.push({ kind: "space", text: isLineComment(last) ? "\n" : " " });
      }
      continue;
    }
    const word = token.text.toUpperCase();
    const startsLine =
      depth === 0 && token.kind === "keyword" && laid.length > 0 && (CLAUSE_STARTS.has(word) || JOINS.has(word)) && !continuesClause(previousWord, token);
    if (startsLine && !(last?.kind === "space" && last.text === "\n")) {
      if (last?.kind === "space") {
        laid.pop();
      }
      laid.push({ kind: "space", text: "\n" });
    }
    if (token.text === "(") {
      depth += 1;
    } else if (token.text === ")") {
      depth = Math.max(0, depth - 1);
    }
    laid.push(token);
    previousWord = token.kind === "keyword" ? token : undefined;
  }
  if (laid[laid.length - 1]?.kind === "space") {
    laid.pop();
  }
  return laid;
}
