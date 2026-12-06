"""Контракт API: status, ошибки, заглушки, права сокета, события watch."""

from __future__ import annotations

import json
import os
import socket
import stat
import threading
from pathlib import Path

import pytest

from omavpn_core import config, state as state_mod, vpn
from omavpn_core.api import STUB_METHODS, Api, JsonRpcServer
from omavpn_core.events import EventBus
from omavpn_core.jobs import JobManager


def rpc(socket_path: Path, method: str, params: dict | None = None) -> dict:
    request = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        request["params"] = params
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect(str(socket_path))
        client.sendall((json.dumps(request) + "\n").encode("utf-8"))
        raw = b""
        while not raw.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            raw += chunk
    return json.loads(raw.decode("utf-8"))


def raw_call(socket_path: Path, payload: bytes) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect(str(socket_path))
        client.sendall(payload)
        raw = b""
        while not raw.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            raw += chunk
    return json.loads(raw.decode("utf-8"))


@pytest.fixture
def agent(sandbox):
    """Поднять настоящее API на временном сокете в песочнице."""
    bus = EventBus()
    manager = JobManager(bus)
    api = Api(bus=bus, jobs=manager)
    server = JsonRpcServer(api, Path(os.environ["OMAVPN_ROOT"]) / "agent.sock")
    server.start()
    # rev>0: агент в реальной жизни пишет state первым тиком supervisor.
    state_mod.save_state(state_mod.initial_state())
    try:
        yield server
    finally:
        server.stop()


def test_status_get_snapshot_schema_and_intent(agent):
    config.save_settings({"desired_mode": "off", "quiet": False})

    response = rpc(agent.socket_path, "status.get")
    assert response["jsonrpc"] == "2.0"
    snapshot = response["result"]
    assert snapshot["schema"] == 2
    assert snapshot["rev"] > 0
    assert snapshot["intent"]["desired"] == "off"
    assert snapshot["intent"]["quiet"] is False

    same = rpc(agent.socket_path, "status.snapshot")["result"]
    assert same["schema"] == 2
    assert same["rev"] == snapshot["rev"]


def test_unknown_method_is_32601(agent):
    response = rpc(agent.socket_path, "vpn.teleport")
    assert "error" in response
    assert response["error"]["code"] == -32601
    assert "vpn.teleport" in response["error"]["message"]


def test_stub_methods_return_not_implemented(agent):
    assert "vpn.on" not in STUB_METHODS  # Ф2a: реализован в vpn.py
    assert "panic.disable_all" in STUB_METHODS
    for method in sorted(STUB_METHODS):
        result = rpc(agent.socket_path, method)["result"]
        assert result == {"ok": False, "error": "not_implemented"}, method


def test_invalid_json_and_bad_params(agent):
    parse_error = raw_call(agent.socket_path, b"{oops\n")
    assert parse_error["error"]["code"] == -32700

    bad_params = rpc(agent.socket_path, "status.get", [1, 2])
    assert bad_params["error"]["code"] == -32602

    no_job = rpc(agent.socket_path, "job.status", {})
    assert no_job["error"]["code"] == -32602

    unknown_job = rpc(agent.socket_path, "job.status", {"job_id": "j-999"})
    assert unknown_job["error"]["code"] == -32602


def test_socket_permissions(agent):
    socket_mode = stat.S_IMODE(agent.socket_path.stat().st_mode)
    dir_mode = stat.S_IMODE(agent.socket_path.parent.stat().st_mode)
    assert socket_mode == 0o600
    assert dir_mode == 0o700


def test_watch_sends_initial_state_then_events(agent):
    request = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "events.watch",
        "params": {"count": 2},
    }
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect(str(agent.socket_path))
        client.sendall((json.dumps(request) + "\n").encode("utf-8"))
        reader = client.makefile("rb")
        # Первое событие — начальный снапшот, его отправляет сам сервер;
        # после него подписка точно активна, можно генерировать событие.
        first = json.loads(reader.readline())
        agent.api.bus.emit({"type": "notice", "text": "тест"})
        second = json.loads(reader.readline())
        final = json.loads(reader.readline())
        reader.close()

    events = [first["params"], second["params"]]
    assert events[0]["type"] == "state"
    assert events[1]["type"] == "notice"
    assert final["id"] == 7
    assert final["result"]["count"] == 2


# --- VPN (Ф2a): методы идут в vpn.py, subprocess всегда подменён ----------


def test_vpn_profiles_returns_normalized_list(agent, monkeypatch):
    payload = json.dumps(
        {"ok": True, "profiles": [{"index": 0, "name": "Германия", "node_count": 3}]}
    )
    monkeypatch.setattr(vpn, "run_omavpn", lambda *a, **kw: (0, payload, ""))

    result = rpc(agent.socket_path, "vpn.profiles")["result"]
    assert result["ok"] is True
    assert result["profiles"] == [{"index": 0, "name": "Германия", "servers": 3}]


def test_vpn_on_calls_module_action(agent, monkeypatch):
    calls: list[str] = []

    def fake_on(**kwargs):
        calls.append("on")
        return {"ok": True, "state": "on", "via": "mock"}

    monkeypatch.setattr(vpn, "on", fake_on)
    result = rpc(agent.socket_path, "vpn.on")["result"]
    assert result == {"ok": True, "state": "on", "via": "mock"}
    assert calls == ["on"]


def test_vpn_best_returns_job_id_and_second_is_busy(agent, monkeypatch):
    gate = threading.Event()

    def fake_run(args, timeout=0, *, path=None):
        gate.wait(5)
        return 0, json.dumps({"ok": True, "best": {"profile_index": 0, "index": 1}}), ""

    monkeypatch.setattr(vpn, "run_omavpn", fake_run)
    try:
        first = rpc(agent.socket_path, "vpn.best")["result"]
        assert first["accepted"] is True
        assert first["job_id"].startswith("j-")

        second = rpc(agent.socket_path, "vpn.best")["result"]
        assert second["accepted"] is False
        assert second["reason"] == "busy"
        assert second["job_id"] == first["job_id"]
    finally:
        gate.set()
    assert agent.api.jobs.wait(first["job_id"], timeout=5)


def test_vpn_bad_params_are_32602(agent, monkeypatch):
    monkeypatch.setattr(vpn, "run_omavpn", lambda *a, **kw: (0, '{"ok": true}', ""))
    assert rpc(agent.socket_path, "vpn.mode", {"mode": "system"})["error"]["code"] == -32602
    assert rpc(agent.socket_path, "vpn.strict", {})["error"]["code"] == -32602
    assert rpc(agent.socket_path, "vpn.select", {})["error"]["code"] == -32602
    assert rpc(agent.socket_path, "vpn.subscription.set", {})["error"]["code"] == -32602
    assert rpc(agent.socket_path, "vpn.teleport")["error"]["code"] == -32601


def test_vpn_subscription_get_and_set_via_api(agent, monkeypatch):
    monkeypatch.delenv("OMAVPN_SUB_URL", raising=False)
    empty = rpc(agent.socket_path, "vpn.subscription.get")["result"]
    assert empty["ok"] is True and empty["url"] == ""

    saved = rpc(
        agent.socket_path, "vpn.subscription.set", {"url": "https://sub.example.com/x"}
    )["result"]
    assert saved["ok"] is True and saved["changed"] is True

    current = rpc(agent.socket_path, "vpn.subscription.get")["result"]
    assert current["url"] == "https://sub.example.com/x"

    bad = rpc(
        agent.socket_path, "vpn.subscription.set", {"url": "ftp://sub.example.com/x"}
    )["result"]
    assert bad["ok"] is False
    assert current["file"] and Path(current["file"]).read_text(encoding="utf-8") == (
        "https://sub.example.com/x\n"
    )
