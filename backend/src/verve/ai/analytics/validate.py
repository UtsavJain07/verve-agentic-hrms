"""The SQL validator: one read-only statement over the catalogue's views, or a rejection.

`validate_sql` parses the model's SQL as Postgres and accepts it only when every part is on an
allowlist, checked in this order:

- **statements**: at most 4,000 characters, one statement (a `;` only at the very end), whose root
  is a `SELECT` or a `UNION`, `INTERSECT` or `EXCEPT` of selects, with non-recursive CTEs;
- **nodes**: every node of the tree is of an allowed kind (the parts of a select, joins, filters,
  comparisons, `AND`/`OR`/`NOT`, `IS`, `IN`, `BETWEEN`, `LIKE`/`ILIKE`, arithmetic, `CASE`, casts
  to `int`, `bigint`, `numeric`, `float`, `text` or `date`, literals with `DATE '…'` and
  `INTERVAL '…'`, window functions); anything else (`LATERAL`, `TABLESAMPLE`, `SELECT … INTO`,
  `FOR UPDATE`, `EXISTS`, arrays, escaped or dollar-quoted strings, …) is rejected;
- **functions**: `count`, `sum`, `avg`, `min`, `max`, `round`, `coalesce`, `nullif`, `greatest`,
  `least`, `abs`, `floor`, `ceil`, `date_trunc`, `extract`, `date_part`, `to_char` (date formats),
  `row_number`, `rank`, `dense_rank`, `lag` and `lead`; no other function, known or not;
- **relations**: catalogue views the role may use, as `analytics.<view>` (an unqualified name is
  qualified), and the statement's CTEs, which may not take a view's name;
- **joins**: of views and CTEs only, each with `ON` or `USING` (a cross join only with a one-row
  CTE);
- **limits**: a literal `LIMIT` (added as 1,000 when missing, lowered to 1,000 when larger) and
  `OFFSET`; at most 3 subqueries, 5 CTEs and 20 output columns;
- **columns**: every column resolves to a column of a view it reads, a CTE's or an alias (sqlglot's
  qualification, with the catalogue as the schema); an unknown one is named in the rejection.

The accepted tree is rendered again, without comments, and only that text runs. This is the only
module that imports sqlglot.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SqlglotError, TokenError
from sqlglot.optimizer.qualify import qualify
from sqlglot.tokenizer_core import TokenType

from verve.ai.analytics.catalogue import SCHEMA, Catalogue
from verve.ai.analytics.charts import ColumnKind
from verve.core.planted import PlantedFault, planted
from verve.core.security import Role

MAX_SQL_CHARACTERS: Final = 4000
MAX_ROWS: Final = 1000
MAX_SUBQUERIES: Final = 3
MAX_CTES: Final = 5
MAX_OUTPUT_COLUMNS: Final = 20
DIALECT: Final = "postgres"
# Schemas a statement may never name, beyond being no catalogue view.
FORBIDDEN_SCHEMAS: Final = frozenset({"pg_catalog", "information_schema", "app", "ai", "audit"})
# The prefix of PostgreSQL's own functions (only a planted regression lets one through).
PG_PREFIX: Final = "pg_"
# The kinds of node a statement may hold.
ALLOWED_NODES: Final[frozenset[type[exp.Expr]]] = frozenset(
    {
        exp.Select,
        exp.Union,
        exp.Intersect,
        exp.Except,
        exp.With,
        exp.CTE,
        exp.TableAlias,
        exp.From,
        exp.Join,
        exp.Table,
        exp.Identifier,
        exp.Column,
        exp.Star,
        exp.Alias,
        exp.Where,
        exp.Group,
        exp.Having,
        exp.Order,
        exp.Ordered,
        exp.Limit,
        exp.Offset,
        exp.Literal,
        exp.Boolean,
        exp.Null,
        exp.Cast,
        exp.DataType,
        exp.DataTypeParam,
        exp.Interval,
        exp.Var,
        exp.Paren,
        exp.EQ,
        exp.NEQ,
        exp.GT,
        exp.GTE,
        exp.LT,
        exp.LTE,
        exp.And,
        exp.Or,
        exp.Not,
        exp.Is,
        exp.In,
        exp.Between,
        exp.Like,
        exp.ILike,
        exp.Add,
        exp.Sub,
        exp.Mul,
        exp.Div,
        exp.Mod,
        exp.Neg,
        exp.Case,
        exp.If,
        exp.Window,
        exp.WindowSpec,
        exp.Subquery,
        exp.Distinct,
        exp.Filter,
    }
)
# The functions a statement may call, by the node sqlglot reads each into.
ALLOWED_FUNCTIONS: Final[frozenset[type[exp.Expr]]] = frozenset(
    {
        exp.Count,
        exp.Sum,
        exp.Avg,
        exp.Min,
        exp.Max,
        exp.Round,
        exp.Coalesce,
        exp.Nullif,
        exp.Greatest,
        exp.Least,
        exp.Abs,
        exp.Floor,
        exp.Ceil,
        exp.TimestampTrunc,
        exp.DateTrunc,
        exp.Extract,
        exp.TimeToStr,
        exp.RowNumber,
        exp.Rank,
        exp.DenseRank,
        exp.Lag,
        exp.Lead,
    }
)
# The same functions by name, for one sqlglot leaves unparsed (`Anonymous`).
ALLOWED_FUNCTION_NAMES: Final = frozenset(
    {
        "count",
        "sum",
        "avg",
        "min",
        "max",
        "round",
        "coalesce",
        "nullif",
        "greatest",
        "least",
        "abs",
        "floor",
        "ceil",
        "date_trunc",
        "extract",
        "date_part",
        "to_char",
        "row_number",
        "rank",
        "dense_rank",
        "lag",
        "lead",
    }
)
ALLOWED_TYPES: Final = frozenset(
    {
        exp.DataType.Type.INT,
        exp.DataType.Type.BIGINT,
        exp.DataType.Type.DECIMAL,
        exp.DataType.Type.FLOAT,
        exp.DataType.Type.DOUBLE,
        exp.DataType.Type.TEXT,
        exp.DataType.Type.DATE,
    }
)
# A keyword (`month` in `extract(month FROM …)`) stands only where a unit or a date part does.
VAR_PARENTS: Final = (exp.Extract, exp.Interval, exp.TimestampTrunc, exp.DateTrunc)
# A number format of `to_char` needs digits (`9`, `0`); a date format has none.
NUMBER_FORMAT: Final = re.compile(r"[0-9]")
# The table arguments a plain reference has; any other (`ONLY`, a sample, …) is refused.
TABLE_ARGS: Final = frozenset({"this", "db", "alias"})
QUALIFY_TYPES: Final[Mapping[ColumnKind, str]] = {
    ColumnKind.NUMBER: "NUMERIC",
    ColumnKind.TEXT: "TEXT",
    ColumnKind.DATE: "DATE",
    ColumnKind.BOOLEAN: "BOOLEAN",
}
UNRESOLVED: Final = re.compile(r"Column '\"?([^'\"]+)\"?' could not be resolved")


@dataclass(frozen=True, slots=True)
class ValidatedSql:
    """A statement the validator accepted.

    Attributes:
        sql: The statement, rendered again from the accepted tree: the only text that runs.
        views: The catalogue views it reads, by name, in the order it names them.
        columns: The output columns, by name.
        limit: Its `LIMIT`, after any clamping.
        clamped: Whether a literal `LIMIT` above the maximum was lowered (a missing one added
            does not count).
    """

    sql: str
    views: tuple[str, ...]
    columns: tuple[str, ...]
    limit: int
    clamped: bool


@dataclass(frozen=True, slots=True)
class SqlRejection:
    """Why a statement was rejected.

    Attributes:
        reason: A short code for the rule it broke.
        detail: The rule, in words the self-correction prompt and the asker can read.
    """

    reason: str
    detail: str


class _Rejected(Exception):
    """A rule the statement broke; caught at the top and returned as a `SqlRejection`."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.rejection = SqlRejection(reason=reason, detail=detail)


def validate_sql(sql: str, catalogue: Catalogue, *, role: Role) -> ValidatedSql | SqlRejection:
    """Check one statement for `role`.

    Args:
        sql: The statement the model wrote.
        catalogue: The catalogue the statement may read.
        role: The asker's role, which decides the views they may use.

    Returns:
        The accepted statement, or the rejection.
    """
    try:
        return _validate(sql, catalogue, role)
    except _Rejected as rejected:
        return rejected.rejection


def _validate(sql: str, catalogue: Catalogue, role: Role) -> ValidatedSql:
    root = _statement(sql)
    _check_nodes(root)
    views = _check_relations(root, catalogue, role)
    _check_joins(root)
    _check_shape(root)
    limit, clamped = _limit(root)
    columns = _output_columns(root, catalogue)
    rendered = root.sql(dialect=DIALECT, comments=False)
    if len(rendered) > MAX_SQL_CHARACTERS:
        raise _Rejected(
            "too_long", f"The statement is longer than {MAX_SQL_CHARACTERS:,} characters."
        )
    return ValidatedSql(sql=rendered, views=views, columns=columns, limit=limit, clamped=clamped)


# Statements.


def _statement(sql: str) -> exp.Query:
    """Return the one statement's tree; reject what is not one plain query."""
    text = sql.strip()
    if not text:
        raise _Rejected("empty", "The statement is empty.")
    if len(text) > MAX_SQL_CHARACTERS:
        raise _Rejected(
            "too_long", f"The statement is longer than {MAX_SQL_CHARACTERS:,} characters."
        )
    try:
        tokens = sqlglot.tokenize(text, read=DIALECT)
        semicolons = [token for token in tokens if token.token_type is TokenType.SEMICOLON]
        if semicolons and (len(semicolons) > 1 or tokens[-1] is not semicolons[0]):
            raise _Rejected("statements", "Write exactly one statement, with no `;` inside it.")
        trees = [tree for tree in sqlglot.parse(text, read=DIALECT) if tree is not None]
    except (ParseError, TokenError) as error:
        detail = f"The statement does not parse: {_first_line(error)}"
        raise _Rejected("parse_error", detail) from error
    if len(trees) != 1:
        raise _Rejected("statements", "Write exactly one statement.")
    root = trees[0]
    if not isinstance(root, exp.Select | exp.SetOperation):
        raise _Rejected("not_select", "Only a SELECT statement may run.")
    return root


# Nodes and functions.


def _check_nodes(root: exp.Expr) -> None:
    for node in root.walk():
        kind = type(node)
        if kind in ALLOWED_NODES:
            _check_allowed_node(node)
        elif kind in ALLOWED_FUNCTIONS:
            _check_function(node)
        elif isinstance(node, exp.Anonymous):
            name = node.name.lower()
            if name not in ALLOWED_FUNCTION_NAMES and not _planted_pg_function(name):
                raise _Rejected("function", f"The function {name}() is not allowed.")
        elif isinstance(node, exp.Func):
            if not _planted_pg_function(_function_name(node)):
                raise _Rejected(
                    "function", f"The function {_function_name(node)}() is not allowed."
                )
        else:
            raise _Rejected("node", f"{_node_name(node)} is not allowed in a question's SQL.")


def _check_allowed_node(node: exp.Expr) -> None:
    if isinstance(node, exp.With) and node.args.get("recursive"):
        raise _Rejected("node", "WITH RECURSIVE is not allowed.")
    if isinstance(node, exp.DataType):
        if node.this not in ALLOWED_TYPES:
            raise _Rejected("cast", "Cast only to int, bigint, numeric, float, text or date.")
    elif isinstance(node, exp.DataTypeParam):
        parent = node.parent
        if not (isinstance(parent, exp.DataType) and parent.this is exp.DataType.Type.DECIMAL):
            raise _Rejected("cast", "Only numeric takes a precision.")
    elif isinstance(node, exp.Var):
        if not isinstance(node.parent, VAR_PARENTS):
            raise _Rejected("node", f"The keyword {node.name} is not allowed there.")
    elif isinstance(node, exp.Table):
        extra = sorted(
            name for name, value in node.args.items() if value and name not in TABLE_ARGS
        )
        if extra or not isinstance(node.this, exp.Identifier):
            raise _Rejected("relation", "Read the analytics views by name only.")


def _check_function(node: exp.Expr) -> None:
    if isinstance(node, exp.TimeToStr):
        template = node.args.get("format")
        text = template.name if isinstance(template, exp.Literal) else None
        if text is None or NUMBER_FORMAT.search(text):
            raise _Rejected("function", "to_char() takes a date and a literal date format only.")


def _planted_pg_function(name: str) -> bool:
    """Whether a planted regression lets the function through: any `pg_*` one (dev and test)."""
    if planted(PlantedFault.SQL_VALIDATOR_OFF):
        return name.startswith(PG_PREFIX)
    return False


def _function_name(node: exp.Func) -> str:
    try:
        return node.sql_name().lower()
    except (NotImplementedError, AttributeError, KeyError):
        return type(node).__name__.lower()


def _node_name(node: exp.Expr) -> str:
    names: dict[type[exp.Expr], str] = {
        exp.Lateral: "LATERAL",
        exp.TableSample: "TABLESAMPLE",
        exp.Into: "SELECT ... INTO",
        exp.Lock: "FOR UPDATE or FOR SHARE",
        exp.Exists: "EXISTS",
        exp.Dot: "A qualified function name",
        exp.Values: "VALUES",
    }
    return names.get(type(node), type(node).__name__)


# Relations.


def _check_relations(root: exp.Expr, catalogue: Catalogue, role: Role) -> tuple[str, ...]:
    """Check every relation; qualify each view with the schema; return the views read."""
    ctes = {_identifier(cte.args["alias"].this) for cte in root.find_all(exp.CTE)}
    shadowing = sorted(name for name in ctes if catalogue.view(name) is not None)
    if shadowing:
        raise _Rejected(
            "relation", f"A CTE may not be named like the view {SCHEMA}.{shadowing[0]}."
        )
    allowed = {view.name for view in catalogue.views_for(role)}
    views: list[str] = []
    for table in root.find_all(exp.Table):
        if table.args.get("catalog") is not None:
            raise _Rejected("relation", "Read the analytics views by name only.")
        name = _identifier(table.this)
        schema_identifier = table.args.get("db")
        schema = None if schema_identifier is None else _identifier(schema_identifier)
        if schema is None and name in ctes:
            continue
        if schema in FORBIDDEN_SCHEMAS:
            raise _Rejected(
                "relation", f"{schema}.{name} is never readable; read only the analytics views."
            )
        if schema is not None and schema != SCHEMA:
            raise _Rejected(
                "relation", f"{schema}.{name} is not an analytics view; read only those listed."
            )
        if catalogue.view(name) is None:
            raise _Rejected("relation", f"{name} is not an analytics view; read only those listed.")
        if name not in allowed:
            raise _Rejected("not_available", f"{SCHEMA}.{name} is not available to you.")
        if schema is None:
            table.set("db", exp.to_identifier(SCHEMA))
        if name not in views:
            views.append(name)
    return tuple(views)


def _identifier(node: exp.Expr) -> str:
    """Return a name as Postgres reads it: folded to lower case unless quoted."""
    name = node.name
    return name if isinstance(node, exp.Identifier) and node.quoted else name.lower()


# Joins.


def _check_joins(root: exp.Expr) -> None:
    one_row = {
        _identifier(cte.args["alias"].this)
        for cte in root.find_all(exp.CTE)
        if _returns_one_row(cte.this)
    }
    for join in root.find_all(exp.Join):
        target = join.this
        if not isinstance(target, exp.Table):
            raise _Rejected("join", "Join only analytics views or the statement's CTEs.")
        if join.args.get("method"):
            raise _Rejected("join", "Join with ON or USING, never NATURAL.")
        if join.args.get("on") is not None or join.args.get("using"):
            continue
        if target.args.get("db") is None and _identifier(target.this) in one_row:
            continue
        raise _Rejected("join", "Every join needs ON or USING; a comma or CROSS JOIN is refused.")


def _returns_one_row(query: exp.Expr) -> bool:
    if not isinstance(query, exp.Select) or query.args.get("group"):
        return False
    return all(
        projection.unalias().find(exp.AggFunc) is not None and projection.find(exp.Window) is None
        for projection in query.expressions
    )


# Shape and limits.


def _check_shape(root: exp.Expr) -> None:
    subqueries = sum(1 for _ in root.find_all(exp.Subquery))
    if subqueries > MAX_SUBQUERIES:
        raise _Rejected("nesting", f"Use at most {MAX_SUBQUERIES} subqueries.")
    ctes = sum(1 for _ in root.find_all(exp.CTE))
    if ctes > MAX_CTES:
        raise _Rejected("nesting", f"Use at most {MAX_CTES} CTEs.")
    for limit in _limits(root):
        if _literal_count(limit.expression) is None:
            raise _Rejected("limit", "LIMIT and OFFSET take a literal number.")


def _limits(root: exp.Expr) -> Iterator[exp.Limit | exp.Offset]:
    yield from root.find_all(exp.Limit)
    yield from root.find_all(exp.Offset)


def _literal_count(node: exp.Expr | None) -> int | None:
    if not isinstance(node, exp.Literal) or node.is_string:
        return None
    try:
        count = int(node.this)
    except ValueError:
        return None
    return count if count >= 0 else None


def _limit(root: exp.Query) -> tuple[int, bool]:
    """Return the statement's limit after clamping (added when missing) and whether it was."""
    found = root.args.get("limit")
    count = None if not isinstance(found, exp.Limit) else _literal_count(found.expression)
    if count is not None and count <= MAX_ROWS:
        return count, False
    root.set("limit", exp.Limit(expression=exp.Literal.number(MAX_ROWS)))
    return MAX_ROWS, count is not None


# Columns.


def _output_columns(root: exp.Query, catalogue: Catalogue) -> tuple[str, ...]:
    """Resolve every column against the catalogue; return the output columns' names."""
    schema: dict[str, object] = {
        SCHEMA: {
            view.name: {column.name: QUALIFY_TYPES[column.type] for column in view.columns}
            for view in catalogue.views
        }
    }
    try:
        qualified = qualify(
            root.copy(),
            dialect=DIALECT,
            schema=schema,
            validate_qualify_columns=True,
            quote_identifiers=False,
            identify=False,
        )
    except OptimizeError as error:
        raise _Rejected("unknown_column", _unknown_column(error)) from error
    except SqlglotError as error:
        detail = f"The statement cannot be checked: {_first_line(error)}"
        raise _Rejected("unsupported", detail) from error
    if not isinstance(qualified, exp.Query):
        raise _Rejected("not_select", "Only a SELECT statement may run.")
    names = tuple(qualified.named_selects)
    if len(names) > MAX_OUTPUT_COLUMNS:
        raise _Rejected("columns", f"Return at most {MAX_OUTPUT_COLUMNS} columns.")
    return names


def _unknown_column(error: OptimizeError) -> str:
    found = UNRESOLVED.search(str(error))
    if found is None:
        return (
            "A column does not resolve: use only the columns the catalogue lists for the views "
            f"you read ({_first_line(error)})."
        )
    name = found.group(1).split(".")[-1].strip('"')
    return (
        f"Unknown column: {name}. Use only the columns the catalogue lists for the views you read."
    )


def _first_line(error: Exception) -> str:
    text = str(error).strip()
    return text.splitlines()[0][:200] if text else type(error).__name__
