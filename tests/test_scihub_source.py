import time
import types

import pytest

from scihub_cli.core.challenge_detection import is_scihub_altcha_challenge_html
from scihub_cli.core.doi_processor import DOIProcessor
from scihub_cli.core.parser import ContentParser
from scihub_cli.sources.scihub_source import SciHubSource


class _StubMirrorManager:
    def __init__(self, mirrors):
        self.mirrors = mirrors
        self.failed = []

    def get_working_mirror(self):
        return self.mirrors[0]

    def mark_failed(self, mirror):
        self.failed.append(mirror)

    def invalidate_cache(self):
        return None


class _StubDownloader:
    def __init__(self, url_to_response, *, fast_fail=False):
        self.url_to_response = url_to_response
        self.fast_fail = fast_fail
        self.calls = []
        self.call_kwargs = []

    def get_page_content(self, url, **kwargs):
        self.calls.append(url)
        self.call_kwargs.append(kwargs)
        return self.url_to_response.get(url, (None, None))


def test_scihub_source_switches_mirrors_on_failure():
    mirrors = ["https://m1.test", "https://m2.test"]
    doi = "10.1234/abcd"
    formatted = DOIProcessor.format_doi_for_url(doi)

    html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1234/abcd.pdf"></iframe>
    </body></html>
    """
    responses = {
        f"{mirrors[0]}/{formatted}": ("Forbidden", 403),
        f"{mirrors[0]}/{doi}": ("Forbidden", 403),
        f"{mirrors[1]}/{formatted}": (html, 200),
    }

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses)

    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    url = source.get_pdf_url(doi)
    assert url == "https://m2.test/downloads/10.1234/abcd.pdf?download=true"
    assert mirror_manager.failed == [mirrors[0]]


def test_scihub_source_fast_fail_limits_mirror_attempts_and_skips_fallback():
    mirrors = ["https://m1.test", "https://m2.test", "https://m3.test"]
    doi = "10.1234/abcd"
    formatted = DOIProcessor.format_doi_for_url(doi)

    no_pdf_html = "<html><body>no pdf here</body></html>"
    success_html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1234/abcd.pdf"></iframe>
    </body></html>
    """
    responses = {
        f"{mirrors[0]}/{formatted}": (no_pdf_html, 200),
        f"{mirrors[0]}/{doi}": (no_pdf_html, 200),
        f"{mirrors[1]}/{formatted}": (no_pdf_html, 200),
        f"{mirrors[1]}/{doi}": (no_pdf_html, 200),
        f"{mirrors[2]}/{formatted}": (success_html, 200),
    }

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses, fast_fail=True)

    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    url = source.get_pdf_url(doi)
    assert url is None
    assert downloader.calls == [
        f"{mirrors[0]}/{formatted}",
        f"{mirrors[1]}/{formatted}",
    ]


def test_scihub_source_fast_fail_skips_status_fallback_to_raw_doi(monkeypatch):
    monkeypatch.setenv("SCIHUB_DOI_URL_STYLE", "at")
    # The "@" URL style is what exercises the raw-DOI status fallback below.
    mirrors = ["https://m1.test"]
    doi = "10.1234/abcd"
    formatted = DOIProcessor.format_doi_for_url(doi)

    success_html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1234/abcd.pdf"></iframe>
    </body></html>
    """
    responses = {
        f"{mirrors[0]}/{formatted}": ("Forbidden", 403),
        f"{mirrors[0]}/{doi}": (success_html, 200),
    }

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses, fast_fail=True)
    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    url = source.get_pdf_url(doi)
    assert url is None
    assert downloader.calls == [f"{mirrors[0]}/{formatted}"]


def test_scihub_source_fast_fail_uses_page_timeout_override():
    mirrors = ["https://m1.test"]
    doi = "10.1234/abcd"
    formatted = DOIProcessor.format_doi_for_url(doi)
    responses = {f"{mirrors[0]}/{formatted}": ("<html>no pdf</html>", 200)}

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses, fast_fail=True)
    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    _ = source.get_pdf_url(doi)
    assert downloader.calls == [f"{mirrors[0]}/{formatted}"]
    assert downloader.call_kwargs
    timeout = downloader.call_kwargs[0].get("timeout_seconds")
    assert isinstance(timeout, float)
    assert 1.0 <= timeout <= source._FAST_FAIL_PAGE_TIMEOUT_SECONDS


def test_scihub_source_fast_fail_rescue_doi_allows_status_fallback_and_bypass(monkeypatch):
    monkeypatch.setenv("SCIHUB_DOI_URL_STYLE", "at")
    # The "@" URL style is what exercises the raw-DOI status fallback below.
    mirrors = ["https://m1.test"]
    doi = "10.1016/j.applthermaleng.2021.116919"
    formatted = DOIProcessor.format_doi_for_url(doi)
    success_html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1016/j.applthermaleng.2021.116919.pdf"></iframe>
    </body></html>
    """
    responses = {
        f"{mirrors[0]}/{formatted}": ("Forbidden", 403),
        f"{mirrors[0]}/{doi}": (success_html, 200),
    }

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses, fast_fail=True)
    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    url = source.get_pdf_url(doi)
    assert url == "https://m1.test/downloads/10.1016/j.applthermaleng.2021.116919.pdf?download=true"
    assert downloader.calls == [f"{mirrors[0]}/{formatted}", f"{mirrors[0]}/{doi}"]
    assert downloader.call_kwargs[0].get("force_challenge_bypass") is True
    assert downloader.call_kwargs[1].get("force_challenge_bypass") is True
    timeout = downloader.call_kwargs[0].get("timeout_seconds")
    assert isinstance(timeout, float)
    assert 1.0 <= timeout <= source._FAST_FAIL_RESCUE_PAGE_TIMEOUT_SECONDS


def test_scihub_source_fast_fail_rescue_doi_can_use_third_mirror():
    mirrors = ["https://m1.test", "https://m2.test", "https://m3.test"]
    doi = "10.1080/09593969.2015.1017773"
    formatted = DOIProcessor.format_doi_for_url(doi)
    success_html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1080/09593969.2015.1017773.pdf"></iframe>
    </body></html>
    """
    responses = {
        f"{mirrors[0]}/{formatted}": ("<html>no pdf</html>", 200),
        f"{mirrors[1]}/{formatted}": ("<html>still no pdf</html>", 200),
        f"{mirrors[2]}/{formatted}": (success_html, 200),
    }

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses, fast_fail=True)
    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    url = source.get_pdf_url(doi)
    assert url == "https://m3.test/downloads/10.1080/09593969.2015.1017773.pdf?download=true"
    assert downloader.calls == [
        f"{mirrors[0]}/{formatted}",
        f"{mirrors[1]}/{formatted}",
        f"{mirrors[2]}/{formatted}",
    ]


def test_scihub_source_fast_fail_rescue_doi_can_fallback_after_no_result_200(monkeypatch):
    monkeypatch.setenv("SCIHUB_DOI_URL_STYLE", "at")
    # The "@" URL style is what exercises the raw-DOI status fallback below.
    mirrors = ["https://m1.test"]
    doi = "10.1080/09593969.2015.1017773"
    formatted = DOIProcessor.format_doi_for_url(doi)
    success_html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1080/09593969.2015.1017773.pdf"></iframe>
    </body></html>
    """
    responses = {
        f"{mirrors[0]}/{formatted}": ("<html>no pdf here</html>", 200),
        f"{mirrors[0]}/{doi}": (success_html, 200),
    }

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses, fast_fail=True)
    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    url = source.get_pdf_url(doi)
    assert url == "https://m1.test/downloads/10.1080/09593969.2015.1017773.pdf?download=true"
    assert downloader.calls == [f"{mirrors[0]}/{formatted}", f"{mirrors[0]}/{doi}"]


def test_scihub_source_fast_fail_rescue_reorders_tail_mirrors_by_hint(monkeypatch):
    monkeypatch.setenv("SCIHUB_DOI_URL_STYLE", "at")
    mirrors = [
        "https://sci-hub.ren",
        "https://sci-hub.vg",
        "https://sci-hub.mk",
        "https://sci-hub.ee",
    ]
    doi = "10.1080/09593969.2015.1017773"
    formatted = DOIProcessor.format_doi_for_url(doi)
    success_html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1080/09593969.2015.1017773.pdf"></iframe>
    </body></html>
    """
    no_pdf = "<html>no pdf</html>"
    responses = {
        f"{mirror}/{name}": (no_pdf, 200) for mirror in mirrors for name in (formatted, doi)
    }
    responses[f"{mirrors[3]}/{formatted}"] = (success_html, 200)

    mirror_manager = _StubMirrorManager(mirrors)
    downloader = _StubDownloader(responses, fast_fail=True)
    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    url = source.get_pdf_url(doi)
    assert url == "https://sci-hub.ee/downloads/10.1080/09593969.2015.1017773.pdf?download=true"
    # Preferred mirror stays first; the tail follows rescue hint order (mk, vg, ee).
    assert downloader.calls == [
        f"{mirrors[0]}/{formatted}",
        f"{mirrors[0]}/{doi}",
        f"{mirrors[2]}/{formatted}",
        f"{mirrors[2]}/{doi}",
        f"{mirrors[1]}/{formatted}",
        f"{mirrors[1]}/{doi}",
        f"{mirrors[3]}/{formatted}",
    ]


def _challenge_html():
    return (
        "<html><head><title>Sci-Hub: are you are robot?</title></head>"
        "<body><altcha-widget></altcha-widget></body></html>"
    )


def test_scihub_altcha_detection_tokens():
    assert is_scihub_altcha_challenge_html("<title>Sci-Hub: are you are robot?</title>")
    assert not is_scihub_altcha_challenge_html(
        '<altcha-widget challengeurl="/captcha/challenge"></altcha-widget>'
        '<meta name="citation_pdf_url" content="/storage/paper.pdf">'
    )
    assert not is_scihub_altcha_challenge_html("<iframe id='pdf' src='/downloads/x.pdf'></iframe>")


def test_scihub_source_retries_altcha_challenge_interstitial():
    mirrors = ["https://m1.test"]
    doi = "10.1234/abcd"
    formatted = DOIProcessor.format_doi_for_url(doi)
    success_html = """
    <html><body>
      <iframe id="pdf" src="/downloads/10.1234/abcd.pdf"></iframe>
    </body></html>
    """
    responses = iter([(_challenge_html(), 200), (_challenge_html(), 200), (success_html, 200)])

    class _SequenceDownloader(_StubDownloader):
        def get_page_content(self, url, **kwargs):  # noqa: ARG002
            self.calls.append(url)
            self.call_kwargs.append(kwargs)
            return next(responses)

    downloader = _SequenceDownloader({})
    source = SciHubSource(
        mirror_manager=_StubMirrorManager(mirrors),
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    assert source.get_pdf_url(doi) == "https://m1.test/downloads/10.1234/abcd.pdf?download=true"
    assert len(downloader.calls) == 3
    assert all(call == f"{mirrors[0]}/{formatted}" for call in downloader.calls)


def test_scihub_source_fast_fail_limits_challenge_retries(monkeypatch):
    mirrors = ["https://m1.test"]
    doi = "10.1234/abcd"
    formatted = DOIProcessor.format_doi_for_url(doi)
    challenge = _challenge_html()
    total_calls = SciHubSource._FAST_FAIL_CHALLENGE_EXTRA_ATTEMPTS + 1
    responses = iter([(challenge, 200)] * total_calls)

    class _SequenceDownloader(_StubDownloader):
        def get_page_content(self, url, **kwargs):  # noqa: ARG002
            self.calls.append(url)
            self.call_kwargs.append(kwargs)
            return next(responses)

    downloader = _SequenceDownloader({}, fast_fail=True)
    source = SciHubSource(
        mirror_manager=_StubMirrorManager(mirrors),
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )
    monkeypatch.setattr(
        "scihub_cli.sources.scihub_source.fetch_page_via_flaresolverr", lambda url: (None, {})
    )

    assert source.get_pdf_url(doi) is None
    assert downloader.calls == [f"{mirrors[0]}/{formatted}"] * total_calls


def _resolved_page_html():
    return '<html><body><iframe id="pdf" src="/downloads/10.1234/abcd.pdf"></iframe></body></html>'


def _sequence_source(downloader_responses, mirrors):
    responses = iter(downloader_responses)

    class _SequenceDownloader(_StubDownloader):
        def get_page_content(self, url, **kwargs):  # noqa: ARG002
            self.calls.append(url)
            self.call_kwargs.append(kwargs)
            return next(responses)

    downloader = _SequenceDownloader({}, fast_fail=True)
    downloader.session = types.SimpleNamespace(cookies=_RecordingCookieJar())
    source = SciHubSource(
        mirror_manager=_StubMirrorManager(mirrors),
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )
    return source, downloader


class _RecordingCookieJar:
    def __init__(self):
        self.updates = []

    def update(self, mapping):
        self.updates.append(dict(mapping))


def test_scihub_source_flaresolverr_backstop_resolves_challenge(monkeypatch):
    mirrors = ["https://m1.test"]
    doi = "10.1234/abcd"
    challenge = _challenge_html()
    source, downloader = _sequence_source([(challenge, 200)] * 3, mirrors)
    calls = []

    def _fake_fetch(url):
        calls.append(url)
        return _resolved_page_html(), {"session": "verified", "refresh": "abc"}

    monkeypatch.setattr("scihub_cli.sources.scihub_source.fetch_page_via_flaresolverr", _fake_fetch)

    assert source.get_pdf_url(doi) == "https://m1.test/downloads/10.1234/abcd.pdf?download=true"
    assert calls == ["https://m1.test/10.1234/abcd"]
    jar = downloader.session.cookies
    assert jar.updates == [{"session": "verified", "refresh": "abc"}]


def test_scihub_source_flaresolverr_backstop_prefer_set_cookies(monkeypatch):
    mirrors = ["https://m1.test"]
    doi = "10.1234/abcd"
    challenge = _challenge_html()
    source, downloader = _sequence_source([(challenge, 200)] * 3, mirrors)
    adopted = []

    def _set_cookies(cookies):
        adopted.append(dict(cookies))

    downloader.session = types.SimpleNamespace(set_cookies=_set_cookies)
    monkeypatch.setattr(
        "scihub_cli.sources.scihub_source.fetch_page_via_flaresolverr",
        lambda url: (_resolved_page_html(), {"PHPSESSID": "x"}),
    )

    assert source.get_pdf_url(doi) is not None
    assert adopted == [{"PHPSESSID": "x"}]


def test_scihub_source_flaresolverr_backstop_gives_up(monkeypatch):
    mirrors = ["https://m1.test"]
    doi = "10.1234/abcd"
    challenge = _challenge_html()
    source, downloader = _sequence_source([(challenge, 200)] * 3, mirrors)
    monkeypatch.setattr(
        "scihub_cli.sources.scihub_source.fetch_page_via_flaresolverr",
        lambda url: (challenge, {}),
    )

    assert source.get_pdf_url(doi) is None
    assert downloader.session.cookies.updates == []


@pytest.mark.parametrize("fast_fail", [False, True])
@pytest.mark.parametrize("response", [(None, 504), ("<html>no pdf here</html>", 200)])
def test_slash_doi_failure_requests_each_mirror_once(monkeypatch, fast_fail, response):
    monkeypatch.delenv("SCIHUB_DOI_URL_STYLE", raising=False)
    mirrors = ["https://m1.test", "https://m2.test"]
    doi = "10.1016/j.applthermaleng.2021.116919"
    success_html = '<iframe id="pdf" src="/downloads/paper.pdf"></iframe>'
    downloader = _StubDownloader(
        {f"{mirrors[0]}/{doi}": response, f"{mirrors[1]}/{doi}": (success_html, 200)},
        fast_fail=fast_fail,
    )
    source = SciHubSource(_StubMirrorManager(mirrors), ContentParser(), DOIProcessor(), downloader)

    assert source.get_pdf_url(doi) == "https://m2.test/downloads/paper.pdf?download=true"
    assert downloader.calls == [f"{mirror}/{doi}" for mirror in mirrors]


@pytest.mark.parametrize(
    ("doi", "skipped"),
    [
        ("10.1234/abcd", False),
        # ISBN-prefixed book and chapter DOIs resolve in practice and must be tried.
        ("10.1007/978-3-662-00814-0", False),
        ("10.1007/978-3-662-00814-0_6", False),
        ("10.1016/b978-0-323-85527-3.00005-4", False),
        # Suspect shapes stay skipped.
        ("10.1234", True),
        ("10.1234/ab", True),
        ("10.1234/paper.pdf", True),
        # A trailing underscore is a truncation signal, not a chapter suffix.
        ("10.1234/truncating_", True),
    ],
)
def test_low_confidence_fast_fail_skip_patterns(doi, skipped):
    assert SciHubSource._should_skip_fast_fail_for_low_confidence_doi(doi) is skipped


def test_scihub_source_fast_fail_tries_book_chapter_doi(monkeypatch):
    monkeypatch.delenv("SCIHUB_DOI_URL_STYLE", raising=False)
    mirrors = ["https://m1.test", "https://m2.test"]
    doi = "10.1007/978-3-662-00814-0_6"
    success_html = '<iframe id="pdf" src="/downloads/chapter.pdf"></iframe>'
    downloader = _StubDownloader(
        {f"{mirrors[0]}/{doi}": (success_html, 200)},
        fast_fail=True,
    )
    source = SciHubSource(_StubMirrorManager(mirrors), ContentParser(), DOIProcessor(), downloader)

    assert source.get_pdf_url(doi) == "https://m1.test/downloads/chapter.pdf?download=true"
    assert downloader.calls == [f"{mirrors[0]}/{doi}"]


def test_scihub_source_stuck_challenge_marks_mirror_and_rotates(monkeypatch):
    monkeypatch.delenv("SCIHUB_DOI_URL_STYLE", raising=False)
    mirrors = ["https://m1.test", "https://m2.test"]
    doi = "10.1234/abcd"
    responses = {
        f"{mirrors[0]}/{doi}": (_challenge_html(), 200),
        f"{mirrors[1]}/{doi}": (_resolved_page_html(), 200),
    }
    monkeypatch.setattr(
        "scihub_cli.sources.scihub_source.fetch_page_via_flaresolverr", lambda url: (None, {})
    )
    downloader = _StubDownloader(responses)
    mirror_manager = _StubMirrorManager(mirrors)
    source = SciHubSource(
        mirror_manager=mirror_manager,
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    assert source.get_pdf_url(doi) == "https://m2.test/downloads/10.1234/abcd.pdf?download=true"
    assert mirror_manager.failed == [mirrors[0]]
    assert downloader.calls == [f"{mirrors[0]}/{doi}"] * 3 + [f"{mirrors[1]}/{doi}"]


@pytest.mark.parametrize(("budget", "upper"), [(2.5, 2.5), (0.3, 1.0)])
def test_scihub_source_challenge_retry_timeout_capped_by_deadline(monkeypatch, budget, upper):
    monkeypatch.delenv("SCIHUB_DOI_URL_STYLE", raising=False)
    mirror = "https://m1.test"
    url = f"{mirror}/10.1234/abcd"
    downloader = _StubDownloader({url: (_challenge_html(), 200)})
    sleeps = []
    monkeypatch.setattr("scihub_cli.sources.scihub_source.time.sleep", sleeps.append)
    monkeypatch.setattr(
        "scihub_cli.sources.scihub_source.fetch_page_via_flaresolverr", lambda url: (None, {})
    )
    source = SciHubSource(
        mirror_manager=_StubMirrorManager([mirror]),
        parser=ContentParser(),
        doi_processor=DOIProcessor(),
        downloader=downloader,
    )

    result = source._retry_after_challenge_interstitial(
        url,
        mirror,
        url,
        fast_fail=True,
        page_timeout=5.0,
        deadline_ts=time.monotonic() + budget,
    )

    assert result is None
    assert sleeps == [source._CHALLENGE_RETRY_DELAY_SECONDS] * 2
    timeouts = [kwargs["timeout_seconds"] for kwargs in downloader.call_kwargs]
    assert len(timeouts) == 2
    assert all(1.0 <= timeout <= upper for timeout in timeouts)
