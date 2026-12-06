"""Обновления (Ф7a): правило G5, SHA256 и откат — на фейках, без сети."""

from __future__ import annotations

import hashlib

import pytest

from omavpn_core import updater

COMPS = list(updater.COMPONENTS)


def _fetch(latest="v9.9.9"):
    return lambda url: {"tag_name": latest, "assets": []}


def test_g5_unknown_installed_not_outdated(tmp_path):
    installed = {name: "" for name in COMPS}
    result = updater.check(
        now=1000.0, root=tmp_path, settings={"update_check_hours": 0},
        fetch=_fetch(), installed=installed, force=True,
    )
    assert result["outdated"] == []
    for entry in result["components"].values():
        assert entry["outdated"] is False


def test_older_installed_is_outdated(tmp_path):
    installed = {name: "0.0.1" for name in COMPS}
    result = updater.check(
        now=1000.0, root=tmp_path, settings={"update_check_hours": 0},
        fetch=_fetch(), installed=installed, force=True,
    )
    assert set(result["outdated"]) == set(COMPS)


def test_sha_mismatch_does_not_install(tmp_path):
    def downloader(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"hello")
        return dest

    def installer(name, path, root):
        raise AssertionError("устанавливать при неверном sha нельзя")

    result = updater.update_component(
        "zapret", root=tmp_path, url="https://example/zapret.zip",
        sha256="deadbeef", downloader=downloader, installer=installer,
    )
    assert result["ok"] is False
    assert result["failed"] == ["zapret"]


def test_verify_failure_rolls_back(tmp_path):
    payload = b"artifact-bytes"
    digest = hashlib.sha256(payload).hexdigest()
    seen = {}

    def downloader(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        return dest

    def backup(name, root):
        return tmp_path / "backup"

    def installer(name, path, root):
        return {"ok": True}

    def verify(name, root):
        return {"ok": False, "error": "новая версия не запустилась"}

    def restore(name, backup_path, root):
        seen["restore"] = True
        return {"ok": True}

    result = updater.update_component(
        "zapret", root=tmp_path, url="https://example/zapret.zip", sha256=digest,
        downloader=downloader, backup=backup, installer=installer,
        verify=verify, restore=restore,
    )
    assert result["ok"] is False
    assert "zapret" in result["rolled_back"]
    assert seen.get("restore") is True


def test_missing_digest_fails_closed_before_download(tmp_path):
    """Нет sha256 — установка отменяется, downloader/installer не вызываются."""
    called = {"download": False, "install": False}

    def downloader(url, dest):
        called["download"] = True
        raise AssertionError("скачивание при пустом digest")

    def installer(name, path, root):
        called["install"] = True
        raise AssertionError("установка при пустом digest")

    result = updater.update_component(
        "zapret",
        root=tmp_path,
        url="https://example/zapret.tar.gz",
        sha256="",
        downloader=downloader,
        installer=installer,
    )

    assert result["ok"] is False
    assert result["manual"] is True
    assert "sha256" in result["errors"]["zapret"]
    assert called == {"download": False, "install": False}
    assert not (tmp_path / ".local" / "share" / "omavpn" / "zapret").exists()


def test_pick_asset_skips_sha_and_openwrt():
    assets = [
        {"name": "sha256sum.txt", "content_type": "text/plain",
         "browser_download_url": "https://e/sha256sum.txt",
         "digest": "sha256:aa"},
        {"name": "zapret2-v1.0.8-openwrt-embedded.tar.gz",
         "content_type": "application/gzip",
         "browser_download_url": "https://e/openwrt.tar.gz"},
        {"name": "zapret2-v1.0.8.tar.gz", "content_type": "application/gzip",
         "browser_download_url": "https://e/zapret2.tar.gz",
         "digest": "sha256:bb"},
        {"name": "zapret2-v1.0.8.zip", "content_type": "application/zip",
         "browser_download_url": "https://e/zapret2.zip"},
    ]
    url, digest = updater._pick_asset(assets)
    assert url == "https://e/zapret2.tar.gz"
    assert digest == "bb"


def test_pick_asset_prefers_linux_build():
    assets = [
        {"name": "Xray-windows-64.zip", "content_type": "application/zip",
         "browser_download_url": "https://e/win.zip"},
        {"name": "Xray-linux-64.zip", "content_type": "application/zip",
         "browser_download_url": "https://e/linux.zip"},
        {"name": "Xray-macos-64.zip", "content_type": "application/zip",
         "browser_download_url": "https://e/mac.zip"},
    ]
    url, _ = updater._pick_asset(assets)
    assert url == "https://e/linux.zip"


def test_pick_asset_ignores_non_archives_when_no_archive():
    # если архивов нет — берём что-то с url, не падая
    assets = [{"name": "readme.txt", "content_type": "text/plain",
               "browser_download_url": "https://e/readme.txt"}]
    url, _ = updater._pick_asset(assets)
    assert url == "https://e/readme.txt"


class _FakeResponse:
    """Мини-ответ urlopen: заголовки и куски тела без сети."""

    def __init__(self, chunks, headers):
        self._chunks = list(chunks)
        self.headers = headers

    def read(self, _size=-1):
        return self._chunks.pop(0) if self._chunks else b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_download_rejects_declared_oversize(tmp_path, monkeypatch):
    """Content-Length больше лимита — отказ до записи файла."""
    monkeypatch.setattr(updater, "_DOWNLOAD_MAX_BYTES", 1000)
    response = _FakeResponse([b"x"], {"Content-Length": "2000"})
    monkeypatch.setattr(
        updater.urllib.request, "urlopen", lambda *a, **k: response
    )
    dest = tmp_path / "artifact.bin"

    with pytest.raises(updater.UpdateError, match="лимит"):
        updater._default_download("https://example/artifact", dest)

    assert not dest.exists(), "файл не должен появляться при превышении"


def test_download_stops_when_stream_exceeds_limit(tmp_path, monkeypatch):
    """Без Content-Length считаем прочитанное; превысили — файл удалён."""
    monkeypatch.setattr(updater, "_DOWNLOAD_MAX_BYTES", 1000)
    response = _FakeResponse([b"a" * 600, b"b" * 600], {})
    monkeypatch.setattr(
        updater.urllib.request, "urlopen", lambda *a, **k: response
    )
    dest = tmp_path / "artifact.bin"

    with pytest.raises(updater.UpdateError, match="лимит"):
        updater._default_download("https://example/artifact", dest)

    assert not dest.exists(), "частичный файл должен быть удалён"
