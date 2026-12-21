"""
SQLite Persistence Layer for Real-Time FinMatch AI.

Stores live market instruments (India Mutual Funds from AMFI/mfapi.in,
India & Global ETFs/Stocks from Yahoo Finance, and user-uploaded PDF/doc factsheets),
FX rates, query audit logs, recommendation feedback, and saved watchlists.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple


DEFAULT_DB_PATH = Path("outputs/finmatch.db")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _content_hash(raw_text: str) -> str:
    return hashlib.sha256(raw_text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _translate_sql_for_pg(sql: str) -> str:
    """Translates SQLite parameter placeholders and minor syntax to PostgreSQL."""
    out = sql.replace("?", "%s")
    out = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "SERIAL PRIMARY KEY",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"\bREAL\b", "DOUBLE PRECISION", out)
    out = re.sub(
        r"\bopportunity_id\s+GLOB\s+'OPP\[0-9\]\[0-9\]\[0-9\]'",
        "opportunity_id ~ '^OPP[0-9]{3}$'",
        out,
    )
    return out


class _DualRow(dict):
    """Supports both dict['col'] and sqlite3.Row-style row[0] indexing."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class _PgCursorWrapper:
    def __init__(self, cur: Any, lastrowid: Optional[int] = None):
        self._cur = cur
        self.lastrowid = lastrowid
        self.rowcount = cur.rowcount

    def fetchone(self) -> Any:
        row = self._cur.fetchone()
        return _DualRow(row) if isinstance(row, dict) else row

    def fetchall(self) -> List[Any]:
        return [_DualRow(r) if isinstance(r, dict) else r for r in self._cur.fetchall()]


class _PgConnWrapper:
    """Minimal sqlite3-compatible wrapper around a psycopg3 connection."""

    def __init__(self, conn: Any):
        self._conn = conn

    def execute(self, sql: str, params: Tuple[Any, ...] | List[Any] = ()) -> _PgCursorWrapper:
        pg_sql = _translate_sql_for_pg(sql)
        low = pg_sql.lstrip().lower()
        returning_id = (
            low.startswith("insert into ")
            and "returning " not in low
            and "on conflict" not in low
            and any(
                tbl in low
                for tbl in ("query_logs", "feedback", "users", "saved_queries", "price_alerts", "saved_goals")
            )
        )
        if returning_id:
            pg_sql = pg_sql.rstrip().rstrip(";") + " RETURNING id"
        cur = self._conn.execute(pg_sql, params or None)
        last_id = None
        if returning_id:
            row = cur.fetchone()
            if row is not None:
                last_id = int(row["id"] if isinstance(row, dict) else row[0])
        return _PgCursorWrapper(cur, lastrowid=last_id)

    def executescript(self, script: str) -> None:
        for stmt in script.split(";"):
            s = stmt.strip()
            if s:
                self._conn.execute(_translate_sql_for_pg(s))

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


class FinMatchDB:
    """Thread-safe SQLite / PostgreSQL repository backing the real-time FinMatch AI platform."""

    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB_PATH,
        database_url: Optional[str] = None,
    ):
        raw_url = (database_url if database_url is not None else os.getenv("DATABASE_URL", "")).strip()
        if raw_url.startswith("postgres://"):
            raw_url = "postgresql://" + raw_url[len("postgres://"):]
        self.database_url = raw_url if raw_url.startswith("postgresql://") else ""
        self._is_pg = bool(self.database_url)
        self.db_path = Path(db_path)
        if not self._is_pg:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        if self._is_pg:
            import psycopg
            from psycopg.rows import dict_row

            raw_conn = psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=10)
            conn = _PgConnWrapper(raw_conn)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return

        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=15000;")
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS opportunities (
                    opportunity_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    category TEXT NOT NULL,
                    minimum_investment_inr REAL NOT NULL,
                    tenure_min_months REAL,
                    tenure_max_months REAL,
                    risk TEXT NOT NULL,
                    expected_return_min_pct REAL,
                    expected_return_max_pct REAL,
                    return_type TEXT NOT NULL,
                    source_document TEXT NOT NULL,
                    extraction_confidence REAL NOT NULL,
                    raw_text TEXT DEFAULT '',
                    source_format TEXT DEFAULT 'live',
                    content_hash TEXT DEFAULT '',
                    is_core INTEGER DEFAULT 0,
                    market TEXT DEFAULT 'india_mf',
                    currency TEXT DEFAULT 'INR',
                    latest_price REAL,
                    latest_price_inr REAL,
                    price_date TEXT,
                    cagr_1y_pct REAL,
                    cagr_3y_pct REAL,
                    cagr_5y_pct REAL,
                    volatility_pct REAL,
                    max_drawdown_pct REAL,
                    sparkline_json TEXT DEFAULT '[]',
                    sparkline_3y_json TEXT DEFAULT '[]',
                    sparkline_5y_json TEXT DEFAULT '[]',
                    external_symbol TEXT,
                    data_source TEXT DEFAULT 'manual',
                    last_synced_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS query_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query_text TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'hybrid',
                    parsed_constraints_json TEXT NOT NULL,
                    result_count INTEGER NOT NULL DEFAULT 0,
                    top_ids_json TEXT NOT NULL DEFAULT '[]',
                    guardrail_triggered INTEGER NOT NULL DEFAULT 0,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    opportunity_id TEXT NOT NULL,
                    query_text TEXT NOT NULL,
                    rating INTEGER NOT NULL CHECK (rating IN (-1, 1)),
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS saved_queries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL DEFAULT 'guest',
                    label TEXT NOT NULL,
                    query_text TEXT NOT NULL,
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watchlist (
                    user_id TEXT NOT NULL DEFAULT 'guest',
                    opportunity_id TEXT NOT NULL,
                    entry_price REAL,
                    units REAL DEFAULT 0,
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, opportunity_id)
                );

                CREATE TABLE IF NOT EXISTS price_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL DEFAULT 'guest',
                    opportunity_id TEXT NOT NULL,
                    condition TEXT NOT NULL CHECK (condition IN ('price_above', 'price_below', 'drawdown_above')),
                    threshold REAL NOT NULL,
                    note TEXT DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS saved_goals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL DEFAULT 'guest',
                    goal_name TEXT NOT NULL,
                    target_amount_inr REAL NOT NULL,
                    current_corpus_inr REAL NOT NULL DEFAULT 0,
                    years INTEGER NOT NULL,
                    expected_return_pct REAL NOT NULL,
                    inflation_pct REAL NOT NULL DEFAULT 6.0,
                    adjust_for_inflation INTEGER NOT NULL DEFAULT 1,
                    required_monthly_sip_inr REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Migrate older DB tables safely if missing new live-market columns
            def _table_cols(tbl: str) -> set[str]:
                if self._is_pg:
                    rows = conn.execute(
                        "SELECT column_name AS name FROM information_schema.columns WHERE table_name = ?",
                        (tbl,),
                    ).fetchall()
                else:
                    rows = conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                return {r["name"] for r in rows}

            existing_cols = _table_cols("opportunities")
            migrations = [
                ("market", "TEXT DEFAULT 'uploaded'"),
                ("currency", "TEXT DEFAULT 'INR'"),
                ("latest_price", "REAL"),
                ("latest_price_inr", "REAL"),
                ("price_date", "TEXT"),
                ("cagr_1y_pct", "REAL"),
                ("cagr_3y_pct", "REAL"),
                ("cagr_5y_pct", "REAL"),
                ("volatility_pct", "REAL"),
                ("max_drawdown_pct", "REAL"),
                ("sparkline_json", "TEXT DEFAULT '[]'"),
                ("sparkline_3y_json", "TEXT DEFAULT '[]'"),
                ("sparkline_5y_json", "TEXT DEFAULT '[]'"),
                ("external_symbol", "TEXT"),
                ("data_source", "TEXT DEFAULT 'manual'"),
                ("last_synced_at", "TEXT"),
            ]
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE opportunities ADD COLUMN {col_name} {col_def}")

            # Safely migrate saved_queries, watchlist, price_alerts to include user_id scoping
            sq_cols = _table_cols("saved_queries")
            if "user_id" not in sq_cols:
                conn.execute("ALTER TABLE saved_queries ADD COLUMN user_id TEXT NOT NULL DEFAULT 'guest'")

            al_cols = _table_cols("price_alerts")
            if "user_id" not in al_cols:
                conn.execute("ALTER TABLE price_alerts ADD COLUMN user_id TEXT NOT NULL DEFAULT 'guest'")

            wl_cols = _table_cols("watchlist")
            if not self._is_pg and "user_id" not in wl_cols:
                conn.executescript(
                    """
                    CREATE TABLE watchlist_new (
                        user_id TEXT NOT NULL DEFAULT 'guest',
                        opportunity_id TEXT NOT NULL,
                        entry_price REAL,
                        units REAL DEFAULT 0,
                        note TEXT DEFAULT '',
                        created_at TEXT NOT NULL,
                        PRIMARY KEY (user_id, opportunity_id)
                    );
                    INSERT INTO watchlist_new (user_id, opportunity_id, entry_price, units, note, created_at)
                    SELECT 'guest', opportunity_id, entry_price, units, note, created_at FROM watchlist;
                    DROP TABLE watchlist;
                    ALTER TABLE watchlist_new RENAME TO watchlist;
                    """
                )

    def _row_to_opportunity(self, row: sqlite3.Row, include_meta: bool = True) -> Dict[str, Any]:
        rec: Dict[str, Any] = {
            "opportunity_id": row["opportunity_id"],
            "name": row["name"],
            "provider": row["provider"],
            "category": row["category"],
            "minimum_investment_inr": int(row["minimum_investment_inr"])
            if float(row["minimum_investment_inr"]).is_integer()
            else round(float(row["minimum_investment_inr"]), 2),
            "tenure_min_months": row["tenure_min_months"],
            "tenure_max_months": row["tenure_max_months"],
            "risk": row["risk"],
            "expected_return_min_pct": row["expected_return_min_pct"],
            "expected_return_max_pct": row["expected_return_max_pct"],
            "return_type": row["return_type"],
            "source_document": row["source_document"],
            "extraction_confidence": float(row["extraction_confidence"]),
        }
        if include_meta:
            raw_spark = row["sparkline_json"] or "[]"
            try:
                spark = json.loads(raw_spark)
            except json.JSONDecodeError:
                spark = []
            try:
                spark_3y = json.loads(row["sparkline_3y_json"] or "[]")
            except (json.JSONDecodeError, KeyError, IndexError):
                spark_3y = []
            try:
                spark_5y = json.loads(row["sparkline_5y_json"] or "[]")
            except (json.JSONDecodeError, KeyError, IndexError):
                spark_5y = []
            rec.update(
                {
                    "raw_text": row["raw_text"] or "",
                    "source_format": row["source_format"] or "live",
                    "is_core": bool(row["is_core"]),
                    "market": row["market"] or "uploaded",
                    "currency": row["currency"] or "INR",
                    "latest_price": row["latest_price"],
                    "latest_price_inr": row["latest_price_inr"],
                    "price_date": row["price_date"],
                    "cagr_1y_pct": row["cagr_1y_pct"],
                    "cagr_3y_pct": row["cagr_3y_pct"],
                    "cagr_5y_pct": row["cagr_5y_pct"],
                    "volatility_pct": row["volatility_pct"],
                    "max_drawdown_pct": row["max_drawdown_pct"],
                    "sparkline": spark,
                    "sparkline_3y": spark_3y,
                    "sparkline_5y": spark_5y,
                    "external_symbol": row["external_symbol"],
                    "data_source": row["data_source"] or "manual",
                    "last_synced_at": row["last_synced_at"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "content_hash": row["content_hash"] or "",
                }
            )
        return rec

    # ------------------------------------------------------------------
    # Meta / FX Rate Storage
    # ------------------------------------------------------------------
    def set_meta(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), _utc_now_iso()),
            )

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    # ------------------------------------------------------------------
    # Cleanup Legacy Mock Rows
    # ------------------------------------------------------------------
    def purge_legacy_mock_records(self) -> int:
        """Removes any old static OPP001..OPP030 demo rows from SQLite."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM opportunities
                WHERE (data_source = 'manual' OR data_source IS NULL OR data_source = 'mock')
                  AND opportunity_id GLOB 'OPP[0-9][0-9][0-9]'
                  AND is_core = 1
                """
            )
            return cur.rowcount

    # ------------------------------------------------------------------
    # Catalog Operations
    # ------------------------------------------------------------------
    def upsert_opportunity(
        self,
        record: Dict[str, Any],
        raw_text: str = "",
        source_format: str = "live",
        is_core: bool = False,
    ) -> None:
        now = _utc_now_iso()
        c_hash = _content_hash(raw_text or json.dumps(record, sort_keys=True, default=str))
        spark = record.get("sparkline") or []
        spark_json = json.dumps(spark) if isinstance(spark, list) else str(spark)
        spark_3y = record.get("sparkline_3y") or []
        spark_3y_json = json.dumps(spark_3y) if isinstance(spark_3y, list) else str(spark_3y)
        spark_5y = record.get("sparkline_5y") or []
        spark_5y_json = json.dumps(spark_5y) if isinstance(spark_5y, list) else str(spark_5y)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO opportunities (
                    opportunity_id, name, provider, category, minimum_investment_inr,
                    tenure_min_months, tenure_max_months, risk,
                    expected_return_min_pct, expected_return_max_pct, return_type,
                    source_document, extraction_confidence, raw_text, source_format,
                    content_hash, is_core,
                    market, currency, latest_price, latest_price_inr, price_date,
                    cagr_1y_pct, cagr_3y_pct, cagr_5y_pct, volatility_pct, max_drawdown_pct,
                    sparkline_json, sparkline_3y_json, sparkline_5y_json, external_symbol, data_source, last_synced_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(opportunity_id) DO UPDATE SET
                    name = excluded.name,
                    provider = excluded.provider,
                    category = excluded.category,
                    minimum_investment_inr = excluded.minimum_investment_inr,
                    tenure_min_months = excluded.tenure_min_months,
                    tenure_max_months = excluded.tenure_max_months,
                    risk = excluded.risk,
                    expected_return_min_pct = excluded.expected_return_min_pct,
                    expected_return_max_pct = excluded.expected_return_max_pct,
                    return_type = excluded.return_type,
                    source_document = excluded.source_document,
                    extraction_confidence = excluded.extraction_confidence,
                    raw_text = excluded.raw_text,
                    source_format = excluded.source_format,
                    content_hash = excluded.content_hash,
                    market = excluded.market,
                    currency = excluded.currency,
                    latest_price = excluded.latest_price,
                    latest_price_inr = excluded.latest_price_inr,
                    price_date = excluded.price_date,
                    cagr_1y_pct = excluded.cagr_1y_pct,
                    cagr_3y_pct = excluded.cagr_3y_pct,
                    cagr_5y_pct = excluded.cagr_5y_pct,
                    volatility_pct = excluded.volatility_pct,
                    max_drawdown_pct = excluded.max_drawdown_pct,
                    sparkline_json = excluded.sparkline_json,
                    sparkline_3y_json = excluded.sparkline_3y_json,
                    sparkline_5y_json = excluded.sparkline_5y_json,
                    external_symbol = excluded.external_symbol,
                    data_source = excluded.data_source,
                    last_synced_at = excluded.last_synced_at,
                    updated_at = excluded.updated_at
                """,
                (
                    record["opportunity_id"],
                    record["name"],
                    record["provider"],
                    record["category"],
                    float(record["minimum_investment_inr"]),
                    record.get("tenure_min_months"),
                    record.get("tenure_max_months"),
                    record["risk"],
                    record.get("expected_return_min_pct"),
                    record.get("expected_return_max_pct"),
                    record["return_type"],
                    record["source_document"],
                    float(record.get("extraction_confidence", 1.0)),
                    raw_text or record.get("raw_text", ""),
                    source_format,
                    c_hash,
                    1 if is_core else 0,
                    record.get("market", "uploaded"),
                    record.get("currency", "INR"),
                    record.get("latest_price"),
                    record.get("latest_price_inr"),
                    record.get("price_date"),
                    record.get("cagr_1y_pct"),
                    record.get("cagr_3y_pct"),
                    record.get("cagr_5y_pct"),
                    record.get("volatility_pct"),
                    record.get("max_drawdown_pct"),
                    spark_json,
                    spark_3y_json,
                    spark_5y_json,
                    record.get("external_symbol"),
                    record.get("data_source", "manual"),
                    record.get("last_synced_at", now),
                    now,
                    now,
                ),
            )

    def list_opportunities(
        self,
        include_meta: bool = True,
        risk: Optional[str] = None,
        category: Optional[str] = None,
        provider: Optional[str] = None,
        return_type: Optional[str] = None,
        market: Optional[str] = None,
        max_budget: Optional[float] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []

        if risk:
            clauses.append("LOWER(risk) = LOWER(?)")
            params.append(risk)
        if category:
            clauses.append("LOWER(category) = LOWER(?)")
            params.append(category)
        if provider:
            clauses.append("LOWER(provider) = LOWER(?)")
            params.append(provider)
        if return_type:
            clauses.append("LOWER(return_type) = LOWER(?)")
            params.append(return_type)
        if market:
            clauses.append("LOWER(market) = LOWER(?)")
            params.append(market)
        if max_budget is not None:
            clauses.append("minimum_investment_inr <= ?")
            params.append(float(max_budget))
        if search:
            like = f"%{search.strip()}%"
            clauses.append(
                "(opportunity_id LIKE ? OR name LIKE ? OR provider LIKE ? OR category LIKE ? OR external_symbol LIKE ? OR raw_text LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])

        sql = "SELECT * FROM opportunities"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY market ASC, opportunity_id ASC"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_opportunity(r, include_meta=include_meta) for r in rows]

    def get_opportunity(
        self, opp_id: str, include_meta: bool = True
    ) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM opportunities WHERE UPPER(opportunity_id) = UPPER(?)",
                (opp_id.strip(),),
            ).fetchone()
        if not row:
            return None
        return self._row_to_opportunity(row, include_meta=include_meta)

    def delete_opportunity(self, opp_id: str, allow_core: bool = True) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT opportunity_id FROM opportunities WHERE UPPER(opportunity_id) = UPPER(?)",
                (opp_id.strip(),),
            ).fetchone()
            if not row:
                return False, f"Instrument '{opp_id}' not found."
            conn.execute(
                "DELETE FROM opportunities WHERE UPPER(opportunity_id) = UPPER(?)",
                (opp_id.strip(),),
            )
        return True, f"Removed '{opp_id}'."

    def next_custom_id(self) -> str:
        """Generates the next sequential DOCxxx ID for uploaded factsheets."""
        with self._connect() as conn:
            rows = conn.execute("SELECT opportunity_id FROM opportunities").fetchall()
        max_num = 0
        for r in rows:
            oid = str(r["opportunity_id"]).upper()
            if oid.startswith("DOC") and oid[3:].isdigit():
                max_num = max(max_num, int(oid[3:]))
        return f"DOC{max_num + 1:03d}"

    def get_catalog_vocabulary(self) -> Tuple[List[str], List[str]]:
        with self._connect() as conn:
            providers = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT provider FROM opportunities ORDER BY provider ASC"
                ).fetchall()
            ]
            categories = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT category FROM opportunities ORDER BY category ASC"
                ).fetchall()
            ]
        return providers, categories

    # ------------------------------------------------------------------
    # Query Logs
    # ------------------------------------------------------------------
    def log_query(
        self,
        query_text: str,
        mode: str,
        parsed_constraints: Dict[str, Any],
        top_ids: List[str],
        guardrail_triggered: bool,
        latency_ms: float,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO query_logs (
                    query_text, mode, parsed_constraints_json, result_count,
                    top_ids_json, guardrail_triggered, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    query_text,
                    mode,
                    json.dumps(parsed_constraints),
                    len(top_ids),
                    json.dumps(top_ids),
                    1 if guardrail_triggered else 0,
                    round(latency_ms, 2),
                    _utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def get_recent_queries(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM query_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        results: List[Dict[str, Any]] = []
        for r in rows:
            results.append(
                {
                    "id": r["id"],
                    "query_text": r["query_text"],
                    "mode": r["mode"],
                    "result_count": r["result_count"],
                    "top_ids": json.loads(r["top_ids_json"] or "[]"),
                    "guardrail_triggered": bool(r["guardrail_triggered"]),
                    "latency_ms": r["latency_ms"],
                    "created_at": r["created_at"],
                }
            )
        return results

    # ------------------------------------------------------------------
    # Feedback
    # ------------------------------------------------------------------
    def add_feedback(
        self, opportunity_id: str, query_text: str, rating: int, note: str = ""
    ) -> Dict[str, Any]:
        if rating not in (-1, 1):
            raise ValueError("Rating must be 1 (helpful) or -1 (not helpful).")
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO feedback (opportunity_id, query_text, rating, note, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (opportunity_id.strip().upper(), query_text.strip(), rating, note.strip(), now),
            )
            fid = int(cur.lastrowid)
        return {
            "id": fid,
            "opportunity_id": opportunity_id.strip().upper(),
            "query_text": query_text.strip(),
            "rating": rating,
            "note": note.strip(),
            "created_at": now,
        }

    def list_feedback(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feedback ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_feedback_summary(self) -> Dict[str, Any]:
        with self._connect() as conn:
            up = conn.execute("SELECT COUNT(*) FROM feedback WHERE rating = 1").fetchone()[0]
            down = conn.execute("SELECT COUNT(*) FROM feedback WHERE rating = -1").fetchone()[0]
            total = up + down
        return {
            "total": total,
            "positive": up,
            "negative": down,
            "approval_rate": round(up / total, 4) if total > 0 else None,
        }

    # ------------------------------------------------------------------
    # Users (Auth)
    # ------------------------------------------------------------------
    def create_user(self, name: str, email: str, password_hash: str) -> Dict[str, Any]:
        clean_email = email.strip().lower()
        clean_name = name.strip()
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
            if existing:
                raise ValueError("An account with this email already exists.")
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (clean_name, clean_email, password_hash, now),
            )
            uid = int(cur.lastrowid)
        return {"id": uid, "name": clean_name, "email": clean_email, "created_at": now}

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
        return dict(row) if row else None

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ?", (int(user_id),)
            ).fetchone()
        return dict(row) if row else None

    def count_users(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])

    def list_user_ids(self) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id FROM users ORDER BY id").fetchall()
        return [str(r["id"]) for r in rows]

    # ------------------------------------------------------------------
    # Saved Queries (Per-User Scoped)
    # ------------------------------------------------------------------
    def save_query(
        self, label: str, query_text: str, notes: str = "", user_id: str = "guest"
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO saved_queries (user_id, label, query_text, notes, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (str(user_id), label.strip(), query_text.strip(), notes.strip(), now),
            )
            sid = int(cur.lastrowid)
        return {
            "id": sid,
            "user_id": str(user_id),
            "label": label.strip(),
            "query_text": query_text.strip(),
            "notes": notes.strip(),
            "created_at": now,
        }

    def list_saved_queries(self, user_id: str = "guest") -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM saved_queries WHERE user_id = ? ORDER BY id DESC",
                (str(user_id),),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_saved_query(self, saved_id: int, user_id: str = "guest") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM saved_queries WHERE id = ? AND user_id = ?",
                (saved_id, str(user_id)),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Watchlist & Price / Drawdown Alerts (Per-User Scoped)
    # ------------------------------------------------------------------
    def upsert_watchlist(
        self,
        opportunity_id: str,
        entry_price: Optional[float] = None,
        units: float = 0.0,
        note: str = "",
        user_id: str = "guest",
    ) -> Dict[str, Any]:
        oid = opportunity_id.strip()
        opp = self.get_opportunity(oid, include_meta=True)
        if not opp:
            raise ValueError(f"Instrument '{oid}' not found.")
        if entry_price is None and opp.get("latest_price") is not None:
            entry_price = float(opp["latest_price"])
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO watchlist (user_id, opportunity_id, entry_price, units, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, opportunity_id) DO UPDATE SET
                    entry_price = excluded.entry_price,
                    units = excluded.units,
                    note = excluded.note
                """,
                (str(user_id), opp["opportunity_id"], entry_price, max(0.0, float(units or 0)), note.strip(), now),
            )
        return self.get_watchlist_item(opp["opportunity_id"], user_id=user_id)

    def get_watchlist_item(
        self, opportunity_id: str, user_id: str = "guest"
    ) -> Optional[Dict[str, Any]]:
        for item in self.list_watchlist(user_id=user_id):
            if item["opportunity_id"].upper() == opportunity_id.strip().upper():
                return item
        return None

    def list_watchlist(self, user_id: str = "guest") -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM watchlist WHERE user_id = ? ORDER BY created_at DESC",
                (str(user_id),),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            opp = self.get_opportunity(r["opportunity_id"], include_meta=True)
            if not opp:
                continue
            entry = r["entry_price"]
            cur_price = opp.get("latest_price")
            units = float(r["units"] or 0.0)
            pnl_pct = None
            pnl_amt = None
            if entry and cur_price and float(entry) > 0:
                pnl_pct = round(((float(cur_price) / float(entry)) - 1.0) * 100.0, 2)
                if units > 0:
                    fx = float(self.get_meta("usd_inr_rate", 85.0) or 85.0)
                    unit_diff = float(cur_price) - float(entry)
                    if opp.get("currency") == "USD":
                        unit_diff *= fx
                    pnl_amt = round(unit_diff * units, 2)
            out.append(
                {
                    "opportunity_id": opp["opportunity_id"],
                    "name": opp["name"],
                    "provider": opp["provider"],
                    "category": opp["category"],
                    "market": opp["market"],
                    "currency": opp["currency"],
                    "risk": opp["risk"],
                    "latest_price": cur_price,
                    "latest_price_inr": opp.get("latest_price_inr"),
                    "price_date": opp.get("price_date"),
                    "cagr_1y_pct": opp.get("cagr_1y_pct"),
                    "volatility_pct": opp.get("volatility_pct"),
                    "max_drawdown_pct": opp.get("max_drawdown_pct"),
                    "sparkline": opp.get("sparkline", []),
                    "entry_price": entry,
                    "units": units,
                    "pnl_pct": pnl_pct,
                    "pnl_inr": pnl_amt,
                    "note": r["note"] or "",
                    "created_at": r["created_at"],
                }
            )
        return out

    def remove_watchlist(self, opportunity_id: str, user_id: str = "guest") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM watchlist WHERE user_id = ? AND UPPER(opportunity_id) = UPPER(?)",
                (str(user_id), opportunity_id.strip()),
            )
            return cur.rowcount > 0

    def add_alert(
        self,
        opportunity_id: str,
        condition: str,
        threshold: float,
        note: str = "",
        user_id: str = "guest",
    ) -> Dict[str, Any]:
        if condition not in ("price_above", "price_below", "drawdown_above"):
            raise ValueError("condition must be price_above, price_below, or drawdown_above.")
        opp = self.get_opportunity(opportunity_id.strip(), include_meta=False)
        if not opp:
            raise ValueError(f"Instrument '{opportunity_id}' not found.")
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO price_alerts (user_id, opportunity_id, condition, threshold, note, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (str(user_id), opp["opportunity_id"], condition, float(threshold), note.strip(), now),
            )
            aid = int(cur.lastrowid)
        return next((a for a in self.list_alerts(user_id=user_id) if a["id"] == aid), {"id": aid})

    def list_alerts(self, user_id: str = "guest") -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM price_alerts WHERE user_id = ? ORDER BY id DESC",
                (str(user_id),),
            ).fetchall()
        results: List[Dict[str, Any]] = []
        for r in rows:
            opp = self.get_opportunity(r["opportunity_id"], include_meta=True)
            cur_price = opp.get("latest_price") if opp else None
            cur_dd = opp.get("max_drawdown_pct") if opp else None
            thr = float(r["threshold"])
            cond = r["condition"]

            triggered = False
            actual_val = None
            if cond == "price_above" and cur_price is not None:
                actual_val = float(cur_price)
                triggered = actual_val >= thr
            elif cond == "price_below" and cur_price is not None:
                actual_val = float(cur_price)
                triggered = actual_val <= thr
            elif cond == "drawdown_above" and cur_dd is not None:
                actual_val = float(cur_dd)
                triggered = actual_val >= thr

            results.append(
                {
                    "id": r["id"],
                    "opportunity_id": r["opportunity_id"],
                    "name": opp["name"] if opp else r["opportunity_id"],
                    "currency": opp.get("currency", "INR") if opp else "INR",
                    "condition": cond,
                    "threshold": thr,
                    "current_value": actual_val,
                    "triggered": bool(triggered and r["is_active"]),
                    "is_active": bool(r["is_active"]),
                    "note": r["note"] or "",
                    "created_at": r["created_at"],
                }
            )
        return results

    def delete_alert(self, alert_id: int, user_id: str = "guest") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM price_alerts WHERE id = ? AND user_id = ?",
                (alert_id, str(user_id)),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Saved Multi-Goal Tracker (Per-User Scoped)
    # ------------------------------------------------------------------
    def save_goal(
        self,
        goal_name: str,
        target_amount_inr: float,
        current_corpus_inr: float,
        years: int,
        expected_return_pct: float,
        inflation_pct: float,
        adjust_for_inflation: bool,
        required_monthly_sip_inr: float,
        user_id: str = "guest",
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO saved_goals (
                    user_id, goal_name, target_amount_inr, current_corpus_inr,
                    years, expected_return_pct, inflation_pct, adjust_for_inflation,
                    required_monthly_sip_inr, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(user_id),
                    goal_name.strip(),
                    float(target_amount_inr),
                    float(current_corpus_inr),
                    int(years),
                    float(expected_return_pct),
                    float(inflation_pct),
                    1 if adjust_for_inflation else 0,
                    float(required_monthly_sip_inr),
                    now,
                ),
            )
            gid = int(cur.lastrowid)
        return next((g for g in self.list_goals(user_id=user_id) if g["id"] == gid), {"id": gid})

    def list_goals(self, user_id: str = "guest") -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM saved_goals WHERE user_id = ? ORDER BY id DESC",
                (str(user_id),),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            target = float(r["target_amount_inr"])
            eff_target = (
                target * ((1.0 + float(r["inflation_pct"]) / 100.0) ** int(r["years"]))
                if r["adjust_for_inflation"]
                else target
            )
            corpus = float(r["current_corpus_inr"])
            pct = round(min(100.0, (corpus / eff_target) * 100.0), 1) if eff_target > 0 else 0.0
            out.append(
                {
                    "id": r["id"],
                    "goal_name": r["goal_name"],
                    "target_amount_inr": round(target, 0),
                    "effective_target_inr": round(eff_target, 0),
                    "current_corpus_inr": round(corpus, 0),
                    "progress_pct": pct,
                    "years": int(r["years"]),
                    "expected_return_pct": float(r["expected_return_pct"]),
                    "inflation_pct": float(r["inflation_pct"]),
                    "adjust_for_inflation": bool(r["adjust_for_inflation"]),
                    "required_monthly_sip_inr": round(float(r["required_monthly_sip_inr"]), 0),
                    "created_at": r["created_at"],
                }
            )
        return out

    def delete_goal(self, goal_id: int, user_id: str = "guest") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM saved_goals WHERE id = ? AND user_id = ?",
                (goal_id, str(user_id)),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Live Market Analytics Summary
    # ------------------------------------------------------------------
    def get_analytics(self) -> Dict[str, Any]:
        opps = self.list_opportunities(include_meta=True)
        by_risk: Dict[str, int] = {}
        by_category: Dict[str, int] = {}
        by_market: Dict[str, int] = {}
        by_source: Dict[str, int] = {}
        cagrs_1y: List[float] = []
        vols: List[float] = []
        scatter: List[Dict[str, Any]] = []

        for o in opps:
            by_risk[o["risk"]] = by_risk.get(o["risk"], 0) + 1
            by_category[o["category"]] = by_category.get(o["category"], 0) + 1
            mkt = o.get("market", "uploaded")
            by_market[mkt] = by_market.get(mkt, 0) + 1
            src = o.get("data_source", "manual")
            by_source[src] = by_source.get(src, 0) + 1

            c1 = o.get("cagr_1y_pct")
            v = o.get("volatility_pct")
            if c1 is not None:
                cagrs_1y.append(float(c1))
            if v is not None:
                vols.append(float(v))
            if c1 is not None and v is not None:
                scatter.append(
                    {
                        "id": o["opportunity_id"],
                        "name": o["name"],
                        "market": mkt,
                        "risk": o["risk"],
                        "volatility_pct": round(float(v), 2),
                        "cagr_1y_pct": round(float(c1), 2),
                    }
                )

        top_performers = sorted(
            [o for o in opps if o.get("cagr_1y_pct") is not None],
            key=lambda x: float(x["cagr_1y_pct"]),
            reverse=True,
        )[:5]

        lowest_vol = sorted(
            [o for o in opps if o.get("volatility_pct") is not None],
            key=lambda x: float(x["volatility_pct"]),
        )[:5]

        with self._connect() as conn:
            total_queries = conn.execute("SELECT COUNT(*) FROM query_logs").fetchone()[0]
            guardrail_hits = conn.execute(
                "SELECT COUNT(*) FROM query_logs WHERE guardrail_triggered = 1"
            ).fetchone()[0]
            avg_latency = conn.execute(
                "SELECT AVG(latency_ms) FROM query_logs"
            ).fetchone()[0]

        fx_usd_inr = self.get_meta("usd_inr_rate")
        last_sync = self.get_meta("last_live_sync")

        return {
            "total_opportunities": len(opps),
            "unique_providers": len({o["provider"] for o in opps}),
            "unique_categories": len(by_category),
            "usd_inr_rate": fx_usd_inr,
            "last_synced_at": last_sync,
            "avg_cagr_1y_pct": round(sum(cagrs_1y) / len(cagrs_1y), 2) if cagrs_1y else 0.0,
            "avg_volatility_pct": round(sum(vols) / len(vols), 2) if vols else 0.0,
            "distributions": {
                "market": by_market,
                "risk": by_risk,
                "category": dict(sorted(by_category.items(), key=lambda x: -x[1])),
                "data_source": by_source,
            },
            "risk_return_scatter": scatter,
            "top_performers": [
                {
                    "opportunity_id": o["opportunity_id"],
                    "name": o["name"],
                    "market": o["market"],
                    "risk": o["risk"],
                    "cagr_1y_pct": o["cagr_1y_pct"],
                    "volatility_pct": o["volatility_pct"],
                }
                for o in top_performers
            ],
            "lowest_volatility": [
                {
                    "opportunity_id": o["opportunity_id"],
                    "name": o["name"],
                    "market": o["market"],
                    "risk": o["risk"],
                    "cagr_1y_pct": o["cagr_1y_pct"],
                    "volatility_pct": o["volatility_pct"],
                }
                for o in lowest_vol
            ],
            "queries": {
                "total": total_queries,
                "guardrail_triggered": guardrail_hits,
                "avg_latency_ms": round(float(avg_latency), 2) if avg_latency is not None else 0.0,
                "recent": self.get_recent_queries(limit=12),
            },
            "feedback": self.get_feedback_summary(),
        }
