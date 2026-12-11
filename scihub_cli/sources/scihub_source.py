"""
Sci-Hub source implementation.
"""

import time
from urllib.parse import urlparse

from ..core.challenge_detection import is_scihub_altcha_challenge_html
from ..core.doi_processor import DOIProcessor
from ..core.downloader import FileDownloader
from ..core.flaresolverr import fetch_page_via_flaresolverr
from ..core.mirror_manager import MirrorManager
from ..core.parser import ContentParser
from ..utils.logging import get_logger
from .base import PaperSource

logger = get_logger(__name__)


class SciHubSource(PaperSource):
    """Sci-Hub paper source."""

    _FAST_FAIL_MAX_MIRRORS = 2
    _FAST_FAIL_TOTAL_BUDGET_SECONDS = 12.0
    _FAST_FAIL_PAGE_TIMEOUT_SECONDS = 5.0
    _FAST_FAIL_RESCUE_MAX_MIRRORS = 4
    _FAST_FAIL_RESCUE_TOTAL_BUDGET_SECONDS = 24.0
    _FAST_FAIL_RESCUE_PAGE_TIMEOUT_SECONDS = 8.0
    _FAST_FAIL_RESCUE_PREFIXES = (
        "10.1002/",
        "10.1016/",
        "10.1021/",
        "10.1057/",
        "10.1080/",
        "10.1108/",
        "10.1115/",
        "10.1177/",
        "10.2501/",
    )
    _FAST_FAIL_RESCUE_MIRROR_ORDER_HINTS = (
        "sci-hub.mk",
        "sci-hub.vg",
        "sci-hub.ren",
        "sci-hub.ee",
    )
    _BLOCKED_COOLDOWN_SECONDS = 600.0
    _FAST_FAIL_BLOCKED_COOLDOWN_SECONDS = 120.0
    # Sci-Hub alternates article pages with a transient altcha "are you are
    # robot?" interstitial.  Re-fetch the same URL a bounded number of times
    # so the coin flip settles instead of abandoning the mirror.
    _CHALLENGE_PAGE_EXTRA_ATTEMPTS = 2
    _FAST_FAIL_CHALLENGE_EXTRA_ATTEMPTS = 2
    _CHALLENGE_RETRY_DELAY_SECONDS = 0.7

    def __init__(
        self,
        mirror_manager: MirrorManager,
        parser: ContentParser,
        doi_processor: DOIProcessor,
        downloader: FileDownloader,
    ):
        """
        Initialize Sci-Hub source.

        Args:
            mirror_manager: Mirror management instance
            parser: HTML parser instance
            doi_processor: DOI processor instance
            downloader: File downloader instance
        """
        self.mirror_manager = mirror_manager
        self.parser = parser
        self.doi_processor = doi_processor
        self.downloader = downloader
        self._blocked_until = 0.0
        self.last_referer: str | None = None

    @property
    def name(self) -> str:
        return "Sci-Hub"

    def can_handle(self, identifier: str) -> bool:
        """Sci-Hub is only attempted for DOIs (avoids unnecessary requests for non-DOI IDs)."""
        return identifier.startswith("10.")

    def get_pdf_url(self, doi: str) -> str | None:
        """
        Get PDF download URL from Sci-Hub.

        Args:
            doi: The DOI to look up

        Returns:
            PDF URL if found, None otherwise
        """
        try:
            cooldown_seconds = self._BLOCKED_COOLDOWN_SECONDS
            fast_fail = bool(getattr(self.downloader, "fast_fail", False))
            if fast_fail and cooldown_seconds > 0:
                cooldown_seconds = min(cooldown_seconds, self._FAST_FAIL_BLOCKED_COOLDOWN_SECONDS)

            if cooldown_seconds > 0:
                now = time.monotonic()
                if now < self._blocked_until:
                    remaining = int(self._blocked_until - now)
                    logger.debug(
                        f"[Sci-Hub] Skipping mirror attempts (cooldown {remaining}s remaining)"
                    )
                    return None
            if fast_fail and self._should_skip_fast_fail_for_low_confidence_doi(doi):
                logger.debug(f"[Sci-Hub] Fast-fail skip low-confidence DOI pattern: {doi}")
                return None
            fast_fail_rescue = fast_fail and self._is_fast_fail_rescue_doi(doi)
            total_budget = (
                self._FAST_FAIL_RESCUE_TOTAL_BUDGET_SECONDS
                if fast_fail_rescue
                else self._FAST_FAIL_TOTAL_BUDGET_SECONDS
            )
            max_mirrors = (
                self._FAST_FAIL_RESCUE_MAX_MIRRORS
                if fast_fail_rescue
                else self._FAST_FAIL_MAX_MIRRORS
            )
            page_timeout_cap = (
                self._FAST_FAIL_RESCUE_PAGE_TIMEOUT_SECONDS
                if fast_fail_rescue
                else self._FAST_FAIL_PAGE_TIMEOUT_SECONDS
            )
            deadline = time.monotonic() + total_budget if fast_fail else None
            # Get working mirror (uses cache if available)
            preferred_mirror = self.mirror_manager.get_working_mirror()
            mirrors = [preferred_mirror]
            for mirror in self.mirror_manager.mirrors:
                if mirror not in mirrors:
                    mirrors.append(mirror)
            if fast_fail_rescue:
                hints = {
                    hint: idx for idx, hint in enumerate(self._FAST_FAIL_RESCUE_MIRROR_ORDER_HINTS)
                }

                def _mirror_rank(url: str) -> tuple[int, str]:
                    lowered = (url or "").lower()
                    for token, rank in hints.items():
                        if token in lowered:
                            return rank, lowered
                    return len(hints), lowered

                # Keep preferred mirror first, but reorder remaining mirrors by rescue effectiveness.
                tail = [m for m in mirrors if m != preferred_mirror]
                mirrors = [preferred_mirror, *sorted(tail, key=_mirror_rank)]
            if fast_fail and len(mirrors) > max_mirrors:
                mirrors = mirrors[:max_mirrors]

            blocked_count = 0
            for mirror in mirrors:
                page_timeout: float | None = None
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        logger.debug(f"[Sci-Hub] Fast-fail budget exhausted for {doi}")
                        break
                    page_timeout = max(1.0, min(page_timeout_cap, remaining))
                if mirror != preferred_mirror:
                    logger.debug(f"[Sci-Hub] Switching mirror to {mirror} for {doi}")
                download_url, page_ok, blocked = self._get_download_url_from_mirror(
                    mirror,
                    doi,
                    fast_fail=fast_fail,
                    page_timeout=page_timeout,
                    allow_fast_fail_status_fallback=fast_fail_rescue,
                    allow_challenge_bypass=fast_fail_rescue,
                    deadline_ts=deadline,
                )
                if download_url:
                    logger.debug(f"[Sci-Hub] Found PDF URL: {download_url}")
                    return download_url
                if not page_ok:
                    self.mirror_manager.mark_failed(mirror)
                if blocked:
                    blocked_count += 1
                    self.mirror_manager.mark_failed(mirror)

            if cooldown_seconds > 0 and blocked_count and blocked_count == len(mirrors):
                self._blocked_until = time.monotonic() + cooldown_seconds
                logger.warning(
                    "[Sci-Hub] All mirrors returned block pages; cooling down for %ss",
                    int(cooldown_seconds),
                )

            logger.warning(f"[Sci-Hub] Could not extract download URL for {doi}")
            return None

        except Exception as e:
            logger.warning(f"[Sci-Hub] Error getting PDF URL for {doi}: {e}")
            # Invalidate mirror cache on exception
            self.mirror_manager.invalidate_cache()
            return None

    def _get_download_url_from_mirror(
        self,
        mirror: str,
        doi: str,
        *,
        fast_fail: bool = False,
        page_timeout: float | None = None,
        allow_fast_fail_status_fallback: bool = False,
        allow_challenge_bypass: bool = False,
        deadline_ts: float | None = None,
    ) -> tuple[str | None, bool, bool]:
        """Attempt to extract a PDF URL from a specific Sci-Hub mirror."""
        formatted_doi = self.doi_processor.format_doi_for_url(doi) if doi.startswith("10.") else doi
        scihub_url = f"{mirror}/{formatted_doi}"
        fallback_url = f"{mirror}/{doi}"
        can_fallback = (
            doi.startswith("10.")
            and fallback_url != scihub_url
            and (not fast_fail or allow_fast_fail_status_fallback)
        )
        logger.debug(f"[Sci-Hub] Accessing: {scihub_url}")

        html_content, status_code = self.downloader.get_page_content(
            scihub_url,
            timeout_seconds=page_timeout,
            force_challenge_bypass=allow_challenge_bypass,
        )
        referer_url = scihub_url
        if not html_content or status_code != 200:
            if can_fallback:
                can_fallback = False
                logger.debug(f"[Sci-Hub] Trying fallback: {fallback_url}")
                html_content, status_code = self.downloader.get_page_content(
                    fallback_url,
                    timeout_seconds=page_timeout,
                    force_challenge_bypass=allow_challenge_bypass,
                )
                if html_content and status_code == 200:
                    referer_url = fallback_url
            if not html_content or status_code != 200:
                logger.warning(f"[Sci-Hub] Failed to access page: {status_code}")
                return None, False, False
        if html_content and self.parser._looks_like_scihub_block_page(html_content):
            logger.warning(f"[Sci-Hub] Detected blocked mirror page for {mirror}")
            return None, True, True

        challenge_attempted = False
        download_url = self._extract_download_url_guarded(html_content, mirror, referer_url)
        if not download_url and is_scihub_altcha_challenge_html(html_content or ""):
            challenge_attempted = True
            logger.debug(f"[Sci-Hub] Challenge interstitial for {doi} via {mirror}; retrying")
            download_url = self._retry_after_challenge_interstitial(
                scihub_url,
                mirror,
                referer_url,
                fast_fail=fast_fail,
                page_timeout=page_timeout,
                allow_challenge_bypass=allow_challenge_bypass,
                deadline_ts=deadline_ts,
            )
        if not download_url and can_fallback:
            logger.debug(f"[Sci-Hub] Extraction failed, trying fallback: {fallback_url}")
            html_content, status_code = self.downloader.get_page_content(
                fallback_url,
                timeout_seconds=page_timeout,
                force_challenge_bypass=allow_challenge_bypass,
            )
            if html_content and status_code == 200:
                referer_url = fallback_url
                download_url = self._extract_download_url_guarded(html_content, mirror, referer_url)

        if download_url:
            self.last_referer = referer_url
            logger.debug(f"[Sci-Hub] Referer for download: {referer_url}")
            return download_url, True, False
        logger.warning(f"[Sci-Hub] Could not extract download URL for {doi} via {mirror}")
        # A challenge that survives every retry is as good as a dead fetch:
        # report the mirror as failed so the caller rotates to the next one
        # instead of re-rolling the same coin on the next DOI.
        return None, not challenge_attempted, False

    def _retry_after_challenge_interstitial(
        self,
        url: str,
        mirror: str,
        referer_url: str,
        *,
        fast_fail: bool = False,
        page_timeout: float | None = None,
        allow_challenge_bypass: bool = False,
        deadline_ts: float | None = None,
    ) -> str | None:
        """Re-fetch a page that served the altcha challenge interstitial."""
        attempts = (
            self._FAST_FAIL_CHALLENGE_EXTRA_ATTEMPTS
            if fast_fail
            else self._CHALLENGE_PAGE_EXTRA_ATTEMPTS
        )
        for index in range(attempts):
            retry_timeout = page_timeout
            if deadline_ts is not None:
                remaining = deadline_ts - time.monotonic()
                if remaining <= 0:
                    logger.debug(
                        f"[Sci-Hub] Fast-fail budget exhausted during challenge retries for {url}"
                    )
                    break
                retry_timeout = (
                    min(page_timeout, max(1.0, remaining))
                    if page_timeout is not None
                    else max(1.0, remaining)
                )
            time.sleep(self._CHALLENGE_RETRY_DELAY_SECONDS)
            html, status = self.downloader.get_page_content(
                url,
                timeout_seconds=retry_timeout,
                force_challenge_bypass=allow_challenge_bypass,
            )
            if not html or status != 200:
                continue
            if is_scihub_altcha_challenge_html(html):
                logger.debug(
                    f"[Sci-Hub] Challenge interstitial persisted (attempt {index + 1}/{attempts})"
                )
                continue
            download_url = self._extract_download_url_guarded(html, mirror, referer_url)
            if download_url:
                logger.debug(f"[Sci-Hub] Challenge interstitial resolved after {index + 1} retries")
                return download_url
            logger.debug(f"[Sci-Hub] Retry page yielded no extractable URL via {mirror}")
        return self._fetch_challenge_page_via_flaresolverr(url, mirror, referer_url)

    def _fetch_challenge_page_via_flaresolverr(
        self, url: str, mirror: str, referer_url: str
    ) -> str | None:
        """Last resort for a stubborn challenge: a real browser via FlareSolverr.

        The in-process solve and plain re-fetches have both failed, so the URL
        is handed to a locally running FlareSolverr instance (disabled when
        ``SCIHUB_FLARESOLVERR_URL`` is empty or the service is unreachable).
        """
        html, cookies = fetch_page_via_flaresolverr(url)
        if not html:
            logger.debug("[FlareSolverr] Browser fetch returned no page for the challenge")
            return None
        self._adopt_browser_cookies(cookies)
        if is_scihub_altcha_challenge_html(html):
            logger.debug("[FlareSolverr] Challenge persisted through the browser fetch")
            return None
        download_url = self._extract_download_url_guarded(html, mirror, referer_url)
        if download_url:
            logger.debug("[FlareSolverr] Browser fetch resolved the challenge")
            return download_url
        logger.debug("[FlareSolverr] Browser fetch yielded no extractable download URL")
        return None

    def _adopt_browser_cookies(self, cookies: dict[str, str]) -> None:
        """Copy browser-verified cookies into the downloader session.

        The next fetch on that session is the PDF download, and without the
        verifying cookies it would hit the interstitial again.  ``BasicSession``
        exposes ``set_cookies``; raw requests sessions carry a cookie jar.
        """
        if not cookies:
            return
        session = self.downloader.session
        setter = getattr(session, "set_cookies", None)
        if callable(setter):
            setter(cookies)
            return
        jar = getattr(session, "cookies", None)
        if jar is not None:
            jar.update(cookies)

    def _extract_download_url_guarded(
        self, html_content: str | None, mirror: str, referer_url: str
    ) -> str | None:
        if not html_content:
            return None
        download_url = self.parser.extract_download_url(html_content, mirror)
        if download_url and self._is_self_redirect(download_url, referer_url):
            logger.debug(
                f"[Sci-Hub] Extraction returned the page's own URL via {mirror}; "
                "treating it as a challenge interstitial"
            )
            return None
        return download_url

    @staticmethod
    def _is_self_redirect(download_url: str, page_url: str) -> bool:
        target = urlparse(download_url)
        page = urlparse(page_url)
        if not target.netloc or not page.netloc:
            return False
        return target.netloc.lower() == page.netloc.lower() and target.path.rstrip(
            "/"
        ) == page.path.rstrip("/")

    @staticmethod
    def _should_skip_fast_fail_for_low_confidence_doi(doi: str) -> bool:
        """
        Skip Sci-Hub in fast-fail mode for malformed/low-confidence DOI patterns.

        Only truly suspect shapes stay skipped: missing or tiny suffixes and
        ``.pdf``-in-suffix inputs.  A trailing underscore is a truncation
        signal, but mid-suffix underscores and the ``978-`` ISBN prefix are
        legitimate Springer/eBook chapter DOIs that resolve in practice.
        """
        lowered = (doi or "").strip().lower()
        if not lowered.startswith("10."):
            return False
        if "/" not in lowered:
            return True

        _prefix, suffix = lowered.split("/", 1)
        if not suffix or len(suffix) < 4:
            return True
        if ".pdf" in suffix:
            return True
        return suffix.endswith("_")

    @classmethod
    def _is_fast_fail_rescue_doi(cls, doi: str) -> bool:
        lowered = (doi or "").strip().lower()
        if not lowered.startswith("10."):
            return False
        return any(lowered.startswith(prefix) for prefix in cls._FAST_FAIL_RESCUE_PREFIXES)
