"""Power BI configuration helpers.

Supports two modes:
1. Demo mode (active): Power BI "Publish to web" URL stored in POWERBI_PUBLISH_URL.
   WARNING: Publish to web URLs make reports publicly accessible to anyone with the link.
   Use only with synthetic/non-sensitive demo datasets.
2. Future secure option (placeholder): Authenticated Power BI Embedded ("App Owns Data")
   using Azure AD Service Principal credentials stored in environment variables.
   No credentials or URLs are hardcoded here.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse


_ALLOWED_POWERBI_HOSTS = (
    "app.powerbi.com",
    "app.fabric.microsoft.com",
    "msit.powerbi.com",
    "app.powerbigov.us",
)


def is_valid_powerbi_url(url: str) -> bool:
    """Validate that an embed URL uses HTTPS and points to a Power BI host."""
    if not url:
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith(f".{h}") for h in _ALLOWED_POWERBI_HOSTS)


def get_powerbi_public_config() -> dict:
    """Return non-secret Power BI integration status for the frontend."""
    raw_publish_url = os.getenv("POWERBI_PUBLISH_URL", "").strip()
    publish_url_valid = is_valid_powerbi_url(raw_publish_url)

    tenant_id = os.getenv("POWERBI_TENANT_ID", "").strip()
    client_id = os.getenv("POWERBI_CLIENT_ID", "").strip()
    client_secret = os.getenv("POWERBI_CLIENT_SECRET", "").strip()
    workspace_id = os.getenv("POWERBI_WORKSPACE_ID", "").strip()
    report_id = os.getenv("POWERBI_REPORT_ID", "").strip()

    secure_keys_present = {
        "POWERBI_TENANT_ID": bool(tenant_id),
        "POWERBI_CLIENT_ID": bool(client_id),
        "POWERBI_CLIENT_SECRET": bool(client_secret),
        "POWERBI_WORKSPACE_ID": bool(workspace_id),
        "POWERBI_REPORT_ID": bool(report_id),
    }
    secure_configured = all(secure_keys_present.values())

    return {
        "mode": "publish_to_web" if publish_url_valid else "unconfigured",
        "publish_to_web": {
            "configured": publish_url_valid,
            "has_value": bool(raw_publish_url),
            "url": raw_publish_url if publish_url_valid else None,
            "invalid_reason": (
                "URL must start with https:// and point to a Power BI domain (e.g. app.powerbi.com)."
                if raw_publish_url and not publish_url_valid
                else None
            ),
            "public_warning": (
                "Power BI 'Publish to web' makes this report publicly accessible to anyone "
                "with the URL. Use it only for synthetic demo data."
            ),
        },
        "secure_embedded": {
            "configured": secure_configured,
            "implemented": False,
            "required_env_vars": secure_keys_present,
            "note": (
                "Future production option: Azure AD Service Principal authentication "
                "('App Owns Data') with short-lived Power BI Embed Tokens."
            ),
        },
    }
