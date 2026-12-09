"""subscription ask: скрытый ввод, который не утекает в вывод и логи.

URL подписки — секрет: он не должен появляться в stdout/stderr, в argv
процесса и в тексте ошибки. Тесты подменяют чтение с /dev/tty (реальный
терминал в CI не нужен) и проверяют ровно это; отдельный тест поднимает pty и
убеждается, что эхо ввода выключено.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "bin" / "omavpn"

URL = "https://sub.example.com/token-SECRET-123"


def _load_cli():
    """Загрузить bin/omavpn как модуль (скрипт безопасен: main под __main__)."""
    loader = importlib.machinery.SourceFileLoader("omavpn_cli_ask", str(CLI))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _run(cli, argv):
    """main() на ошибке делает sys.exit — возвращаем код, как оболочка."""
    try:
        return cli.main(argv)
    except SystemExit as exc:  # noqa: PERF203 — так CLI сообщает об ошибке
        return int(exc.code or 0)


def _subscription_file(root: Path) -> Path:
    return root / ".config" / "omavpn" / "subscription"


def test_ask_saves_url_without_printing_it(sandbox, monkeypatch, capsys):
    cli = _load_cli()
    monkeypatch.setattr(cli, "_read_subscription_url", lambda: URL)
    monkeypatch.setattr(cli, "update_sub", lambda: [])
    monkeypatch.setattr(cli, "is_on", lambda: False)

    assert _run(cli, ["--json", "subscription", "ask"]) == 0
    captured = capsys.readouterr()

    assert URL not in captured.out
    assert URL not in captured.err
    payload = json.loads(captured.out)
    assert "url" not in payload and "previous" not in payload
    path = _subscription_file(sandbox)
    assert path.read_text(encoding="utf-8").strip() == URL
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_ask_redacts_url_from_download_error(sandbox, monkeypatch, capsys):
    cli = _load_cli()
    monkeypatch.setattr(cli, "_read_subscription_url", lambda: URL)

    def boom():
        raise RuntimeError(f"провайдер не ответил: {URL}")

    monkeypatch.setattr(cli, "update_sub", boom)

    assert _run(cli, ["subscription", "ask"]) == 1
    captured = capsys.readouterr()
    text = captured.out + captured.err

    assert URL not in text
    assert "‹URL подписки›" in text
    assert not _subscription_file(sandbox).exists()


def test_ask_without_terminal_saves_nothing(sandbox, monkeypatch, capsys):
    cli = _load_cli()

    def no_tty():
        raise OSError("no tty")

    monkeypatch.setattr(cli, "_open_tty", no_tty)

    assert _run(cli, ["subscription", "ask"]) == 1
    captured = capsys.readouterr()
    text = (captured.out + captured.err).lower()
    assert not _subscription_file(sandbox).exists()
    assert "терминал" in text or "terminal" in text


def test_ask_empty_input_is_skip(sandbox, monkeypatch, capsys):
    cli = _load_cli()
    monkeypatch.setattr(cli, "_read_subscription_url", lambda: "")
    called = {"update": False}

    def update():
        called["update"] = True
        return []

    monkeypatch.setattr(cli, "update_sub", update)

    assert _run(cli, ["subscription", "ask"]) == 1
    assert not called["update"], "пустой ввод не должен ходить в сеть"
    assert not _subscription_file(sandbox).exists()


def test_ask_never_echoes_on_a_real_tty(sandbox):
    """Настоящий pty: ввод не отражается в выводе терминала (эхо выключено)."""
    import pty
    import select
    import sys
    import time

    pid, fd = pty.fork()
    if pid == 0:  # потомок: настоящий CLI с pty как управляющим терминалом
        os.environ["OMAVPN_ROOT"] = str(sandbox)
        os.environ["OMAVPN_ASK_TIMEOUT"] = "20"
        os.execvp(sys.executable, [sys.executable, str(CLI), "subscription", "ask"])
    output = b""
    sent = False
    deadline = time.time() + 10
    try:
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready:
                if os.waitpid(pid, os.WNOHANG) != (0, 0):
                    break
                continue
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
            if not sent and "пропустить" in output.decode("utf-8", "replace"):
                time.sleep(0.2)
                os.write(fd, URL.encode() + b"\n")
                sent = True
                deadline = time.time() + 5
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass

    text = output.decode("utf-8", "replace")
    assert sent, f"не дождались приглашения: {text!r}"
    assert URL not in text, "введённый URL отразился в терминале"
