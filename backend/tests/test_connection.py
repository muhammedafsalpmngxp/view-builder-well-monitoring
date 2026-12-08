"""The database connection on a fake pyodbc: how it is opened, the datetimeoffset converter, and how values come back.

pyodbc cannot read SQL Server's datetimeoffset type (ODBC type -155) on its own: any query that returns such a
column fails with "ODBC SQL type -155 is not yet supported". FLAF's core.engineering_task_plan.actual_end is one.
"""
from __future__ import annotations

import struct
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_config, reset_config
from app.db import connection
from app.db.connection import SQL_SS_TIMESTAMPOFFSET, decode_datetimeoffset


def packed(year, month, day, hour, minute, second, frac_100ns, tz_hour, tz_minute) -> bytes:
    """The bytes the ODBC driver hands back for a datetimeoffset value."""
    return struct.pack("<6hI2h", year, month, day, hour, minute, second, frac_100ns, tz_hour, tz_minute)


def test_a_datetimeoffset_is_decoded_with_its_offset():
    value = decode_datetimeoffset(packed(2026, 3, 1, 14, 5, 9, 1234567, 4, 0))
    assert value == datetime(2026, 3, 1, 14, 5, 9, 123456, tzinfo=timezone(timedelta(hours=4)))


def test_a_negative_offset_keeps_its_minutes():
    value = decode_datetimeoffset(packed(2025, 12, 31, 23, 59, 59, 0, -3, -30))
    assert value.utcoffset() == -timedelta(hours=3, minutes=30)


def test_a_null_datetimeoffset_stays_null():
    assert decode_datetimeoffset(None) is None


def test_the_value_goes_out_as_text_with_its_offset():
    value = decode_datetimeoffset(packed(2026, 3, 1, 14, 5, 9, 0, 4, 0))
    assert connection._plain(value) == "2026-03-01 14:05:09+04:00"


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.description, self._rows = conn, None, []

    def execute(self, sql):
        self.conn.sent.append(sql)
        self.description = [("actual_end",)]
        raw = packed(2026, 3, 1, 14, 5, 9, 0, 4, 0)
        convert = self.conn.converters.get(SQL_SS_TIMESTAMPOFFSET)
        if convert is None:                       # what the real driver does without the converter
            raise RuntimeError("ODBC SQL type -155 is not yet supported.  column-index=0  type=-155")
        self._rows = [(convert(raw),)]

    def fetchmany(self, n):
        rows, self._rows = self._rows, []
        return rows

    def nextset(self):
        return False

    def close(self):
        pass


class FakeConn:
    def __init__(self):
        self.converters, self.sent, self.timeout = {}, [], 0
        self.rolled_back = self.closed = False

    def add_output_converter(self, sqltype, fn):
        self.converters[sqltype] = fn

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


@pytest.fixture
def fake_pyodbc(monkeypatch):
    monkeypatch.setenv("SVB_DB_SERVER", "db.example.test")
    monkeypatch.setenv("SVB_DB_USER", "reader")
    monkeypatch.setenv("SVB_DB_PASSWORD", "pw-test")
    reset_config()
    opened: list[tuple[FakeConn, dict]] = []

    def connect(_text, **kwargs):
        conn = FakeConn()
        opened.append((conn, kwargs))
        return conn

    monkeypatch.setitem(sys.modules, "pyodbc", types.SimpleNamespace(connect=connect))
    return opened


def test_every_connection_is_read_only_and_reads_datetimeoffset(fake_pyodbc):
    conn = connection.connect(get_config())
    _conn, kwargs = fake_pyodbc[0]
    assert kwargs == {"autocommit": False, "readonly": True}
    assert conn.converters[SQL_SS_TIMESTAMPOFFSET] is decode_datetimeoffset


def test_a_query_returning_a_datetimeoffset_column_works(fake_pyodbc):
    res = connection.run_query("SET NOCOUNT ON;\nSELECT [actual_end] FROM [AlTasnimBI].[core].[engineering_task_plan];",
                               cfg=get_config())
    assert res.error == "" and res.columns == ["actual_end"]
    assert res.rows == [["2026-03-01 14:05:09+04:00"]]
    conn, _ = fake_pyodbc[0]
    assert conn.rolled_back and conn.closed
