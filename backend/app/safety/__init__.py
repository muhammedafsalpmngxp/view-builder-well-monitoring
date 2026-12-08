"""The validator: two independent checks (statement shapes on tokens, and the sqlglot tree). Both must accept."""
from __future__ import annotations

from app.config import Allowlist, Limits
from app.safety.ast_check import ast_problems
from app.safety.gate import gate_problems


def validate(sql: str, allow: Allowlist, limits: Limits, area_tables: set[str]) -> tuple[list[str], list[str]]:
    """(problems of the token check, problems of the tree check). Both empty means the script may run."""
    return gate_problems(sql, allow, limits), ast_problems(sql, allow, {t.lower() for t in area_tables})


def assert_safe(sql: str, allow: Allowlist, limits: Limits, area_tables: set[str]) -> None:
    """Raises Refused unless both checks accept: called again right before anything is sent to the database."""
    from app.safety.gate import Refused

    gate, tree = validate(sql, allow, limits, area_tables)
    if gate or tree:
        raise Refused("; ".join(gate + tree))
