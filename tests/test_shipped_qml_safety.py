"""Поставляемый QML не скачивает и не запускает код сам.

Легаси `shell-plugin/bypass-status/Panel.qml` умел `bash -lc` + curl с
raw.githubusercontent.com и запускал скачанный omavpn-updater. Этот файл удалён;
тест сторожит, чтобы загрузка не вернулась в тот набор QML, который реально
копируется в ~/.config/omarchy/plugins (install.sh и update_widget).
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN = REPO_ROOT / "shell-plugin" / "bypass-status"
INSTALL = REPO_ROOT / "install.sh"

# Исполняемая загрузка/запуск из сети, которых в поставляемом QML быть не должно.
FORBIDDEN_MARKERS = ("bash -lc", "raw.githubusercontent.com", "omavpn-updater")


def _shipped_qml() -> list[Path]:
    files = [PLUGIN / "PanelV4.qml"]
    for sub in ("components", "pages"):
        files.extend(sorted((PLUGIN / sub).glob("*.qml")))
    return files


def test_shipped_qml_has_no_runtime_download_or_shell_launch():
    assert _shipped_qml(), "не найдены поставляемые QML-файлы"
    offenders = []
    for path in _shipped_qml():
        text = path.read_text(encoding="utf-8")
        for marker in FORBIDDEN_MARKERS:
            if marker in text:
                offenders.append(f"{path.relative_to(REPO_ROOT)}: {marker}")
    assert not offenders, "в поставляемом QML осталась загрузка/запуск: " + ", ".join(offenders)


def test_legacy_panel_is_gone_and_install_sh_does_not_copy_it():
    assert not (PLUGIN / "Panel.qml").exists(), "легаси Panel.qml вернулся в дерево"
    text = INSTALL.read_text(encoding="utf-8")
    assert "PanelV4.qml" in text, "install.sh должен ставить PanelV4.qml"
    assert "Panel.qml" not in text, "install.sh не должен упоминать/копировать легаси Panel.qml"


def test_manifest_entry_point_exists_in_shipped_tree():
    manifest = json.loads((REPO_ROOT / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest["entryPoints"]["barWidget"]
    assert entry == "PanelV4.qml"
    assert (PLUGIN / entry).is_file(), f"входа {entry} нет в shell-plugin/bypass-status"


def test_both_preset_switches_report_pending_apply():
    """Главная и Настройки одинаково сообщают, что сценарий ждёт перезапуска.

    API отвечает ``pending_apply``/``requires_restart``, когда живой TUN ещё
    работает по прежней конфигурации. Оба обработчика обязаны показать это,
    а не подтверждать смену маршрута.
    """
    handlers = {
        "pages/SettingsPage.qml": "function applyPreset",
        "components/PresetChips.qml": "function apply",
    }
    for rel, marker in handlers.items():
        text = (PLUGIN / rel).read_text(encoding="utf-8")
        start = text.index(marker)
        block = text[start:text.index("\n  }", start)]
        assert "pending_apply" in block, f"{rel}: нет проверки pending_apply"
        assert "requires_restart" in block, f"{rel}: нет проверки requires_restart"
        assert "применится при перезапуске VPN" in block, rel
        assert "» применён" in block, rel
