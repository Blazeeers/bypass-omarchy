"""Скрипты zapret: синтаксис bash, версионный слой zapret1/zapret2 и чистые
части автоподбора стратегии zapret2 (разбор blockcheck2, сегменты NFQWS2_OPT,
слияние с дефолтным конфигом, ключ сети)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ZDIR = Path(__file__).resolve().parents[1] / "zapret"
BASH = shutil.which("bash")
STRATEGY = ZDIR / "zapret2-strategy.sh"

pytestmark = pytest.mark.skipif(BASH is None, reason="bash недоступен")


def _scripts() -> list[Path]:
    items = [p for p in ZDIR.glob("*.sh")]
    autotune = ZDIR / "zapret-autotune"
    if autotune.is_file():
        items.append(autotune)
    return sorted(items)


@pytest.mark.parametrize("script", _scripts(), ids=lambda p: p.name)
def test_bash_syntax(script: Path):
    done = subprocess.run([BASH, "-n", str(script)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def _source_env(version: str) -> str:
    code = (
        'set -euo pipefail; '
        f'ZAPRET_FORCE_VERSION={version}; '
        f'. "{ZDIR / "zapret-env.sh"}"; '
        'printf "%s|%s|%s|%s|%s" '
        '"$ZAPRET_VERSION" "$ZAPRET_DIR" "$ZAPRET_SERVICE" '
        '"$ZAPRET_OPT_VAR" "$NFQWS_BIN"'
    )
    done = subprocess.run([BASH, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_env_picks_zapret2():
    ver, zdir, service, opt_var, binary = _source_env("2").split("|")
    assert ver == "2"
    assert zdir == "/opt/zapret2"
    assert service == "zapret2.service"
    assert opt_var == "NFQWS2_OPT"
    assert binary == "nfqws2"


def test_env_picks_zapret1():
    ver, zdir, service, opt_var, binary = _source_env("1").split("|")
    assert ver == "1"
    assert zdir == "/opt/zapret"
    assert service == "zapret.service"
    assert opt_var == "NFQWS_OPT"
    assert binary == "nfqws"


# --- zapret2-strategy: разбор лога blockcheck2 ------------------------------

BC_LOG = """\
!!!!! https_tls12: working strategy found for ipv4 youtube.com : nfqws2 --filter-tcp=443 --filter-l7=tls --payload=tls_client_hello --lua-desync=fake:blob=fake_default_tls:tcp_md5 --lua-desync=multidisorder:pos=1,midsld !!!!!
!!!!! https_tls12: working strategy found for ipv4 googlevideo.com : nfqws2 --filter-tcp=443 --filter-l7=tls --payload=tls_client_hello --lua-desync=fake:blob=fake_default_tls:tcp_md5 --lua-desync=multidisorder:pos=1,midsld !!!!!
!!!!! http: working strategy found for ipv4 youtube.com : nfqws2 --filter-tcp=80 --filter-l7=http --payload=http_req --lua-desync=fake:blob=fake_default_http:tcp_md5 !!!!!

* SUMMARY

* COVERAGE
2/2 : --filter-tcp=443 --filter-l7=tls --payload=tls_client_hello --lua-desync=fake:blob=fake_default_tls:tcp_md5 --lua-desync=multidisorder:pos=1,midsld
1/2 : --filter-tcp=80 --filter-l7=http --payload=http_req --lua-desync=fake:blob=fake_default_http:tcp_md5
"""

DEFAULT_OPT = """\
NFQWS2_OPT="
--filter-tcp=80 --filter-l7=http <HOSTLIST> --payload=http_req --lua-desync=fake:blob=fake_default_http:tcp_md5 --lua-desync=multisplit:pos=method+2 --new
--filter-tcp=443 --filter-l7=tls <HOSTLIST> --payload=tls_client_hello --lua-desync=fake:blob=fake_default_tls:tcp_md5:tcp_seq=-10000 --lua-desync=multidisorder:pos=1,midsld --new
--filter-udp=443 --filter-l7=quic <HOSTLIST_NOAUTO> --payload=quic_initial --lua-desync=fake:blob=fake_default_quic:repeats=6
"
"""


def _run(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    merged.update(env or {})
    return subprocess.run([BASH, str(STRATEGY), *args], capture_output=True,
                          text=True, env=merged)


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_takes_best_coverage(tmp_path: Path):
    log = _write(tmp_path, "bc.log", BC_LOG)
    done = _run("parse", str(log))
    assert done.returncode == 0, done.stderr
    args = done.stdout.strip()
    assert "--filter-tcp=443" in args
    assert "--lua-desync=multidisorder:pos=1,midsld" in args
    assert "--filter-tcp=80" not in args  # стратегия для http не должна победить


def test_parse_without_coverage_uses_found_lines(tmp_path: Path):
    log = _write(tmp_path, "bc.log", "\n".join(BC_LOG.splitlines()[:3]) + "\n")
    done = _run("parse", str(log))
    assert done.returncode == 0, done.stderr
    assert "--filter-tcp=443" in done.stdout


def test_parse_no_strategy(tmp_path: Path):
    log = _write(tmp_path, "bc.log", "https_tls12: nfqws2 strategy for ipv4 a.com not found\n")
    done = _run("parse", str(log))
    assert done.returncode == 1
    assert done.stdout.strip() == ""


def test_segment_inserts_hostlist_marker():
    tls = _run("segment", "--filter-tcp=443", "--filter-l7=tls",
               "--payload=tls_client_hello", "--lua-desync=x")
    assert tls.returncode == 0, tls.stderr
    tokens = tls.stdout.split()
    assert tokens[:4] == ["--filter-tcp=443", "--filter-l7=tls", "<HOSTLIST>", "--payload=tls_client_hello"]
    quic = _run("segment", "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial")
    assert "<HOSTLIST_NOAUTO>" in quic.stdout.split()


def test_segment_does_not_duplicate_markers():
    done = _run("segment", "--filter-tcp=443", "--hostlist=/tmp/x", "<HOSTLIST>",
                "--payload=tls_client_hello")
    assert done.returncode == 0, done.stderr
    out = done.stdout
    assert out.count("<HOSTLIST>") == 1
    assert "--hostlist=/tmp/x" not in out


def test_classify_segments():
    assert _run("classify", "--filter-tcp=80 --payload=http_req").stdout.strip() == "http"
    assert _run("classify", "--filter-tcp=443 --filter-l7=tls").stdout.strip() == "tls"
    assert _run("classify", "--filter-udp=443 --filter-l7=quic").stdout.strip() == "quic"


def test_merge_replaces_only_same_protocol(tmp_path: Path):
    cfg = _write(tmp_path, "config", DEFAULT_OPT)
    tls_args = ["--filter-tcp=443", "--filter-l7=tls", "--payload=tls_client_hello",
                "--lua-desync=NEW"]
    # Конфиг ниже — NFQWS2_OPT, поэтому merge обязан читать переменную v2.
    done = _run("merge", str(cfg), *tls_args, env={"ZAPRET_FORCE_VERSION": "2"})
    assert done.returncode == 0, done.stderr
    body = done.stdout
    assert "--lua-desync=NEW" in body
    assert "--lua-desync=multisplit:pos=method+2" in body      # http не тронут
    assert "quic_initial" in body                               # quic не тронут
    assert body.count("<HOSTLIST>") == 2
    assert body.count("<HOSTLIST_NOAUTO>") == 1


def test_merge_keeps_tls_default_for_http_strategy(tmp_path: Path):
    cfg = _write(tmp_path, "config", DEFAULT_OPT)
    done = _run("merge", str(cfg), "--filter-tcp=80", "--filter-l7=http",
                "--payload=http_req", "--lua-desync=NEWHTTP",
                env={"ZAPRET_FORCE_VERSION": "2"})
    assert done.returncode == 0, done.stderr
    assert "--lua-desync=NEWHTTP" in done.stdout
    assert "tcp_seq=-10000" in done.stdout


# --- zapret2-strategy: ключ сети -------------------------------------------

def _fake_tools(tmp_path: Path, dev: str, ssid: str, mac: str) -> Path:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "ip").write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        f'  "-o route show default") echo "default via 192.168.1.1 dev {dev} proto dhcp";;\n'
        f'  "neigh show 192.168.1.1") echo "192.168.1.1 dev {dev} lladdr {mac} REACHABLE";;\n'
        "  *) exit 0 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    (bindir / "iwgetid").write_text(
        f"#!/bin/sh\n[ -n '{ssid}' ] && echo '{ssid}'\nexit 0\n", encoding="utf-8"
    )
    (bindir / "nmcli").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    for name in ("ip", "iwgetid", "nmcli"):
        (bindir / name).chmod(0o755)
    return bindir


def test_netkey_is_stable_and_uses_ssid(tmp_path: Path):
    bindir = _fake_tools(tmp_path, "wlp2s0", "HomeNet", "aa:bb:cc:dd:ee:ff")
    env = {"PATH": f"{bindir}:{os.environ['PATH']}"}
    first = _run("netkey", env=env)
    second = _run("netkey", env=env)
    assert first.returncode == 0, first.stderr
    assert first.stdout.strip() == second.stdout.strip() == "wifi-HomeNet"


def test_netkey_falls_back_to_iface_and_mac(tmp_path: Path):
    bindir = _fake_tools(tmp_path, "eth0", "", "11:22:33:44:55:66")
    env = {"PATH": f"{bindir}:{os.environ['PATH']}"}
    done = _run("netkey", env=env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "net-eth0-11_22_33_44_55_66"
