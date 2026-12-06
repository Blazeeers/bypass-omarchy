"""install.sh: готовность агента проверяется повтором status до дедлайна.

Функции извлекаются из install.sh текстом: запускать весь установщик в тесте
нельзя — он трогает систему. Проверяем именно логику повтора и дедлайн.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _functions() -> str:
    text = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    start = text.find("agent_status() {")
    wait = text.find("wait_agent_ready() {")
    assert start != -1 and wait != -1, "в install.sh нет agent_status/wait_agent_ready"
    end = text.find("\n}\n", wait)
    assert end != -1, "не найден конец wait_agent_ready"
    return text[start:end + 3]


def _run(tmp_path: Path, body: str, timeout: float = 20) -> tuple[int, float, str]:
    counter = tmp_path / "calls"
    ctl = tmp_path / "omavpnctl"
    ctl.write_text(
        "#!/usr/bin/env bash\n"
        f'count=$(( $(cat "{counter}" 2>/dev/null || echo 0) + 1 ))\n'
        f'printf "%s" "$count" > "{counter}"\n'
        + body,
        encoding="utf-8",
    )
    ctl.chmod(0o755)
    script = (
        f'LOCAL_BIN="{tmp_path}"\n'
        + _functions()
        + "\nwait_agent_ready "
        + str(timeout)
        + "\n"
    )
    started = time.monotonic()
    proc = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=timeout + 15
    )
    elapsed = time.monotonic() - started
    return proc.returncode, elapsed, counter.read_text() if counter.exists() else "0"


def test_wait_agent_ready_retries_until_status_answers(tmp_path):
    """Первые две попытки — отказ, третья отвечает: ждём, а не падаем сразу."""
    code, elapsed, calls = _run(tmp_path, 'if [ "$count" -lt 3 ]; then exit 1; fi\nexit 0\n')
    assert code == 0, "повтор status не дождался ответа"
    assert int(calls) == 3
    assert elapsed < 10, f"ожидание вышло за разумный предел: {elapsed:.1f} с"


def test_wait_agent_ready_honours_deadline(tmp_path):
    """Нет ответа — функция возвращает отказ после дедлайна, а не висит."""
    code, elapsed, calls = _run(tmp_path, "exit 1\n", timeout=2)
    assert code != 0, "без ответа status готовность не должна подтверждаться"
    assert elapsed >= 1.0, f"дедлайн 2 с завершился слишком рано: {elapsed:.1f} с"
    assert int(calls) >= 2, "должен быть повтор, а не одна попытка"


def _readiness_functions() -> str:
    text = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    start = text.find("readiness() {")
    func = text.find("install_result_code() {")
    assert start != -1 and func != -1, "в install.sh нет readiness-функций"
    end = text.find("\n", func)
    assert end != -1
    return text[start:end + 1]


@pytest.mark.parametrize(
    ("agent_fail", "panel_fail", "rc"),
    [("агент", "", 1), ("", "панель", 1), ("", "", 0)],
)
def test_readiness_matrix(agent_fail, panel_fail, rc):
    """VPN-таймеры — всегда; autostart и rc — только при полной готовности."""
    script = (
        "RUNTIME_OK=1\n"
        + _readiness_functions()
        + '\nreadiness "$AGENT_FAIL" "$PANEL_FAIL"\n'
        + "vpn_timers_ready; echo timers:$?\n"
        + "autostart_ready; echo autostart:$?\n"
        + "install_result_code; echo rc:$?\n"
    )
    env = dict(os.environ, AGENT_FAIL=agent_fail, PANEL_FAIL=panel_fail)
    proc = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
    lines = dict(line.split(":", 1) for line in proc.stdout.strip().splitlines())

    assert lines["timers"] == "0", "VPN-таймеры не зависят от панели/агента"
    assert lines["autostart"] == ("0" if rc == 0 else "1")
    assert lines["rc"] == str(rc)


def test_install_gates_timers_and_autostart():
    text = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    assert text.count("if vpn_timers_ready; then") >= 4
    assert "if autostart_ready; then" in text
    assert "if ! install_result_code; then" in text
