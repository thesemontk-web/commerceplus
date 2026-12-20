"""CommercePulse Flask E-Commerce Analytics Web Application.

Strictly read-only against Microsoft SQL Server (local) or Azure SQL Database (cloud).
Supports environment-driven configuration for secure public cloud deployment.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from datetime import datetime
from typing import Any

import pandas as pd
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from database import (
    apply_filters,
    data_cache,
    get_db_settings,
    query_filtered_orders_sql,
    test_connection,
)
from powerbi_embed import get_powerbi_public_config

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "").strip() or secrets.token_hex(32)

_IS_PRODUCTION = os.getenv("FLASK_ENV", "").strip().lower() == "production" or (
    os.getenv("RENDER", "").strip().lower() == "true"
)
_FORCE_HTTPS = os.getenv("FORCE_HTTPS", "true" if _IS_PRODUCTION else "false").strip().lower() in (
    "true",
    "1",
    "yes",
)

if os.getenv("TRUST_PROXY", "true").strip().lower() in ("true", "1", "yes"):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)  # type: ignore[method-assign]

_REFRESH_LOCK = threading.Lock()
_LAST_REFRESH_TS = 0.0
_REFRESH_COOLDOWN = max(0, int(os.getenv("REFRESH_COOLDOWN_SECONDS", "10") or "10"))

_ALLOWED_SORT_KEYS = {
    "order_id",
    "order_date",
    "customer_id",
    "product",
    "category",
    "city",
    "quantity",
    "sales_amount",
    "revenue",
    "profit",
    "payment_method",
    "payment_status",
    "order_status",
}

_MAX_MULTI_VALUES = 50
_MAX_STRING_LEN = 120


class ValidationError(ValueError):
    """Raised when a user supplies invalid query parameters."""


# ---------------------------------------------------------------------
# Security Headers & Global Error Handlers
# ---------------------------------------------------------------------


@app.after_request
def _apply_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "geolocation=(), microphone=(), camera=()",
    )
    if _FORCE_HTTPS and request.is_secure:
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
    return response


@app.errorhandler(404)
def _not_found(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "API endpoint not found."}), 404
    return (
        render_template(
            "about.html",
            active_page="about",
            page_title="Page Not Found",
            page_subtitle="The requested page could not be found.",
            not_found=True,
        ),
        404,
    )


@app.errorhandler(500)
def _internal_error(err):
    logger.exception("Unhandled server error: %s", err)
    if request.path.startswith("/api/"):
        return jsonify({"error": "Internal server error. Please try again."}), 500
    return (
        render_template(
            "about.html",
            active_page="about",
            page_title="Server Error",
            page_subtitle="An unexpected error occurred.",
            server_error=True,
        ),
        500,
    )


# ---------------------------------------------------------------------
# Validation & Filtering Helpers
# ---------------------------------------------------------------------


def _parse_multi_param(name: str) -> list[str]:
    """Accept ?param=A&param=B or ?param=A,B with length validation."""
    raw_values = request.args.getlist(name)
    items: list[str] = []
    for raw in raw_values:
        for part in raw.split(","):
            val = part.strip()
            if not val or val.lower() == "all":
                continue
            if len(val) > _MAX_STRING_LEN:
                raise ValidationError(f"Filter value for '{name}' is too long.")
            items.append(val)
    if len(items) > _MAX_MULTI_VALUES:
        raise ValidationError(f"Too many values supplied for '{name}'.")
    return items


def _parse_iso_date(name: str) -> str | None:
    raw = request.args.get(name, "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.strptime(raw, "%Y-%m-%d")
        return parsed.strftime("%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError(f"Invalid '{name}' format. Expected YYYY-MM-DD.") from exc


def _parse_bounded_int(name: str, default: int, min_val: int, max_val: int) -> int:
    raw = request.args.get(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValidationError(f"Parameter '{name}' must be an integer.") from exc
    if val < min_val or val > max_val:
        raise ValidationError(
            f"Parameter '{name}' must be between {min_val} and {max_val}."
        )
    return val


def _parse_and_validate_filters() -> dict[str, Any]:
    categories = _parse_multi_param("category")
    cities = _parse_multi_param("city")
    products = _parse_multi_param("product")
    payment_methods = _parse_multi_param("payment_method")
    order_statuses = _parse_multi_param("order_status")

    years_raw = _parse_multi_param("year")
    years: list[int] = []
    for y in years_raw:
        if not y.isdigit() or not (1900 <= int(y) <= 2100):
            raise ValidationError(f"Invalid year filter value: '{y}'.")
        years.append(int(y))

    start_date = _parse_iso_date("start_date")
    end_date = _parse_iso_date("end_date")
    if start_date and end_date and start_date > end_date:
        raise ValidationError("'start_date' cannot be after 'end_date'.")

    return {
        "categories": categories or None,
        "cities": cities or None,
        "products": products or None,
        "years": years or None,
        "start_date": start_date,
        "end_date": end_date,
        "payment_methods": payment_methods or None,
        "order_statuses": order_statuses or None,
    }


def _get_filtered_df() -> tuple[pd.DataFrame, dict[str, Any]]:
    filters = _parse_and_validate_filters()
    df = data_cache.get_dataframe()
    filtered = apply_filters(df, **filters)
    return filtered, filters


def _active_filters_echo(filters: dict[str, Any]) -> dict[str, Any]:
    return {
        "category": filters["categories"] or [],
        "city": filters["cities"] or [],
        "product": filters["products"] or [],
        "year": filters["years"] or [],
        "start_date": filters["start_date"],
        "end_date": filters["end_date"],
        "payment_method": filters["payment_methods"] or [],
        "order_status": filters["order_statuses"] or [],
    }


def _sanitize_csv_cell(value: Any) -> Any:
    """Prevent spreadsheet formula injection on string CSV cells."""
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _compute_kpis(df: pd.DataFrame) -> dict[str, Any]:
    if df.empty:
        return {
            "total_sales": 0.0,
            "total_revenue": 0.0,
            "total_profit": 0.0,
            "total_orders": 0,
            "unique_customers": 0,
            "average_order_value": 0.0,
            "total_quantity": 0,
            "profit_margin_pct": 0.0,
            "revenue_realization_pct": 0.0,
            "orders_per_customer": 0.0,
            "return_cancel_rate_pct": 0.0,
            "delivered_orders": 0,
            "currency": "INR",
            "currency_symbol": "₹",
        }

    total_sales = float(df["sales_amount"].sum())
    total_revenue = float(df["revenue"].sum())
    total_profit = float(df["profit"].sum())
    total_orders = int(df["order_id"].nunique())
    unique_customers = int(df["customer_id"].nunique())
    aov = total_sales / total_orders if total_orders > 0 else 0.0
    total_quantity = int(df["quantity"].sum())
    profit_margin_pct = (total_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0
    revenue_realization_pct = (total_revenue / total_sales * 100.0) if total_sales > 0 else 0.0
    orders_per_customer = total_orders / unique_customers if unique_customers > 0 else 0.0
    delivered_orders = int((df["order_status"] == "Delivered").sum())
    returned_or_cancelled = int(
        df["order_status"].isin(["Cancelled", "Returned"]).sum()
    )
    return_cancel_rate = (
        returned_or_cancelled / total_orders * 100.0 if total_orders > 0 else 0.0
    )

    return {
        "total_sales": round(total_sales, 2),
        "total_revenue": round(total_revenue, 2),
        "total_profit": round(total_profit, 2),
        "total_orders": total_orders,
        "unique_customers": unique_customers,
        "average_order_value": round(aov, 2),
        "total_quantity": total_quantity,
        "profit_margin_pct": round(profit_margin_pct, 2),
        "revenue_realization_pct": round(revenue_realization_pct, 2),
        "orders_per_customer": round(orders_per_customer, 2),
        "return_cancel_rate_pct": round(return_cancel_rate, 2),
        "delivered_orders": delivered_orders,
        "currency": "INR",
        "currency_symbol": "₹",
    }


def _handle_api_error(exc: Exception, status: int = 500) -> tuple[Response, int]:
    if isinstance(exc, ValidationError):
        return jsonify({"error": str(exc)}), 400
    logger.exception("API error: %s", exc)
    # Avoid leaking internal DB connection details or credentials in production
    safe_msg = (
        "Unable to fetch analytics data right now. Please check database connectivity."
        if _IS_PRODUCTION
        else str(exc)
    )
    return jsonify({"error": safe_msg}), status


# ---------------------------------------------------------------------
# Web Pages (5 dedicated routes extending templates/index.html)
# ---------------------------------------------------------------------


@app.route("/")
@app.route("/overview")
def page_overview() -> str:
    return render_template(
        "overview.html",
        active_page="overview",
        page_title="CommercePulse Overview",
        page_subtitle="Live sales, revenue, profit, and customer insights from SQL Server",
    )


@app.route("/products")
def page_products() -> str:
    return render_template(
        "products.html",
        active_page="products",
        page_title="Profit & Products",
        page_subtitle="Profit margins, discount impact, category breakdown, and SKU performance",
    )


@app.route("/orders")
def page_orders() -> str:
    return render_template(
        "orders.html",
        active_page="orders",
        page_title="Orders & Payments",
        page_subtitle="Order fulfillment, payment channels, and searchable SQL Server records",
    )


@app.route("/powerbi")
def page_powerbi() -> str:
    return render_template(
        "powerbi.html",
        active_page="powerbi",
        page_title="Power BI Reports",
        page_subtitle="Embedded Power BI reporting view (Publish to web demo mode)",
        powerbi=get_powerbi_public_config(),
    )


@app.route("/about")
def page_about() -> str:
    return render_template(
        "about.html",
        active_page="about",
        page_title="About CommercePulse",
        page_subtitle="Architecture, data source, security design, and public cloud deployment guide",
    )


# ---------------------------------------------------------------------
# Health, Refresh & Filters Metadata APIs
# ---------------------------------------------------------------------


@app.route("/api/health")
def api_health():
    try:
        info = test_connection()
        return jsonify(info)
    except Exception as exc:
        logger.exception("Database health check failed")
        meta: dict[str, Any] = {"status": "error"}
        try:
            settings = get_db_settings()
            meta["database"] = settings["database"]
            meta["table"] = settings["table"]
        except Exception:
            pass
        meta["error"] = (
            "Database connection unavailable."
            if _IS_PRODUCTION
            else str(exc)
        )
        return jsonify(meta), 503


@app.route("/api/refresh", methods=["POST", "GET"])
def api_refresh():
    global _LAST_REFRESH_TS
    try:
        with _REFRESH_LOCK:
            now = time.monotonic()
            if _REFRESH_COOLDOWN > 0 and (now - _LAST_REFRESH_TS) < _REFRESH_COOLDOWN:
                meta = data_cache.get_metadata()
                return jsonify(
                    {
                        "status": "cached",
                        "message": f"Data was refreshed recently. Please wait {_REFRESH_COOLDOWN}s.",
                        **meta,
                    }
                )
            _LAST_REFRESH_TS = now

        df = data_cache.get_dataframe(force_refresh=True)
        meta = data_cache.get_metadata()
        return jsonify(
            {
                "status": "refreshed",
                "row_count": int(len(df)),
                **meta,
            }
        )
    except Exception as exc:
        return _handle_api_error(exc, 503)


@app.route("/api/filters")
def api_filters():
    try:
        df = data_cache.get_dataframe()
        if df.empty:
            return jsonify(
                {
                    "categories": [],
                    "products": [],
                    "product_categories": {},
                    "cities": [],
                    "years": [],
                    "payment_methods": [],
                    "order_statuses": [],
                    "min_date": None,
                    "max_date": None,
                    "total_rows": 0,
                }
            )

        prod_cat_df = (
            df[["product", "category"]]
            .drop_duplicates()
            .sort_values(["category", "product"])
        )
        product_categories = {
            row["product"]: row["category"] for _, row in prod_cat_df.iterrows()
        }

        return jsonify(
            {
                "categories": sorted(df["category"].dropna().unique().tolist()),
                "products": sorted(df["product"].dropna().unique().tolist()),
                "product_categories": product_categories,
                "cities": sorted(df["city"].dropna().unique().tolist()),
                "years": sorted(int(y) for y in df["year"].dropna().unique().tolist()),
                "payment_methods": sorted(df["payment_method"].dropna().unique().tolist()),
                "order_statuses": sorted(df["order_status"].dropna().unique().tolist()),
                "min_date": df["order_date"].min().strftime("%Y-%m-%d"),
                "max_date": df["order_date"].max().strftime("%Y-%m-%d"),
                "total_rows": int(len(df)),
            }
        )
    except Exception as exc:
        return _handle_api_error(exc, 503)


# ---------------------------------------------------------------------
# Summary & Core KPI APIs
# ---------------------------------------------------------------------


@app.route("/api/summary")
@app.route("/api/kpis")
def api_summary():
    try:
        df, filters = _get_filtered_df()
        return jsonify(
            {
                **_compute_kpis(df),
                "filters": _active_filters_echo(filters),
            }
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/revenue")
@app.route("/api/total-revenue")
def api_revenue():
    try:
        df, filters = _get_filtered_df()
        if df.empty:
            return jsonify(
                {
                    "metric": "total_revenue",
                    "value": 0.0,
                    "total_sales": 0.0,
                    "realization_pct": 0.0,
                    "currency": "INR",
                    "currency_symbol": "₹",
                    "monthly": [],
                    "filters": _active_filters_echo(filters),
                }
            )
        total_revenue = float(df["revenue"].sum())
        total_sales = float(df["sales_amount"].sum())
        monthly = (
            df.groupby("month", as_index=False)
            .agg(revenue=("revenue", "sum"), sales=("sales_amount", "sum"))
            .sort_values("month")
        )
        return jsonify(
            {
                "metric": "total_revenue",
                "value": round(total_revenue, 2),
                "total_sales": round(total_sales, 2),
                "realization_pct": round(total_revenue / total_sales * 100.0, 2)
                if total_sales > 0
                else 0.0,
                "currency": "INR",
                "currency_symbol": "₹",
                "monthly": [
                    {
                        "month": r["month"],
                        "revenue": round(float(r["revenue"]), 2),
                        "sales": round(float(r["sales"]), 2),
                    }
                    for _, r in monthly.iterrows()
                ],
                "filters": _active_filters_echo(filters),
            }
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/profit")
@app.route("/api/total-profit")
def api_profit():
    try:
        df, filters = _get_filtered_df()
        if df.empty:
            return jsonify(
                {
                    "metric": "total_profit",
                    "value": 0.0,
                    "profit_margin_pct": 0.0,
                    "currency": "INR",
                    "currency_symbol": "₹",
                    "monthly": [],
                    "filters": _active_filters_echo(filters),
                }
            )
        total_profit = float(df["profit"].sum())
        total_revenue = float(df["revenue"].sum())
        monthly = (
            df.groupby("month", as_index=False)
            .agg(profit=("profit", "sum"), revenue=("revenue", "sum"))
            .sort_values("month")
        )
        return jsonify(
            {
                "metric": "total_profit",
                "value": round(total_profit, 2),
                "total_revenue": round(total_revenue, 2),
                "profit_margin_pct": round(total_profit / total_revenue * 100.0, 2)
                if total_revenue > 0
                else 0.0,
                "currency": "INR",
                "currency_symbol": "₹",
                "monthly": [
                    {
                        "month": r["month"],
                        "profit": round(float(r["profit"]), 2),
                        "profit_margin_pct": round(
                            float(r["profit"]) / float(r["revenue"]) * 100.0, 2
                        )
                        if r["revenue"] > 0
                        else 0.0,
                    }
                    for _, r in monthly.iterrows()
                ],
                "filters": _active_filters_echo(filters),
            }
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/total-sales")
def api_total_sales():
    try:
        df, _ = _get_filtered_df()
        value = round(float(df["sales_amount"].sum()), 2) if not df.empty else 0.0
        return jsonify(
            {"metric": "total_sales", "value": value, "currency": "INR", "currency_symbol": "₹"}
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/total-orders")
def api_total_orders():
    try:
        df, _ = _get_filtered_df()
        value = int(df["order_id"].nunique()) if not df.empty else 0
        return jsonify({"metric": "total_orders", "value": value})
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/customers")
@app.route("/api/unique-customers")
def api_customers():
    try:
        df, filters = _get_filtered_df()
        if df.empty:
            return jsonify(
                {
                    "metric": "unique_customers",
                    "value": 0,
                    "unique_customers": 0,
                    "repeat_customers": 0,
                    "repeat_rate_pct": 0.0,
                    "orders_per_customer": 0.0,
                    "avg_revenue_per_customer": 0.0,
                    "top_customers": [],
                    "filters": _active_filters_echo(filters),
                }
            )
        cust_grouped = (
            df.groupby("customer_id", as_index=False)
            .agg(
                orders=("order_id", "nunique"),
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
                quantity=("quantity", "sum"),
            )
            .sort_values("revenue", ascending=False)
        )
        unique_customers = int(len(cust_grouped))
        repeat_customers = int((cust_grouped["orders"] > 1).sum())
        total_orders = int(df["order_id"].nunique())
        total_revenue = float(df["revenue"].sum())

        top_customers = [
            {
                "customer_id": row["customer_id"],
                "orders": int(row["orders"]),
                "quantity": int(row["quantity"]),
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
            }
            for _, row in cust_grouped.head(10).iterrows()
        ]
        return jsonify(
            {
                "metric": "unique_customers",
                "value": unique_customers,
                "unique_customers": unique_customers,
                "repeat_customers": repeat_customers,
                "repeat_rate_pct": round(repeat_customers / unique_customers * 100.0, 2)
                if unique_customers > 0
                else 0.0,
                "orders_per_customer": round(total_orders / unique_customers, 2)
                if unique_customers > 0
                else 0.0,
                "avg_revenue_per_customer": round(total_revenue / unique_customers, 2)
                if unique_customers > 0
                else 0.0,
                "top_customers": top_customers,
                "filters": _active_filters_echo(filters),
            }
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/average-order-value")
def api_average_order_value():
    try:
        df, _ = _get_filtered_df()
        if df.empty:
            aov = 0.0
        else:
            orders = int(df["order_id"].nunique())
            aov = float(df["sales_amount"].sum()) / orders if orders > 0 else 0.0
        return jsonify(
            {
                "metric": "average_order_value",
                "value": round(aov, 2),
                "currency": "INR",
                "currency_symbol": "₹",
            }
        )
    except Exception as exc:
        return _handle_api_error(exc)


# ---------------------------------------------------------------------
# Analytics Breakdown APIs
# ---------------------------------------------------------------------


@app.route("/api/city-sales")
def api_city_sales():
    try:
        df, _ = _get_filtered_df()
        if df.empty:
            return jsonify({"data": []})

        grouped = (
            df.groupby("city", as_index=False)
            .agg(
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
                orders=("order_id", "nunique"),
                customers=("customer_id", "nunique"),
            )
            .sort_values("revenue", ascending=False)
        )
        records = [
            {
                "city": row["city"],
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "orders": int(row["orders"]),
                "customers": int(row["customers"]),
                "profit_margin_pct": round(
                    float(row["profit"]) / float(row["revenue"]) * 100.0, 2
                )
                if row["revenue"] > 0
                else 0.0,
            }
            for _, row in grouped.iterrows()
        ]
        return jsonify({"data": records})
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/category-sales")
def api_category_sales():
    try:
        df, _ = _get_filtered_df()
        if df.empty:
            return jsonify({"data": []})

        total_sales = float(df["sales_amount"].sum())
        grouped = (
            df.groupby("category", as_index=False)
            .agg(
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
                orders=("order_id", "nunique"),
                quantity=("quantity", "sum"),
            )
            .sort_values("sales", ascending=False)
        )
        records = [
            {
                "category": row["category"],
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "orders": int(row["orders"]),
                "quantity": int(row["quantity"]),
                "profit_margin_pct": round(
                    float(row["profit"]) / float(row["revenue"]) * 100.0, 2
                )
                if row["revenue"] > 0
                else 0.0,
                "sales_share_pct": round(
                    float(row["sales"]) / total_sales * 100.0, 2
                )
                if total_sales > 0
                else 0.0,
            }
            for _, row in grouped.iterrows()
        ]
        return jsonify({"data": records})
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/monthly-sales")
def api_monthly_sales():
    try:
        df, _ = _get_filtered_df()
        if df.empty:
            return jsonify({"data": [], "yearly": []})

        monthly = (
            df.groupby("month", as_index=False)
            .agg(
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
                orders=("order_id", "nunique"),
                customers=("customer_id", "nunique"),
            )
            .sort_values("month", ascending=True)
        )
        monthly_records = [
            {
                "month": row["month"],
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "orders": int(row["orders"]),
                "customers": int(row["customers"]),
                "profit_margin_pct": round(
                    float(row["profit"]) / float(row["revenue"]) * 100.0, 2
                )
                if row["revenue"] > 0
                else 0.0,
            }
            for _, row in monthly.iterrows()
        ]

        yearly = (
            df.groupby("year", as_index=False)
            .agg(
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
                orders=("order_id", "nunique"),
                customers=("customer_id", "nunique"),
            )
            .sort_values("year", ascending=True)
        )
        yearly_records = [
            {
                "year": int(row["year"]),
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "orders": int(row["orders"]),
                "customers": int(row["customers"]),
                "profit_margin_pct": round(
                    float(row["profit"]) / float(row["revenue"]) * 100.0, 2
                )
                if row["revenue"] > 0
                else 0.0,
            }
            for _, row in yearly.iterrows()
        ]
        return jsonify({"data": monthly_records, "yearly": yearly_records})
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/payment-analysis")
@app.route("/api/payment-methods")
def api_payment_analysis():
    try:
        df, _ = _get_filtered_df()
        if df.empty:
            return jsonify({"data": [], "payment_status": []})

        total_orders = int(df["order_id"].nunique())
        grouped = (
            df.groupby("payment_method", as_index=False)
            .agg(
                orders=("order_id", "nunique"),
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
            )
            .sort_values("orders", ascending=False)
        )
        records = [
            {
                "payment_method": row["payment_method"],
                "orders": int(row["orders"]),
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "order_share_pct": round(
                    int(row["orders"]) / total_orders * 100.0, 2
                )
                if total_orders > 0
                else 0.0,
            }
            for _, row in grouped.iterrows()
        ]

        status_grouped = (
            df.groupby("payment_status", as_index=False)
            .agg(
                orders=("order_id", "nunique"),
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
            )
            .sort_values("orders", ascending=False)
        )
        status_records = [
            {
                "payment_status": row["payment_status"],
                "orders": int(row["orders"]),
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "order_share_pct": round(
                    int(row["orders"]) / total_orders * 100.0, 2
                )
                if total_orders > 0
                else 0.0,
            }
            for _, row in status_grouped.iterrows()
        ]

        return jsonify({"data": records, "payment_status": status_records})
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/order-status")
def api_order_status():
    try:
        df, _ = _get_filtered_df()
        if df.empty:
            return jsonify({"data": []})

        total_orders = int(df["order_id"].nunique())
        grouped = (
            df.groupby("order_status", as_index=False)
            .agg(
                orders=("order_id", "nunique"),
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
            )
            .sort_values("orders", ascending=False)
        )
        records = [
            {
                "order_status": row["order_status"],
                "orders": int(row["orders"]),
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "order_share_pct": round(
                    int(row["orders"]) / total_orders * 100.0, 2
                )
                if total_orders > 0
                else 0.0,
            }
            for _, row in grouped.iterrows()
        ]
        return jsonify({"data": records})
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/top-products")
def api_top_products():
    try:
        df, _ = _get_filtered_df()
        limit = _parse_bounded_int("limit", default=10, min_val=1, max_val=50)
        if df.empty:
            return jsonify({"data": [], "all_products": [], "discount_impact": []})

        grouped = (
            df.groupby(["product", "category"], as_index=False)
            .agg(
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
                orders=("order_id", "nunique"),
                quantity=("quantity", "sum"),
            )
            .sort_values("profit", ascending=False)
        )

        def _row_to_product(row) -> dict[str, Any]:
            return {
                "product": row["product"],
                "category": row["category"],
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "orders": int(row["orders"]),
                "quantity": int(row["quantity"]),
                "profit_margin_pct": round(
                    float(row["profit"]) / float(row["revenue"]) * 100.0, 2
                )
                if row["revenue"] > 0
                else 0.0,
            }

        all_products = [_row_to_product(row) for _, row in grouped.iterrows()]
        products = all_products[:limit]

        disc_grouped = (
            df.groupby(["discount", "discount_pct"], as_index=False)
            .agg(
                orders=("order_id", "nunique"),
                sales=("sales_amount", "sum"),
                revenue=("revenue", "sum"),
                profit=("profit", "sum"),
            )
            .sort_values("discount_pct", ascending=True)
        )
        discount_impact = [
            {
                "discount": row["discount"],
                "discount_pct": float(row["discount_pct"]),
                "orders": int(row["orders"]),
                "sales": round(float(row["sales"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "profit_margin_pct": round(
                    float(row["profit"]) / float(row["revenue"]) * 100.0, 2
                )
                if row["revenue"] > 0
                else 0.0,
            }
            for _, row in disc_grouped.iterrows()
        ]
        return jsonify(
            {
                "data": products,
                "all_products": all_products,
                "discount_impact": discount_impact,
            }
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/orders")
def api_orders():
    try:
        search = request.args.get("search", "").strip()
        if len(search) > _MAX_STRING_LEN:
            raise ValidationError("Search query is too long.")
        page = _parse_bounded_int("page", default=1, min_val=1, max_val=100000)
        page_size = _parse_bounded_int("page_size", default=15, min_val=5, max_val=100)
        sort_by = request.args.get("sort_by", "order_date").strip().lower()
        if sort_by not in _ALLOWED_SORT_KEYS:
            raise ValidationError(f"Unsupported sort_by column: '{sort_by}'.")
        sort_dir = request.args.get("sort_dir", "desc").strip().lower()
        if sort_dir not in ("asc", "desc"):
            sort_dir = "desc"

        # Support direct parameterized SQL mode (?mode=sql)
        if request.args.get("mode", "").strip().lower() == "sql":
            filters = _parse_and_validate_filters()
            result = query_filtered_orders_sql(
                **filters,
                search=search or None,
                sort_by=sort_by,
                sort_dir=sort_dir,
                page=page,
                page_size=page_size,
            )
            return jsonify(result)

        df, _ = _get_filtered_df()
        search_lower = search.lower()

        if not df.empty and search_lower:
            mask = (
                df["order_id"].str.lower().str.contains(search_lower, regex=False)
                | df["customer_id"].str.lower().str.contains(search_lower, regex=False)
                | df["product"].str.lower().str.contains(search_lower, regex=False)
                | df["category"].str.lower().str.contains(search_lower, regex=False)
                | df["city"].str.lower().str.contains(search_lower, regex=False)
                | df["payment_method"].str.lower().str.contains(search_lower, regex=False)
                | df["order_status"].str.lower().str.contains(search_lower, regex=False)
            )
            df = df[mask]

        total = int(len(df))
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        start = (page - 1) * page_size
        end = start + page_size

        if df.empty:
            return jsonify(
                {
                    "data": [],
                    "page": 1,
                    "page_size": page_size,
                    "total": 0,
                    "total_pages": 1,
                }
            )

        ascending = sort_dir == "asc"
        slice_df = df.sort_values(
            [sort_by, "order_id"], ascending=[ascending, False]
        ).iloc[start:end]

        records = [
            {
                "order_id": row["order_id"],
                "order_date": row["order_date"].strftime("%Y-%m-%d")
                if pd.notna(row["order_date"])
                else "",
                "customer_id": row["customer_id"],
                "product": row["product"],
                "category": row["category"],
                "quantity": int(row["quantity"]),
                "unit_price": round(float(row["unit_price"]), 2),
                "discount": row["discount"],
                "sales_amount": round(float(row["sales_amount"]), 2),
                "revenue": round(float(row["revenue"]), 2),
                "profit": round(float(row["profit"]), 2),
                "payment_method": row["payment_method"],
                "payment_status": row["payment_status"],
                "order_status": row["order_status"],
                "city": row["city"],
            }
            for _, row in slice_df.iterrows()
        ]
        return jsonify(
            {
                "data": records,
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": total_pages,
            }
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/orders/export")
def api_orders_export():
    """Export currently filtered rows as CSV with formula-injection protection."""
    try:
        df, _ = _get_filtered_df()
        search = request.args.get("search", "").strip().lower()
        if len(search) > _MAX_STRING_LEN:
            raise ValidationError("Search query is too long.")
        if not df.empty and search:
            mask = (
                df["order_id"].str.lower().str.contains(search, regex=False)
                | df["customer_id"].str.lower().str.contains(search, regex=False)
                | df["product"].str.lower().str.contains(search, regex=False)
                | df["category"].str.lower().str.contains(search, regex=False)
                | df["city"].str.lower().str.contains(search, regex=False)
                | df["payment_method"].str.lower().str.contains(search, regex=False)
                | df["order_status"].str.lower().str.contains(search, regex=False)
            )
            df = df[mask]

        export_cols = [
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
        export_df = df[export_cols].sort_values("order_date", ascending=False).copy()
        for col in export_df.select_dtypes(include=["object", "string"]).columns:
            export_df[col] = export_df[col].map(_sanitize_csv_cell)
        csv_data = export_df.to_csv(index=False)
        return Response(
            csv_data,
            mimetype="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": "attachment; filename=commercepulse_export.csv"
            },
        )
    except Exception as exc:
        return _handle_api_error(exc)


@app.route("/api/powerbi/config")
def api_powerbi_config():
    return jsonify(get_powerbi_public_config())


if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("PORT", os.getenv("FLASK_PORT", "5000")))
    debug = os.getenv("FLASK_DEBUG", "false").strip().lower() in ("true", "1", "yes")
    try:
        loaded_df = data_cache.get_dataframe()
        logger.info("Preloaded %d rows from SQL Server.", len(loaded_df))
    except Exception as exc:
        logger.warning("Startup preload failed (will retry on request): %s", exc)
    app.run(host=host, port=port, debug=debug)
