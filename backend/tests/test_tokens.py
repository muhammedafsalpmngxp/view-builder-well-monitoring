"""The tokenizer and statement splitter the token gate stands on (design 8.4, check 1)."""
from __future__ import annotations

import pytest

from app.safety.tokens import ScriptError, statements, tokenize


def _kinds(sql: str) -> list[tuple[str, str]]:
    return [(t.kind, t.text) for t in tokenize(sql)]


def test_comments_are_dropped_including_nested_block_comments():
    assert _kinds("SELECT /* a /* b */ c */ 1 -- tail\n") == [("word", "SELECT"), ("number", "1")]


def test_strings_brackets_and_quotes_are_single_tokens():
    toks = _kinds("SELECT N'it''s; DROP', [a]]b; c], \"q\"\"x\"")
    assert toks == [("word", "SELECT"), ("string", "N'it''s; DROP'"), ("comma", ","),
                    ("quoted", "[a]]b; c]"), ("comma", ","), ("quoted", '"q""x"')]


def test_bracketed_name_unescapes():
    t = tokenize("[a]]b]")[0]
    assert t.name == "a]b"


def test_variables_temp_names_and_two_char_operators():
    assert _kinds("@x <> @@v ##g #t >= 1") == [("var", "@x"), ("op", "<>"), ("var", "@@v"), ("temp", "##g"),
                                               ("temp", "#t"), ("op", ">="), ("number", "1")]


@pytest.mark.parametrize("sql", ["SELECT 'x", "SELECT [x", "/* x", "SELECT (1", "SELECT 1)"])
def test_unclosed_or_unbalanced_text_raises(sql):
    with pytest.raises(ScriptError):
        tokenize(sql)


def test_parenthesis_depth_is_recorded():
    toks = tokenize("SELECT (a)")
    assert [t.depth for t in toks] == [0, 0, 1, 0]


def _heads(sql: str) -> list[str]:
    return [s.head for s in statements(tokenize(sql))]


def test_statements_split_on_semicolons_and_on_a_new_statement_word():
    assert _heads("SET NOCOUNT ON; DECLARE @a INT = 1 SELECT @a AS [a]") == ["SET", "DECLARE", "SELECT"]


def test_a_cte_list_and_its_select_are_one_statement():
    sql = ";WITH a AS (SELECT 1 AS x), b AS (SELECT x FROM a) SELECT x FROM b UNION ALL SELECT 2"
    assert _heads(sql) == ["WITH"]


def test_a_second_select_after_a_cte_query_is_a_new_statement():
    assert _heads("WITH a AS (SELECT 1 AS x) SELECT x FROM a SELECT 2") == ["WITH", "SELECT"]


def test_case_end_and_else_do_not_split_a_statement():
    sql = "SELECT CASE WHEN 1 = 1 THEN 'a' ELSE 'b' END AS [c] FROM t"
    assert _heads(sql) == ["SELECT"]


def test_a_drop_after_a_query_without_semicolon_is_its_own_statement():
    assert _heads("SELECT 1 AS a DROP TABLE x") == ["SELECT", "DROP"]


def test_a_line_comment_also_ends_at_a_bare_carriage_return():
    """SQL Server ends a -- comment at CR or LF; the gate must not read the next line as comment."""
    assert ("word", "DROP") in _kinds("SELECT 1 -- note\rDROP TABLE x")
