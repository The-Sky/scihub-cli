import base64
import hashlib
import json

from scihub_cli.core.altcha_solver import (
    build_challenge_payload,
    extract_challenge_endpoints,
    solve_challenge_number,
    try_solve_scihub_altcha,
)
from scihub_cli.core.downloader import FileDownloader

_PAGE_URL = "https://www.sci-hub.ee/10.1038/323533a0"
_INTERSTITIAL = (
    "<html><head><title>Sci-Hub: are you are robot?</title></head>"
    "<body>"
    '<altcha-widget challengeurl="/captcha/challenge/24070589" auto="on"></altcha-widget>'
    '<script>fetch("/captcha/solution/24070589", { method: "POST", '
    "body: JSON.stringify({ captcha: payload }) });</script>"
    "</body></html>"
)


def _solvable_params(number: int = 3, max_number: int = 10, salt: str = "cafe") -> dict:
    digest = hashlib.sha256(f"{salt}{number}".encode()).hexdigest()
    return {
        "algorithm": "SHA-256",
        "challenge": digest,
        "maxNumber": max_number,
        "salt": salt,
        "signature": "c2ln",
    }


class _JsonResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = {} if payload is None else payload

    def json(self):
        return self._payload


class _SolverSession:
    """Minimal session double for the altcha solver round trip."""

    def __init__(self, *, params=None, accepted=True, challenge_status=200):
        self.params = _solvable_params() if params is None else params
        self.accepted = accepted
        self.challenge_status = challenge_status
        self.challenge_urls = []
        self.solution_urls = []
        self.solution_bodies = []

    def get(self, url, timeout=None):  # noqa: ARG002
        self.challenge_urls.append(url)
        return _JsonResponse(status_code=self.challenge_status, payload=self.params)

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002, ARG002
        self.solution_urls.append(url)
        self.solution_bodies.append(json)
        return _JsonResponse(payload={"success": self.accepted})


class _UntouchedSession:
    def get(self, url, **kwargs):  # noqa: ARG002
        raise AssertionError("session must not be contacted")

    def post(self, url, **kwargs):  # noqa: ARG002
        raise AssertionError("session must not be contacted")


def test_extract_challenge_endpoints_absolute():
    challenge_url, solution_url = extract_challenge_endpoints(_PAGE_URL, _INTERSTITIAL)
    assert challenge_url == "https://www.sci-hub.ee/captcha/challenge/24070589"
    assert solution_url == "https://www.sci-hub.ee/captcha/solution/24070589"


def test_extract_challenge_endpoints_tolerates_spacing_variants():
    html = (
        '<altcha-widget challengeurl = "/captcha/challenge/7"></altcha-widget>'
        "<script>target='/captcha/solution/7';</script>"
    )
    challenge_url, solution_url = extract_challenge_endpoints(_PAGE_URL, html)
    assert challenge_url == "https://www.sci-hub.ee/captcha/challenge/7"
    assert solution_url == "https://www.sci-hub.ee/captcha/solution/7"


def test_extract_challenge_endpoints_incomplete():
    assert extract_challenge_endpoints(_PAGE_URL, "") is None
    # Only the widget attribute, no inline solution target.
    assert (
        extract_challenge_endpoints(
            _PAGE_URL, '<altcha-widget challengeurl="/captcha/challenge/7">'
        )
        is None
    )
    # Only the solution fragment, no challenge attribute.
    assert (
        extract_challenge_endpoints(_PAGE_URL, "<script>fetch('/captcha/solution/7')</script>")
        is None
    )


def test_solve_challenge_number_finds_answer():
    solved = solve_challenge_number(_solvable_params(number=7))
    assert solved is not None
    number, took_ms = solved
    assert number == 7
    assert isinstance(took_ms, int) and took_ms >= 0


def test_solve_challenge_number_covers_upper_bound():
    solved = solve_challenge_number(_solvable_params(number=20, max_number=20))
    assert solved is not None
    assert solved[0] == 20


def test_solve_challenge_number_returns_none_without_solution():
    params = _solvable_params(max_number=50)
    params["challenge"] = "f" * 64
    assert solve_challenge_number(params) is None


def test_solve_challenge_number_rejects_malformed_params():
    assert solve_challenge_number(None) is None
    assert solve_challenge_number("not-a-dict") is None
    assert solve_challenge_number({}) is None
    assert solve_challenge_number({"algorithm": "SHA-256", "challenge": "a" * 64}) is None
    assert solve_challenge_number({"challenge": "a" * 64, "salt": "s", "maxNumber": 0}) is None
    assert solve_challenge_number({"challenge": "a" * 64, "salt": "s", "maxNumber": "abc"}) is None
    assert (
        solve_challenge_number(
            {"algorithm": "MD5", "challenge": "a" * 64, "salt": "s", "maxNumber": 5}
        )
        is None
    )


def test_build_challenge_payload_matches_widget_format():
    params = _solvable_params()
    payload = build_challenge_payload(params, 3, 42)
    decoded = base64.b64decode(payload).decode()
    assert decoded == (
        '{"algorithm":"SHA-256","challenge":'
        f'"{params["challenge"]}",'
        '"number":3,"salt":"cafe","signature":"c2ln","took":42}'
    )


def test_try_solve_scihub_altcha_verifies():
    session = _SolverSession()
    solved = try_solve_scihub_altcha(session, _PAGE_URL, _INTERSTITIAL)
    assert solved is True
    assert session.challenge_urls == ["https://www.sci-hub.ee/captcha/challenge/24070589"]
    assert session.solution_urls == ["https://www.sci-hub.ee/captcha/solution/24070589"]
    captcha = session.solution_bodies[0]["captcha"]
    decoded = json.loads(base64.b64decode(captcha))
    assert decoded["challenge"] == session.params["challenge"]
    assert decoded["number"] == 3


def test_try_solve_scihub_altcha_rejected_solution():
    session = _SolverSession(accepted=False)
    assert try_solve_scihub_altcha(session, _PAGE_URL, _INTERSTITIAL) is False


def test_try_solve_scihub_altcha_without_endpoints():
    assert try_solve_scihub_altcha(_UntouchedSession(), _PAGE_URL, "<html>plain</html>") is False


def test_try_solve_scihub_altcha_tolerates_session_errors():
    class _Exploding:
        def get(self, url, **kwargs):  # noqa: ARG002
            raise RuntimeError("session down")

        def post(self, url, **kwargs):  # noqa: ARG002
            raise AssertionError("must not reach the solution POST")

    assert try_solve_scihub_altcha(_Exploding(), _PAGE_URL, _INTERSTITIAL) is False


def test_try_solve_scihub_altcha_non_200_challenge_fetch():
    session = _SolverSession(challenge_status=404)
    assert try_solve_scihub_altcha(session, _PAGE_URL, _INTERSTITIAL) is False
    assert session.solution_urls == []


def test_try_solve_scihub_altcha_non_dict_params():
    session = _SolverSession(params=[1, 2, 3])
    assert try_solve_scihub_altcha(session, _PAGE_URL, _INTERSTITIAL) is False
    assert session.solution_urls == []


class _PageResponse:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text


class _AltchaStubSession:
    """Page + challenge endpoints on one session, like the downloader stub."""

    def __init__(self, *, interstitial, article_html, accepted=True):
        self.interstitial = interstitial
        self.article_html = article_html
        self.accepted = accepted
        self.page_urls = []
        self.solved = False

    def get(self, url, timeout=None):  # noqa: ARG002
        if "/captcha/challenge/" in url:
            return _JsonResponse(payload=_solvable_params())
        self.page_urls.append(url)
        if self.solved:
            return _PageResponse(text=self.article_html)
        return _PageResponse(text=self.interstitial)

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002, ARG002
        if "/captcha/solution/" not in url:
            raise AssertionError(f"unexpected POST target {url}")
        self.solved = self.accepted
        return _JsonResponse(payload={"success": self.accepted})


def test_get_page_content_solves_altcha_interstitial():
    article_html = '<html><body><iframe id="pdf" src="/downloads/x.pdf"></iframe></body></html>'
    session = _AltchaStubSession(interstitial=_INTERSTITIAL, article_html=article_html)
    downloader = FileDownloader(session=session, timeout=5)

    html, status = downloader.get_page_content(_PAGE_URL)

    assert status == 200
    assert html == article_html
    assert session.page_urls == [_PAGE_URL, _PAGE_URL]


def test_get_page_content_keeps_interstitial_when_solve_fails():
    session = _AltchaStubSession(
        interstitial=_INTERSTITIAL,
        article_html="<html>should not be fetched</html>",
        accepted=False,
    )
    downloader = FileDownloader(session=session, timeout=5)

    html, status = downloader.get_page_content(_PAGE_URL)

    assert status == 200
    assert html == _INTERSTITIAL
    assert session.page_urls == [_PAGE_URL]


def test_get_page_content_settles_after_solve_before_refetch(monkeypatch):
    article_html = '<html><body><iframe id="pdf" src="/downloads/x.pdf"></iframe></body></html>'
    session = _AltchaStubSession(interstitial=_INTERSTITIAL, article_html=article_html)
    downloader = FileDownloader(session=session, timeout=5)
    sleeps = []
    monkeypatch.setattr("scihub_cli.core.downloader.time.sleep", sleeps.append)

    html, status = downloader.get_page_content(_PAGE_URL)

    assert status == 200
    assert html == article_html
    assert session.page_urls == [_PAGE_URL, _PAGE_URL]
    assert sleeps == [downloader._ALTCHA_SETTLE_DELAY_SECONDS]
