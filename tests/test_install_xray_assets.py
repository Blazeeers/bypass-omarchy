"""install.sh: гео-базы Xray (geosite.dat/geoip.dat) ставятся рядом с бинарником.

Xray ищет базы рядом со своим executable. Старый установщик распаковывал из
архива только ``xray``, поэтому root-копия в /usr/local/libexec/omavpn падала
на ``geosite:category-ru`` с «no such file or directory».
"""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INSTALL = REPO / "install.sh"

pytestmark = pytest.mark.skipif(not INSTALL.is_file(), reason="нет install.sh")


def _xray_block() -> str:
    text = INSTALL.read_text(encoding="utf-8")
    begin = text.find("# --- Xray ---")
    end = text.find("# --- sing-box ---", begin)
    assert begin != -1 and end != -1, "в install.sh нет блока Xray"
    return text[begin:end]


def _extract_script(block: str) -> str:
    """Питон-код первого heredoc внутри блока Xray."""
    marker = "<<'PY'"
    begin = block.find(marker)
    assert begin != -1, "в блоке Xray нет heredoc PY"
    begin = block.find("\n", begin) + 1
    end = block.find("\nPY\n", begin)
    assert end != -1, "heredoc PY не закрыт"
    return block[begin:end]


def test_xray_block_extracts_geo_assets() -> None:
    block = _xray_block()
    for name in ("geosite.dat", "geoip.dat"):
        assert name in block, f"install.sh не распаковывает {name}"


def test_xray_block_still_extracts_binary_atomically() -> None:
    block = _xray_block()
    assert "os.replace(tmp, out)" in block
    assert "open(out" not in block, "запись поверх работающего xray — ETXTBSY"


def test_installer_root_step_copies_geo_assets(tmp_path: Path) -> None:
    text = INSTALL.read_text(encoding="utf-8")
    begin = text.find("HOOK_CMD=(sh -c '")
    end = text.find("' sh ", begin)
    assert begin != -1 and end != -1, "в install.sh нет HOOK_CMD"
    hook = text[begin:end]
    for name in ("geosite.dat", "geoip.dat"):
        assert f'install -o root -g root -m 0644 "$bin_dir/{name}" "$sys_bin/{name}"' in hook


def _make_zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def _run_extract(tmp_path: Path, members: dict[str, bytes]) -> tuple[subprocess.CompletedProcess, Path]:
    archive = _make_zip(tmp_path / "xray.zip", members)
    dest = tmp_path / "bin"
    dest.mkdir()
    script = _extract_script(_xray_block())
    proc = subprocess.run(
        ["python3", "-c", "import sys\n" + script, str(archive), str(dest)],
        capture_output=True, text=True,
    )
    return proc, dest


def test_extract_writes_binary_and_dat(tmp_path: Path) -> None:
    members = {"xray": b"binary", "geosite.dat": b"geosite", "geoip.dat": b"geoip"}
    proc, dest = _run_extract(tmp_path, members)
    assert proc.returncode == 0, proc.stderr
    assert (dest / "xray").read_bytes() == members["xray"]
    assert (dest / "xray").stat().st_mode & 0o777 == 0o755
    for name in ("geosite.dat", "geoip.dat"):
        assert (dest / name).read_bytes() == members[name]
        assert (dest / name).stat().st_mode & 0o777 == 0o644


def test_extract_warns_when_dat_missing(tmp_path: Path) -> None:
    proc, dest = _run_extract(tmp_path, {"xray": b"binary"})
    assert proc.returncode == 0, proc.stderr
    assert (dest / "xray").exists()
    assert "geosite.dat" in proc.stderr
    assert "geoip.dat" in proc.stderr


def test_extract_fails_without_xray(tmp_path: Path) -> None:
    proc, _ = _run_extract(tmp_path, {"geosite.dat": b"geosite"})
    assert proc.returncode != 0
    assert "xray не найден" in proc.stderr
