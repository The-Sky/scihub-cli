"""
Logging configuration for Sci-Hub CLI.
"""

import logging
import sys


def setup_logging(
    verbose: bool = False,
    quiet: bool = False,
    log_file: str | None = None,
    console: bool = True,
) -> logging.Logger:
    """Set up logging configuration.

    ``console=False`` keeps output file-only (used when the live batch
    display renders progress itself), returning a logger that forwards
    records to handlers installed by the caller.
    """
    # Import here to avoid circular imports
    from ..config.settings import settings

    # Attempt to reconfigure console for UTF-8 output on Windows
    if sys.platform == "win32":
        try:
            if sys.stdout.isatty() and sys.stdout.encoding.lower() != "utf-8":
                sys.stdout.reconfigure(encoding="utf-8")
            if sys.stderr.isatty() and sys.stderr.encoding.lower() != "utf-8":
                sys.stderr.reconfigure(encoding="utf-8")
        except Exception as e:
            print(f"Warning: Could not reconfigure console to UTF-8: {e}", file=sys.stderr)

    # Set logging level
    if quiet:
        level = logging.WARNING
    elif verbose:
        level = logging.DEBUG
    else:
        level = logging.INFO

    # Use provided log file or default
    log_file_path = log_file or settings.log_file

    # Configure logging
    handlers: list[logging.Handler] = [logging.FileHandler(log_file_path, encoding="utf-8")]
    if console:
        handlers.append(logging.StreamHandler(sys.stdout))

    logging.basicConfig(level=level, format=settings.LOG_FORMAT, handlers=handlers)

    return logging.getLogger(__name__)


def get_logger(name: str = __name__) -> logging.Logger:
    """Get a logger instance."""
    return logging.getLogger(name)
