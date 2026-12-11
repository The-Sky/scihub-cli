"""
Optional FlareSolverr fallback for challenge-guarded Sci-Hub pages.

The pure-Python altcha solver handles Sci-Hub's "are you are robot?"
interstitial deterministically; FlareSolverr is the last resort for when that
solve fails (page-format change, stricter verification) or a mirror serves a
harder challenge.  A locally running FlareSolverr instance fetches the URL
through a real browser, which executes the widget's JavaScript and returns the
resolved page plus the cookies that verified the session.

The service is optional and degrades gracefully: when nothing listens on the
endpoint the request fails fast and callers fall through to their normal
handling.  ``SCIHUB_FLARESOLVERR_URL`` overrides the endpoint; an empty value
disables the fallback entirely.
"""

import os
from typing import Any

import requests

from ..utils.logging import get_logger

logger = get_logger(__name__)

FLARESOLVERR_URL_ENV = "SCIHUB_FLARESOLVERR_URL"
DEFAULT_FLARESOLVERR_URL = "http://localhost:8191/v1"
DEFAULT_MAX_TIMEOUT_MS = 30_000


def flaresolverr_url() -> str:
    """Return the configured FlareSolverr endpoint (empty string disables)."""
    raw = os.getenv(FLARESOLVERR_URL_ENV)
    if raw is None:
        return DEFAULT_FLARESOLVERR_URL
    return raw.strip()


def fetch_page_via_flaresolverr(
    url: str,
    *,
    max_timeout_ms: int = DEFAULT_MAX_TIMEOUT_MS,
) -> tuple[str | None, dict[str, str]]:
    """Fetch ``url`` through FlareSolverr.

    Returns ``(html, cookies)`` from the browser session; both empty/empty
    when the service is disabled, unreachable, or reports a failure.
    """
    endpoint = flaresolverr_url()
    if not endpoint:
        return None, {}
    try:
        response = requests.post(
            endpoint,
            json={"cmd": "request.get", "url": url, "maxTimeout": max_timeout_ms},
            timeout=max_timeout_ms / 1000 + 10,
        )
        data: Any = response.json()
    except (requests.RequestException, ValueError, TypeError) as e:
        logger.debug(f"[FlareSolverr] Request failed for {url}: {e}")
        return None, {}
    if not isinstance(data, dict) or data.get("status") != "ok":
        message = data.get("message") if isinstance(data, dict) else None
        logger.debug(f"[FlareSolverr] Request not ok for {url}: {message}")
        return None, {}
    solution = data.get("solution")
    html = solution.get("response") if isinstance(solution, dict) else None
    cookies = _extract_cookies(solution.get("cookies") if isinstance(solution, dict) else None)
    if not isinstance(html, str) or not html:
        logger.debug(f"[FlareSolverr] Response carried no page body for {url}")
        return None, cookies
    return html, cookies


def _extract_cookies(raw: Any) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if not isinstance(raw, list):
        return cookies
    for cookie in raw:
        if not isinstance(cookie, dict):
            continue
        name = cookie.get("name")
        value = cookie.get("value")
        if isinstance(name, str) and name and isinstance(value, str):
            cookies[name] = value
    return cookies
