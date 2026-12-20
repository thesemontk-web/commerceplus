"""Read-only SQL Server / Azure SQL connection, parameterized queries, and pandas cache."""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import pandas as pd
import pyodbc
from dotenv import load_dotenv

load_dotenv()

_IDENTIFIER_PART_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PREFERRED_DRIVERS = [
    "ODBC Driver 18 for SQL Server",
    "ODBC Driver 17 for SQL Server",
    "ODBC Driver 13 for SQL Server",
    "ODBC Driver 11 for SQL Server",
    "SQL Server Native Client 11.0",
    "SQL Server",
]

EXPECTED_COLUMNS = [
    "order_id",
    "order_date",
    "year",
    "customer_id",
    "product",
    "category",
    "quantity",
    "unit_price",
    "discount",
    "total_amount",
    "payment_method",
    "payment_status",
    "order_status",
    "city",
    "revenue",
    "profit",
    "sales_amount",
]

_ALLOWED_ORDER_SORT_COLUMNS = {
    "order_id": "[order_id]",
    "order_date": "[order_date]",
    "customer_id": "[customer_id]",
    "product": "[product]",
    "category": "[category]",
    "city": "[city]",
    "quantity": "[quantity]",
    "sales_amount": "[sales_amount]",
    "revenue": "[revenue]",
    "profit": "[profit]",
    "payment_method": "[payment_method]",
    "payment_status": "[payment_status]",
    "order_status": "[order_status]",
}


def detect_sql_driver() -> str:
    """Return the configured ODBC driver or auto-detect the newest SQL Server driver."""
    configured = os.getenv("SQL_DRIVER", "").strip()
    installed = pyodbc.drivers()

    if configured:
        if configured in installed:
            return configured
        raise RuntimeError(
            f"Configured SQL_DRIVER '{configured}' is not installed. "
            f"Available drivers: {', '.join(installed) or 'none'}"
        )

    for candidate in _PREFERRED_DRIVERS:
        if candidate in installed:
            return candidate

    sql_drivers = [d for d in installed if "sql server" in d.lower()]
    if sql_drivers:
        return sql_drivers[0]

    raise RuntimeError(
        "No SQL Server ODBC driver found on this machine. "
        "Install Microsoft ODBC Driver 18 for SQL Server and retry."
    )


def _format_table_identifier(raw_table: str) -> str:
    """Safely validate and bracket-quote a table name like 'dbo.ecommerce'."""
    cleaned = raw_table.strip().replace("[", "").replace("]", "")
    parts = [p.strip() for p in cleaned.split(".") if p.strip()]
    if not parts or len(parts) > 3:
        raise ValueError(f"Invalid SQL_TABLE identifier: {raw_table!r}")
    for part in parts:
        if not _IDENTIFIER_PART_RE.match(part):
            raise ValueError(f"Unsafe SQL identifier part: {part!r}")
    if len(parts) == 1:
        return f"[dbo].[{parts[0]}]"
    return ".".join(f"[{p}]" for p in parts)


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("yes", "true", "1", "on")


def get_db_settings() -> dict[str, Any]:
    """Read SQL Server / Azure SQL settings strictly from environment variables."""
    server = os.getenv("SQL_SERVER", "").strip()
    port = os.getenv("SQL_PORT", "").strip()
    database = os.getenv("SQL_DATABASE", "").strip()
    raw_table = os.getenv("SQL_TABLE", "dbo.ecommerce").strip()
    trusted = _parse_bool_env("SQL_TRUSTED_CONNECTION", True)
    encrypt = _parse_bool_env("SQL_ENCRYPT", True)
    trust_cert = _parse_bool_env("SQL_TRUST_SERVER_CERTIFICATE", trusted)
    cache_ttl_raw = os.getenv("CACHE_TTL_SECONDS", "300").strip() or "300"
    conn_timeout_raw = os.getenv("SQL_CONNECTION_TIMEOUT", "15").strip() or "15"

    if not server:
        raise RuntimeError(
            "SQL_SERVER is not configured. Set SQL_SERVER in your environment or .env file."
        )
    if not database:
        raise RuntimeError(
            "SQL_DATABASE is not configured. Set SQL_DATABASE in your environment or .env file."
        )

    # Azure SQL endpoints require host,port when custom port is provided
    server_endpoint = server
    if port:
        if not port.isdigit() or not (1 <= int(port) <= 65535):
            raise ValueError("SQL_PORT must be a valid TCP port number (1-65535).")
        if "," not in server and "\\" not in server:
            server_endpoint = f"{server},{port}"

    return {
        "server": server,
        "server_endpoint": server_endpoint,
        "port": port or None,
        "database": database,
        "table": raw_table,
        "quoted_table": _format_table_identifier(raw_table),
        "trusted_connection": trusted,
        "encrypt": encrypt,
        "trust_server_certificate": trust_cert,
        "username": os.getenv("SQL_USERNAME", "").strip(),
        "password": os.getenv("SQL_PASSWORD", ""),
        "cache_ttl_seconds": max(0, int(cache_ttl_raw)),
        "connection_timeout": max(3, min(60, int(conn_timeout_raw))),
        "is_azure_sql": ".database.windows.net" in server.lower(),
    }


def build_connection_string(driver: str | None = None) -> tuple[str, str, dict[str, Any]]:
    """Build a pyodbc connection string supporting local Windows Auth and Azure SQL Auth."""
    settings = get_db_settings()
    chosen_driver = driver or detect_sql_driver()

    parts = [
        f"DRIVER={{{chosen_driver}}}",
        f"SERVER={settings['server_endpoint']}",
        f"DATABASE={settings['database']}",
    ]

    if settings["trusted_connection"]:
        parts.append("Trusted_Connection=yes")
    else:
        if not settings["username"] or not settings["password"]:
            raise RuntimeError(
                "SQL_TRUSTED_CONNECTION is disabled, so SQL_USERNAME and SQL_PASSWORD "
                "must be set in your environment variables."
            )
        parts.append(f"UID={settings['username']}")
        parts.append(f"PWD={settings['password']}")

    if "18" in chosen_driver or "17" in chosen_driver or settings["is_azure_sql"]:
        parts.append(f"Encrypt={'yes' if (settings['encrypt'] or settings['is_azure_sql']) else 'no'}")
    if settings["trust_server_certificate"] and not settings["is_azure_sql"]:
        parts.append("TrustServerCertificate=yes")
    elif settings["is_azure_sql"]:
        # Always verify TLS certificates for Azure SQL Database in production
        parts.append("TrustServerCertificate=no")

    return ";".join(parts) + ";", chosen_driver, settings


def get_connection(timeout: int | None = None) -> tuple[pyodbc.Connection, str, dict[str, Any]]:
    """Open a read-only pyodbc connection to SQL Server / Azure SQL."""
    conn_str, driver, settings = build_connection_string()
    conn_timeout = timeout if timeout is not None else settings["connection_timeout"]
    conn = pyodbc.connect(conn_str, timeout=conn_timeout, readonly=True)
    return conn, driver, settings


def build_parameterized_where(
    categories: list[str] | None = None,
    cities: list[str] | None = None,
    products: list[str] | None = None,
    years: list[int] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    payment_methods: list[str] | None = None,
    order_statuses: list[str] | None = None,
    search: str | None = None,
) -> tuple[str, list[Any]]:
    """Construct a parameterized SQL WHERE clause using '?' placeholders."""
    clauses: list[str] = []
    params: list[Any] = []

    def _add_in_filter(column: str, values: list[Any] | None) -> None:
        if not values:
            return
        placeholders = ", ".join("?" for _ in values)
        clauses.append(f"[{column}] IN ({placeholders})")
        params.extend(values)

    _add_in_filter("category", categories)
    _add_in_filter("city", cities)
    _add_in_filter("product", products)
    _add_in_filter("year", years)
    _add_in_filter("payment_method", payment_methods)
    _add_in_filter("order_status", order_statuses)

    if start_date:
        clauses.append("[order_date] >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("[order_date] <= ?")
        params.append(end_date)

    if search:
        pattern = f"%{search}%"
        clauses.append(
            "("
            "[order_id] LIKE ? OR "
            "[customer_id] LIKE ? OR "
            "[product] LIKE ? OR "
            "[category] LIKE ? OR "
            "[city] LIKE ? OR "
            "[payment_method] LIKE ? OR "
            "[order_status] LIKE ?"
            ")"
        )
        params.extend([pattern] * 7)

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def query_filtered_orders_sql(
    *,
    categories: list[str] | None = None,
    cities: list[str] | None = None,
    products: list[str] | None = None,
    years: list[int] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    payment_methods: list[str] | None = None,
    order_statuses: list[str] | None = None,
    search: str | None = None,
    sort_by: str = "order_date",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """Run a direct parameterized SQL Server query for paginated orders (read-only)."""
    order_col = _ALLOWED_ORDER_SORT_COLUMNS.get(sort_by, "[order_date]")
    direction = "ASC" if sort_dir.lower() == "asc" else "DESC"
    where_sql, params = build_parameterized_where(
        categories=categories,
        cities=cities,
        products=products,
        years=years,
        start_date=start_date,
        end_date=end_date,
        payment_methods=payment_methods,
        order_statuses=order_statuses,
        search=search,
    )

    conn, _driver, settings = get_connection()
    try:
        quoted_table = settings["quoted_table"]
        cursor = conn.cursor()
        cursor.execute(f"SELECT COUNT(*) FROM {quoted_table}{where_sql}", params)
        total = int(cursor.fetchone()[0])

        total_pages = max(1, (total + page_size - 1) // page_size)
        safe_page = min(max(1, page), total_pages)
        offset = (safe_page - 1) * page_size

        cols_sql = ", ".join(f"[{c}]" for c in EXPECTED_COLUMNS)
        sql = (
            f"SELECT {cols_sql} FROM {quoted_table}{where_sql} "
            f"ORDER BY {order_col} {direction}, [order_id] DESC "
            f"OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
        )
        cursor.execute(sql, [*params, offset, page_size])
        rows = cursor.fetchall()
        records = []
        for r in rows:
            row_map = dict(zip(EXPECTED_COLUMNS, r))
            records.append(
                {
                    "order_id": str(row_map["order_id"]).strip(),
                    "order_date": row_map["order_date"].strftime("%Y-%m-%d")
                    if row_map["order_date"] is not None
                    else "",
                    "customer_id": str(row_map["customer_id"]).strip(),
                    "product": str(row_map["product"]).strip(),
                    "category": str(row_map["category"]).strip(),
                    "quantity": int(row_map["quantity"]),
                    "unit_price": round(float(row_map["unit_price"]), 2),
                    "discount": str(row_map["discount"]).strip(),
                    "sales_amount": round(float(row_map["sales_amount"]), 2),
                    "revenue": round(float(row_map["revenue"]), 2),
                    "profit": round(float(row_map["profit"]), 2),
                    "payment_method": str(row_map["payment_method"]).strip(),
                    "payment_status": str(row_map["payment_status"]).strip(),
                    "order_status": str(row_map["order_status"]).strip(),
                    "city": str(row_map["city"]).strip(),
                }
            )
        return {
            "data": records,
            "page": safe_page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "source": "sql_parameterized",
        }
    finally:
        conn.close()


def _normalize_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize SQL Server types into clean pandas columns for fast analytics."""
    if df.empty:
        return df

    df.columns = [str(c).strip().lower() for c in df.columns]

    missing = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"Source table is missing expected columns: {', '.join(missing)}"
        )

    for col in ("unit_price", "total_amount", "revenue", "profit", "sales_amount"):
        df[col] = df[col].apply(
            lambda v: float(v) if isinstance(v, Decimal) else v
        )
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce").fillna(0).astype(int)
    df["order_date"] = pd.to_datetime(df["order_date"], errors="coerce")
    df["year"] = pd.to_numeric(df["year"], errors="coerce").fillna(0).astype(int)
    df["month"] = df["order_date"].dt.to_period("M").astype(str)

    # Parse discount strings like '10%' into numeric percent (10.0)
    discount_str = df["discount"].astype(str).str.replace("%", "", regex=False).str.strip()
    df["discount_pct"] = pd.to_numeric(discount_str, errors="coerce").fillna(0.0)

    for str_col in (
        "order_id",
        "customer_id",
        "product",
        "category",
        "discount",
        "payment_method",
        "payment_status",
        "order_status",
        "city",
    ):
        df[str_col] = df[str_col].astype(str).str.strip()

    return df


class EcommerceDataCache:
    """Thread-safe in-memory cache holding the read-only SQL Server dataset."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._df: pd.DataFrame | None = None
        self._loaded_at: float = 0.0
        self._loaded_at_iso: str | None = None
        self._driver: str | None = None
        self._settings: dict[str, Any] | None = None

    def get_dataframe(self, force_refresh: bool = False) -> pd.DataFrame:
        settings = get_db_settings()
        ttl = settings["cache_ttl_seconds"]

        with self._lock:
            now = time.monotonic()
            cache_valid = (
                self._df is not None
                and not force_refresh
                and ttl > 0
                and (now - self._loaded_at) < ttl
            )
            if cache_valid:
                return self._df  # type: ignore[return-value]

        df, driver, loaded_settings = self._fetch_from_sql()

        with self._lock:
            self._df = df
            self._loaded_at = time.monotonic()
            self._loaded_at_iso = datetime.now(timezone.utc).isoformat()
            self._driver = driver
            self._settings = loaded_settings
            return self._df

    def _fetch_from_sql(self) -> tuple[pd.DataFrame, str, dict[str, Any]]:
        conn, driver, settings = get_connection()
        try:
            quoted_table = settings["quoted_table"]
            cols_sql = ", ".join(f"[{c}]" for c in EXPECTED_COLUMNS)
            query = f"SELECT {cols_sql} FROM {quoted_table}"

            cursor = conn.cursor()
            cursor.execute(query)
            col_names = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()
            df = pd.DataFrame.from_records([tuple(r) for r in rows], columns=col_names)
            df = _normalize_dataframe(df)
            return df, driver, settings
        finally:
            conn.close()

    def get_metadata(self) -> dict[str, Any]:
        with self._lock:
            return {
                "loaded_at": self._loaded_at_iso,
                "row_count": int(len(self._df)) if self._df is not None else 0,
                "driver": self._driver,
                "database": self._settings["database"] if self._settings else None,
                "table": self._settings["table"] if self._settings else None,
                "hosting_mode": (
                    "Azure SQL Database"
                    if self._settings and self._settings["is_azure_sql"]
                    else "SQL Server"
                ),
            }


data_cache = EcommerceDataCache()


def test_connection() -> dict[str, Any]:
    """Run a lightweight read-only health check against SQL Server / Azure SQL."""
    conn, driver, settings = get_connection(timeout=8)
    try:
        cursor = conn.cursor()
        cursor.execute(f"SELECT COUNT(*) FROM {settings['quoted_table']}")
        row_count = int(cursor.fetchone()[0])
        meta = data_cache.get_metadata()
        # Mask server hostname in production cloud deployments if desired
        expose_server = _parse_bool_env("EXPOSE_DB_HOST_IN_HEALTH", not settings["is_azure_sql"])
        return {
            "status": "connected",
            "driver": driver,
            "server": settings["server"] if expose_server else "configured-cloud-sql",
            "database": settings["database"],
            "table": settings["table"],
            "hosting_mode": "Azure SQL Database" if settings["is_azure_sql"] else "Local SQL Server",
            "auth_mode": "Windows Authentication"
            if settings["trusted_connection"]
            else "SQL Server Authentication",
            "row_count": row_count,
            "cache_loaded_at": meta["loaded_at"],
            "cache_ttl_seconds": settings["cache_ttl_seconds"],
        }
    finally:
        conn.close()


def apply_filters(
    df: pd.DataFrame,
    categories: list[str] | None = None,
    cities: list[str] | None = None,
    products: list[str] | None = None,
    years: list[int] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    payment_methods: list[str] | None = None,
    order_statuses: list[str] | None = None,
) -> pd.DataFrame:
    """Filter the DataFrame safely using validated query parameters."""
    if df.empty:
        return df

    filtered = df
    if categories:
        filtered = filtered[filtered["category"].isin(categories)]
    if cities:
        filtered = filtered[filtered["city"].isin(cities)]
    if products:
        filtered = filtered[filtered["product"].isin(products)]
    if years:
        filtered = filtered[filtered["year"].isin(years)]
    if start_date:
        start_ts = pd.to_datetime(start_date, errors="coerce")
        if pd.notna(start_ts):
            filtered = filtered[filtered["order_date"] >= start_ts]
    if end_date:
        end_ts = pd.to_datetime(end_date, errors="coerce")
        if pd.notna(end_ts):
            filtered = filtered[filtered["order_date"] <= end_ts]
    if payment_methods:
        filtered = filtered[filtered["payment_method"].isin(payment_methods)]
    if order_statuses:
        filtered = filtered[filtered["order_status"].isin(order_statuses)]

    return filtered
