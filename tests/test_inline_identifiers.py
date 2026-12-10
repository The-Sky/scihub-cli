from __future__ import annotations

import sys
from pathlib import Path

import pytest

from scihub_cli.client import SciHubClient
from scihub_cli.core.doi_processor import DOIProcessor
from scihub_cli.core.identifier_classifier import looks_like_identifier
from scihub_cli.core.source_manager import SourceManager
from scihub_cli.models import DownloadResult
from scihub_cli.scihub_dl_refactored import main

INLINE_BLOB = (
    "10.1211/0022357001774101\n"
    "10.3390/w18070879\n"
    "10.1007/BF02544039\n"
    "10.1016/0039-128x(89)90074-3\n"
)

INLINE_BLOB_IDENTIFIERS = [
    "10.1211/0022357001774101",
    "10.3390/w18070879",
    "10.1007/BF02544039",
    "10.1016/0039-128x(89)90074-3",
]

PROSE_TOKENS = ["The", "the", "Notes", "world", "Notes on estimation", "hello, world", "-o"]

FILENAME_TOKENS = [
    "papers.txt",
    "some-paper.txt",
    "dois.txt",
    "./dois.txt",
    "~/dois.txt",
    "/tmp/dois.txt",
    "some/directory.txt",
]


def _make_client(tmp_path: Path) -> tuple[SciHubClient, list[str]]:
    client = SciHubClient(
        output_dir=str(tmp_path / "out"),
        source_manager=SourceManager(sources=[], enable_year_routing=False),
    )
    seen: list[str] = []

    def _fake_download(identifier: str, progress_callback=None):  # noqa: ARG001
        seen.append(identifier)
        return DownloadResult(
            identifier=identifier,
            normalized_identifier=DOIProcessor.normalize_doi(identifier),
            success=True,
        )

    client.download_paper = _fake_download  # type: ignore[method-assign]
    return client, seen


def _identifier_lines(text: str) -> list[str]:
    return [line for line in (text or "").splitlines() if line.strip()]


def _run_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, argv: list[str]) -> tuple[dict, int]:
    captured: dict = {}

    def fake_download(
        self,
        text,
        parallel=None,
        progress_callback=None,
        result_callback=None,
        task_start_callback=None,
    ):  # noqa: ARG002
        captured["text"] = text
        return []

    monkeypatch.setattr(SciHubClient, "download_from_text", fake_download)
    monkeypatch.setattr(sys, "argv", ["scihub-cli", *argv, "-o", str(tmp_path / "out")])
    return captured, main()


@pytest.mark.parametrize(
    "token",
    [
        "https://publisher.example/doi/10.1000/xyz",
        "http://example.org/paper",
        "doi:10.1000/xyz",
        "10.1000/xyz",
        "10.1211/0022357001774101",
        "10.1016/0039-128x(89)90074-3",
        "10.1007/BF02544039",
        "2001.12345",
        "1706.03762v2",
        "hep-th/9901001",
        "math.OC/0301042",
        "PMC6505544",
        "PMID:1234",
    ],
)
def test_identifier_shapes_are_recognized(token: str):
    assert looks_like_identifier(token) is True


@pytest.mark.parametrize("token", PROSE_TOKENS + FILENAME_TOKENS + ["", "   ", "-", "1.1/abc"])
def test_prose_and_filenames_are_rejected(token: str):
    assert looks_like_identifier(token) is False


def test_bare_doi_blob_yields_every_identifier_not_just_the_first(tmp_path: Path):
    client, seen = _make_client(tmp_path)

    client.download_from_text(INLINE_BLOB, parallel=1)

    assert [value.lower() for value in seen] == [value.lower() for value in INLINE_BLOB_IDENTIFIERS]


def test_identifier_text_splits_on_newlines(tmp_path: Path):
    client, seen = _make_client(tmp_path)

    client.download_from_text("10.1000/aaa\n10.1000/bbb\n10.1000/ccc", parallel=1)

    assert [value.lower() for value in seen] == [
        "10.1000/aaa",
        "10.1000/bbb",
        "10.1000/ccc",
    ]


def test_comments_and_blank_lines_are_filtered_from_text(tmp_path: Path):
    client, seen = _make_client(tmp_path)

    client.download_from_text("# heading\n\n10.1000/aaa\n\n   \n10.1000/bbb\n", parallel=1)

    assert [value.lower() for value in seen] == ["10.1000/aaa", "10.1000/bbb"]


def test_download_from_file_and_download_from_text_agree(tmp_path: Path):
    file_client, file_seen = _make_client(tmp_path)
    text_client, text_seen = _make_client(tmp_path)
    input_file = tmp_path / "identifiers.txt"
    input_file.write_text(INLINE_BLOB, encoding="utf-8")

    file_client.download_from_file(str(input_file), parallel=1)
    text_client.download_from_text(INLINE_BLOB, parallel=1)

    assert [value.lower() for value in file_seen] == [value.lower() for value in text_seen]


def test_download_from_file_still_filters_comments(tmp_path: Path):
    client, seen = _make_client(tmp_path)
    input_file = tmp_path / "identifiers.txt"
    input_file.write_text("# heading\n\n10.1000/aaa\n\n  \n10.1000/bbb\n", encoding="utf-8")

    client.download_from_file(str(input_file), parallel=1)

    assert [value.lower() for value in seen] == ["10.1000/aaa", "10.1000/bbb"]


def test_one_blob_splits_several_identifier_shapes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    captured, exit_code = _run_cli(
        monkeypatch,
        tmp_path,
        [" ", "10.1000/aaa, 10.1000/bbb\n10.1000/ccc "],
    )

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == [
        "10.1000/aaa",
        "10.1000/bbb",
        "10.1000/ccc",
    ]


def test_inline_blob_argument_is_split(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    captured, exit_code = _run_cli(monkeypatch, tmp_path, [INLINE_BLOB])

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == INLINE_BLOB_IDENTIFIERS


def test_identifier_flag_may_be_repeated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    captured, exit_code = _run_cli(
        monkeypatch, tmp_path, ["-i", "10.1000/aaa", "-i", "10.1000/bbb"]
    )

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == ["10.1000/aaa", "10.1000/bbb"]


def test_one_flag_accepts_a_separator_list(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    captured, exit_code = _run_cli(monkeypatch, tmp_path, ["-i", "10.1000/aaa, 10.1000/bbb"])

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == ["10.1000/aaa", "10.1000/bbb"]


def test_flags_interleave_with_positional_identifiers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    captured, exit_code = _run_cli(monkeypatch, tmp_path, ["10.1000/aaa", "-p", "2", "10.1000/bbb"])

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == ["10.1000/aaa", "10.1000/bbb"]


def test_existing_file_wins_over_identifier_flag(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dois.txt").write_text("10.1000/aaa\n10.2000/bbb\n", encoding="utf-8")

    captured, exit_code = _run_cli(monkeypatch, tmp_path, ["-i", "10.3000/ccc", "dois.txt"])

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == ["10.1000/aaa", "10.2000/bbb", "10.3000/ccc"]


def test_file_and_inline_identifiers_are_combined(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dois.txt").write_text("10.1000/aaa\n", encoding="utf-8")

    captured, exit_code = _run_cli(monkeypatch, tmp_path, ["dois.txt", "-i", "10.1000/bbb"])

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == ["10.1000/aaa", "10.1000/bbb"]


def test_file_named_like_an_identifier_is_still_read_as_a_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dois.txt").write_text("10.1000/aaa\n", encoding="utf-8")
    identifier_path = tmp_path / "10.9999" / "other"
    identifier_path.parent.mkdir(parents=True)
    identifier_path.write_text("10.9999/other\n", encoding="utf-8")

    captured, exit_code = _run_cli(monkeypatch, tmp_path, ["10.9999/other"])

    assert exit_code == 0
    assert _identifier_lines(captured["text"]) == ["10.9999/other"]


def test_missing_input_file_is_still_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    missing = tmp_path / "does-not-exist.txt"

    captured, exit_code = _run_cli(monkeypatch, tmp_path, [str(missing)])

    assert exit_code == 1
    assert "text" not in captured


def test_prose_argument_is_not_treated_as_an_identifier(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    captured, exit_code = _run_cli(monkeypatch, tmp_path, ["Notes on estimation"])

    assert exit_code == 1
    assert "text" not in captured


def test_no_input_reports_a_usage_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    captured: dict = {}

    def fake_download(
        self,
        text,
        parallel=None,
        progress_callback=None,
        result_callback=None,
        task_start_callback=None,
    ):  # noqa: ARG002
        captured["text"] = text
        return []

    monkeypatch.setattr(SciHubClient, "download_from_text", fake_download)
    monkeypatch.setattr(sys, "argv", ["scihub-cli"])

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 2
    assert "text" not in captured
