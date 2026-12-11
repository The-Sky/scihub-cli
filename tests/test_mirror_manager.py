import hashlib
import json
import types

import requests

from scihub_cli.config.mirrors import MirrorConfig
from scihub_cli.core.mirror_manager import (
    MIRROR_HEALTHCHECK_CHALLENGE_EXTRA_ATTEMPTS,
    MirrorManager,
)


class _MirrorResponse:
    def __init__(self, *, status_code=200, text="", content=None):
        self.status_code = status_code
        self.text = text
        self.content = content if content is not None else text.encode()


_CHALLENGE_HTML = (
    "<html><head><title>Sci-Hub: are you are robot?</title></head>"
    "<body><altcha-widget></altcha-widget></body></html>"
)
_ARTICLE_HTML = (
    "<html><head>"
    '<meta name="citation_pdf_url" content="/storage/2024/7422/abc/paper.pdf">'
    '<altcha-widget challengeurl="/captcha/challenge"></altcha-widget>'
    "</head><body></body></html>"
)


def test_mirror_manager_respects_custom_mirrors(monkeypatch):
    mirrors = ["https://custom-mirror.invalid", "https://backup-mirror.invalid"]
    manager = MirrorManager(mirrors=mirrors, timeout=1)

    def fake_test(mirror: str, allow_403: bool = False) -> bool:  # noqa: ARG001
        return mirror == mirrors[1]

    monkeypatch.setattr(manager, "_test_mirror", fake_test)

    assert manager.get_working_mirror(force_refresh=True) == mirrors[1]


def test_mirror_manager_retests_when_all_blacklisted(monkeypatch):
    mirrors = ["https://easy-mirror.invalid", "https://hard-mirror.invalid"]
    manager = MirrorManager(mirrors=mirrors, timeout=1)

    manager.mark_failed(mirrors[0])
    manager.mark_failed(mirrors[1])

    def fake_is_hard(mirror: str) -> bool:
        return mirror == mirrors[1]

    def fake_parallel(candidates: list[str], allow_403: bool = False, max_workers: int = 5):  # noqa: ARG001
        # During fallback, easy mirrors are retried first and should recover.
        if candidates == [mirrors[0]]:
            return mirrors[0]
        return None

    monkeypatch.setattr("scihub_cli.core.mirror_manager.MirrorConfig.is_hard_mirror", fake_is_hard)
    monkeypatch.setattr(manager, "_test_mirrors_parallel", fake_parallel)

    chosen = manager.get_working_mirror(force_refresh=True)
    assert chosen == mirrors[0]


def test_mirror_health_check_does_not_accept_home_page_200(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    calls = []

    def fake_get(url, **kwargs):  # noqa: ARG001
        calls.append(url)
        return _MirrorResponse(text="<html><title>Sci-Hub</title><body>Welcome</body></html>")

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)

    assert manager._test_mirror(mirror) is False
    assert calls == ["https://mirror.example/10.1038/323533a0"]


def test_mirror_health_check_requires_article_pdf_link(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    calls = []
    html = (
        '<html><body><iframe id="pdf" src="/downloads/10.1038/323533a0.pdf"></iframe></body></html>'
    )

    def fake_get(url, **kwargs):  # noqa: ARG001
        calls.append(url)
        return _MirrorResponse(text=html)

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)

    assert manager._test_mirror(mirror) is True
    assert calls == ["https://mirror.example/10.1038/323533a0"]


def test_mirror_health_check_accepts_citation_pdf_url_meta(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    html = (
        "<html><head>"
        '<meta name="citation_pdf_url" content="/storage/2024/7422/abc/paper.pdf">'
        "</head><body></body></html>"
    )

    def fake_get(url, **kwargs):  # noqa: ARG001
        return _MirrorResponse(text=html)

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)

    assert manager._test_mirror(mirror) is True


def test_mirror_health_check_rejects_block_page(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    response = _MirrorResponse(
        text="<html>Scientific Mutual Aid Community. You can request this article.</html>"
    )
    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", lambda *a, **k: response)

    assert manager._test_mirror(mirror) is False


def test_mirror_health_check_retries_altcha_interstitial(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    calls = []
    responses = [_MirrorResponse(text=_CHALLENGE_HTML), _MirrorResponse(text=_ARTICLE_HTML)]

    def fake_get(url, **kwargs):  # noqa: ARG001
        calls.append(url)
        return responses[len(calls) - 1]

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)
    monkeypatch.setattr("scihub_cli.core.mirror_manager.time.sleep", lambda *_: None)

    assert manager._test_mirror(mirror) is True
    assert len(calls) == 2


def test_mirror_health_check_fails_when_interstitial_persists(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    calls = []

    def fake_get(url, **kwargs):  # noqa: ARG001
        calls.append(url)
        return _MirrorResponse(text=_CHALLENGE_HTML)

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)
    monkeypatch.setattr("scihub_cli.core.mirror_manager.time.sleep", lambda *_: None)

    assert manager._test_mirror(mirror) is False
    assert len(calls) == 1 + MIRROR_HEALTHCHECK_CHALLENGE_EXTRA_ATTEMPTS


_INTERSTITIAL_HTML = (
    "<html><head><title>Sci-Hub: are you are robot?</title></head><body>"
    '<altcha-widget challengeurl="/captcha/challenge/7"></altcha-widget>'
    '<script>fetch("/captcha/solution/7", { method: "POST" });</script>'
    "</body></html>"
)


def test_mirror_health_check_solves_interstitial_in_process(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    calls = []

    def fake_get(url, **kwargs):  # noqa: ARG001
        calls.append(url)
        return _MirrorResponse(text=_CHALLENGE_HTML)

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)
    monkeypatch.setattr(
        manager,
        "_solve_healthcheck_interstitial",
        lambda m, article_url, html: _ARTICLE_HTML.encode(),
    )

    assert manager._test_mirror(mirror) is True
    assert calls == [f"{mirror}/{manager.probe_doi}"]


def test_mirror_health_check_defers_when_solve_fails(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    calls = []

    def fake_get(url, **kwargs):  # noqa: ARG001
        calls.append(url)
        return _MirrorResponse(text=_CHALLENGE_HTML)

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)
    monkeypatch.setattr(
        manager, "_solve_healthcheck_interstitial", lambda m, article_url, html: None
    )
    monkeypatch.setattr("scihub_cli.core.mirror_manager.time.sleep", lambda *_: None)

    assert manager._test_mirror(mirror) is False
    assert len(calls) == 1 + MIRROR_HEALTHCHECK_CHALLENGE_EXTRA_ATTEMPTS


def test_solve_healthcheck_interstitial_refetches_after_solve(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    salt = "cafe"
    digest = hashlib.sha256(f"{salt}3".encode()).hexdigest()
    params = {
        "algorithm": "SHA-256",
        "challenge": digest,
        "maxNumber": 10,
        "salt": salt,
        "signature": "c2ln",
    }
    article_html = (
        '<html><head><iframe id="pdf" src="/downloads/323533a0.pdf"></iframe></head></html>'
    )
    session_calls = []

    class _JsonResponse(_MirrorResponse):
        def __init__(self, payload):
            super().__init__(text=json.dumps(payload))
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeSession:
        headers = {}
        trust_env = True

        def get(self, url, **kwargs):  # noqa: ARG002
            session_calls.append(("get", url))
            if "/captcha/challenge/" in url:
                return _JsonResponse(params)
            return _MirrorResponse(text=article_html)

        def post(self, url, **kwargs):  # noqa: ARG002
            session_calls.append(("post", url))
            return _JsonResponse({"success": True})

        def close(self):
            return None

    monkeypatch.setattr(
        "scihub_cli.core.mirror_manager.requests",
        types.SimpleNamespace(Session=_FakeSession, RequestException=requests.RequestException),
    )

    page = manager._solve_healthcheck_interstitial(
        mirror, f"{mirror}/{manager.probe_doi}", _INTERSTITIAL_HTML
    )

    assert page == article_html.encode()
    assert session_calls == [
        ("get", f"{mirror}/captcha/challenge/7"),
        ("post", f"{mirror}/captcha/solution/7"),
        ("get", f"{mirror}/{manager.probe_doi}"),
    ]


def test_mirror_health_check_accepts_widget_on_full_article_page(monkeypatch):
    mirror = "https://mirror.example"
    manager = MirrorManager(mirrors=[mirror], timeout=1)
    calls = []

    def fake_get(url, **kwargs):  # noqa: ARG001
        calls.append(url)
        return _MirrorResponse(text=_ARTICLE_HTML)

    monkeypatch.setattr("scihub_cli.core.mirror_manager.requests.get", fake_get)

    assert manager._test_mirror(mirror) is True
    assert len(calls) == 1


def test_scihub_st_leads_the_easy_mirror_list():
    assert MirrorConfig.get_easy_mirrors()[0] == "https://sci-hub.st"
    assert MirrorConfig.get_all_mirrors()[0] == "https://sci-hub.st"
    assert "https://sci-hub.mk" in MirrorConfig.get_easy_mirrors()


def test_default_mirror_manager_keeps_scihub_st_first():
    manager = MirrorManager(timeout=1)

    assert manager.mirrors[0] == "https://sci-hub.st"
