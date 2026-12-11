import requests

import scihub_cli.core.flaresolverr as flaresolverr_module
from scihub_cli.core.flaresolverr import (
    DEFAULT_FLARESOLVERR_URL,
    FLARESOLVERR_URL_ENV,
    fetch_page_via_flaresolverr,
    flaresolverr_url,
)

_URL = "https://www.sci-hub.ee/10.1038/323533a0"


def _capture_post(monkeypatch, *, payload=None, exc=None):
    calls = []

    def _post(url, **kwargs):
        calls.append((url, kwargs))
        if exc is not None:
            raise exc
        return _Response(payload)

    monkeypatch.setattr(flaresolverr_module.requests, "post", _post)
    return calls


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def test_flaresolverr_url_resolution(monkeypatch):
    monkeypatch.delenv(FLARESOLVERR_URL_ENV, raising=False)
    assert flaresolverr_url() == DEFAULT_FLARESOLVERR_URL
    monkeypatch.setenv(FLARESOLVERR_URL_ENV, " http://fsr.test:8191/v1 ")
    assert flaresolverr_url() == "http://fsr.test:8191/v1"
    monkeypatch.setenv(FLARESOLVERR_URL_ENV, "")
    assert flaresolverr_url() == ""


def test_fetch_page_disabled(monkeypatch):
    monkeypatch.setenv(FLARESOLVERR_URL_ENV, "")

    def _fail(*args, **kwargs):
        raise AssertionError("disabled endpoint must not be contacted")

    monkeypatch.setattr(flaresolverr_module.requests, "post", _fail)
    assert fetch_page_via_flaresolverr(_URL) == (None, {})


def test_fetch_page_success(monkeypatch):
    payload = {
        "status": "ok",
        "message": "",
        "solution": {
            "response": "<html><body>article</body></html>",
            "cookies": [
                {"name": "PHPSESSID", "value": "abc"},
                {"name": "refresh", "value": "def"},
            ],
        },
    }
    calls = _capture_post(monkeypatch, payload=payload)

    html, cookies = fetch_page_via_flaresolverr(_URL)

    assert html == "<html><body>article</body></html>"
    assert cookies == {"PHPSESSID": "abc", "refresh": "def"}
    url, kwargs = calls[0]
    assert url == DEFAULT_FLARESOLVERR_URL
    assert kwargs["json"] == {
        "cmd": "request.get",
        "url": _URL,
        "maxTimeout": flaresolverr_module.DEFAULT_MAX_TIMEOUT_MS,
    }


def test_fetch_page_skips_malformed_cookies(monkeypatch):
    payload = {
        "status": "ok",
        "solution": {
            "response": "<html>article</html>",
            "cookies": [
                {"name": "PHPSESSID", "value": "abc"},
                {"name": "", "value": "skip-me"},
                {"name": "no-value", "value": 42},
                {"name": "non-dict"},
                "junk",
            ],
        },
    }
    _capture_post(monkeypatch, payload=payload)

    html, cookies = fetch_page_via_flaresolverr(_URL)
    assert html == "<html>article</html>"
    assert cookies == {"PHPSESSID": "abc"}


def test_fetch_page_reports_not_ok(monkeypatch):
    payload = {
        "status": "error",
        "message": "Browser did not start",
        "solution": None,
    }
    _capture_post(monkeypatch, payload=payload)
    assert fetch_page_via_flaresolverr(_URL) == (None, {})


def test_fetch_page_without_body(monkeypatch):
    payload = {"status": "ok", "solution": {"response": "", "cookies": []}}
    _capture_post(monkeypatch, payload=payload)
    assert fetch_page_via_flaresolverr(_URL) == (None, {})


def test_fetch_page_tolerates_request_errors(monkeypatch):
    _capture_post(monkeypatch, exc=requests.ConnectionError("refused"))
    assert fetch_page_via_flaresolverr(_URL) == (None, {})
