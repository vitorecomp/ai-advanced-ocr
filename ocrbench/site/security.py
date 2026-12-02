"""Security, escaping, URL sanitization, and CSP helpers for site rendering."""

import html
import json
import re
from typing import Any
from urllib.parse import urlparse

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'none';"
)

_MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")


def esc(value: Any) -> str:
    """HTML-escape any dynamic value including quotes."""
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def safe_model_slug(model_id: str) -> str:
    """Validate model_id before using it as an HTML filename slug."""
    if not _MODEL_ID_RE.match(model_id) or ".." in model_id:
        raise ValueError(f"Unsafe model identifier for filename: {model_id!r}")
    return model_id


def safe_href(url: Any) -> str | None:
    """Allow only http(s) URLs or safe local relative paths; reject script/data URIs."""
    if not isinstance(url, str):
        return None
    stripped = url.strip()
    if not stripped or "\\" in stripped or any(ord(ch) < 32 or ord(ch) == 127 for ch in stripped):
        return None
    lower = stripped.lower()
    if lower.startswith(("javascript:", "data:", "vbscript:", "//")):
        return None
    parsed = urlparse(stripped)
    if parsed.scheme:
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return None
        return esc(stripped)
    if ".." in parsed.path.split("/") or stripped.startswith("/"):
        return None
    return esc(stripped)


def safe_json_for_html(data: Any) -> str:
    """Serialize JSON safely for embedding inside <script type='application/json'>."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
