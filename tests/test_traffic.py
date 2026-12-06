"""Сэмплер трафика: скорость, EWMA, ring buffer и защита от сброса счётчиков."""

from __future__ import annotations

from omavpn_core.traffic import CAPACITY, TrafficSampler, read_netdev_counters


def test_two_samples_give_positive_rate_and_growing_series():
    sampler = TrafficSampler("omavpn0")
    first = sampler.sample((1000, 100), now=100.0)
    second = sampler.sample((3000, 500), now=101.0)

    assert first["rx"] == 0 and first["tx"] == 0
    assert first["rx_total"] == 1000 and first["tx_total"] == 100
    assert second["rx"] > 0
    assert second["tx"] > 0
    assert len(second["series"]) == 2
    assert second["series"][-1][0] == 101
    assert second["rx_total"] == 3000 and second["tx_total"] == 500
    assert second["iface"] == "omavpn0"


def test_ewma_smooths_instant_rate():
    sampler = TrafficSampler("omavpn0", alpha=0.5)
    sampler.sample((0, 0), now=100.0)
    second = sampler.sample((1000, 0), now=101.0)      # мгновенно 1000 Б/с
    third = sampler.sample((2000, 0), now=102.0)       # снова 1000 Б/с

    assert second["rx"] == 500                          # 0.5 · 1000
    assert third["rx"] == 750                           # 0.5 · 1000 + 0.5 · 500


def test_series_capped_at_capacity():
    sampler = TrafficSampler("omavpn0")
    for index in range(CAPACITY + 10):
        sampler.sample((index * 1000, index * 100), now=100.0 + index)

    snapshot = sampler.snapshot()
    assert len(snapshot["series"]) == CAPACITY
    # Хранится хвост: первая точка соответствует 10-му замеру.
    assert snapshot["series"][0][0] == 110
    assert snapshot["series"][-1][0] == 100 + CAPACITY + 9


def test_counter_reset_does_not_go_negative():
    sampler = TrafficSampler("omavpn0", alpha=1.0)
    sampler.sample((5000, 5000), now=100.0)
    after_down = sampler.sample((0, 0), now=101.0)      # TUN пересоздали
    after_up = sampler.sample((100, 100), now=102.0)

    assert after_down["rx"] == 0 and after_down["tx"] == 0
    assert after_up["rx"] == 100 and after_up["tx"] == 100
    assert all(point[1] >= 0 and point[2] >= 0 for point in after_up["series"])


def test_read_netdev_counters_parses_interface(tmp_path):
    proc = tmp_path / "net-dev"
    proc.write_text(
        "Inter-|   Receive                                                |  Transmit\n"
        " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets\n"
        "    lo: 100 0 0 0 0 0 0 0 200 0 0 0 0 0 0 0\n"
        "omavpn0: 4096 10 0 0 0 0 0 0 1024 5 0 0 0 0 0 0\n",
        encoding="utf-8",
    )

    assert read_netdev_counters("omavpn0", str(proc)) == (4096, 1024)
    assert read_netdev_counters("missing", str(proc)) is None
    assert read_netdev_counters("omavpn0", str(tmp_path / "nope")) is None


def test_sample_without_reader_reports_zero_when_iface_absent(tmp_path):
    sampler = TrafficSampler("omavpn0", reader=lambda iface: None)
    point = sampler.sample(now=10.0)

    assert point["rx"] == 0 and point["tx"] == 0
    assert point["rx_total"] == 0
    assert point["series"] == [[10, 0, 0]]
