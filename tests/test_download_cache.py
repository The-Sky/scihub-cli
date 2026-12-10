import json
from pathlib import Path

from scihub_cli.client import SciHubClient
from scihub_cli.config.settings import Settings, settings
from scihub_cli.core.file_manager import FileManager
from scihub_cli.models import DownloadResult


def _make_file(path: Path, size: int = 20_000) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return str(path)


def test_settings_defaults():
    assert Settings.DEFAULT_BATCH_DELAY == 0.0
    assert Settings.DEFAULT_USE_CACHE is True
    assert settings.batch_delay == Settings.DEFAULT_BATCH_DELAY
    assert settings.use_cache is Settings.DEFAULT_USE_CACHE


def test_record_and_find_cached_download(tmp_path: Path):
    manager = FileManager(str(tmp_path))
    file_path = _make_file(tmp_path / "paper.pdf")

    manager.record_download(["10.1/ABC"], file_path, len(b"x" * 20_000), "arXiv")

    assert (tmp_path / FileManager.DOWNLOAD_INDEX_FILENAME).exists()
    record = manager.find_cached_download("10.1/abc")
    assert record is not None
    assert record["file_path"] == file_path
    assert record["source"] == "arXiv"

    # Keys are matched case-insensitively; missing keys return None.
    assert manager.find_cached_download("10.1/missing") is None


def test_truncated_file_is_not_cached(tmp_path: Path):
    manager = FileManager(str(tmp_path))
    file_path = _make_file(tmp_path / "small.pdf", size=5)

    manager.record_download(["10.2/small"], file_path, 5, "PMC")

    assert manager.find_cached_download("10.2/small") is None


def test_index_survives_new_manager_instance(tmp_path: Path):
    manager = FileManager(str(tmp_path))
    file_path = _make_file(tmp_path / "persisted.pdf")
    manager.record_download(["10.3/persisted"], file_path, None, "CORE")

    payload = json.loads((tmp_path / FileManager.DOWNLOAD_INDEX_FILENAME).read_text("utf-8"))
    assert payload["version"] == 1
    assert payload["entries"]["10.3/persisted"]["file_path"] == file_path

    second = FileManager(str(tmp_path))
    record = second.find_cached_download("10.3/persisted")
    assert record is not None
    assert record["source"] == "CORE"


def test_find_existing_by_identifier_deterministic_name(tmp_path: Path):
    manager = FileManager(str(tmp_path))
    file_path = _make_file(tmp_path / "10.4_cachehit.pdf")

    assert manager.find_existing_by_identifier("10.4/cachehit") == file_path
    assert manager.find_existing_by_identifier("10.4/absent") is None


def test_client_cache_hit_skips_download(tmp_path: Path):
    manager = FileManager(str(tmp_path))
    file_path = _make_file(tmp_path / "cached.pdf")
    manager.record_download(["10.5/cached"], file_path, 20_000, "arXiv")

    client = SciHubClient(output_dir=str(tmp_path), fast_fail=True)

    result = client.download_paper("10.5/cached")
    assert result.success
    assert result.cached
    assert result.file_path == file_path
    assert result.source == "cache"
    assert result.download_time == 0.0


def test_client_force_bypasses_cache(tmp_path: Path):
    manager = FileManager(str(tmp_path))
    file_path = _make_file(tmp_path / "forced.pdf")
    manager.record_download(["10.6/forced"], file_path, 20_000, "arXiv")

    client = SciHubClient(output_dir=str(tmp_path), fast_fail=True, force=True)
    calls = []

    def _fake_download(**kwargs):
        calls.append(kwargs.get("identifier"))
        return DownloadResult(
            identifier=kwargs.get("identifier"),
            normalized_identifier=kwargs.get("normalized_identifier"),
            success=False,
            error="forced network failure",
        )

    client._download_single_paper = _fake_download

    result = client.download_paper("10.6/forced")
    assert calls == ["10.6/forced"]
    assert not result.cached


def test_client_disabled_cache_skips_lookup(tmp_path: Path):
    file_path = _make_file(tmp_path / "skip.pdf")
    client = SciHubClient(output_dir=str(tmp_path), use_cache=False, fast_fail=True)
    calls = []

    def _fake_download(**kwargs):
        calls.append(kwargs.get("identifier"))
        return DownloadResult(
            identifier=kwargs.get("identifier"),
            normalized_identifier=kwargs.get("normalized_identifier"),
            success=False,
            error="network failure",
        )

    client._download_single_paper = _fake_download

    client.file_manager.record_download(["10.7/skip"], file_path, 20_000, "arXiv")
    result = client.download_paper("10.7/skip")
    assert calls == ["10.7/skip"]
    assert not result.cached
