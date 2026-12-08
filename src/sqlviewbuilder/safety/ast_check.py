"""Check 2 of the validator: the syntax tree (design 8.4), independent of the token check.

sqlglot (T-SQL) must parse the script into Set / Declare statements followed by one Select (or a Union of
selects). Every node is then walked: tables (three-part names, the area's tables only), table functions, functions,
columns (no secret-looking or hidden ones), stars, write nodes and query options.

How sqlglot 30.22 shows the house style (measured on the FLAF templates):
  [AlTasnimBI].[dbo].[fn_GetPeriods](...)  -> Table(catalog=AlTasnimBI, db=dbo, this=Anonymous(fn_GetPeriods))
  STRING_SPLIT(@x, N',')                   -> Table(this=Anonymous(STRING_SPLIT)), no name
  N'text'                                  -> National (a string)
  OPTION (MAXRECURSION 0)                  -> QueryOption(this=Var(MAXRECURSION), expression=Literal(0))
"""
from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

from sqlviewbuilder.config import Allowlist

#: Node types that write, run code or change the session; never allowed.
_WRITE_NODES = tuple(getattr(exp, n) for n in (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Command", "Into", "Transaction", "Commit",
    "Rollback", "Use", "Grant", "Revoke", "LoadData", "Copy", "TruncateTable", "Execute", "ExecuteSql",
) if hasattr(exp, n))
_HINT_NODES = tuple(getattr(exp, n) for n in ("WithTableHint", "IndexTableHint") if hasattr(exp, n))


@dataclass
class Parsed:
    """The script as sqlglot reads it; ``query`` is the final SELECT."""
    statements: list[exp.Expression] = field(default_factory=list)
    query: exp.Expression | None = None
    error: str = ""


def parse(sql: str) -> Parsed:
    try:
        trees = [t for t in sqlglot.parse(sql, read="tsql", error_level=sqlglot.ErrorLevel.RAISE) if t is not None]
        # a comment after the last ';' comes back as an empty Semicolon statement: it is only a comment
        trees = [t for t in trees if not (isinstance(t, exp.Semicolon) and not t.args.get("this"))]
    except Exception as exc:  # noqa: BLE001 - any parser failure refuses the script
        first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return Parsed(error=f"sqlglot cannot parse it: {first[:300]}")
    if not trees:
        return Parsed(error="sqlglot found no statement.")
    return Parsed(statements=trees, query=trees[-1])


def function_name(node: exp.Expression) -> str:
    """The name the allowlist uses: the sqlglot class name, or the called name for an Anonymous function."""
    if isinstance(node, exp.Anonymous):
        return str(node.name).strip("[]").upper()
    return type(node).__name__


def cte_names(tree: exp.Expression) -> set[str]:
    return {c.alias.lower() for c in tree.find_all(exp.CTE) if c.alias}


def ast_problems(sql: str, allow: Allowlist, area_tables: set[str]) -> list[str]:
    """Why the tree is not allowed (empty when it is). ``area_tables`` holds lower-case 'schema.table' names."""
    parsed = parse(sql)
    if parsed.error:
        return [parsed.error]
    problems: list[str] = []
    *head, last = parsed.statements
    for s in head:
        if not isinstance(s, (exp.Set, exp.Declare)):
            problems.append(f"A '{type(s).__name__}' statement before the query is not allowed: only SET NOCOUNT ON and DECLARE.")
    if not isinstance(last, (exp.Select, exp.Union)):
        problems.append(f"The last statement must be the SELECT; it is a '{type(last).__name__}'.")

    database = allow.database.lower()
    functions = {f for f in allow.functions}
    anonymous = {f.upper() for f in allow.anonymous_functions}
    table_functions = {f.lower() for f in allow.table_functions}
    markers = [m.lower() for m in allow.secret_markers]
    hidden = {h.lower() for h in allow.hidden_columns}
    hidden_names = {h.split(".")[-1] for h in hidden}

    for tree in parsed.statements:
        ctes = cte_names(tree)
        for node in tree.walk():
            if _WRITE_NODES and isinstance(node, _WRITE_NODES):
                problems.append(f"Has a '{type(node).__name__}' part: nothing may write or run code.")
            if _HINT_NODES and isinstance(node, _HINT_NODES):
                problems.append("Has a table hint: table hints are not allowed.")
        for t in tree.find_all(exp.Table):
            problems.extend(_table_problems(t, ctes, database, area_tables, table_functions))
        for f in tree.find_all(exp.Func):
            name = function_name(f)
            if isinstance(f, exp.Anonymous):
                if name not in anonymous and name.lower() not in {x.split(".")[-1] for x in table_functions}:
                    problems.append(f"Calls the function {name}, which is not allowed.")
            elif name not in functions:
                problems.append(f"Uses the function '{name}' (sqlglot name), which is not in the allowlist.")
        for c in tree.find_all(exp.Column):
            col = (c.name or "").lower()
            if any(m in col for m in markers):
                problems.append(f"Reads the column '{c.name}', whose name looks secret.")
            if col in hidden_names:
                problems.append(f"Reads the hidden column '{c.name}'.")
        for star in tree.find_all(exp.Star):
            if not isinstance(star.parent, exp.Count):
                problems.append("Uses '*' outside COUNT(*): name the columns.")
                break
        for q in tree.find_all(exp.QueryOption):
            if str(q.this.name if hasattr(q.this, "name") else q.this).upper() != "MAXRECURSION":
                problems.append("The only query option allowed is MAXRECURSION.")
    return list(dict.fromkeys(problems))


def _table_problems(t: exp.Table, ctes: set[str], database: str, area_tables: set[str],
                    table_functions: set[str]) -> list[str]:
    inner = t.this
    if isinstance(inner, exp.Func):                      # a table function: STRING_SPLIT(...) or a schema function
        fname = function_name(inner).lower()
        schema = (t.db or "").lower()
        catalog = (t.catalog or "").lower()
        qualified = f"{schema}.{fname}" if schema else fname
        if qualified not in table_functions:
            return [f"Reads the table function {qualified}, which is not allowed."]
        if schema and catalog != database:
            return [f"Name the table function in three parts: [{database}].[{schema}].[{fname}]."]
        return []
    name = (t.name or "").lower()
    if not name:
        return []                                         # a derived table or VALUES list: its own nodes are walked
    parts = [p for p in (t.args.get("catalog"), t.args.get("db")) if p is not None]
    if not parts and name in ctes:
        return []                                         # a CTE of this statement
    if isinstance(t.args.get("catalog"), exp.Dot) or len(t.parts) > 3:
        return [f"Reads {t.sql(dialect='tsql')} through a linked server: not allowed."]
    schema = (t.db or "").lower()
    catalog = (t.catalog or "").lower()
    if not schema or not catalog:
        return [f"Name the table '{t.sql(dialect='tsql')}' in three parts: [{database}].[schema].[table]."]
    if catalog != database:
        return [f"Reads the database '{t.catalog}': only {database} may be read."]
    if f"{schema}.{name}" not in area_tables:
        return [f"Reads {schema}.{name}, which is not one of this subject's tables."]
    return []


def final_aliases(sql: str) -> list[str]:
    """The column names of the final SELECT (of the first SELECT of a UNION), in order."""
    parsed = parse(sql)
    q = parsed.query
    if q is None:
        return []
    while isinstance(q, exp.Union):
        q = q.this
    if not isinstance(q, exp.Select):
        return []
    return [e.alias_or_name for e in q.expressions]


def ctes(sql: str) -> dict[str, str]:
    """The final query's CTEs: name (lower case) -> its SQL as sqlglot writes it, whitespace collapsed."""
    parsed = parse(sql)
    if parsed.query is None:
        return {}
    out: dict[str, str] = {}
    for c in parsed.query.find_all(exp.CTE):
        if c.alias:
            out[c.alias.lower()] = " ".join(c.this.sql(dialect="tsql").split()).lower()
    return out
