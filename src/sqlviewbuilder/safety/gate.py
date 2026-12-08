"""Check 1 of the validator: the statement shapes, on tokens (design 8.4).

A script may hold only:
  SET NOCOUNT ON
  DECLARE @name TYPE [= expression]          (one variable per statement, a scalar type from the allowlist)
  one final query: SELECT ... or WITH ... SELECT ..., with an optional OPTION (MAXRECURSION n)
Anything else is refused, and so is any refused word, #temp name, @@system variable, table hint or letter outside
ASCII anywhere outside strings, comments and [bracketed] names.
"""
from __future__ import annotations

from sqlviewbuilder.config import Allowlist, Limits
from sqlviewbuilder.safety.tokens import ScriptError, Statement, Token, statements, tokenize

#: Never allowed as a word anywhere in a script (strings, comments and [names] are not words).
REFUSED_WORDS = {
    "INTO", "INSERT", "UPDATE", "DELETE", "MERGE", "DROP", "CREATE", "ALTER", "TRUNCATE",
    "EXEC", "EXECUTE", "SP_EXECUTESQL",
    "GRANT", "REVOKE", "DENY", "USE", "GO",
    "BEGIN", "COMMIT", "ROLLBACK", "TRAN", "TRANSACTION", "SAVE",
    "WAITFOR", "KILL", "DBCC", "BACKUP", "RESTORE", "RECONFIGURE", "SHUTDOWN",
    "OPENROWSET", "OPENQUERY", "OPENDATASOURCE", "OPENXML", "BULK",
    "IF", "WHILE", "GOTO", "RETURN", "PRINT", "RAISERROR", "THROW",
    "OPEN", "FETCH", "CLOSE", "DEALLOCATE", "CURSOR", "READTEXT", "WRITETEXT", "UPDATETEXT",
}


class Refused(ValueError):
    """The script is not one the tool may run."""


def gate_problems(sql: str, allow: Allowlist, limits: Limits) -> list[str]:
    """Why the script may not run (empty when it may)."""
    if not (sql or "").strip():
        return ["The SQL is empty."]
    if len(sql) > limits.max_sql_chars:
        return [f"The SQL is {len(sql)} characters long; the limit is {limits.max_sql_chars}."]
    try:
        tokens = tokenize(sql)
    except ScriptError as exc:
        return [f"The SQL cannot be read: {exc}."]
    if not tokens:
        return ["The SQL holds only comments."]

    problems: list[str] = []
    refused = REFUSED_WORDS | {w.upper() for w in allow.refused_words}
    system_vars = {v.upper() for v in allow.system_variables}
    hints = {h.upper() for h in allow.table_hints}

    bad_words = sorted({t.upper for t in tokens if t.kind == "word"
                        and (t.upper in refused or t.upper.startswith(("SP_", "XP_")))})
    if bad_words:
        problems.append("Uses " + ", ".join(bad_words) + ": only SET NOCOUNT ON, DECLARE and one SELECT are allowed.")
    non_ascii = sorted({t.text for t in tokens if t.kind in ("word", "var", "op", "temp") and not t.text.isascii()})
    if non_ascii:
        problems.append("Has letters or signs outside ASCII outside strings and [names]: " + ", ".join(non_ascii[:5]) + ".")
    temps = sorted({t.text for t in tokens if t.kind == "temp"})
    if temps:
        problems.append("Uses temp tables (" + ", ".join(temps[:5]) + "): write CTEs instead.")
    sysvars = sorted({t.text for t in tokens if t.kind == "var" and t.text.startswith("@@")
                      and t.text.upper() not in system_vars})
    if sysvars:
        problems.append("Uses system variables (" + ", ".join(sysvars) + ").")
    for k, t in enumerate(tokens):
        if t.upper == "WITH" and k + 1 < len(tokens) and tokens[k + 1].kind == "lparen":
            inside = _paren_words(tokens, k + 1)
            if not inside or not set(inside) <= hints:
                problems.append("Uses a table hint WITH (" + ", ".join(inside) + "): table hints are not allowed.")
                break

    stmts = statements(tokens)
    if len(stmts) > limits.max_statements:
        problems.append(f"Has {len(stmts)} statements; the limit is {limits.max_statements}.")
    queries = [i for i, s in enumerate(stmts) if s.head in ("SELECT", "WITH")]
    if len(queries) != 1:
        problems.append(f"Has {len(queries)} SELECT statements; exactly one, the last statement, is allowed.")
    elif queries[0] != len(stmts) - 1:
        problems.append("The SELECT must be the last statement.")
    for s in stmts:
        if s.head in ("SELECT", "WITH"):
            problems.extend(_query_problems(s))
        elif s.head == "SET":
            if [t.upper for t in s.tokens] != ["SET", "NOCOUNT", "ON"]:
                problems.append(f"The statement '{s.text()}' is not allowed: the only SET allowed is SET NOCOUNT ON.")
        elif s.head == "DECLARE":
            problems.extend(_declare_problems(s, allow))
        else:
            problems.append(f"The statement '{s.text()}' is not allowed: only SET NOCOUNT ON, DECLARE and one SELECT.")
    return list(dict.fromkeys(problems))


def _paren_words(tokens: list[Token], k: int) -> list[str]:
    depth = tokens[k].depth
    out: list[str] = []
    for t in tokens[k + 1:]:
        if t.kind == "rparen" and t.depth == depth:
            break
        if t.kind == "word":
            out.append(t.upper)
    return out


def _declare_problems(s: Statement, allow: Allowlist) -> list[str]:
    t = s.tokens
    if len(t) < 3 or t[1].kind != "var" or t[1].text.startswith("@@"):
        return [f"The statement '{s.text()}' is not allowed: DECLARE one @variable with a type."]
    k = 2
    if t[k].upper == "AS":
        k += 1
    if k >= len(t) or t[k].kind != "word":
        return [f"'{s.text()}': DECLARE needs a type."]
    kind = t[k].upper
    types = {x.upper() for x in allow.declare_types}
    if kind not in types:
        return [f"'{s.text()}': the type {kind} is not allowed (allowed: {', '.join(sorted(types))})."]
    if any(x.kind == "comma" and x.depth == 0 for x in t[k + 1:]):
        return [f"'{s.text()}': declare one variable per statement."]
    k += 1
    if k < len(t) and t[k].kind == "lparen":           # VARCHAR(10), DECIMAL(10, 1)
        depth = t[k].depth
        k += 1
        while k < len(t) and not (t[k].kind == "rparen" and t[k].depth == depth):
            if t[k].kind not in ("number", "comma") and t[k].upper != "MAX":
                return [f"'{s.text()}': the type's size must be a number."]
            k += 1
        k += 1
    if k < len(t) and t[k].text != "=":
        return [f"'{s.text()}': only '= expression' may follow the type."]
    return []


def _query_problems(s: Statement) -> list[str]:
    t = s.tokens
    for k, x in enumerate(t):
        if x.upper != "OPTION":
            continue
        if x.depth != 0:
            return ["OPTION is allowed only at the end of the query."]
        rest = t[k + 1:]
        shape = [y.kind if y.kind in ("lparen", "rparen", "number") else y.upper for y in rest]
        if shape != ["lparen", "MAXRECURSION", "number", "rparen"]:
            return ["The only query option allowed is OPTION (MAXRECURSION n), at the very end."]
    return []
