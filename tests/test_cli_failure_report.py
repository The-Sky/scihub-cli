import json
import logging
from pathlib import Path

from scihub_cli.models import DownloadResult
from scihub_cli.scihub_dl_refactored import _log_batch_summary, _write_failure_report


def _build_result(identifier: str, success: bool, **kwargs) -> DownloadResult:
    return DownloadResult(
        identifier=identifier,
        normalized_identifier=kwargs.pop("normalized_identifier", identifier),
        success=success,
        **kwargs,
    )


def test_write_failure_report_skips_when_all_success(tmp_path: Path):
    results = [
        _build_result(
            "10.1/ok",
            True,
            source="arXiv",
            md_success=True,
            file_path=str(tmp_path / "ok.pdf"),
        )
    ]

    report_path = _write_failure_report(results, str(tmp_path))

    assert report_path is None
    assert not (tmp_path / "download-report.json").exists()


def test_write_failure_report_contains_failures(tmp_path: Path):
    results = [
        _build_result(
            "10.1/fail-download",
            False,
            source="Unpaywall",
            error="Access denied (403)",
            source_attempts=[
                {"source": "Unpaywall", "status": "error", "error": "Access denied (403)"}
            ],
            html_snapshots=[
                {
                    "source": "Unpaywall",
                    "status_code": 403,
                    "fetcher": "requests",
                    "file_path": "trace/fail-download-403.html",
                }
            ],
        ),
        _build_result(
            "10.1/fail-md",
            True,
            source="arXiv",
            file_path=str(tmp_path / "fail-md.pdf"),
            md_success=False,
            md_error="conversion failed",
        ),
        _build_result(
            "10.1/success",
            True,
            source="CORE",
            file_path=str(tmp_path / "success.pdf"),
            md_success=True,
        ),
    ]

    report_path = _write_failure_report(results, str(tmp_path))

    assert report_path is not None
    payload = json.loads(Path(report_path).read_text(encoding="utf-8"))
    assert payload["summary"]["total"] == 3
    assert payload["summary"]["download_failures"] == 1
    assert payload["summary"]["md_failures"] == 1
    assert payload["download_failures"][0]["identifier"] == "10.1/fail-download"
    assert payload["download_failures"][0]["source_attempts"]
    assert payload["download_failures"][0]["html_snapshots"]
    assert payload["md_failures"][0]["identifier"] == "10.1/fail-md"


def test_batch_summary_lists_found_and_not_found(tmp_path: Path, caplog):
    results = [
        _build_result(
            "10.1/ok",
            True,
            source="arXiv",
            file_path=str(tmp_path / "ok.pdf"),
        ),
        _build_result("10.1/missing", False, error="No PDF found"),
    ]

    with caplog.at_level(logging.INFO, logger="scihub_cli.scihub_dl_refactored"):
        _log_batch_summary(results)

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "Download summary: 1/2 papers found (1 new, 0 cached, 1 failed)" in text
    assert "[1/2] 10.1/ok — arXiv (0.0s)" in text
    assert "[2/2] 10.1/missing — FAILED: No PDF found" in text
    assert "Not found: 10.1/missing: No PDF found" in text


def test_batch_summary_empty_batch_logs_nothing(caplog):
    with caplog.at_level(logging.INFO, logger="scihub_cli.scihub_dl_refactored"):
        _log_batch_summary([])

    assert not [record for record in caplog.records if "Download summary" in record.getMessage()]
