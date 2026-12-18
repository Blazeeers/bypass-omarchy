"""Профиль диагностики: атомарный снимок, маскировка секретов, пробы сокета.

Профиль должен работать без агента и без сети, переживать недоступный сокет и
не тащить в архив подписку/конфиги ядра. Проверяем это на песочнице:
никаких живых команд — runner подменён, системные файлы читаются только из
``OMAVPN_ROOT``.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from omavpn_core import paths, profile_snapshot

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "bin" / "omavpn-profile"
ROOT_CLI = REPO_ROOT / "omavpn-profile"


def _fake_runner(outputs: dict[str, str] | None = None, rc: int = 0):
    table = dict(outputs or {})

    def run(argv: list[str], timeout: float):
        key = " ".join(argv)
        return SimpleNamespace(
            returncode=rc,
            stdout=table.get(key, ""),
            stderr="",
        )

    return run


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _all_bundle_text(directory: Path) -> str:
    parts: list[str] = []
    for item in sorted(directory.rglob("*")):
        if item.is_file():
            parts.append(item.read_text(encoding="utf-8", errors="replace"))
    archive = directory.with_name(directory.name + ".tar.gz")
    if archive.is_file():
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar.getmembers():
                if member.isfile():
                    handle = tar.extractfile(member)
                    if handle is not None:
                        parts.append(handle.read().decode("utf-8", "replace"))
    return "\n".join(parts)


def test_capture_default_location_summary_manifest_and_modes(sandbox: Path) -> None:
    now = 1_700_000_000.0
    _write(
        paths.state_path(sandbox),
        json.dumps(
            {
                "schema": 2,
                "rev": 7,
                "updated": now - 3,
                "vpn": {"state": "on", "mode": "tun", "tun_iface": "omavpn0"},
                "zapret": {"active": False, "service": "inactive"},
                "health": {"level": "ok", "summary": "всё хорошо", "stale": False},
                "net": {"iface": "enu1c2", "key": "wifi-Wired_connection_1"},
                "activity": [{"ts": now - 10, "kind": "guard", "text": "всё в порядке"}],
            },
            ensure_ascii=False,
        ),
    )
    _write(paths.settings_path(sandbox), json.dumps({"desired_mode": "vpn"}))
    _write(paths.state_dir(sandbox) / "agent.log", "старт агента\n")

    result = profile_snapshot.capture(
        sandbox,
        label="before wifi!",
        now=now,
        runner=_fake_runner(),
        include_system=False,
    )

    directory = Path(result["directory"])
    assert directory == paths.state_dir(sandbox) / "profiles" / "20231114T221320Z-before-wifi"
    assert directory.is_dir()
    assert result["kind"] == profile_snapshot.KIND
    assert result["schema"] == profile_snapshot.PROFILE_SCHEMA
    assert result["label"] == "before-wifi"
    assert result["network_used"] is False
    assert result["secrets_read"] is False

    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == profile_snapshot.KIND
    assert manifest["file_count"] == len(manifest["files"]) + 1
    assert {row["path"] for row in manifest["files"]} >= {
        "summary.txt", "system.json", "agent.json", "report.json",
        "files.json", "network.json", "services.json",
    }
    for row in manifest["files"]:
        file = directory / row["path"]
        assert file.is_file()
        assert file.stat().st_size == row["size"]
        assert len(row["sha256"]) == 64

    summary = (directory / "summary.txt").read_text(encoding="utf-8")
    assert "Профиль диагностики omavpn" in summary
    assert "RPC jobs.list: ошибка" in summary
    assert "vpn: state=on" in summary
    assert "before-wifi" in summary

    # Каталог и файлы закрыты от других пользователей; архив рядом и latest.
    assert (directory.stat().st_mode & 0o777) == 0o700
    assert ((directory / "summary.txt").stat().st_mode & 0o777) == 0o600
    archive = directory.with_name(directory.name + ".tar.gz")
    assert archive.is_file()
    assert (archive.stat().st_mode & 0o777) == 0o600
    latest = directory.parent / "latest"
    assert latest.is_symlink()
    assert os.readlink(latest) == directory.name


def test_capture_output_and_refuses_existing_destination(sandbox: Path, tmp_path: Path) -> None:
    dest = tmp_path / "my-profile"
    first = profile_snapshot.capture(
        sandbox,
        output=dest,
        runner=_fake_runner(),
        include_system=False,
        link_latest=False,
    )
    assert Path(first["directory"]) == dest
    assert Path(first["archive"]) == tmp_path / "my-profile.tar.gz"
    assert first["latest"] == ""

    with pytest.raises(profile_snapshot.ProfileError):
        profile_snapshot.capture(
            sandbox,
            output=dest,
            runner=_fake_runner(),
            include_system=False,
        )
    (tmp_path / "existing-dir").mkdir()
    with pytest.raises(profile_snapshot.ProfileError):
        profile_snapshot.capture(
            sandbox,
            output=tmp_path / "existing-dir",
            runner=_fake_runner(),
            include_system=False,
        )
    # Архив-конфликт не должен оставить каталог-полуфабрикат.
    (tmp_path / "only-archive.tar.gz").write_text("x", encoding="utf-8")
    with pytest.raises(profile_snapshot.ProfileError):
        profile_snapshot.capture(
            sandbox,
            output=tmp_path / "only-archive",
            runner=_fake_runner(),
            include_system=False,
        )
    assert not (tmp_path / "only-archive").exists()


def test_capture_scrubs_secrets_and_never_copies_sensitive_files(sandbox: Path, tmp_path: Path) -> None:
    uuid = "11111111-2222-3333-4444-555555555555"
    link = f"vless://{uuid}@host.example:443?publicKey=SECRETPBK&sid=abcd#node"
    secret = "https://sub.example/secret-token"
    leak = "LEAKME_DO_NOT_COPY_12345"
    for path in (
        paths.state_path(sandbox),
        paths.history_path(sandbox),
        paths.state_dir(sandbox) / "agent.log",
        paths.config_dir(sandbox) / "route_overrides.json",
        paths.cache_dir(sandbox) / "health.json",
    ):
        if path.suffix == ".json":
            _write(path, json.dumps({
                "updated": time.time(),
                "last_error": link,
                "note": f"uuid={uuid} publicKey=SECRETPBK subscription={secret}",
                "activity": [{"ts": 1, "kind": "error", "text": link}],
            }))
        else:
            _write(path, f"ошибка: {link}\npublicKey=SECRETPBK\n")
    _write(paths.settings_path(sandbox), json.dumps({
        "desired_mode": "vpn",
        "note": link,
        "subscription": secret,
    }))
    # Эти файлы принципиально не читаются, даже если в них лежит маркер.
    _write(paths.subscription_path(sandbox), leak)
    _write(paths.cache_dir(sandbox) / "sub.json", json.dumps({"servers": [leak], "url": secret}))
    _write(paths.state_dir(sandbox) / "singbox.json", json.dumps({"outbounds": [{"password": leak}]}))
    _write(paths.state_dir(sandbox) / "xray.json", json.dumps({"privateKey": leak}))

    result = profile_snapshot.capture(
        sandbox,
        output=tmp_path / "scrubbed",
        runner=_fake_runner(),
        include_system=False,
        link_latest=False,
    )
    text = _all_bundle_text(Path(result["directory"]))
    for canary in (uuid, "SECRETPBK", "publicKey", "vless://", "secret-token", leak):
        assert canary not in text, canary

    inventory = json.loads((Path(result["directory"]) / "files.json").read_text())
    excluded = {
        row["label"]: row for row in inventory["inventory"]
        if row["label"] in {"subscription", "cache-sub.json", "state-singbox.json", "state-xray.json"}
    }
    assert set(excluded) == {
        "subscription", "cache-sub.json", "state-singbox.json", "state-xray.json",
    }
    assert all(row["content_read"] is False for row in excluded.values())


def test_ps_all_has_no_args_and_ps_omavpn_scrubs_secrets(
    sandbox: Path, tmp_path: Path,
) -> None:
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJl"
    password = "hunter2"
    header = (
        "    PID    PPID ELAPSED STAT %CPU %MEM WCHAN                    COMMAND\n"
    )
    outputs = {
        "ps -eo pid,ppid,etimes,stat,pcpu,pmem,wchan:24,comm --sort=pid": (
            header
            + "   1234       1     100 Sl   0.1  0.2 -                        omavpn-agent\n"
            + "   2222       1     100 S    0.0  0.1 -                        curl\n"
        ),
        "ps -eo pid,ppid,etimes,stat,pcpu,pmem,wchan:24,args --sort=pid": (
            header
            + "   1234       1     100 Sl   0.1  0.2 -                        "
              "python3 /home/user/.local/bin/omavpn-agent --verbose\n"
            + "   3333       1     100 S    0.0  0.1 -                        "
              "sing-box run -c /tmp/singbox.json\n"
            + "   4444       1     100 S    0.0  0.1 -                        "
              "bash /usr/local/bin/zapret2-strategy run\n"
            + "   2222       1     100 S    0.0  0.1 -                        "
              f"curl -H 'Authorization: Bearer {jwt}' --password {password} "
              "https://example.test/path\n"
            + "   5555       1     100 S    0.0  0.1 -                        "
              f"bash -lc 'curl --password {password} https://example.test'\n"
        ),
    }
    result = profile_snapshot.capture(
        sandbox,
        output=tmp_path / "ps-profile",
        runner=_fake_runner(outputs),
        include_system=True,
        link_latest=False,
    )
    directory = Path(result["directory"])
    ps_all = (directory / "commands" / "ps_all.txt").read_text(encoding="utf-8")
    ps_omavpn = (directory / "commands" / "ps_omavpn.txt").read_text(encoding="utf-8")
    assert "omavpn-agent" in ps_all and "curl" in ps_all
    assert "hunter2" not in ps_all and "eyJ" not in ps_all
    for visible in ("omavpn-agent --verbose", "sing-box run", "zapret2-strategy run"):
        assert visible in ps_omavpn, ps_omavpn
    assert "curl" not in ps_omavpn
    text = _all_bundle_text(directory)
    assert password not in text
    assert jwt not in text
    assert "eyJ" not in text
    # Локальная маскировка профиля ловит то, что не ловит support._scrub_text.
    masked = profile_snapshot._scrub_text(
        f"Authorization: Bearer {jwt} --password {password} -p{password}"
    )
    assert jwt not in masked and password not in masked
    assert "Bearer [скрыто]" in masked


def test_capture_with_fake_system_commands_collects_network_and_services(sandbox: Path) -> None:
    now = 1_700_000_000.0
    _write(paths.state_path(sandbox), json.dumps({
        "updated": now, "rev": 1,
        "vpn": {"state": "on", "mode": "tun", "tun_iface": "omavpn0"},
        "zapret": {"active": False},
        "health": {"level": "ok"},
        "net": {"iface": "enu1c2", "key": "wifi-Wired_connection_1", "ssid": ""},
    }))
    outputs = {
        "ip -j link": json.dumps([
            {"ifname": "enu1c2", "operstate": "UP", "flags": ["UP"], "mtu": 1500},
            {"ifname": "wlan0", "operstate": "UP", "flags": ["UP"], "mtu": 1500},
        ]),
        "ip -j addr": json.dumps([{"ifname": "enu1c2", "addr_info": []}]),
        "ip -j route show default": json.dumps([
            {"dev": "enu1c2", "gateway": "192.0.2.1", "metric": 100},
        ]),
        "ip -j route show table all": json.dumps([{"dst": "default", "dev": "enu1c2"}]),
        "ip -j rule": json.dumps([{"priority": 0, "table": "local"}]),
        "ss -H -xpn": (
            "u_str ESTAB 0 0 /run/user/1000/omavpn/agent.sock 1 * 2 "
            'users:(("python3",pid=42,fd=9))\n'
        ),
        "ss -H -xlnp": (
            "u_str LISTEN 0 16 /run/user/1000/omavpn/agent.sock 3 * 0 "
            'users:(("python3",pid=42,fd=4))\n'
        ),
        "systemctl --user show omavpn-agent.service --property=" + profile_snapshot._UNIT_PROPS:
            "LoadState=loaded\nActiveState=active\nSubState=running\nMainPID=42\n",
    }
    result = profile_snapshot.capture(
        sandbox,
        output=Path(os.environ["OMAVPN_ROOT"]) / "out-profile",
        now=now,
        runner=_fake_runner(outputs),
        link_latest=False,
    )
    directory = Path(result["directory"])
    network = json.loads((directory / "network.json").read_text())
    assert network["collected"] is True
    assert network["default_routes_v4"] == [
        {"dev": "enu1c2", "gateway": "192.0.2.1", "metric": 100}
    ]
    assert network["routes_all_count"] == 1
    agent = json.loads((directory / "agent.json").read_text())
    assert any("agent.sock" in line for line in agent["ss_agent_lines"])
    summary = (directory / "summary.txt").read_text()
    assert "default v4: dev=enu1c2 via=192.0.2.1 metric=100" in summary
    assert "Соединения на сокет (ss): LISTEN=1, ESTAB=1" in summary
    assert (directory / "commands" / "ip_link_json.txt").is_file()
    index = json.loads((directory / "commands" / "_index.json").read_text())
    assert any(row["label"] == "ip_link_json" for row in index["commands"])


def test_rpc_probe_and_capture_see_live_socket_agent(sandbox: Path) -> None:
    runtime = paths.runtime_dir(sandbox)
    runtime.mkdir(parents=True, exist_ok=True)
    sock_path = runtime / "agent.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(sock_path))
    listener.listen(8)
    listener.settimeout(5.0)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            with conn:
                reader = conn.makefile("rb")
                while True:
                    raw = reader.readline()
                    if not raw:
                        break
                    request = json.loads(raw.decode())
                    if request["method"] == "jobs.list":
                        payload = {"jsonrpc": "2.0", "id": request["id"],
                                   "result": {"jobs": []}}
                    else:
                        payload = {"jsonrpc": "2.0", "id": request["id"],
                                   "result": {"ok": True, "rev": 3, "vpn": {"state": "on"}}}
                    conn.sendall((json.dumps(payload) + "\n").encode())

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    try:
        probe = profile_snapshot._rpc_probe(sock_path, "jobs.list")
        assert probe["ok"] is True
        assert probe["connect_ms"] >= 0
        assert probe["response"]["result"] == {"jobs": []}

        result = profile_snapshot.capture(
            sandbox,
            label="live-socket",
            runner=_fake_runner(),
            include_system=False,
        )
        directory = Path(result["directory"])
        agent = json.loads((directory / "agent.json").read_text())
        assert agent["probes"]["jobs.list"]["ok"] is True
        assert agent["probes"]["status.snapshot"]["ok"] is True
        assert agent["rpc_status_file"] == "agent/status.rpc.json"
        status = json.loads((directory / "agent" / "status.rpc.json").read_text())
        assert status["result"]["rev"] == 3
        summary = (directory / "summary.txt").read_text()
        assert "RPC jobs.list: ok" in summary
        assert "Живой статус по RPC: agent/status.rpc.json" in summary
    finally:
        stop.set()
        listener.close()
        worker.join(timeout=2)


def test_cli_profile_writes_bundle_without_system_commands(sandbox: Path, tmp_path: Path) -> None:
    dest = tmp_path / "cli-profile"
    env = os.environ.copy()
    env["OMAVPN_ROOT"] = str(sandbox)
    proc = subprocess.run(
        [
            sys.executable, str(CLI),
            "--output", str(dest),
            "--label", "cli-check",
            "--no-system",
            "--quiet",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == str(dest)
    assert (dest / "manifest.json").is_file()
    assert (dest / "summary.txt").is_file()
    assert (tmp_path / "cli-profile.tar.gz").is_file()
    manifest = json.loads((dest / "manifest.json").read_text())
    assert manifest["command_count"] == 0
    assert manifest["label"] == "cli-check"

    ctl_help = subprocess.run(
        [sys.executable, str(REPO_ROOT / "bin" / "omavpnctl"), "profile", "--help"],
        capture_output=True,
        text=True,
        timeout=15,
        env=env,
    )
    assert ctl_help.returncode == 0
    assert "--label" in ctl_help.stdout


def test_root_wrapper_runs_straight_from_checkout(sandbox: Path, tmp_path: Path) -> None:
    assert ROOT_CLI.is_file()
    assert os.access(ROOT_CLI, os.X_OK)
    dest = tmp_path / "root-cli-profile"
    env = os.environ.copy()
    env["OMAVPN_ROOT"] = str(sandbox)
    proc = subprocess.run(
        [str(ROOT_CLI), "--output", str(dest), "--no-system", "--quiet"],
        capture_output=True,
        text=True,
        timeout=15,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == str(dest)
    assert (dest / "manifest.json").is_file()
    assert (dest / "summary.txt").is_file()


def test_install_and_uninstall_ship_profile_script() -> None:
    install = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    uninstall = (REPO_ROOT / "uninstall.sh").read_text(encoding="utf-8")
    assert '"$HERE/bin/omavpn-profile"' in install
    assert '"$STAGE_BIN/omavpn-profile"' in install
    assert '"$LOCAL_BIN/omavpn-profile"' in install
    assert 'omavpn-profile"' in uninstall
