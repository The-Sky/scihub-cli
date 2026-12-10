#!/usr/bin/env python3
"""
Sci-Hub Batch Downloader - Refactored Version

A command-line tool to batch download academic papers from Sci-Hub.
This is the backward-compatible interface that uses the new modular architecture.
"""

import argparse
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .client import SciHubClient
from .config.settings import settings
from .config.user_config import user_config
from .core.identifier_classifier import looks_like_identifier
from .models import DownloadResult
from .utils.display import BatchDisplay, DisplayHandler
from .utils.logging import get_logger, setup_logging


def _result_to_dict(result: DownloadResult) -> dict:
    return {
        "identifier": result.identifier,
        "normalized_identifier": result.normalized_identifier,
        "success": result.success,
        "cached": result.cached,
        "source": result.source,
        "download_url": result.download_url,
        "file_path": result.file_path,
        "file_size": result.file_size,
        "download_time": result.download_time,
        "title": result.title,
        "year": result.year,
        "error": result.error,
        "md_path": result.md_path,
        "md_success": result.md_success,
        "md_error": result.md_error,
        "source_attempts": result.source_attempts,
        "html_snapshots": result.html_snapshots,
    }


def _write_failure_report(results: list[DownloadResult], output_dir: str) -> str | None:
    failures = [result for result in results if not result.success]
    md_failures = [result for result in results if result.success and result.md_success is False]
    if not failures and not md_failures:
        return None

    successful_downloads = [result for result in results if result.success]
    md_attempted = [result for result in successful_downloads if result.md_success is not None]
    md_successes = [result for result in successful_downloads if result.md_success is True]

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total": len(results),
            "download_success": len(successful_downloads),
            "download_failures": len(failures),
            "md_attempted": len(md_attempted),
            "md_success": len(md_successes),
            "md_failures": len(md_failures),
        },
        "download_failures": [_result_to_dict(result) for result in failures],
        "md_failures": [_result_to_dict(result) for result in md_failures],
        "results": [_result_to_dict(result) for result in results],
    }

    report_path = Path(output_dir) / "download-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(report_path)


def _log_batch_summary(results: list[DownloadResult], verbose: bool = False) -> None:
    """Print one result line per paper plus a compact batch summary.

    Downloaded and cached papers get an INFO line each; failures get a
    WARNING.  The final summary counts new vs cached downloads and lists
    misses; the found-detail list is only printed in verbose mode.
    """
    if not results:
        return
    logger = get_logger(__name__)
    total = len(results)
    downloaded = [result for result in results if result.success and not result.cached]
    cached = [result for result in results if result.success and result.cached]
    not_found = [result for result in results if not result.success]

    for index, result in enumerate(results, start=1):
        label = f"[{index}/{total}] {result.identifier}"
        if result.cached:
            filename = Path(result.file_path).name if result.file_path else "unknown file"
            logger.info(f"{label} — cached ({filename})")
        elif result.success:
            logger.info(
                f"{label} — {result.source or 'source'} ({(result.download_time or 0.0):.1f}s)"
            )
        else:
            logger.warning(f"{label} — FAILED: {result.error or 'Unknown error'}")

    logger.info(
        "Download summary: %s/%s papers found (%s new, %s cached, %s failed)",
        len(downloaded) + len(cached),
        total,
        len(downloaded),
        len(cached),
        len(not_found),
    )
    if verbose:
        for result in downloaded + cached:
            filename = Path(result.file_path).name if result.file_path else "unknown file"
            logger.info(f"  Found: {result.identifier} -> {filename}")
    for result in not_found:
        error = result.error or "Unknown error"
        logger.info(f"  Not found: {result.identifier}: {error}")


def _parse_mirror_argument(value: str | None) -> list[str] | None:
    """Split a --mirror argument into an ordered, de-duplicated mirror list.

    A single value behaves exactly as before.  A comma-separated value keeps a
    fallback chain: MirrorManager probes the tier in parallel and rotates to the
    next mirror when one is blocked or stops exposing a PDF link.
    """
    if not value:
        return None
    mirrors: list[str] = []
    for candidate in re.split(r"[,\s]+", value.strip()):
        candidate = candidate.strip().rstrip("/")
        if candidate and candidate not in mirrors:
            mirrors.append(candidate)
    return mirrors or None


_INPUT_SEPARATOR_PATTERN = re.compile(r"[\s,]+")


def _split_inline_identifiers(value: str) -> list[str]:
    return [token for token in _INPUT_SEPARATOR_PATTERN.split((value or "").strip()) if token]


def _looks_like_inline_identifiers(value: str) -> bool:
    tokens = _split_inline_identifiers(value)
    return bool(tokens) and all(looks_like_identifier(token) for token in tokens)


def _resolve_input_text(inputs: list[str], identifier_args: list[str] | None) -> str:
    """Flatten positional arguments and ``-i`` values into a single input text.

    Positional arguments keep file precedence: an argument naming an existing
    path (or ``-`` for stdin) is read as a file even if it also parses as an
    identifier.  Anything else that is not a bare identifier is still handed to
    ``open`` so a typo'd filename reports a missing file instead of queuing
    prose as identifiers and exiting 0 with an empty batch.
    """
    chunks: list[str] = []

    for value in inputs or []:
        candidate = (value or "").strip()
        if not candidate:
            continue
        if candidate == "-":
            chunks.append(sys.stdin.read())
            continue
        if not Path(candidate).exists() and _looks_like_inline_identifiers(candidate):
            chunks.extend(_split_inline_identifiers(candidate))
            continue
        with open(candidate, encoding="utf-8") as f:
            chunks.append(f.read())

    for value in identifier_args or []:
        chunks.extend(_split_inline_identifiers(value))

    return "\n".join(chunks)


def main():
    """Main entry point for the script."""
    if len(sys.argv) > 1 and sys.argv[1] == "skill":
        from .skill_installer import main as skill_main

        return skill_main(sys.argv[2:])

    parser = argparse.ArgumentParser(
        prog="scihub-cli",
        description="Multi-source academic paper downloader.",
        epilog=(
            f"v{__version__} - Sources: OpenAlex, Europe PMC, Unpaywall, arXiv, CORE, Sci-Hub "
            "| Features: intelligent routing"
        ),
    )

    parser.add_argument(
        "inputs",
        nargs="*",
        metavar="INPUT",
        help="Text file containing DOIs or URLs (one per line), or inline identifiers",
    )
    parser.add_argument(
        "-i",
        "--identifier",
        dest="identifiers",
        action="append",
        metavar="DOI",
        help=(
            "Identifier passed on the command line instead of a file.  Repeat the "
            "flag, or separate several identifiers with commas and/or newlines."
        ),
    )
    parser.add_argument(
        "-o",
        "--output",
        default=settings.output_dir,
        help=f"Output directory for downloaded PDFs (default: {settings.output_dir})",
    )
    parser.add_argument(
        "-m",
        "--mirror",
        "--scihub-mirror",
        help=(
            "Specific Sci-Hub mirror(s) to use, e.g. https://sci-hub.ren. "
            "Separate several mirrors with commas to keep a fallback chain."
        ),
    )
    parser.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=settings.timeout,
        help=f"Request timeout in seconds (default: {settings.timeout})",
    )
    parser.add_argument(
        "-r",
        "--retries",
        type=int,
        default=settings.retries,
        help=f"Number of retries for failed downloads (default: {settings.retries})",
    )
    parser.add_argument(
        "-p",
        "--parallel",
        type=int,
        default=settings.parallel,
        help=f"Number of parallel downloads (threads) (default: {settings.parallel})",
    )
    parser.add_argument(
        "--to-md",
        action="store_true",
        help="Convert downloaded PDFs to Markdown",
    )
    parser.add_argument(
        "--md-output",
        help="Output directory for generated Markdown (default: <pdf_output>/md)",
    )
    parser.add_argument(
        "--md-backend",
        default="pymupdf4llm",
        help="Markdown conversion backend (default: pymupdf4llm)",
    )
    parser.add_argument(
        "--md-overwrite",
        action="store_true",
        help="Overwrite existing Markdown files",
    )
    parser.add_argument(
        "--md-warn-only",
        action="store_true",
        help="Do not fail the run if Markdown conversion fails",
    )
    parser.add_argument(
        "--trace-html",
        action="store_true",
        help="Capture and persist HTML snapshots for failed downloads",
    )
    parser.add_argument(
        "--trace-html-dir",
        help="Directory for HTML snapshots (default: <output>/trace-html)",
    )
    parser.add_argument(
        "--trace-html-max-chars",
        type=int,
        default=2_000_000,
        help="Maximum characters per HTML snapshot file (default: 2000000)",
    )
    parser.add_argument(
        "--enable-core",
        action="store_true",
        help="Enable CORE source lookups (disabled by default to avoid rate-limit slowdown)",
    )
    parser.add_argument(
        "--disable-core",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--fast-fail",
        dest="fast_fail",
        action="store_true",
        default=True,
        help=(
            "Enable fast-fail profile (default): skip expensive bypass/recovery on permanent "
            "failures for better throughput"
        ),
    )
    parser.add_argument(
        "--no-fast-fail",
        dest="fast_fail",
        action="store_false",
        help="Disable fast-fail profile and allow slower but more aggressive recovery behavior",
    )
    parser.add_argument(
        "--download-deadline",
        type=float,
        help="Hard per-attempt download deadline in seconds (overrides auto profile)",
    )
    parser.add_argument(
        "--academic-only",
        dest="academic_only",
        action="store_true",
        default=True,
        help="Filter out obvious non-academic URLs before downloading (default)",
    )
    parser.add_argument(
        "--no-academic-only",
        dest="academic_only",
        action="store_false",
        help="Disable academic-only filtering and process all input URLs",
    )
    parser.add_argument("--email", help="Email for Unpaywall API (saves to config file)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose logging")
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Only print warnings and errors",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download papers even when a cached file already exists",
    )
    parser.add_argument("--version", action="version", version=f"scihub-cli v{__version__}")

    args = parser.parse_intermixed_args()

    if not args.inputs and not args.identifiers:
        parser.error("at least one INPUT file or -i/--identifier argument is required")

    # Set up logging.  A live batch display replaces console logging when the
    # run is interactive: a TTY without -v/-q.  Logs then go to the file only
    # and warnings/info are surfaced inside the display's message area.
    batch_display: BatchDisplay | None = None
    interactive = sys.stdout.isatty() and not args.verbose and not args.quiet
    setup_logging(verbose=args.verbose, quiet=args.quiet, console=not interactive)
    logger = get_logger(__name__)

    # Handle email configuration
    email = args.email or settings.email
    if args.email:
        user_config.set_email(args.email)
        logger.info(f"Email saved to config: {args.email}")
    elif not email:
        logger.info("No email configured; Unpaywall will be disabled for this run")

    # Initialize client with parameters
    mirrors = _parse_mirror_argument(args.mirror)
    md_output_dir = args.md_output
    if args.to_md and not md_output_dir:
        md_output_dir = os.path.join(args.output, "md")

    client = SciHubClient(
        output_dir=args.output,
        mirrors=mirrors,
        timeout=args.timeout,
        retries=args.retries,
        email=email,
        convert_to_md=args.to_md,
        md_output_dir=md_output_dir,
        md_backend=args.md_backend,
        md_strict=not args.md_warn_only,
        md_overwrite=args.md_overwrite,
        trace_html=args.trace_html,
        trace_html_dir=args.trace_html_dir,
        trace_html_max_chars=args.trace_html_max_chars,
        enable_core=args.enable_core and not args.disable_core,
        fast_fail=args.fast_fail,
        download_deadline_seconds=args.download_deadline,
        academic_only=args.academic_only,
        use_cache=settings.use_cache,
        force=args.force,
    )

    # Download papers.  When a live display is in use it forwards warnings
    # and notable info into its message area while the batch runs.
    console_restored = False
    if interactive:
        batch_display = BatchDisplay(sys.stdout)
        logging.getLogger("scihub_cli").addHandler(DisplayHandler(batch_display))

    def _restore_console_logging() -> None:
        """Re-enable console logging once the live display has finished."""
        nonlocal console_restored
        if batch_display is None or console_restored:
            return
        console_restored = True
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(settings.LOG_FORMAT))
        logging.getLogger().addHandler(handler)

    try:
        input_text = _resolve_input_text(args.inputs, args.identifiers)

        def _on_progress(progress):
            if batch_display is not None:
                batch_display.on_progress(
                    progress.identifier, progress.bytes_downloaded, progress.total_bytes
                )

        def _on_task_start(identifier):
            if batch_display is not None:
                batch_display.register_tasks([identifier])

        results = client.download_from_text(
            input_text,
            args.parallel,
            progress_callback=_on_progress if batch_display is not None else None,
            task_start_callback=_on_task_start if batch_display is not None else None,
            result_callback=batch_display.on_result if batch_display is not None else None,
        )

        if batch_display is not None:
            batch_display.finish()
            _restore_console_logging()

        failures = [result for result in results if not result.success]

        strict_md = args.to_md and not args.md_warn_only
        md_failures = [
            result for result in results if result.success and result.md_success is False
        ]
        if md_failures:
            logger.warning("The following papers failed to convert to Markdown:")
            for result in md_failures:
                error = result.md_error or "Unknown error"
                logger.warning(f"  - {result.identifier}: {error}")

        report_path = _write_failure_report(results, args.output)
        if report_path:
            logger.warning(f"Failure report saved to: {report_path}")

        _log_batch_summary(results, verbose=args.verbose)

        exit_code = 0 if len(failures) == 0 else 1
        if strict_md and md_failures:
            exit_code = 1
        return exit_code

    except Exception as e:
        logger.error(f"An error occurred: {e}")
        return 1
    finally:
        if batch_display is not None and batch_display.is_active():
            batch_display.finish()
            _restore_console_logging()


# Backward compatibility: expose the old SciHubDownloader class interface
class SciHubDownloader:
    """Legacy interface for backward compatibility."""

    def __init__(
        self,
        output_dir: str | None = None,
        mirror: str | None = None,
        timeout: int | None = None,
        retries: int | None = None,
    ):
        """Initialize with legacy interface."""
        mirrors = _parse_mirror_argument(mirror)
        self.client = SciHubClient(
            output_dir=output_dir, mirrors=mirrors, timeout=timeout, retries=retries
        )

    def download_paper(self, identifier: str):
        """Download a paper (legacy interface)."""
        return self.client.download_paper(identifier)

    def download_from_file(self, input_file: str, parallel: int | None = None):
        """Download from file (legacy interface)."""
        return self.client.download_from_file(input_file, parallel)


if __name__ == "__main__":
    sys.exit(main())
