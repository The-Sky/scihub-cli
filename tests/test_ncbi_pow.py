from __future__ import annotations

import hashlib

import pytest

from scihub_cli.core.challenge_detection import derive_alternate_pdf_urls
from scihub_cli.core.downloader import FileDownloader
from scihub_cli.core.ncbi_pow import (
    NcbiPowChallenge,
    extract_pow_challenge,
    is_ncbi_pow_host,
    pow_cookie_value,
    solve_pow,
    try_solve_ncbi_pow,
)
from scihub_cli.core.parser import ContentParser

# A real PoW interstitial fixture captured from pmc.ncbi.nlm.nih.gov.  The
# challenge rotates per request; this one's difficulty-4 solution is nonce 115535.
POW_FIXTURE_CHALLENGE = "VwR3BGL4AGNkAGDhZwZ5AGDmZvV:tNfDMN18WO-8Ir-SrU1kaPkU6x69Qe934uBMSUmk3Lf"
POW_FIXTURE_NONCE = 115535

POW_INTERSTITIAL_HTML = f"""
<html>
  <head><title>Preparing to download ...</title></head>
  <body>
    <div id="main"><h1>Preparing to download ...</h1></div>
    <script type="module">
      const POW_CHALLENGE = "{POW_FIXTURE_CHALLENGE}"
      const POW_DIFFICULTY = "4"
      const POW_COOKIE_NAME = "cloudpmc-viewer-pow"
      const POW_COOKIE_PATH = "/"
      const POW_COOKIE_EXPIRATION = "0.208333"
    </script>
  </body>
</html>
"""

MK_NOT_FOUND_HTML = """
<html>
  <head><title>Sci-Hub - search proxy to download article</title></head>
  <body>
    <p>You can request this article through the <a href="https://www.pidantuan.com">Scientific mutual aid community</a>.</p>
    <div id="message">9432; you can close this page and check later if the article has been downloaded</div>
    <div>No matching proxies found. Please try searching the corresponding DOI again</div>
  </body>
</html>
"""

CF_BLOCK_HTML = """
<html>
  <head><title>Just a moment...</title></head>
  <body>
    <p>Enable JavaScript and cookies to continue</p>
    <script>window._cf_chl_opt = {};</script>
  </body>
</html>
"""


def test_extract_pow_challenge_from_interstitial():
    parsed = extract_pow_challenge(POW_INTERSTITIAL_HTML)
    assert parsed == NcbiPowChallenge(
        challenge=POW_FIXTURE_CHALLENGE,
        difficulty=4,
        cookie_name="cloudpmc-viewer-pow",
        cookie_path="/",
    )


def test_solve_pow_matches_known_nonce():
    nonce = solve_pow(POW_FIXTURE_CHALLENGE, 4)
    assert nonce == POW_FIXTURE_NONCE


def test_pow_cookie_value_format():
    challenge = extract_pow_challenge(POW_INTERSTITIAL_HTML)
    assert challenge is not None
    assert pow_cookie_value(challenge, 7) == f"{POW_FIXTURE_CHALLENGE},7"


def test_try_solve_ncbi_pow_returns_cookie_pair():
    solved = try_solve_ncbi_pow(POW_INTERSTITIAL_HTML)
    assert solved is not None
    name, value = solved
    assert name == "cloudpmc-viewer-pow"
    assert value.startswith(f"{POW_FIXTURE_CHALLENGE},")
    nonce = int(value.rsplit(",", 1)[1])
    digest = hashlib.sha256(f"{POW_FIXTURE_CHALLENGE}{nonce}".encode()).hexdigest()
    assert digest.startswith("0000")


def test_extract_pow_challenge_absent():
    assert extract_pow_challenge("<html><body>plain page</body></html>") is None
    assert try_solve_ncbi_pow("<html><body>plain page</body></html>") is None
    assert try_solve_ncbi_pow("") is None


def test_extract_pow_challenge_respects_difficulty_cap():
    html = POW_INTERSTITIAL_HTML.replace('POW_DIFFICULTY = "4"', 'POW_DIFFICULTY = "9"')
    assert extract_pow_challenge(html) is None


def test_extract_pow_challenge_difficulty_defaults_to_four():
    html = POW_INTERSTITIAL_HTML.replace('const POW_DIFFICULTY = "4"\n      ', "")
    parsed = extract_pow_challenge(html)
    assert parsed is not None
    assert parsed.difficulty == 4


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/x.pdf", True),
        ("https://www.ncbi.nlm.nih.gov/something", True),
        ("https://pmc.ncbi.nlm.nih.gov:443/articles/PMC11372838/pdf/x.pdf", True),
        ("https://www.ncbi.nlm.nih.gov.evil.tld/x", False),
        ("https://evil.tld/ncbi.nlm.nih.gov", False),
        ("not a url", False),
    ],
)
def test_is_ncbi_pow_host(url: str, expected: bool):
    assert is_ncbi_pow_host(url) is expected


def test_ncbi_article_urls_derive_pdf_alternates():
    urls = derive_alternate_pdf_urls(
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/mp4c00665.pdf"
    )
    assert urls == [
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/",
        "https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC11372838&blobtype=pdf",
    ]


def test_pmc_articles_path_derives_pdf_alternates():
    urls = derive_alternate_pdf_urls("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12345/pdf/x.pdf")
    assert urls[0] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/pdf/"


def test_render_backend_url_derives_ncbi_alternates():
    urls = derive_alternate_pdf_urls(
        "https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC11372838&blobtype=pdf"
    )
    assert urls[0] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/"


@pytest.mark.parametrize(
    "source,expected_first",
    [
        ("europe pmc", "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/"),
        ("europe pmc oa", "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/"),
        ("pmc", "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/"),
    ],
)
def test_pmc_fallback_candidates_lead_with_ncbi(source: str, expected_first: str):
    from scihub_cli.client import SciHubClient

    candidates = SciHubClient._derive_pmc_fallback_download_candidates(
        primary_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/x.pdf",
        source=source,
    )
    assert candidates[0] == expected_first


def test_europe_pmc_sources_point_pmcid_pdf_url_at_ncbi():
    from scihub_cli.sources.europe_pmc_oa_source import EuropePMCOASource
    from scihub_cli.sources.europe_pmc_source import EuropePMCSource

    for source_class in (EuropePMCSource, EuropePMCOASource):
        assert source_class._pmcid_pdf_url("PMC11372838") == (
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/"
        )


def test_10_1021_doi_is_a_fast_fail_rescue_prefix():
    from scihub_cli.sources.scihub_source import SciHubSource

    prefixes = SciHubSource._FAST_FAIL_RESCUE_PREFIXES
    assert "10.1021/" in prefixes
    doi = "10.1021/acs.molpharmaceut.4c00665"
    assert any(doi.startswith(prefix) for prefix in prefixes)


def test_not_found_page_is_not_a_block_page():
    assert ContentParser._looks_like_scihub_not_found_page(MK_NOT_FOUND_HTML)
    assert not ContentParser._looks_like_scihub_block_page(MK_NOT_FOUND_HTML)


def test_cloudflare_page_still_counts_as_block_page():
    assert ContentParser._looks_like_scihub_block_page(CF_BLOCK_HTML)


def test_block_page_wins_when_combined_with_not_found_markers():
    mixed = CF_BLOCK_HTML + "\n" + MK_NOT_FOUND_HTML
    assert ContentParser._looks_like_scihub_block_page(mixed)


# ---------------------------------------------------------------------------
# FileDownloader hooks: interstitial -> solved cookie -> PDF
# ---------------------------------------------------------------------------

NCBI_URL = "https://pmc.ncbi.nlm.nih.gov/articles/PMC11372838/pdf/mp4c00665.pdf"


def _pdf_bytes() -> bytes:
    return b"%PDF-1.4\n" + b"0" * 256 + b"\n%%EOF\n"


class _HookResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        content: bytes = b"",
        content_type: str = "application/pdf",
        text: str | None = None,
        url: str = NCBI_URL,
    ):
        self.status_code = status_code
        self.url = url
        self.headers = {"Content-Type": content_type}
        if text is not None:
            self.headers["Content-Type"] = "text/html; charset=utf-8"
            self._text = text
        else:
            self.headers["Content-Length"] = str(len(content))
            self._text = None
        self._content = content

    @property
    def text(self) -> str:
        return self._text or ""

    def iter_content(self, chunk_size: int = 8192):
        for i in range(0, len(self._content), chunk_size):
            yield self._content[i : i + chunk_size]

    def close(self) -> None:
        pass


class _PowSession:
    def __init__(self, *responses: _HookResponse):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def get(self, url: str, **kwargs) -> _HookResponse:
        self.calls.append({"url": url, **kwargs})
        idx = min(len(self.calls) - 1, len(self._responses) - 1)
        return self._responses[idx]


def test_download_retries_ncbi_interstitial_with_solved_cookie(tmp_path):
    expected_cookie = {"cloudpmc-viewer-pow": f"{POW_FIXTURE_CHALLENGE},{POW_FIXTURE_NONCE}"}
    session = _PowSession(
        _HookResponse(content_type="text/html", text=POW_INTERSTITIAL_HTML),
        _HookResponse(content=_pdf_bytes(), content_type="application/pdf"),
    )
    downloader = FileDownloader(session=session, timeout=5)  # type: ignore[arg-type]
    downloader.retry_config.max_attempts = 1

    output = tmp_path / "paper.pdf"
    success, error = downloader.download_file(NCBI_URL, str(output))

    assert success, error
    assert output.read_bytes()[:4] == b"%PDF"
    assert session.calls[0]["url"] == NCBI_URL
    assert session.calls[1].get("cookies") == expected_cookie


def test_probe_retries_ncbi_interstitial_with_solved_cookie():
    expected_cookie = {"cloudpmc-viewer-pow": f"{POW_FIXTURE_CHALLENGE},{POW_FIXTURE_NONCE}"}
    session = _PowSession(
        _HookResponse(content_type="text/html", text=POW_INTERSTITIAL_HTML),
        _HookResponse(content=_pdf_bytes(), content_type="application/pdf"),
    )
    downloader = FileDownloader(session=session, timeout=5)  # type: ignore[arg-type]

    assert downloader.probe_pdf_url(NCBI_URL) is True
    assert session.calls[1].get("cookies") == expected_cookie


def test_probe_does_not_solve_interstitial_on_foreign_host():
    url = "https://example.org/articles/PMC11372838/pdf/x.pdf"
    session = _PowSession(
        _HookResponse(content_type="text/html", text=POW_INTERSTITIAL_HTML, url=url),
    )
    downloader = FileDownloader(session=session, timeout=5)  # type: ignore[arg-type]

    assert downloader.probe_pdf_url(url) is False
    assert len(session.calls) == 1


def test_download_without_interstitial_ignores_pow_hook(tmp_path):
    session = _PowSession(_HookResponse(content=_pdf_bytes(), content_type="application/pdf"))
    downloader = FileDownloader(session=session, timeout=5)  # type: ignore[arg-type]
    downloader.retry_config.max_attempts = 1

    output = tmp_path / "paper.pdf"
    success, error = downloader.download_file(NCBI_URL, str(output))

    assert success, error
    assert len(session.calls) == 1
