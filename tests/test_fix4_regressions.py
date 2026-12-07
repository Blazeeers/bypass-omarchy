"""FIXES4: узкий откат одного компонента, общий lock API/CLI, manual tgws.

Всё на синтетических каталогах: сеть не используется (downloader — локальная
функция), архивы не распаковываются ради запуска, прокси не стартуют.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from omavpn_core import updater as core
from test_fix_tun_health import _load

SHARE_REL = Path(".local") / "share" / "omavpn"


def _xray(root: Path) -> Path:
    return root / SHARE_REL / "bin" / "xray"


def _installer_writes_then_fails(new_bytes: bytes):
    def install(name, artifact, root):
        target = _xray(Path(root))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(new_bytes)
        raise RuntimeError("инъекция: сбой после записи")

    return install


def _downloader(new_bytes: bytes):
    def download(url, dest):
        Path(dest).write_bytes(new_bytes)
        return dest

    return download


def test_restore_failure_of_one_component_keeps_other_and_backup(tmp_path):
    """Сбой отката xray: zapret не тронут, backup цел, путь указан в ошибке."""
    root = tmp_path / "root"
    xray = _xray(root)
    xray.parent.mkdir(parents=True)
    xray.write_bytes(b"OLD-XRAY")
    other = root / SHARE_REL / "zapret" / "keep.txt"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"ZAPRET-UNTOUCHED")
    new = b"NEW-XRAY"
    artifact_sha = hashlib.sha256(new).hexdigest()

    def broken_restore_file(source, target):
        raise OSError(28, "No space left on device (инъекция отката)")

    import omavpn_core.updater as mod
    original = mod._restore_file
    mod._restore_file = broken_restore_file
    try:
        result = core.update_component(
            "xray-core", root=root, url="https://example.invalid/xray.zip",
            sha256=artifact_sha, downloader=_downloader(new),
            installer=_installer_writes_then_fails(new), verify=lambda *a: True,
        )
    finally:
        mod._restore_file = original

    assert result["ok"] is False, result
    assert result["rolled_back"] == [], "откат сорвался — успехом считать нельзя"
    match = re.search(r"backup: (\S+?)\)", result["errors"]["xray-core"])
    assert match, result["errors"]["xray-core"]
    backup = Path(match.group(1))
    assert backup.is_dir(), f"backup пропал: {backup}"
    assert (backup / "manifest.json").is_file()
    saved = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert [t["existed"] for t in saved["targets"]] == [True]
    assert (backup / "files" / "0").read_bytes() == b"OLD-XRAY"
    assert other.read_bytes() == b"ZAPRET-UNTOUCHED", "чужой компонент изменён"
    assert xray.read_bytes() == new, "состояние честно неполное: в цели новая версия"


def test_missing_destination_is_removed_on_failed_update(tmp_path):
    """Прежде отсутствовавшей цели после неудачной установки быть не должно."""
    root = tmp_path / "root"
    assert not _xray(root).exists()
    new = b"NEW-XRAY"
    result = core.update_component(
        "xray-core", root=root, url="https://example.invalid/xray.zip",
        sha256=hashlib.sha256(new).hexdigest(), downloader=_downloader(new),
        installer=_installer_writes_then_fails(new), verify=lambda *a: True,
    )
    assert result["ok"] is False, result
    assert result["rolled_back"] == ["xray-core"], result
    assert not _xray(root).exists(), "новый файл должен быть удалён откатом"


def _lock_path(root: Path) -> Path:
    return core._update_lock_path(root)


def test_api_lock_blocks_cli_with_exit_75(tmp_path):
    """API держит общий замок — CLI получает busy и код 75 до сети/записи."""
    root = tmp_path / "root"
    cli = Path(__file__).resolve().parents[1] / "bin" / "omavpn-updater"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "OMAVPN_ROOT": str(root), "PYTHONDONTWRITEBYTECODE": "1",
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    with core._update_lock(root) as (acquired, reason):
        assert acquired, reason
        done = subprocess.run([sys.executable, str(cli), "--update-json", "--only", "all"],
                              capture_output=True, text=True, timeout=20, env=env)
    assert done.returncode == 75, (done.returncode, done.stdout, done.stderr)
    payload = json.loads(done.stdout.strip().splitlines()[-1])
    assert payload["busy"] is True, payload
    assert not (root / SHARE_REL).exists(), "при busy писать в share нельзя"


def test_cli_lock_blocks_api_before_any_work(tmp_path):
    """CLI держит замок — API получает busy, fetch не вызывается."""
    root = tmp_path / "root"
    lock = _lock_path(root)
    lock.parent.mkdir(parents=True, exist_ok=True)
    ready = tmp_path / "ready"
    holder = tmp_path / "holder.py"
    holder.write_text(
        "import fcntl,os,sys,time\n"
        "fd=os.open(sys.argv[1], os.O_RDWR|os.O_CREAT, 0o600)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
        "open(sys.argv[2],'w').write('1')\n"
        "time.sleep(5)\n", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(holder), str(lock), str(ready)])
    try:
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(0.05)
        assert ready.exists(), "держатель замка не стартовал"

        def forbidden_fetch(*args, **kwargs):
            raise AssertionError("при busy сеть трогать нельзя")

        result = core.update_all(root=root, fetch=forbidden_fetch, force=True)
    finally:
        proc.kill()
        proc.wait(timeout=10)
    assert result["ok"] is False and result.get("busy") is True, result


def test_update_all_does_not_self_deadlock(tmp_path):
    """update_all держит замок один раз: внутренний вызов не даёт busy."""
    root = tmp_path / "root"

    def fetch(*args, **kwargs):
        return {"components": {}, "outdated": []}

    result = core.update_all(root=root, fetch=fetch, force=True)
    assert not result.get("busy"), "update_all самоблокировался"


def test_tgws_update_component_is_manual_without_side_effects(tmp_path):
    """Агентский tgws: manual до сети/бэкапа/записи, ложного успеха нет."""
    root = tmp_path / "root"
    calls: list[tuple] = []

    def forbidden(*args, **kwargs):
        calls.append(args)
        raise AssertionError("при manual ничего скачивать/бэкапить нельзя")

    result = core.update_component("tgws", root=root, downloader=forbidden,
                                   backup=forbidden)
    assert result["ok"] is False and result["manual"] is True, result
    assert "отключено" in result["errors"]["tgws"]
    assert calls == []
    assert not (root / SHARE_REL).exists()


def test_tgws_direct_installer_and_verify_do_not_claim_success(tmp_path):
    """Прямой installer отказывает рано; verify не считает share/bin успехом."""
    root = tmp_path / "root"
    archive = tmp_path / "tgws.zip"
    archive.write_bytes(b"PK\x03\x04not a real zip")
    with pytest.raises(core.UpdateError) as excinfo:
        core._default_installer("tgws", archive, str(root))
    assert "отключено" in str(excinfo.value)

    target = root / SHARE_REL / "bin" / "tg-ws-proxy"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"#!/bin/sh\necho stub\n")
    os.chmod(target, 0o755)
    assert core._default_verify("tgws", str(root)) is False


# --- выживание при обновлении xray: сверка версий ---------------------------

CLI_NAMES = ("omavpn", "omavpn-net-rebuild", "bypass-status",
             "omavpn-updater", "omavpn-guard")


def _xray_zip(archive: Path, payload: bytes) -> Path:
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("xray", payload)
    return archive


def _script(path: Path, line: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho '" + line + "'\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_xray_root_copy_makes_installer_manual(tmp_path, monkeypatch):
    """Root-копия ядра: запись в share/bin её не обновит — честный manual."""
    system = tmp_path / "sys"
    system.mkdir()
    (system / "xray").write_bytes(b"#!/bin/sh\n")
    monkeypatch.setenv("OMAVPN_SYSTEM_BIN", str(system))

    result = core._default_installer("xray-core", tmp_path / "missing.zip", tmp_path)
    assert result["ok"] is False and result["manual"] is True, result
    assert str(system / "xray") in result["error"]
    assert core._default_verify("xray-core", tmp_path) is False


def test_xray_without_root_copy_still_installs_shadow(tmp_path, monkeypatch):
    """Без SYSTEM_BIN/bin/xray прежнее поведение: распаковка в share/bin и verify."""
    monkeypatch.setenv("OMAVPN_SYSTEM_BIN", str(tmp_path / "no-sys"))
    payload = b"#!/bin/sh\necho 'Xray 26.3.27'\n"
    archive = _xray_zip(tmp_path / "xray.zip", payload)

    result = core._default_installer("xray-core", archive, tmp_path)
    assert result["ok"] is True and not result.get("manual"), result
    target = tmp_path / SHARE_REL / "bin" / "xray"
    assert target.read_bytes() == payload
    assert core._default_verify("xray-core", tmp_path) is True


def test_xray_root_copy_refused_before_download(tmp_path, monkeypatch):
    """Root-копия ядра: manual-отказ до скачивания, бэкапа и записи в share."""
    system = tmp_path / "sys"
    system.mkdir()
    (system / "xray").write_bytes(b"#!/bin/sh\n")
    monkeypatch.setenv("OMAVPN_SYSTEM_BIN", str(system))

    calls: list[str] = []

    def forbidden(label):
        def callback(*args, **kwargs):
            calls.append(label)
            raise AssertionError(f"вызван {label}: отказ должен быть до него")
        return callback

    root = tmp_path / "root"
    result = core.update_component(
        "xray-core", root=root, url="https://example.invalid/xray.zip",
        sha256="0" * 64, downloader=forbidden("download"),
        backup=forbidden("backup"), verify=forbidden("verify"),
    )
    assert result["ok"] is False and result["manual"] is True, result
    assert calls == [], calls
    assert str(system / "xray") in result["errors"]["xray-core"]
    assert not _xray(root).exists(), "писать в share/bin при отказе нельзя"


def test_program_targets_cover_all_cli_copies(tmp_path):
    """Бэкап «program» обязан включать все пять CLI — иначе останется смесь."""
    home = tmp_path / "home"
    targets = {path.relative_to(home).as_posix()
               for path in core._component_targets("program", home)}
    for name in CLI_NAMES:
        assert ".local/bin/" + name in targets


class _Bundle:
    def __init__(self, root: Path):
        self.root = str(root)
        self.keep = False

    def ensure(self) -> str:
        return ""


def _updater(monkeypatch, sandbox):
    """bin/omavpn-updater с подменённой сетью; файлы — в песочнице (OMAVPN_ROOT)."""
    mod = _load("omavpn_updater_versions", "bin/omavpn-updater")
    monkeypatch.setattr(mod, "network_updates",
                        lambda force=False: (0.0, {"xray": {"update": True}}, False))
    bundle = sandbox / "bundle"
    (bundle / "bin").mkdir(parents=True)
    (sandbox / ".local" / "bin").mkdir(parents=True, exist_ok=True)
    return mod, bundle


def test_update_core_refuses_cli_drift_without_tty(sandbox, monkeypatch):
    """Расхождение sha и нет TTY: install.sh не запускаем, возвращаем ошибку."""
    mod, bundle = _updater(monkeypatch, sandbox)
    (bundle / "bin" / "omavpn").write_bytes(b"NEW-CLI")
    (sandbox / ".local" / "bin" / "omavpn").write_bytes(b"LOCAL-CLI")
    monkeypatch.setattr(mod, "_interactive", lambda: False)
    monkeypatch.setattr(mod.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("install.sh не должен запускаться"))

    result = mod.update_core(_Bundle(bundle))
    assert result["ok"] is False, result
    assert "не запущено" in result["error"]
    assert "bin/omavpn" in result["error"]


def test_update_core_launches_installer_when_cli_matches(sandbox, monkeypatch):
    """Тот же CLI: установщик разрешён и запускается в терминале."""
    mod, bundle = _updater(monkeypatch, sandbox)
    (bundle / "bin" / "omavpn").write_bytes(b"SAME-CLI")
    (sandbox / ".local" / "bin" / "omavpn").write_bytes(b"SAME-CLI")
    launched: list[list[str]] = []

    class _Popen:
        def __init__(self, argv, **kwargs):
            launched.append(list(argv))

    monkeypatch.setattr(mod.subprocess, "Popen", _Popen)
    monkeypatch.setattr(mod, "_terminal", lambda: ["foot"])
    # Отцепку от cgroup проверяют тесты самообновления; здесь важен сам запуск.
    monkeypatch.setattr(mod, "_SCOPE_PREFIX", [])

    result = mod.update_core(_Bundle(bundle))
    assert result["ok"] is True and result["deferred"] is True, result
    assert launched and launched[0][0] == "foot"


def test_health_versions_idle_on_any_mismatch(sandbox, monkeypatch):
    """Разные CLI, ядро и версия программы против плагина — одна строка idle.

    Не warn: ``degraded`` в вердикте запускал бы оздоровление на штатном
    рассинхроне версий (root-копия отстала после обновления апдейтером).
    """
    system = sandbox / "sysbin"
    system.mkdir()
    monkeypatch.setenv("OMAVPN_SYSTEM_BIN", str(system))
    status = _load("bypass_status_versions_warn", "bin/bypass-status")

    (sandbox / ".local" / "bin").mkdir(parents=True)
    (sandbox / ".local" / "bin" / "omavpn").write_text("local-cli", encoding="utf-8")
    (system / "omavpn").write_text("root-cli", encoding="utf-8")
    _script(sandbox / ".local/share/omavpn/bin/xray", "Xray 1.0.0")
    _script(system / "xray", "Xray 2.0.0")
    init = sandbox / ".local/lib/omavpn_core/__init__.py"
    init.parent.mkdir(parents=True)
    init.write_text('__version__ = "4.0.1"\n', encoding="utf-8")
    manifest = (sandbox / ".config/omarchy/plugins/io.github.blazeeers.omavpn"
                / "manifest.json")
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"version": "4.0.0"}), encoding="utf-8")

    item = status.versions_item()
    assert item["id"] == "versions" and item["name"] == "Версии"
    assert item["state"] == "idle", item
    for part in ("CLI", "ядро", "программа"):
        assert part in item["detail"]


def test_health_versions_ok_when_copies_match(sandbox, monkeypatch):
    system = sandbox / "sysbin"
    system.mkdir()
    monkeypatch.setenv("OMAVPN_SYSTEM_BIN", str(system))
    status = _load("bypass_status_versions_ok", "bin/bypass-status")

    (sandbox / ".local" / "bin").mkdir(parents=True)
    (sandbox / ".local" / "bin" / "omavpn").write_text("same", encoding="utf-8")
    (system / "omavpn").write_text("same", encoding="utf-8")
    _script(sandbox / ".local/share/omavpn/bin/xray", "Xray 1.0.0")
    _script(system / "xray", "Xray 1.0.0")

    item = status.versions_item()
    assert item["state"] == "ok", item


def test_health_versions_idle_without_data(sandbox, monkeypatch):
    """Нет root-копии, ядра и плагина — сверять нечего, но и не bad."""
    monkeypatch.setenv("OMAVPN_SYSTEM_BIN", str(sandbox / "absent"))
    status = _load("bypass_status_versions_idle", "bin/bypass-status")
    item = status.versions_item()
    assert item["state"] == "idle", item
    assert "сверять нечего" in item["detail"]
