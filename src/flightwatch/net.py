"""The whole HTTP layer: ``urllib`` plus retries, timeouts and gzip.

Deliberately small. A watcher that runs a handful of requests per hour does not
need an async client, a connection pool or a dependency tree — but it does need
to survive a flaky provider without crashing the run.
"""

from __future__ import annotations

import gzip
import json
import logging
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "flightwatch/0.1 (+https://github.com/hossam/flightwatch)"
DEFAULT_TIMEOUT = 20.0
DEFAULT_ATTEMPTS = 3
RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


class HttpError(RuntimeError):
    """Non-2xx response, or a transport failure after all retries."""

    def __init__(self, status: int, url: str, body: str = "") -> None:
        detail = body.strip().replace("\n", " ")[:200]
        super().__init__(f"HTTP {status} for {url.split('?')[0]}: {detail or 'no body'}")
        self.status = status
        self.url = url
        self.body = body


def get_json(
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    attempts: int = DEFAULT_ATTEMPTS,
) -> Any:
    """GET ``url`` and decode the JSON body."""
    body, _ = request(
        "GET", _with_params(url, params), headers=headers, timeout=timeout, attempts=attempts
    )
    return _decode_json(body, url)


def post_json(
    url: str,
    payload: Any,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    attempts: int = DEFAULT_ATTEMPTS,
) -> Any:
    """POST ``payload`` as JSON. Returns the decoded response (or ``None``)."""
    data = json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    body, _ = request("POST", url, data=data, headers=hdrs, timeout=timeout, attempts=attempts)
    return _decode_json(body, url) if body.strip() else None


def post_text(
    url: str,
    text: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    attempts: int = DEFAULT_ATTEMPTS,
) -> bytes:
    """POST a plain-text body (what ntfy and most webhooks expect)."""
    hdrs = {"Content-Type": "text/plain; charset=utf-8", **(headers or {})}
    body, _ = request(
        "POST", url, data=text.encode(), headers=hdrs, timeout=timeout, attempts=attempts
    )
    return body


def get_text(
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    attempts: int = DEFAULT_ATTEMPTS,
) -> str:
    body, _ = request(
        "GET", _with_params(url, params), headers=headers, timeout=timeout, attempts=attempts
    )
    return body.decode("utf-8", errors="replace")


def request(
    method: str,
    url: str,
    *,
    data: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    attempts: int = DEFAULT_ATTEMPTS,
) -> tuple[bytes, Mapping[str, str]]:
    """Perform a request, retrying transient failures with jittered backoff."""
    hdrs = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json, text/plain;q=0.9, */*;q=0.8",
        "Accept-Encoding": "gzip",
    }
    hdrs.update(headers or {})

    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw, dict(resp.headers.items())
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            if exc.code in RETRY_STATUS and attempt < attempts:
                delay = _retry_delay(_header_map(exc.headers), attempt)
                log.warning(
                    "%s %s -> HTTP %s, retrying in %.1fs", method, _short(url), exc.code, delay
                )
                time.sleep(delay)
                last = exc
                continue
            raise HttpError(exc.code, url, raw.decode("utf-8", errors="replace")) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            if attempt < attempts:
                delay = _retry_delay(None, attempt)
                log.warning("%s %s -> %s, retrying in %.1fs", method, _short(url), exc, delay)
                time.sleep(delay)
                continue
            raise HttpError(0, url, str(exc)) from exc

    raise HttpError(0, url, f"exhausted retries: {last}")


def _with_params(url: str, params: Mapping[str, Any] | None) -> str:
    if not params:
        return url
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    return f"{url}{'&' if '?' in url else '?'}{query}"


def _header_map(headers: Any) -> dict[str, str]:
    """HTTPError.headers is an email Message; the retry helper wants a plain map."""
    try:
        return {str(key): str(value) for key, value in headers.items()}
    except AttributeError:
        return {}


def _retry_delay(headers: Mapping[str, str] | None, attempt: int) -> float:
    retry_after = (headers or {}).get("Retry-After")
    if retry_after:
        try:
            return min(float(retry_after), 30.0)
        except ValueError:
            pass
    return min(0.5 * (2 ** (attempt - 1)) + random.uniform(0, 0.3), 10.0)


def _decode_json(body: bytes, url: str) -> Any:
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise HttpError(200, url, f"invalid JSON: {body[:120]!r}") from exc


def _short(url: str) -> str:
    base = url.split("?")[0]
    return base if len(base) <= 80 else f"...{base[-77:]}"
