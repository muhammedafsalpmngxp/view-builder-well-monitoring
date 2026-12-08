"""The read-only database connection (design 8.6 and 12).

Every statement this tool sends goes through ``run_query``, and ``run_query`` refuses any script that does not pass
the validator's statement-shape check (SET NOCOUNT ON, DECLAREs, one final SELECT). The connection is opened with
ApplicationIntent=ReadOnly, pyodbc readonly=True and autocommit off, and every session ends with a rollback and a
close, whatever happened. The real guarantee is a read-only login (design 12.1); these are the second line.
"""
from __future__ import annotations

import re
import struct
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.config import Config, DbEnv, get_config
from app.safety.gate import Refused, gate_problems


#: ODBC type code of SQL Server's datetimeoffset (SQL_SS_TIMESTAMPOFFSET). pyodbc has no decoder for it, so any
#: query returning such a column fails ("ODBC SQL type -155 is not yet supported") unless one is registered.
#: FLAF's core.engineering_task_plan.actual_end is one.
SQL_SS_TIMESTAMPOFFSET = -155


def decode_datetimeoffset(raw: bytes | None) -> datetime | None:
    """The driver's fixed layout (year, month, day, hour, minute, second as shorts, fraction in 100 ns units, then
    the offset's hours and minutes) as a timezone-aware datetime. Microsoft documents this layout for pyodbc."""
    if raw is None:
        return None
    year, month, day, hour, minute, second, frac_100ns, tz_hour, tz_minute = struct.unpack("<6hI2h", raw)
    return datetime(year, month, day, hour, minute, second, frac_100ns // 10,
                    tzinfo=timezone(timedelta(hours=tz_hour, minutes=tz_minute)))


class DbUnavailable(RuntimeError):
    """The database settings are missing or the server cannot be reached."""


@dataclass
class QueryResult:
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    total_rows: int = 0
    result_sets: int = 0
    ms: int = 0
    error: str = ""
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"columns": self.columns, "rows": self.rows, "total_rows": self.total_rows,
                "result_sets": self.result_sets, "ms": self.ms, "error": self.error, "truncated": self.truncated}


def _odbc_value(value: str) -> str:
    """A connection-string value, braced so ; = { } in it cannot end the value early."""
    return "{" + str(value).replace("}", "}}") + "}"


def connect_string(db: DbEnv, connect_timeout: int) -> str:
    parts = [
        f"DRIVER={_odbc_value(db.driver)}",
        f"SERVER={_odbc_value(f'{db.server},{db.port}')}",
        f"DATABASE={_odbc_value(db.name)}",
        f"UID={_odbc_value(db.user)}",
        f"PWD={_odbc_value(db.password)}",
        f"Encrypt={db.encrypt}",
        f"TrustServerCertificate={db.trust_server_certificate}",
        "ApplicationIntent=ReadOnly",
        f"Connection Timeout={int(connect_timeout)}",
    ]
    return ";".join(parts) + ";"


def clean_error(text: str, db: DbEnv | None = None) -> str:
    """The SQL Server message without driver prefixes, server, user or password."""
    msg = str(text or "")
    msg = re.sub(r"\[(?:Microsoft|ODBC[^\]]*|SQL Server|unixODBC|FreeTDS)\]", "", msg)
    msg = re.sub(r"\(\d+\)\s*\(SQL\w+\)", "", msg)
    msg = re.sub(r"\(SQLExecDirectW\)|\(SQLDriverConnect\)", "", msg)
    if db is not None:
        for secret in (db.password, db.user, db.server):
            if secret and len(secret) >= 3:
                msg = msg.replace(secret, "***")
    msg = re.sub(r"^\s*\(?'?\d{5}'?,?\s*", "", msg.strip(" ('\""))
    msg = " ".join(msg.replace("\\n", " ").split())
    return msg[:1200]


def _plain(v: Any) -> Any:
    """A value JSON can hold."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, (date, dtime)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "<binary>"
    return str(v)


def connect(cfg: Config | None = None):
    """A read-only connection. The caller must close it (``run_query`` does)."""
    cfg = cfg or get_config()
    db = cfg.env.db
    if not db.ready:
        raise DbUnavailable("The database settings are missing: set SVB_DB_SERVER, SVB_DB_USER and SVB_DB_PASSWORD "
                            "in .env.")
    try:
        import pyodbc
    except ImportError as exc:  # pragma: no cover - depends on the machine
        raise DbUnavailable("pyodbc is not installed.") from exc
    try:
        conn = pyodbc.connect(connect_string(db, cfg.settings.limits.connect_timeout_seconds),
                              autocommit=False, readonly=True)
    except Exception as exc:  # noqa: BLE001 - every driver error becomes one clean message
        raise DbUnavailable("Cannot connect to the database: " + clean_error(str(exc), db)) from None
    conn.timeout = int(cfg.settings.limits.run_timeout_seconds)
    conn.add_output_converter(SQL_SS_TIMESTAMPOFFSET, decode_datetimeoffset)
    return conn


def run_query(sql: str, *, max_rows: int | None = None, timeout: int | None = None,
              cfg: Config | None = None) -> QueryResult:
    """Runs one validated script read-only and returns the first result set (up to ``max_rows`` rows), with the
    total row count and the number of result sets. Refuses, without connecting, any script the statement-shape
    check does not accept. Always rolls back and closes."""
    cfg = cfg or get_config()
    problems = gate_problems(sql, cfg.allowlist, cfg.settings.limits)
    if problems:
        raise Refused("; ".join(problems))
    limit = int(max_rows if max_rows is not None else cfg.settings.limits.run_max_rows)
    result = QueryResult()
    started = time.perf_counter()
    conn = connect(cfg)
    try:
        if timeout:
            conn.timeout = int(timeout)
        cur = conn.cursor()
        try:
            cur.execute(sql)
            while True:
                if cur.description is not None:
                    result.result_sets += 1
                    if result.result_sets == 1:
                        result.columns = [d[0] for d in cur.description]
                        while True:
                            batch = cur.fetchmany(1000)
                            if not batch:
                                break
                            for row in batch:
                                result.total_rows += 1
                                if len(result.rows) < limit:
                                    result.rows.append([_plain(v) for v in row])
                        result.truncated = result.total_rows > len(result.rows)
                if not cur.nextset():
                    break
        finally:
            cur.close()
    except Exception as exc:  # noqa: BLE001 - the message goes back to the author, cleaned
        result.error = clean_error(str(exc), cfg.env.db)
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()
    result.ms = int((time.perf_counter() - started) * 1000)
    return result
