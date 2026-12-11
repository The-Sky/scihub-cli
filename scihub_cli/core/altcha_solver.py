"""
Sci-Hub altcha "are you are robot?" challenge support.

Sci-Hub mirrors alternate article pages with a short interstitial that embeds
an ``<altcha-widget>``.  The widget fetches v1-format challenge parameters
from a per-page endpoint, brute-forces a number whose SHA-256 digest of
``salt + number`` equals the challenge value, and POSTs the base64 payload to
a matching solution endpoint.  Verification is stateful, so solving with the
same session and re-fetching the URL returns the real article page instead of
waiting for the coin flip to settle.
"""

import base64
import hashlib
import json
import re
import time
from typing import Any
from urllib.parse import urljoin

from ..utils.logging import get_logger

logger = get_logger(__name__)

# The widget searches number in [0, maxNumber]; the cap guards against a
# hostile or corrupted parameter value stalling the solve loop.
MAX_SOLVE_ATTEMPTS = 5_000_000

_ALGORITHMS: dict[str, Any] = {
    "sha-256": hashlib.sha256,
    "sha-384": hashlib.sha384,
    "sha-512": hashlib.sha512,
}

_CHALLENGE_URL_RE = re.compile(r'challengeurl\s*=\s*"(?P<url>[^"]+)"')
_SOLUTION_URL_RE = re.compile(r"/captcha/solution/(?P<id>\d+)")


def extract_challenge_endpoints(page_url: str, html: str) -> tuple[str, str] | None:
    """Return the absolute ``(challenge_url, solution_url)`` pair from an interstitial.

    The interstitial carries both endpoints: the widget's ``challengeurl``
    attribute and the inline script's ``/captcha/solution/<id>`` fetch target.
    """
    html = html or ""
    challenge_match = _CHALLENGE_URL_RE.search(html)
    solution_match = _SOLUTION_URL_RE.search(html)
    if not challenge_match or not solution_match:
        return None
    challenge_url = urljoin(page_url, challenge_match.group("url").strip())
    solution_url = urljoin(page_url, f"/captcha/solution/{solution_match.group('id')}")
    return challenge_url, solution_url


def solve_challenge_number(params: dict | None) -> tuple[int, int] | None:
    """Brute-force the altcha answer, returning ``(number, took_ms)``.

    Returns ``None`` when the parameters are malformed, the algorithm is
    unknown, or no number within the (capped) search range hashes to the
    challenge digest.
    """
    if not isinstance(params, dict):
        return None
    hasher = _ALGORITHMS.get(str(params.get("algorithm") or "SHA-256").lower())
    if hasher is None:
        return None
    challenge = str(params.get("challenge") or "")
    salt = str(params.get("salt") or "")
    if not challenge or not salt:
        return None
    try:
        max_number = int(params.get("maxNumber", params.get("max_number", 0)))
    except (TypeError, ValueError):
        return None
    if max_number < 1:
        return None
    attempts = min(max_number, MAX_SOLVE_ATTEMPTS)
    started = time.monotonic()
    for number in range(attempts + 1):
        if hasher(f"{salt}{number}".encode()).hexdigest() == challenge:
            return number, int((time.monotonic() - started) * 1000)
    return None


def build_challenge_payload(params: dict, number: int, took_ms: int) -> str:
    """Format the base64 payload the widget posts as ``{"captcha": <payload>}``.

    Mirrors the altcha web component's serialisation: compact JSON with the
    challenge parameters echoed back plus the solved number and elapsed time.
    """
    solution = {
        "algorithm": str(params.get("algorithm") or "SHA-256"),
        "challenge": params.get("challenge"),
        "number": number,
        "salt": params.get("salt"),
        "signature": params.get("signature"),
        "took": took_ms,
    }
    encoded = json.dumps(solution, separators=(",", ":"))
    return base64.b64encode(encoded.encode()).decode()


def try_solve_scihub_altcha(
    session: Any,
    page_url: str,
    html: str,
    *,
    timeout_seconds: float | None = None,
) -> bool:
    """Solve the interstitial in ``html`` using ``session`` end-to-end.

    Fetches the challenge parameters, solves them in-process, and POSTs the
    payload to the solution endpoint so the session is verified for the
    subsequent page re-fetch.  Returns ``True`` when the server accepted the
    solution.
    """
    endpoints = extract_challenge_endpoints(page_url, html)
    if endpoints is None:
        logger.debug(f"[Altcha] Interstitial for {page_url} carried no challenge endpoints")
        return False
    challenge_url, solution_url = endpoints
    try:
        challenge_response = session.get(challenge_url, timeout=timeout_seconds)
        if getattr(challenge_response, "status_code", None) != 200:
            raise ValueError(f"challenge fetch returned {challenge_response.status_code}")
        params = challenge_response.json()
    except Exception as e:  # noqa: BLE001  (stub sessions raise assorted errors)
        logger.debug(f"[Altcha] Challenge fetch failed for {page_url}: {e}")
        return False
    if not isinstance(params, dict):
        logger.debug(f"[Altcha] Challenge fetch returned no parameters for {page_url}")
        return False
    solved = solve_challenge_number(params)
    if solved is None:
        logger.debug(f"[Altcha] No solution within the search range for {page_url}")
        return False
    number, took_ms = solved
    payload = build_challenge_payload(params, number, took_ms)
    try:
        solution_response = session.post(
            solution_url,
            json={"captcha": payload},
            headers={"Content-Type": "application/json"},
            timeout=timeout_seconds,
        )
        accepted = getattr(solution_response, "status_code", None) == 200 and bool(
            (solution_response.json() or {}).get("success")
        )
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[Altcha] Solution POST failed for {page_url}: {e}")
        return False
    if accepted:
        logger.debug(
            f"[Altcha] Solved challenge for {page_url} (number={number}, took_ms={took_ms})"
        )
    else:
        logger.debug(f"[Altcha] Solution rejected for {page_url} (number={number})")
    return accepted
