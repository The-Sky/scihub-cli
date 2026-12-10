"""
NCBI PMC proof-of-work interstitial support.

PMC PDF downloads can be guarded by a hashcash-style interstitial: the server
serves a small HTML page with inline ``POW_*`` constants and a script that
searches for a nonce whose SHA-256 hash has N leading zeros, stores the
``challenge,nonce`` pair in a cookie, and reloads the URL.  The nonce is
verified statelessly from the challenge alone, so it can be solved and retried
with a single per-request cookie.
"""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urlparse

from ..utils.logging import get_logger

logger = get_logger(__name__)

NCBI_POW_HOST_MARKERS = ("ncbi.nlm.nih.gov",)

_DEFAULT_COOKIE_NAME = "cloudpmc-viewer-pow"

_MAX_DIFFICULTY = 6
_MAX_NONCE = (16**6) - 1


@dataclass(frozen=True)
class NcbiPowChallenge:
    """A parsed proof-of-work challenge from an NCBI interstitial page."""

    challenge: str
    difficulty: int
    cookie_name: str
    cookie_path: str = "/"


_POW_CONST_RE = re.compile(
    r"const\s+POW_(?P<name>CHALLENGE|DIFFICULTY|COOKIE_NAME|COOKIE_PATH)\s*=\s*"
    r'"(?P<value>[^"]*)"',
)


def is_ncbi_pow_host(url: str) -> bool:
    """True when the URL belongs to an NCBI host that serves PoW interstitials."""
    try:
        netloc = urlparse(url).netloc.lower()
        host = netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc
    except ValueError:
        return False
    return any(host == marker or host.endswith(f".{marker}") for marker in NCBI_POW_HOST_MARKERS)


def extract_pow_challenge(html: str) -> NcbiPowChallenge | None:
    """Parse the inline ``POW_*`` constants from an NCBI interstitial page.

    Returns ``None`` when the HTML does not carry a complete challenge or the
    difficulty is not a sane integer.
    """
    constants: dict[str, str] = {}
    for name, value in _iter_pow_constants(html):
        constants.setdefault(name, value)

    challenge = constants.get("CHALLENGE", "").strip()
    if not challenge:
        return None

    difficulty_raw = constants.get("DIFFICULTY", "").strip() or "4"
    try:
        difficulty = int(difficulty_raw)
    except ValueError:
        return None
    if difficulty < 0 or difficulty > _MAX_DIFFICULTY:
        return None

    return NcbiPowChallenge(
        challenge=challenge,
        difficulty=difficulty,
        cookie_name=constants.get("COOKIE_NAME", "").strip() or _DEFAULT_COOKIE_NAME,
        cookie_path=constants.get("COOKIE_PATH", "").strip() or "/",
    )


def solve_pow(challenge: str, difficulty: int) -> int | None:
    """Return the nonce whose SHA-256 of ``challenge + nonce`` starts with
    ``difficulty`` zeros, or ``None`` when none exists within the safety budget.
    """
    if difficulty < 0 or difficulty > _MAX_DIFFICULTY:
        return None
    prefix = "0" * difficulty
    for nonce in range(_MAX_NONCE + 1):
        digest = hashlib.sha256(f"{challenge}{nonce}".encode()).hexdigest()
        if digest.startswith(prefix):
            return nonce
    return None


def pow_cookie_value(challenge: NcbiPowChallenge, nonce: int) -> str:
    """Format the cookie value the NCBI PoW script stores after solving."""
    return f"{challenge.challenge},{nonce}"


def try_solve_ncbi_pow(html: str) -> tuple[str, str] | None:
    """Extract a PoW challenge from ``html``, solve it, and return the retry
    cookie as ``(cookie_name, cookie_value)``.

    Returns ``None`` when the page carries no solvable challenge.
    """
    parsed = extract_pow_challenge(html)
    if parsed is None:
        return None
    nonce = solve_pow(parsed.challenge, parsed.difficulty)
    if nonce is None:
        logger.debug(f"NCBI PoW challenge exceeded nonce budget: {parsed.challenge[:40]}...")
        return None
    logger.debug(f"NCBI PoW solved: nonce={nonce} difficulty={parsed.difficulty}")
    return parsed.cookie_name, pow_cookie_value(parsed, nonce)


def _iter_pow_constants(html: str) -> Iterator[tuple[str, str]]:
    for match in _POW_CONST_RE.finditer(html or ""):
        yield match.group("name"), match.group("value")
