"""Canonical, collation-independent table row digests for backup evidence.

Prepare (#125) and replace (#126) must fingerprint identical restored rows the
same way on PostgreSQL 16/17 even when database ``datcollate``/``datctype``,
``TimeZone``, ``extra_float_digits``, or insertion order differ.

Design:
- Pin lossless type-output GUCs with ``SET LOCAL`` (no commit; caller txn intact).
- Render each row as composite text under those GUCs, then UTF-8 bytes.
- Order by those bytes (bytea), not text collation.
- Aggregate fixed-width per-row SHA-256 hex (built-in ``sha256(bytea)``, no
  pgcrypto) so concatenation has no delimiter ambiguity; duplicates and in-row
  nulls stay distinct via composite output. Empty tables are handled by callers
  (empty digest string).

Does not print row payloads or digests to logs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SCHEMA_RE = re.compile(r"^[A-Za-z0-9_]+$")

# Match pg_dump-style float spelling and ISO timestamptz/interval/bytea output.
_CANONICAL_SET_LOCAL = (
    "SET LOCAL TimeZone TO 'UTC'",
    "SET LOCAL DateStyle TO 'ISO, YMD'",
    "SET LOCAL IntervalStyle TO 'iso_8601'",
    "SET LOCAL extra_float_digits TO 3",
    "SET LOCAL bytea_output TO 'hex'",
)

# encode(sha256(...), 'hex') length
ROW_DIGEST_HEX_LEN = 64


class CanonicalDigestError(ValueError):
    """Refuse unsafe identifiers or a non-canonical digest session."""


def validate_digest_ident(name: str, *, kind: str = "table") -> str:
    if kind == "schema":
        if not _SCHEMA_RE.fullmatch(name):
            raise CanonicalDigestError("unsafe schema for evidence")
    elif not _IDENT_RE.fullmatch(name):
        raise CanonicalDigestError(f"invalid {kind} name for digest")
    return name


def require_safe_table_idents(tables: Iterable[str]) -> list[str]:
    """Validate every table name before any SQL interpolation."""
    return [validate_digest_ident(table, kind="table") for table in tables]


def apply_canonical_row_formatting(conn: Any) -> None:
    """Pin session formatting for cross-server composite text output.

    Uses ``SET LOCAL`` only — does not commit or end the caller transaction.
    Requires UTF8 client encoding (fail closed otherwise).
    """
    row = conn.execute("SHOW client_encoding").fetchone()
    encoding = str(row[0]).upper().replace("-", "") if row else ""
    if encoding != "UTF8":
        raise CanonicalDigestError("client_encoding must be UTF8 for table digests")
    for stmt in _CANONICAL_SET_LOCAL:
        conn.execute(stmt)


def table_row_digest_sql(*, schema: str, table: str) -> str:
    """Return SQL that yields one SHA-256 hex digest for all rows in schema.table."""
    validate_digest_ident(schema, kind="schema")
    validate_digest_ident(table, kind="table")
    # Byte-ordered multiset fingerprint: each row → encode(sha256(utf8(composite)));
    # ORDER BY row_bytes (bytea) is collation-independent; fixed-width hex
    # concatenation avoids delimiter ambiguity. Built-in sha256(bytea) — no pgcrypto.
    return (
        "SELECT encode("
        "sha256(convert_to(COALESCE(string_agg(row_fp, '' ORDER BY row_bytes), ''), 'UTF8')), "
        "'hex') "
        "FROM ("
        "SELECT convert_to(CAST(t AS text), 'UTF8') AS row_bytes, "
        "encode(sha256(convert_to(CAST(t AS text), 'UTF8')), 'hex') AS row_fp "
        f'FROM "{schema}"."{table}" AS t'
        ") s"
    )


def compute_table_row_digest(conn: Any, *, schema: str, table: str) -> str:
    """Compute the canonical digest for one table. Caller must already have
    applied ``apply_canonical_row_formatting`` in this transaction when
    formatting GUCs may differ across endpoints.
    """
    sql = table_row_digest_sql(schema=schema, table=table)
    rows = conn.execute(sql).fetchone()
    return rows[0] if rows and rows[0] is not None else ""
