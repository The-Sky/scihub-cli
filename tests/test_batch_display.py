import io

from scihub_cli.models import DownloadResult
from scihub_cli.utils.display import BatchDisplay, truncate


def _result(identifier: str, **kwargs) -> DownloadResult:
    return DownloadResult(identifier=identifier, normalized_identifier=identifier, **kwargs)


def _make_display() -> tuple[BatchDisplay, io.StringIO]:
    stream = io.StringIO()
    return BatchDisplay(stream=stream, colors=False), stream


def test_done_line_reports_source_and_time():
    display, stream = _make_display()
    display.register_tasks(["10.1/a"])
    display.on_result(_result("10.1/a", success=True, source="arXiv", download_time=2.5))
    text = stream.getvalue()
    assert "10.1/a" in text
    assert "arXiv" in text
    assert "2.5s" in text
    assert "1/1 complete" in text


def test_cached_and_failed_states_render():
    display, stream = _make_display()
    display.register_tasks(["10.2/cached", "10.2/missing"])
    display.on_result(_result("10.2/cached", success=True, cached=True))
    display.on_result(_result("10.2/missing", success=False, error="No PDF found"))
    text = stream.getvalue()
    assert "cached" in text
    assert "No PDF found" in text
    assert "1/2 complete" in text
    assert "1 failed" in text


def test_searching_line_before_completion():
    display, stream = _make_display()
    display.register_tasks(["10.3/pending"])
    assert "searching" in stream.getvalue()


def test_failed_tasks_render_error_text():
    display, stream = _make_display()
    display.on_result(_result("10.4/x", success=False, error="Access denied"))
    assert "Access denied" in stream.getvalue()


def test_progress_reports_byte_counts():
    display, stream = _make_display()
    display.on_progress("10.5/p", bytes_downloaded=50_000, total_bytes=100_000)
    text = stream.getvalue()
    assert "50 kB" in text
    assert "100 kB" in text


def test_identifier_truncation():
    assert truncate("10.9999/" + "x" * 60, 20).endswith("…")
    assert truncate("short", 20) == "short"


def test_message_area_caps_at_four_messages():
    display, stream = _make_display()
    display.register_tasks(["10.6/a"])
    for index in range(6):
        display.notice(f"message-{index}")
    display.finish()
    assert list(display._messages) == [
        "message-2",
        "message-3",
        "message-4",
        "message-5",
    ]


def test_finish_writes_trailing_newline_and_is_idempotent():
    display, stream = _make_display()
    display.register_tasks(["10.7/a"])
    display.finish()
    assert stream.getvalue().endswith("\n")
    display.finish()
    assert stream.getvalue().endswith("\n")


def test_display_degrades_without_color_when_not_tty():
    stream = io.StringIO()
    display = BatchDisplay(stream=stream)
    display.register_tasks(["10.8/a"])
    display.on_result(_result("10.8/a", success=True, source="OpenAlex"))
    assert "\x1b[3" not in stream.getvalue()
