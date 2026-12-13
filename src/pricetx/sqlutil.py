"""Small helpers shared by every module that talks to DuckDB."""

from __future__ import annotations

from importlib import resources
from string import Template
from typing import Any

import duckdb


def load_sql(name: str, **params: Any) -> str:
    """Read src/pricetx/sql/<name> and fill ${placeholders}; fails loudly if one is missing."""
    text = (resources.files("pricetx") / "sql" / name).read_text()
    return Template(text).substitute({k: str(v) for k, v in params.items()})


def sql_list(values: tuple[str, ...]) -> str:
    """Render ('a', 'b') as a SQL list literal."""
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


def rows(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    """Run a query and return rows as dicts, rounding floats to 2 decimals for compact JSON."""
    cur = con.execute(sql, params or [])
    cols = [d[0] for d in cur.description]
    return [
        {c: round(v, 2) if isinstance(v, float) else v for c, v in zip(cols, r, strict=True)} for r in cur.fetchall()
    ]
