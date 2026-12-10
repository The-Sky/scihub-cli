"""In-place terminal progress rendering for batch downloads."""

import logging
import os
import shutil
import sys
import threading
from collections import deque
from typing import IO

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

_COLOR_RED = "31"
_COLOR_GREEN = "32"
_COLOR_YELLOW = "33"
_COLOR_CYAN = "36"
_COLOR_DIM = "2"


def supports_color(stream: IO[str]) -> bool:
    """Return whether ANSI colors are appropriate for the stream."""
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return bool(stream.isatty())
    except AttributeError:
        return False


def truncate(text: str, width: int) -> str:
    """Clip text to a display width, appending an ellipsis when cut."""
    if width <= 0 or not text:
        return ""
    if len(text) <= width:
        return text
    return text[: max(width - 1, 1)] + "…"


def format_bytes(nbytes) -> str:
    """Human-readable byte size."""
    if nbytes is None:
        return "?"
    if nbytes >= 1_000_000:
        return f"{nbytes / 1_000_000:.1f} MB"
    if nbytes >= 1_000:
        return f"{nbytes / 1000:.0f} kB"
    return f"{int(nbytes)} B"


class BatchDisplay:
    """Live, redraw-in-place status block for a batch download run.

    One line per paper plus a short rolling log area for warnings and
    notable info.  Rendering happens under a lock so parallel downloads
    update safely, and the display degrades gracefully when the stream
    is not a TTY.
    """

    MAX_MESSAGES = 4
    ID_WIDTH = 36

    def __init__(self, stream: IO[str] | None = None, colors: bool | None = None):
        self._stream = stream or sys.stdout
        self._colors = supports_color(self._stream) if colors is None else bool(colors)
        self._lock = threading.RLock()
        self._tasks: dict = {}
        self._order: list = []
        self._messages: deque = deque(maxlen=self.MAX_MESSAGES)
        self._total = 0
        self._done = 0
        self._failed = 0
        self._drawn = 0
        self._spinner_index = 0
        self._active = False

    def start(self, total: int | None = None) -> None:
        """Begin the live display."""
        with self._lock:
            self._active = True
            self._total = total or max(len(self._order), 1)
            self._render_locked()

    def _ensure_started(self) -> None:
        """Render once a task appears even if start() was never called."""
        if not self._active:
            self._active = True
            self._render_locked()

    def register_tasks(self, identifiers: list) -> None:
        """Pre-create searching lines for every task in the batch."""
        with self._lock:
            for identifier in identifiers:
                self._task_locked(identifier)
            self._ensure_started()
            self._render_locked()

    def on_progress(self, identifier: str, bytes_downloaded=None, total_bytes=None) -> None:
        """Record in-flight download progress for one paper."""
        with self._lock:
            self._ensure_started()
            task = self._task_locked(identifier)
            if task["state"] in ("done", "cached", "failed"):
                return
            task["state"] = "downloading"
            task["bytes"] = bytes_downloaded
            task["total"] = total_bytes
            self._tick()
            self._render_locked()

    def on_result(self, result) -> None:
        """Record the final outcome of one download task."""
        with self._lock:
            self._ensure_started()
            task = self._task_locked(result.identifier)
            if task["state"] in ("done", "cached", "failed"):
                return
            if result.cached:
                task["state"] = "cached"
            elif result.success:
                task["state"] = "done"
                task["source"] = result.source or "source"
                task["seconds"] = result.download_time or 0.0
                self._done += 1
            else:
                task["state"] = "failed"
                task["error"] = result.error or "failed"
                self._failed += 1
            self._tick()
            self._render_locked()

    def notice(self, message: str) -> None:
        """Append a rolling message shown below the status block."""
        with self._lock:
            self._messages.append(message)
            self._render_locked()

    def finish(self) -> None:
        """Render the final state and release the block."""
        with self._lock:
            if not self._active:
                return
            self._spinner_index = 0
            self._render_locked()
            self._stream.write("\n")
            self._stream.flush()
            self._active = False
            self._drawn = 0

    def is_active(self) -> bool:
        return self._active

    def _task_locked(self, identifier: str) -> dict:
        task = self._tasks.get(identifier)
        if task is None:
            task = {"state": "searching", "bytes": None, "total": None}
            self._tasks[identifier] = task
            self._order.append(identifier)
        return task

    def _tick(self) -> None:
        self._spinner_index += 1

    def _width(self) -> int:
        try:
            return shutil.get_terminal_size((80, 24)).columns
        except OSError:
            return 80

    def _build_lines(self) -> list:
        width = self._width()
        finished = self._done + self._failed
        total = self._total or len(self._order) or 1
        spinner = SPINNER_FRAMES[self._spinner_index % len(SPINNER_FRAMES)]
        header = f"{spinner} {finished}/{total} complete"
        if self._failed:
            header += f" · {self._failed} failed"
        lines = [header]
        detail_width = max(width - self.ID_WIDTH - 6, 10)
        for identifier in self._order:
            lines.append(self._task_line(identifier, detail_width))
        if self._messages:
            lines.append("─" * max(min(width - 1, 72), 12))
            lines.extend(self._messages)
        return lines

    def _task_line(self, identifier: str, detail_width: int) -> str:
        task = self._tasks[identifier]
        state = task["state"]
        shown_id = truncate(identifier, self.ID_WIDTH)
        if state == "done":
            icon = self._style("✓", _COLOR_GREEN)
            detail = self._style(
                truncate(f"{task['source']} · {task['seconds']:.1f}s", detail_width), _COLOR_DIM
            )
        elif state == "cached":
            icon = self._style("⏭", _COLOR_YELLOW)
            detail = self._style("cached", _COLOR_DIM)
        elif state == "failed":
            icon = self._style("✗", _COLOR_RED)
            detail = self._style(truncate(task.get("error") or "failed", detail_width), _COLOR_RED)
        elif state == "downloading":
            icon = self._style("▸", _COLOR_CYAN)
            done = format_bytes(task.get("bytes"))
            total = task.get("total")
            size = f"{done}/{format_bytes(total)}" if total else done
            detail = self._style(truncate(size, detail_width), _COLOR_DIM)
        else:
            icon = self._style("▸", _COLOR_CYAN)
            detail = self._style("searching…", _COLOR_DIM)
        return f"{icon} {shown_id.ljust(self.ID_WIDTH)}  {detail}"

    def _style(self, text: str, color: str) -> str:
        if not self._colors or not text:
            return text
        return f"\x1b[{color}m{text}\x1b[0m"

    def _render_locked(self) -> None:
        lines = self._build_lines()
        chunks = []
        if self._drawn:
            chunks.append(f"\x1b[{self._drawn}A")
        for line in lines:
            chunks.append(f"\r\x1b[2K{line}\n")
        chunks.append("\r\x1b[2K")
        self._stream.write("".join(chunks))
        self._stream.flush()
        self._drawn = len(lines)


class DisplayHandler(logging.Handler):
    """Forward noteworthy log records into a BatchDisplay's message area."""

    def __init__(self, display: BatchDisplay):
        super().__init__(level=logging.INFO)
        self._display = display

    def emit(self, record: logging.LogRecord) -> None:
        if not self._display.is_active():
            return
        try:
            message = record.getMessage()
        except Exception:
            return
        if message:
            self._display.notice(message)
