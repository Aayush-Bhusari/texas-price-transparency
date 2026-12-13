"""The three tools the agent can call, all backed by a locked-down read-only warehouse connection.

find_procedure  turns words into one of the 74 procedure codes.
price_stats     returns the same price ranges the website shows (same rules, same rounding).
run_sql         runs one read-only SELECT for questions the first two cannot answer.

Every tool returns a JSON-safe dict. Problems the model can fix (unknown code, ambiguous metro,
bad SQL) come back as {"error": ...} so the model can retry instead of the program crashing.
"""

from __future__ import annotations

import datetime as dt
import inspect
import re
import threading
from collections.abc import Callable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from pricetx.export import BASE, MIN_RANGE, STATS
from pricetx.sqlutil import rows

ALL_TEXAS = "All Texas"
READ_ONLY_CONFIG: dict[str, str | int | bool] = {"enable_external_access": False, "threads": 2, "memory_limit": "2GB"}
MAX_ROWS = 50
SQL_TIMEOUT_SECONDS = 20
NOTE = "Negotiated rates in US dollars that BCBS Texas pays providers; not what a patient pays out of pocket."

# Same query the website uses (export.BASE and export.STATS), for every network and every metro at once.
STATS_FOR_CODE = f"""
SELECT network, CASE WHEN grouping(metro) = 1 THEN '{ALL_TEXAS}' ELSE metro END AS metro, {STATS}
FROM ({BASE}) WHERE code = ?
GROUP BY GROUPING SETS ((network, metro), (network))
HAVING count(*) >= {MIN_RANGE}
ORDER BY network, businesses DESC
"""

COMPARISON = """
SELECT network, compared_with, hospitals, hospital_median, others, other_median, ratio
FROM agg_hospital_vs_alternative WHERE code = ? ORDER BY network
"""

# Who is counted for each kind of service; mirrors export.RELEVANT in plain words.
INCLUDED = {
    "imaging": "hospitals only",
    "maternity": "hospitals only",
    "inpatient": "hospitals only",
    "lab": "hospitals and labs",
    "surgery": "hospitals and surgery centers",
}

# Tables described to the model for run_sql. Raw rate views are left out: they read files, which is blocked.
SQL_TABLES = (
    "dim_procedure",
    "dim_network",
    "dim_business",
    "fact_business_price",
    "agg_hospital_vs_alternative",
    "hospital_value",
)

_SQL_START = re.compile(r"^(select|with)\b", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset("a an and the of for in on to with at is what how much price prices cost costs".split())  # noqa: SIM905


class ToolError(Exception):
    """A problem the model can fix by calling the tool differently."""


def _json_safe(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, Decimal):
        return round(float(value), 2)
    if isinstance(value, dt.date):
        return value.isoformat()
    return value


def _norm_code(code: Any) -> str:
    text = str(code).strip().upper()
    return (text.lstrip("0") or "0") if text.isdigit() else text


def connect_read_only(warehouse: Path) -> duckdb.DuckDBPyConnection:
    """Read-only with no file access. Every agent-side connection uses these exact settings, because DuckDB
    refuses a second connection to the same file with different settings in the same process."""
    return duckdb.connect(str(warehouse), read_only=True, config=dict(READ_ONLY_CONFIG))


class Toolbox:
    """Holds one read-only connection; use as a context manager."""

    def __init__(self, warehouse: Path) -> None:
        if not warehouse.exists():
            raise FileNotFoundError(f"warehouse not found: {warehouse}")
        self.con = connect_read_only(warehouse)
        self.con.execute("SET lock_configuration = true")
        self.procedures = rows(
            self.con,
            "SELECT billing_code AS code, billing_code_type AS code_type, label, category, compare_class "
            "FROM dim_procedure ORDER BY category, label",
        )
        self._by_code = {p["code"]: p for p in self.procedures}
        self.networks = {r["network"]: r["display_name"] for r in rows(self.con, "SELECT * FROM dim_network")}
        snapshots = self.con.execute("SELECT DISTINCT snapshot::VARCHAR FROM fact_business_price ORDER BY 1")
        self.source = "BCBS Texas in-network rate files (Transparency in Coverage), snapshot " + ", ".join(
            s for (s,) in snapshots.fetchall()
        )
        self.facility_types = [
            t
            for (t,) in self.con.execute(
                "SELECT DISTINCT facility_type FROM dim_business WHERE facility_type IS NOT NULL ORDER BY 1"
            ).fetchall()
        ]
        self._stats_cache: dict[str, list[dict[str, Any]]] = {}
        self._handlers: dict[str, Callable[..., dict[str, Any]]] = {
            "find_procedure": self.find_procedure,
            "price_stats": self.price_stats,
            "run_sql": self.run_sql,
        }

    def __enter__(self) -> Toolbox:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.con.close()

    # ---- dispatch -------------------------------------------------------------------------

    def call(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Run a tool by name; argument mistakes and ToolErrors become {"error": ...}."""
        handler = self._handlers.get(name)
        if handler is None:
            return {"error": f"unknown tool {name!r}; available: {', '.join(self._handlers)}"}
        try:
            inspect.signature(handler).bind(**arguments)
        except TypeError as exc:
            return {"error": f"bad arguments for {name}: {exc}"}
        try:
            return handler(**arguments)
        except ToolError as exc:
            return {"error": str(exc)}

    # ---- tools ----------------------------------------------------------------------------

    def find_procedure(self, query: str) -> dict[str, Any]:
        words = {w for w in _WORD.findall(str(query).lower()) if w not in _STOP}
        scored = []
        for p in self.procedures:
            text = set(_WORD.findall(f"{p['code']} {p['label']} {p['category']}".lower()))
            if hits := len(words & text):
                scored.append((-hits, p["label"], p))
        if not scored:
            return {
                "matches": [],
                "note": "No word matched. Pick the closest procedure from this full list.",
                "all_procedures": [self._public(p) for p in self.procedures],
            }
        scored.sort(key=lambda s: (s[0], s[1]))
        return {"matches": [self._public(p) for _, _, p in scored[:5]]}

    def price_stats(self, code: str, network: str | None = None, metro: str | None = None) -> dict[str, Any]:
        proc = self._procedure(code)
        if network:
            self._network(network)
        found = [r for r in self._stats(proc["code"]) if not network or r["network"] == network]
        metro_name = self._metro(metro, {r["metro"] for r in found}) if metro else ALL_TEXAS
        prices = [
            {"network": r["network"], "network_name": self.networks[r["network"]], **self._numbers(r)}
            for r in found
            if r["metro"] == metro_name
        ]
        if not prices:
            raise ToolError(
                f"not enough data: fewer than {MIN_RANGE} businesses have a price for {proc['code']} "
                f"in {metro_name}" + (f" for {network}" if network else "")
            )
        comparison = [
            {k: _json_safe(v) for k, v in r.items()}
            for r in rows(self.con, COMPARISON, [proc["code"]])
            if not network or r["network"] == network
        ]
        return {
            "procedure": self._public(proc),
            "metro": metro_name,
            "included": INCLUDED.get(proc["category"], "all provider types")
            if proc["compare_class"] != "professional"
            else "all provider types (professional fee)",
            "prices": prices,
            "statewide_hospital_vs_alternative": comparison,
            "note": NOTE,
            "source": self.source,
        }

    def run_sql(self, sql: str) -> dict[str, Any]:
        query = str(sql).strip().rstrip(";").strip()
        if not _SQL_START.match(query):
            raise ToolError("only a single SELECT or WITH query is allowed")
        if ";" in query:
            raise ToolError("only one statement at a time")
        timer = threading.Timer(SQL_TIMEOUT_SECONDS, self.con.interrupt)
        timer.start()
        try:
            cur = self.con.execute(query)
            columns = [d[0] for d in cur.description]
            fetched = cur.fetchmany(MAX_ROWS + 1)
        except duckdb.Error as exc:
            raise ToolError(f"query failed: {exc}") from exc
        finally:
            timer.cancel()
        result: dict[str, Any] = {
            "columns": columns,
            "rows": [[_json_safe(v) for v in r] for r in fetched[:MAX_ROWS]],
            "truncated": len(fetched) > MAX_ROWS,
            "source": self.source,
        }
        if not fetched or fetched == [(0,)]:
            result["note"] = "Nothing matched. " + self._value_hint()
        return result

    # ---- specs for the model --------------------------------------------------------------

    def specs(self) -> list[dict[str, Any]]:
        """Tool descriptions in the format Ollama and OpenAI-style APIs expect."""
        tables = []
        for table in SQL_TABLES:
            cols = self.con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
                [table],
            ).fetchall()
            tables.append(f"{table}({', '.join(c for (c,) in cols)})")
        networks = ", ".join(self.networks)

        def spec(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
            return {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": {"type": "object", "properties": properties, "required": required},
                },
            }

        return [
            spec(
                "find_procedure",
                "Find the billing code for a medical procedure from plain words, e.g. 'knee MRI' or 'colonoscopy'.",
                {"query": {"type": "string", "description": "words describing the procedure, or a code"}},
                ["query"],
            ),
            spec(
                "price_stats",
                "Negotiated price range (p10, p25, median p50, p75, p90, spread = p90/p10) for one procedure code, "
                "across Texas or one metro, for one or all networks. Also returns the statewide hospital vs "
                "cheaper-setting comparison when one exists. These are the same numbers the website shows.",
                {
                    "code": {"type": "string", "description": "procedure code from find_procedure, e.g. 74177"},
                    "network": {"type": "string", "description": f"optional, one of: {networks}"},
                    "metro": {"type": "string", "description": "optional metro name such as Dallas or Houston"},
                },
                ["code"],
            ),
            spec(
                "run_sql",
                "Run one read-only DuckDB SELECT (max 50 rows) when the other tools cannot answer. "
                "fact_business_price has one rate per business (tin_value) per procedure and network; it does not "
                "apply the website's rules, so prefer price_stats for price ranges. "
                + self._value_hint()
                + " Tables: "
                + "; ".join(tables),
                {"sql": {"type": "string", "description": "a single SELECT or WITH query"}},
                ["sql"],
            ),
        ]

    # ---- helpers --------------------------------------------------------------------------

    def _value_hint(self) -> str:
        """Exact text values the model cannot guess; empty results usually mean a guessed value."""
        return (
            "Text values must match exactly, including case. "
            f"facility_type is one of: {', '.join(self.facility_types)}. "
            "metro holds full Census names such as 'Houston-Pasadena-The Woodlands, TX', so match a city with "
            "metro ILIKE '%houston%'. state is a two-letter code such as 'TX'."
        )

    @staticmethod
    def _public(p: Mapping[str, Any]) -> dict[str, Any]:
        return {k: p[k] for k in ("code", "code_type", "label", "category")}

    @staticmethod
    def _numbers(r: Mapping[str, Any]) -> dict[str, Any]:
        return {k: _json_safe(r[k]) for k in ("businesses", "p10", "p25", "p50", "p75", "p90", "spread")}

    def _procedure(self, code: Any) -> dict[str, Any]:
        proc = self._by_code.get(_norm_code(code))
        if proc is None:
            raise ToolError(f"unknown procedure code {code!r}; use find_procedure to look it up")
        return proc

    def _network(self, network: str) -> None:
        if network not in self.networks:
            raise ToolError(f"unknown network {network!r}; use one of: {', '.join(self.networks)}")

    def _stats(self, code: str) -> list[dict[str, Any]]:
        if code not in self._stats_cache:
            self._stats_cache[code] = [r for r in rows(self.con, STATS_FOR_CODE, [code]) if r["metro"] is not None]
        return self._stats_cache[code]

    @staticmethod
    def _metro(wanted: str, available: set[str]) -> str:
        if wanted.strip().casefold() in {"texas", "all texas", "statewide"}:
            return ALL_TEXAS
        names = sorted(available - {ALL_TEXAS, "Unknown"})
        exact = [m for m in names if m.casefold() == wanted.strip().casefold()]
        partial = exact or [m for m in names if wanted.strip().casefold() in m.casefold()]
        if len(partial) == 1:
            return partial[0]
        if partial:
            raise ToolError(f"metro {wanted!r} is ambiguous; pick one of: {'; '.join(partial)}")
        raise ToolError(f"no metro matching {wanted!r} has enough data; available: {'; '.join(names)}")
