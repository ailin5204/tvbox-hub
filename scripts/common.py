#!/usr/bin/env python3
"""Shared helpers for the tvbox-hub tools (stdlib only)."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent

UA = (
    "Mozilla/5.0 (Linux; Android 12; TVBox) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
)

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_json(path: Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with p.open("r", encoding="utf-8-sig") as f:
        return json.load(f)


def save_json(path: Path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_spider_field(value: str) -> Tuple[str, Optional[str]]:
    """Split 'url;md5;abc' into (url, md5_lower)."""
    value = (value or "").strip()
    parts = [p.strip() for p in value.split(";")]
    url = parts[0] if parts else ""
    md5 = None
    for i, part in enumerate(parts):
        if part.lower() == "md5" and i + 1 < len(parts):
            candidate = parts[i + 1].strip().lower()
            import re as _re

            m = _re.search(r"[0-9a-f]{32}", candidate)
            md5 = m.group(0) if m else None
            break
    return url, md5


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def http_request(
    url: str,
    *,
    method: str = "GET",
    timeout: float = 8.0,
    headers: Optional[Dict[str, str]] = None,
    max_bytes: Optional[int] = 2 * 1024 * 1024,
    data: Optional[bytes] = None,
) -> Dict[str, Any]:
    """Small urllib wrapper returning status/body/elapsed_ms. Never raises."""
    start = time.monotonic()
    hdrs = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, method=method, headers=hdrs, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read(max_bytes) if max_bytes else resp.read()
            if body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except Exception:
                    pass
            return {
                "ok": 200 <= status < 400,
                "status": status,
                "body": body,
                "headers": dict(resp.headers.items()),
                "elapsed_ms": int((time.monotonic() - start) * 1000),
                "error": None,
            }
    except urllib.error.HTTPError as e:
        try:
            body = e.read(max_bytes) if max_bytes else e.read()
        except Exception:
            body = b""
        return {
            "ok": False,
            "status": e.code,
            "body": body,
            "headers": dict(e.headers.items()) if e.headers else {},
            "elapsed_ms": int((time.monotonic() - start) * 1000),
            "error": f"HTTP {e.code}",
        }
    except Exception as e:  # timeouts, DNS, SSL, connection reset
        return {
            "ok": False,
            "status": 0,
            "body": b"",
            "headers": {},
            "elapsed_ms": int((time.monotonic() - start) * 1000),
            "error": f"{type(e).__name__}: {e}"[:240],
        }


def _decode_json_bytes(body: bytes) -> Any:
    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin1"):
        try:
            text = body.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = body.decode("utf-8", "replace")
    text = text.strip()
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        return json.loads(text)
    except Exception:
        # tolerate a few common malformed-JSON patterns from TVBox configs
        cleaned = re.sub(r"//[^\n\r]*", "", text)
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
        return json.loads(cleaned)


def fetch_json(url: str, timeout: float = 15.0) -> Tuple[Optional[Any], Dict[str, Any]]:
    r = http_request(url, timeout=timeout, max_bytes=8 * 1024 * 1024)
    meta = {
        "url": url,
        "ok": False,
        "http_status": r["status"],
        "elapsed_ms": r["elapsed_ms"],
        "error": r["error"],
        "sha256": None,
        "size": len(r["body"]) if r.get("body") else 0,
    }
    if not r["ok"]:
        return None, meta
    meta["sha256"] = sha256_bytes(r["body"])
    try:
        data = _decode_json_bytes(r["body"])
        meta["ok"] = True
        return data, meta
    except Exception as e:
        meta["error"] = f"json parse failed: {e}"[:240]
        return None, meta


def merge_url_params(base: str, params: Dict[str, Any]) -> str:
    """Add/replace query parameters on a URL, preserving existing ones."""
    parts = urllib.parse.urlsplit(base)
    q = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    incoming = {k: str(v) for k, v in params.items() if v is not None}
    q = [(k, v) for (k, v) in q if k not in incoming]
    for k, v in incoming.items():
        q.append((k, v))
    query = urllib.parse.urlencode(q)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def safe_slug(value: str, max_len: int = 64) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", value or "").strip("_")
    return s[:max_len] or "site"


def slug_hash(value: str, n: int = 10) -> str:
    return hashlib.sha1(value.encode("utf-8", "replace")).hexdigest()[:n]


def normalize_api_identity(api: str) -> str:
    try:
        p = urllib.parse.urlsplit(api.strip())
        path = p.path.rstrip("/")
        return f"{p.scheme}://{p.netloc.lower()}{path}"
    except Exception:
        return api.strip().rstrip("/")


def b64url_encode(text: str) -> str:
    import base64

    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> str:
    import base64

    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii")).decode("utf-8")
