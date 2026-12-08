"""Журнал действий: нормализация, дедуп, окно 2 часа, лимит 60."""

from __future__ import annotations

import json
import time

from omavpn_core.activity import (
    LIMIT,
    WINDOW_SECONDS,
    ActivityJournal,
    merge_entries,
    normalize_entry,
)


def test_normalize_rejects_garbage():
    assert normalize_entry(None) is None
    assert normalize_entry({"ts": 0, "text": "нет времени"}) is None
    assert normalize_entry({"ts": 100, "text": "  "}) is None
    assert normalize_entry({"ts": 100, "text": "  поднял\n tg-ws  "}) == {
        "ts": 100,
        "kind": "guard",
        "text": "поднял tg-ws",
    }


def test_merge_deduplicates_exact_records():
    existing = [{"ts": 1000, "kind": "heal", "text": "поднят tg-ws-proxy"}]
    incoming = [
        {"ts": 1000, "kind": "heal", "text": "поднят tg-ws-proxy"},
        {"ts": 1000, "kind": "heal", "text": "поднят tg-ws-proxy"},
        {"ts": 1001, "kind": "heal", "text": "поднят tg-ws-proxy"},
    ]

    rows = merge_entries(existing, incoming, now=1100)

    assert len(rows) == 2
    assert rows[0]["ts"] == 1001


def test_merge_keeps_only_two_hour_window():
    now = 10_000
    rows = merge_entries(
        [
            {"ts": now - 60, "kind": "heal", "text": "свежая"},
            {"ts": now - WINDOW_SECONDS + 10, "kind": "heal", "text": "на границе"},
            {"ts": now - WINDOW_SECONDS - 10, "kind": "heal", "text": "старая"},
            {"ts": now + 500, "kind": "heal", "text": "из будущего"},
        ],
        [],
        now=now,
    )

    assert [row["text"] for row in rows] == ["свежая", "на границе"]


def test_merge_caps_at_sixty_newest():
    now = 20_000
    incoming = [
        {"ts": now - index, "kind": "guard", "text": f"запись {index}"}
        for index in range(1, LIMIT + 11)
    ]

    rows = merge_entries([], incoming, now=now)

    assert len(rows) == LIMIT
    assert rows[0]["text"] == "запись 1"
    assert rows[-1]["text"] == f"запись {LIMIT}"


def test_journal_reads_guard_log_and_cache(sandbox):
    moment = time.time()
    guard_dir = sandbox / ".local" / "state" / "omavpn-guard"
    guard_dir.mkdir(parents=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(moment - 120))
    (guard_dir / "guard.log").write_text(
        f"{stamp} перезапустил tg-ws-proxy\n"
        f"{stamp} аудит маршрутов: всё на месте\n",
        encoding="utf-8",
    )
    cache = sandbox / ".cache" / "omavpn"
    cache.mkdir(parents=True)
    (cache / "updates.json").write_text(
        json.dumps({"checked": moment - 60, "verdict": "ok"}), encoding="utf-8"
    )

    journal = ActivityJournal(clock=lambda: moment)
    rows = journal.collect()

    kinds = {row["kind"] for row in rows}
    assert kinds == {"heal", "route", "update"}
    assert any("tg-ws-proxy" in row["text"] for row in rows)
    assert all(row["ts"] >= moment - WINDOW_SECONDS for row in rows)
    # Повторный сбор не плодит дубликаты.
    again = journal.collect()
    assert len(again) == len(rows)


def test_journal_survives_restart_via_state(sandbox):
    moment = time.time()
    state_dir = sandbox / ".local" / "state" / "omavpn"
    state_dir.mkdir(parents=True)
    previous = [{"ts": int(moment - 30), "kind": "heal", "text": "запись прошлого запуска"}]
    (state_dir / "state.json").write_text(
        json.dumps({"schema": 2, "activity": previous}), encoding="utf-8"
    )

    journal = ActivityJournal(clock=lambda: moment)
    rows = journal.collect()

    assert rows and rows[0]["text"] == "запись прошлого запуска"


def test_guard_that_did_nothing_is_not_a_heal(sandbox):
    from omavpn_core import history, paths

    moment = time.time()
    guard_dir = paths.state_dir().parent / "omavpn-guard"
    guard_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(moment - 60))
    (guard_dir / "guard.log").write_text(
        f"{stamp} сервисы заработали сами — VPN не трогаю\n", encoding="utf-8"
    )

    journal = ActivityJournal(clock=lambda: moment)
    rows = journal.collect()

    assert rows and rows[0]["kind"] == "guard"
    assert history.summary(activity=rows, hours=24, now=moment)["heals"] == 0


def test_skipped_heal_messages_are_not_heals(sandbox):
    from omavpn_core import history, paths

    moment = time.time()
    guard_dir = paths.state_dir().parent / "omavpn-guard"
    guard_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(moment - 60))
    (guard_dir / "guard.log").write_text(
        f"{stamp} omavpn heal на паузе (не чаще раза в 10 мин) — иду дальше\n"
        f"{stamp} omavpn heal: VPN выключен и не запущен\n",
        encoding="utf-8",
    )

    journal = ActivityJournal(clock=lambda: moment)
    rows = journal.collect()

    assert {row["kind"] for row in rows} == {"guard"}
    assert history.summary(activity=rows, hours=24, now=moment)["heals"] == 0
