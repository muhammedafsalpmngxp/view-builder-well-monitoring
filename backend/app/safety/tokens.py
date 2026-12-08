"""T-SQL tokens and statements, without a database. Ported from TWise viewbuild's sqlscript.py (tokenize, statements).

Comments are dropped; strings, [bracketed] and "quoted" names are single tokens, so words inside them are never
mistaken for SQL words.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_NUMBER = re.compile(r"0x[0-9A-Fa-f]*|\d*\.?\d+(?:[eE][+-]?\d+)?\.?")
_TWO_CHAR_OPS = ("<=", ">=", "<>", "!=", "!<", "!>", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "::")


@dataclass(frozen=True)
class Token:
    kind: str      # word | quoted | string | number | var | temp | lparen | rparen | semi | comma | dot | op
    text: str
    pos: int
    depth: int     # parentheses open before it

    @property
    def upper(self) -> str:
        return self.text.upper() if self.kind == "word" else ""

    @property
    def name(self) -> str:
        """An identifier without its brackets or quotes."""
        if self.kind == "quoted":
            body = self.text[1:-1]
            return body.replace("]]", "]") if self.text.startswith("[") else body.replace('""', '"')
        return self.text


class ScriptError(ValueError):
    """The script cannot be read: an unclosed string, comment, bracket or parenthesis."""


def _line(sql: str, pos: int) -> int:
    return sql.count("\n", 0, pos) + 1


def tokenize(sql: str) -> list[Token]:
    """The script's tokens, comments left out. Raises ScriptError when something is not closed."""
    tokens: list[Token] = []
    i, n, depth = 0, len(sql), 0
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
            continue
        if sql.startswith("--", i):
            ends = [e for e in (sql.find("\n", i), sql.find("\r", i)) if e >= 0]   # CR alone ends it too
            i = min(ends) + 1 if ends else n
            continue
        if sql.startswith("/*", i):                       # T-SQL block comments nest
            level, j = 1, i + 2
            while j < n and level:
                if sql.startswith("/*", j):
                    level, j = level + 1, j + 2
                elif sql.startswith("*/", j):
                    level, j = level - 1, j + 2
                else:
                    j += 1
            if level:
                raise ScriptError(f"line {_line(sql, i)}: a /* comment is not closed")
            i = j
            continue
        start = i
        if c == "'" or (c in "Nn" and i + 1 < n and sql[i + 1] == "'"):
            j = i + (2 if c != "'" else 1)
            while True:
                k = sql.find("'", j)
                if k < 0:
                    raise ScriptError(f"line {_line(sql, start)}: a string is not closed")
                if k + 1 < n and sql[k + 1] == "'":
                    j = k + 2
                    continue
                i = k + 1
                break
            tokens.append(Token("string", sql[start:i], start, depth))
            continue
        if c in '["':
            close = "]" if c == "[" else '"'
            j = i + 1
            while True:
                k = sql.find(close, j)
                if k < 0:
                    raise ScriptError(f"line {_line(sql, start)}: a {c}name{close} is not closed")
                if k + 1 < n and sql[k + 1] == close:
                    j = k + 2
                    continue
                i = k + 1
                break
            tokens.append(Token("quoted", sql[start:i], start, depth))
            continue
        if c in "@#":
            j = i + 1
            while j < n and sql[j] == c:
                j += 1
            while j < n and (sql[j].isalnum() or sql[j] in "_$#@"):
                j += 1
            tokens.append(Token("var" if c == "@" else "temp", sql[i:j], i, depth))
            i = j
            continue
        if c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            m = _NUMBER.match(sql, i)
            i = m.end()
            tokens.append(Token("number", sql[start:i], start, depth))
            continue
        if c.isalpha() or c == "_":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] in "_$#@"):
                j += 1
            tokens.append(Token("word", sql[i:j], i, depth))
            i = j
            continue
        if c == "(":
            tokens.append(Token("lparen", c, i, depth))
            depth += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                raise ScriptError(f"line {_line(sql, i)}: a ')' closes nothing")
            tokens.append(Token("rparen", c, i, depth))
        elif c == ";":
            tokens.append(Token("semi", c, i, depth))
        elif c == ",":
            tokens.append(Token("comma", c, i, depth))
        elif c == ".":
            tokens.append(Token("dot", c, i, depth))
        else:
            two = sql[i:i + 2]
            if two in _TWO_CHAR_OPS:
                tokens.append(Token("op", two, i, depth))
                i += 2
                continue
            tokens.append(Token("op", c, i, depth))
        i += 1
    if depth:
        raise ScriptError("a '(' is not closed")
    return tokens


# ── Statements ──────────────────────────────────────────────────────────────────────────────────────────────────

#: Words that begin a statement at the top level (outside a CASE).
_STARTS = {"SELECT", "WITH", "DECLARE", "SET", "IF", "ELSE", "BEGIN", "END", "DROP", "CREATE", "ALTER", "INSERT",
           "UPDATE", "DELETE", "MERGE", "EXEC", "EXECUTE", "TRUNCATE", "WHILE", "USE", "GRANT", "REVOKE", "DENY",
           "BACKUP", "RESTORE", "DBCC", "KILL", "WAITFOR", "COMMIT", "ROLLBACK", "RECONFIGURE", "SHUTDOWN", "BULK",
           "PRINT", "RAISERROR", "THROW", "RETURN", "GOTO", "GO", "OPEN", "FETCH", "CLOSE", "DEALLOCATE"}
_SET_OPERATORS = {"UNION", "ALL", "EXCEPT", "INTERSECT"}


@dataclass
class Statement:
    tokens: list[Token]

    @property
    def head(self) -> str:
        return self.tokens[0].upper if self.tokens else ""

    def text(self, limit: int = 8) -> str:
        return " ".join(t.text for t in self.tokens[:limit])


def statements(tokens: list[Token]) -> list[Statement]:
    """The script split into statements: at a semicolon, or where a statement word starts a new one at the top level
    (a SELECT after UNION or after a CTE list, and END of a CASE, continue the statement)."""
    out: list[Statement] = []
    cur: list[Token] = []
    case_depth = 0
    main_select = False         # the current WITH statement already has its SELECT

    def close() -> None:
        nonlocal cur, case_depth, main_select
        if cur:
            out.append(Statement(cur))
        cur, case_depth, main_select = [], 0, False

    for i, t in enumerate(tokens):
        if t.kind == "semi":
            close()
            continue
        w = t.upper
        if w == "CASE":
            case_depth += 1
        elif w == "END" and case_depth:
            case_depth -= 1
            cur.append(t)
            continue
        if cur and t.depth == 0 and w in _STARTS and not (w == "ELSE" and case_depth):
            head = cur[0].upper
            prev = cur[-1]
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            new = True
            if w == "SELECT" and (prev.upper in _SET_OPERATORS or prev.kind == "lparen"
                                  or (head == "WITH" and not main_select)):
                new = False
            elif w == "WITH" and nxt is not None and (nxt.kind == "lparen" or nxt.upper in ("TIES", "ROLLUP", "CUBE")):
                new = False
            if new:
                close()
            elif w == "SELECT":
                main_select = True
        if w == "SELECT" and not cur:
            main_select = True
        cur.append(t)
    close()
    return out
