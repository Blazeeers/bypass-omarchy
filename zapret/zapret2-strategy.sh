#!/usr/bin/env bash
# zapret2-strategy — автоматический подбор рабочей desync-стратегии zapret2
# (nfqws2) под текущую сеть и её применение в /opt/zapret2/config.
#
# Отличие от zapret-autotune: тот перебирает заранее записанные пресеты в
# синтаксисе zapret1 и лечит DNS/VPN-ветку. Здесь — штатный подборщик zapret2
# (`blockcheck2.sh`), который сам перебирает связки `--lua-desync` и печатает
# строку «working strategy found». Найденное уходит в NFQWS2_OPT.
#
# Ключевые решения:
#   * тесты идут реальным WAN-путём (`CURL_OPT="--interface $WAN"`), VPN/TUN не
#     трогаем — можно подбирать при поднятом omavpn;
#   * на время теста останавливается только zapret2.service (иначе DPI-процесс
#     мешает сам себе) и трапом всегда возвращается обратно;
#   * результат кэшируется по сети: /var/lib/omavpn/zapret2-strategy/<netkey>.conf;
#   * «нет стратегии» тоже кэшируется с TTL, чтобы не долбить сеть таймером;
#   * рабочесть проверяется не статусом сервиса, а прямыми curl мимо туннеля.
#
# Команды:
#   zapret2-strategy.sh run           — подобрать/применить для текущей сети
#   zapret2-strategy.sh rescan        — принудительно переподобрать
#   zapret2-strategy.sh show          — кэш сетей
#   zapret2-strategy.sh netkey        — ключ текущей сети (без root)
#   zapret2-strategy.sh parse <log>   — лучшая стратегия из лога blockcheck
#   zapret2-strategy.sh segment <args…>  — сегмент NFQWS2_OPT с <HOSTLIST>
#   zapret2-strategy.sh merge <cfg> <args…> — новый NFQWS2_OPT (тело)
#
# Устанавливается zapret2-strategy-install.sh (юниты + NM-хук). Требует zapret2:
# маркеры <HOSTLIST>/<HOSTLIST_NOAUTO> — синтаксис zapret2, у zapret1 их нет.
set -uo pipefail
_HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=/dev/null
[ -f "$_HERE/zapret-env.sh" ] && . "$_HERE/zapret-env.sh"

CFG="${ZAPRET_CONFIG:-/opt/zapret2/config}"
SERVICE="${ZAPRET_SERVICE:-zapret2.service}"
OPT_VAR="${ZAPRET_OPT_VAR:-NFQWS2_OPT}"
ENABLE_VAR="${ZAPRET_ENABLE_VAR:-NFQWS2_ENABLE}"
NFQWS="${NFQWS_BIN:-nfqws2}"
BLOCKCHECK="${ZAPRET_BLOCKCHECK:-/opt/zapret2/blockcheck2.sh}"

STATE_DIR="${STATE_DIR:-/var/lib/omavpn/zapret2-strategy}"
LOG="${LOG:-/var/log/zapret2-strategy.log}"
LOCK="${LOCK:-/run/zapret2-strategy.lock}"

# Подбор: домены — то, что реально нужно открывать мимо туннеля.
BC_DOMAINS="${BC_DOMAINS:-youtube.com googlevideo.com}"
BC_IPVS="${BC_IPVS:-4}"
BC_LEVEL="${BC_LEVEL:-veryquick}"
BC_REPEATS="${BC_REPEATS:-1}"
BC_PARALLEL="${BC_PARALLEL:-0}"
BC_TIMEOUT="${BC_TIMEOUT:-540}"
# Сколько живёт пометка «нет стратегии» — чтобы таймер не гонял перебор каждые
# полчаса на сети, где обход в принципе не находится.
NO_STRATEGY_TTL="${NO_STRATEGY_TTL:-21600}"
# Куда бить при проверке результата. 150 КиБ — порог «видео реально идёт».
YT_TEST_URL="${YT_TEST_URL:-https://www.youtube.com/watch?v=aqz-KE-bpKQ}"
YT_MIN_BYTES="${YT_MIN_BYTES:-153600}"
YT_RANGE_END="${YT_RANGE_END:-262143}"

LOG_MAX_BYTES="${LOG_MAX_BYTES:-2097152}"
LOG_KEEP_LINES="${LOG_KEEP_LINES:-2000}"

log() {
  echo "$(date '+%F %T') $*" | tee -a "$LOG" 2>/dev/null
  local size
  size=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
  if [ "${size:-0}" -gt "$LOG_MAX_BYTES" ]; then
    tail -n "$LOG_KEEP_LINES" "$LOG" > "$LOG.tmp" 2>/dev/null \
      && mv -f "$LOG.tmp" "$LOG" 2>/dev/null
  fi
}

die() { echo "zapret2-strategy: $*" >&2; exit 1; }

need_root() {
  [ "$(id -u)" -eq 0 ] || die "нужен root: sudo $0 ${1:-run}"
}

# --- сеть -------------------------------------------------------------------
# WAN — физический выход. VPN/туннели и мосты пропускаем: иначе подберём
# стратегию под трафик, который в туннель и так не попадает.
wan_iface() {
  ip -o route show default 2>/dev/null | awk '{
    d="";
    for (i=1;i<=NF;i++) if ($i=="dev") d=$(i+1);
    if (d!="" && d!="omavpn0" && d!="tailscale0" && d !~ /^tun/ && d !~ /^(docker|br-|virbr|veth|wg|ppp)/) {
      print d; exit
    }
  }'
}

# Стабильный ключ сети: SSID Wi-Fi, иначе iface+MAC шлюза (адрес шлюза может
# смениться после перезагрузки роутера, MAC — нет).
netkey() {
  local iface ssid key gw mac
  iface="$(wan_iface)"
  [ -n "$iface" ] || iface="unknown"
  ssid=""
  case "$iface" in
    wl*|wlan*|wlp*) ssid="$(iwgetid -r "$iface" 2>/dev/null || true)" ;;
  esac
  [ -n "$ssid" ] || ssid="$(nmcli -t -f GENERAL.CONNECTION device show "$iface" 2>/dev/null | cut -d: -f2-)"
  if [ -n "$ssid" ] && [ "$iface" != "unknown" ]; then
    key="wifi-${ssid}"
  else
    gw="$(ip -o route show default 2>/dev/null | awk '/default/{print $3; exit}')"
    mac="$(ip neigh show "$gw" 2>/dev/null | awk '/lladdr/{print $5; exit}')"
    key="net-${iface}-${mac:-$gw}"
  fi
  printf '%s' "$key" | tr -c 'A-Za-z0-9._-' '_'
}

# --- конфиг zapret2 ---------------------------------------------------------
opt_get() {
  python3 - "$CFG" "$OPT_VAR" <<'PY'
import re, sys
cfg, key = sys.argv[1], sys.argv[2]
try:
    text = open(cfg, encoding="utf-8").read()
except OSError:
    sys.exit(1)
m = re.search(re.escape(key) + r'="(.*?)"', text, re.S)
print((m.group(1) if m else "").strip())
PY
}

# Тело NFQWS2_OPT приходит аргументом (многострочно). Значение пишется как есть
# — через функцию-замену, чтобы re не интерпретировал обратные слэши в теле.
opt_set() {
  python3 - "$CFG" "$OPT_VAR" "${1:-}" <<'PY'
import re, sys
cfg, key = sys.argv[1], sys.argv[2]
body = sys.argv[3].strip()
if not body:
    sys.exit("пустое тело NFQWS2_OPT")
try:
    text = open(cfg, encoding="utf-8").read()
except OSError as exc:
    sys.exit(f"не читается {cfg}: {exc}")
value = "\n" + body + "\n"
pattern = re.compile(r'^#?\s*' + re.escape(key) + r'=".*?"', re.M | re.S)
if pattern.search(text):
    text = pattern.sub(lambda _m: key + '="' + value + '"', text, count=1)
else:
    text = text.rstrip() + '\n' + key + '="' + value + '"\n'
open(cfg, "w", encoding="utf-8").write(text)
PY
}

# --- разбор лога blockcheck2 ------------------------------------------------
# Печатает одну строку с аргументами лучшей стратегии (максимальное покрытие).
# Приоритет — секции COVERAGE (blockcheck сам сортирует её по числу попаданий),
# иначе считаем уникальные домены по строкам «working strategy found».
parse_best() {
  python3 - "$1" <<'PY'
import re
import sys

path = sys.argv[1]
try:
    text = open(path, encoding="utf-8", errors="replace").read()
except OSError:
    sys.exit(1)
lines = text.splitlines()

found = re.compile(
    r'^!!!!!.*working strategy found for ipv\d+ (\S+) : (?:nfqws2?|tpws|nfqws) (.+?)\s*!!!!!$'
)
coverage = re.compile(r'^(\d+)/(\d+) : (.+)$')

best_cov = None
in_cov = False
for line in lines:
    line = line.strip()
    if line == "* COVERAGE":
        in_cov = True
        continue
    if in_cov:
        m = coverage.match(line)
        if m and m.group(3).startswith("--"):
            if best_cov is None:
                best_cov = m.group(3).strip()
        elif line and not m:
            in_cov = False

if best_cov:
    print(best_cov)
    sys.exit(0)

counts = {}
order = []
for line in lines:
    m = found.match(line.strip())
    if not m:
        continue
    args = m.group(2).strip()
    if not args:
        continue
    if args not in counts:
        counts[args] = set()
        order.append(args)
    counts[args].add(m.group(1))

if not counts:
    sys.exit(1)
best = max(order, key=lambda a: (len(counts[a]), -order.index(a)))
print(best)
PY
}

# --- сегмент NFQWS2_OPT -----------------------------------------------------
# Маркер hostlist ставится один раз: после последнего --filter-* (перед
# --payload, если он есть). Строки --hostlist* из входа выкидываем, чтобы при
# повторной правке не появлялось дублей.
build_segment() {
  python3 - "$@" <<'PY'
import sys

tokens = [t for t in sys.argv[1:]
          if t and not t.startswith("--hostlist")
          and t not in ("<HOSTLIST>", "<HOSTLIST_NOAUTO>")]
if not tokens:
    sys.exit("пустые аргументы стратегии")

udp = any(t.startswith("--filter-udp=") for t in tokens)
marker = "<HOSTLIST_NOAUTO>" if udp else "<HOSTLIST>"

idx = None
for i, t in enumerate(tokens):
    if t.startswith("--payload="):
        idx = i
        break
if idx is None:
    for i, t in enumerate(tokens):
        if t.startswith("--filter-"):
            idx = i + 1
if idx is None:
    idx = len(tokens)
tokens.insert(idx, marker)
print(" ".join(tokens))
PY
}

# --- слияние с текущим конфигом --------------------------------------------
# Класс сегмента: http (tcp/80), tls (tcp/443), quic (udp/443). Заменяем только
# сегмент того же класса, остальные протоколы остаются дефолтными.
segment_class() {
  python3 - "$1" <<'PY'
import re
import sys
s = sys.argv[1]
if re.search(r'--filter-udp=\S*\b443\b', s):
    print("quic")
elif re.search(r'--filter-tcp=\S*\b443\b', s):
    print("tls")
elif re.search(r'--filter-tcp=\S*\b80\b', s):
    print("http")
else:
    print("other")
PY
}

merge_opt() { # $1 — путь к конфигу, дальше аргументы стратегии
  python3 - "$1" "$OPT_VAR" "${BASH_SOURCE[0]}" "${@:2}" <<'PY'
import re
import subprocess
import sys

cfg, key, script = sys.argv[1], sys.argv[2], sys.argv[3]
args = sys.argv[4:]
text = open(cfg, encoding="utf-8").read()
m = re.search(re.escape(key) + r'="(.*?)"', text, re.S)
current = (m.group(1) if m else "").strip()
segments = [s.strip() for s in re.split(r'\s+--new\s*', current) if s.strip()]


def call(*cmd):
    done = subprocess.run(["bash", script, *cmd], capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit(done.stderr.strip() or "ошибка сборки сегмента")
    return done.stdout.strip()


new_segment = call("segment", *args)
if not new_segment:
    sys.exit("пустой сегмент стратегии")
new_class = call("classify", new_segment)

out = []
replaced = False
for seg in segments:
    if call("classify", seg) == new_class:
        out.append(new_segment)
        replaced = True
    else:
        out.append(seg)
if not replaced:
    out.append(new_segment)
print("\n--new\n".join(out))
PY
}

# --- проверки результата ----------------------------------------------------
http_code() {
  local code
  code="$(curl -4 --interface "$WAN" -s -o /dev/null -w '%{http_code}' \
    --max-time 15 "$1" 2>/dev/null || true)"
  printf '%s' "$code"
}

# Прямые проверки мимо туннеля: страница, 204-заглушка и кусок видео.
verify_direct() {
  local yt gv url bytes
  yt="$(http_code https://www.youtube.com/)"
  gv="$(http_code https://redirector.googlevideo.com/generate_204)"
  log "проверка: youtube=$yt googlevideo=$gv"
  [ "$yt" = "200" ] || return 1
  [ "$gv" = "204" ] || return 1

  url=""
  if command -v yt-dlp >/dev/null 2>&1; then
    url="$(timeout 60 yt-dlp --no-cache-dir -q --no-warnings \
      -f 'worstvideo[protocol^=https]/worstaudio[protocol^=https]/worst' \
      -g "$YT_TEST_URL" 2>/dev/null | head -n1)"
  fi
  [ -n "$url" ] || { log "проверка: yt-dlp не дал ссылку на видео"; return 1; }
  bytes="$(curl -4 --interface "$WAN" -s -o /dev/null -w '%{size_download}' \
    -r "0-$YT_RANGE_END" --max-time 40 "$url" 2>/dev/null || echo 0)"
  log "проверка: видео ${bytes:-0} байт (нужно ≥ $YT_MIN_BYTES)"
  [ "${bytes:-0}" -ge "$YT_MIN_BYTES" ] 2>/dev/null
}

# Сервис поднят, nfqws2 жив, пакеты стоят в очередь 300.
service_ok() {
  systemctl is-active --quiet "$SERVICE" || { log "сервис $SERVICE не активен"; return 1; }
  pgrep -x "$NFQWS" >/dev/null 2>&1 || { log "$NFQWS не запущен"; return 1; }
  nft list ruleset 2>/dev/null | grep -Eq 'queue .* (to|num) 300' \
    || nft list ruleset 2>/dev/null | grep -q 'to 300' \
    || { log "нет nft queue 300"; return 1; }
  return 0
}

start_service() {
  systemctl start "$SERVICE" >/dev/null 2>&1 || true
  sleep 2
  service_ok && { log "сервис $SERVICE активен, $NFQWS up, queue 300 на месте"; return 0; }
  return 1
}

# --- уборка после blockcheck ------------------------------------------------
# Перебор создаёт свою nft-таблицу и свои процессы nfqws2 со случайным qnum.
# При таймауте/сигнале он может не убрать за собой, а чужая таблица потом
# конфликтует с боевой. Сервис на этот момент остановлен — значит, любые
# оставшиеся nfqws2 принадлежат перебору.
cleanup_blockcheck() {
  local t
  for t in $(nft list tables 2>/dev/null | awk '/table inet blockcheck2-/{print $3}'); do
    nft delete table inet "$t" 2>/dev/null || true
  done
  pkill -x "$NFQWS" 2>/dev/null || true
}

# --- кэш --------------------------------------------------------------------
cache_get() { # $1 key, $2 field
  local f="$STATE_DIR/$1.conf"
  [ -f "$f" ] || return 1
  sed -n "s/^$2=//p" "$f" | head -n1
}

cache_put() { # $1 key, $2 status, $3 strategy
  local f="$STATE_DIR/$1.conf"
  {
    echo "status=$2"
    echo "updated=$(date +%s)"
    echo "wan=$WAN"
    echo "strategy=$3"
  } > "$f"
}

cache_age() {
  local f="$STATE_DIR/$1.conf" ts now
  [ -f "$f" ] || { echo 999999; return; }
  ts="$(cache_get "$1" updated || echo 0)"
  now="$(date +%s)"
  case "$ts" in ''|*[!0-9]*) ts=0 ;; esac
  echo $(( now - ts ))
}

backup_config() {
  local dir="$STATE_DIR/backup-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$dir" || return 1
  cp -a "$CFG" "$dir/config" || return 1
  { ls -1dt "$STATE_DIR"/backup-* 2>/dev/null || true; } \
    | tail -n +4 | while IFS= read -r old; do rm -rf -- "$old"; done
  printf '%s' "$dir"
}

restore_config() { # $1 backup dir
  [ -n "${1:-}" ] && [ -f "$1/config" ] || return 1
  cp -a "$1/config" "$CFG"
}

# --- сам подбор -------------------------------------------------------------
scan_and_apply() { # $1 netkey
  local key="$1" backup bc_log best merged rc
  backup="$(backup_config)" || { log "не удалось сохранить бэкап $CFG"; return 1; }
  log "бэкап конфига: $backup"

  systemctl stop "$SERVICE" >/dev/null 2>&1 || true
  log "перебор: BATCH=1 TEST=standard DOMAINS=\"$BC_DOMAINS\" SCANLEVEL=$BC_LEVEL WAN=$WAN"

  bc_log="$(mktemp "${TMPDIR:-/tmp}/zapret2-strategy-bc.XXXXXX")"
  timeout "$BC_TIMEOUT" env BATCH=1 \
    TEST=standard \
    DOMAINS="$BC_DOMAINS" \
    IPVS="$BC_IPVS" \
    SCANLEVEL="$BC_LEVEL" \
    REPEATS="$BC_REPEATS" \
    PARALLEL="$BC_PARALLEL" \
    ENABLE_HTTP=1 ENABLE_HTTPS_TLS12=1 ENABLE_HTTPS_TLS13=1 ENABLE_HTTP3=0 \
    CURL_OPT="--interface $WAN" \
    bash "$BLOCKCHECK" > "$bc_log" 2>&1
  rc=$?
  cleanup_blockcheck
  log "blockcheck завершён (код $rc), лог: $bc_log"

  best="$(parse_best "$bc_log" || true)"
  cp -f "$bc_log" "$STATE_DIR/last-blockcheck.log" 2>/dev/null || true
  rm -f "$bc_log"

  if [ -z "$best" ]; then
    log "рабочая стратегия не найдена"
    restore_config "$backup" && log "конфиг восстановлен из $backup"
    start_service || log "ВНИМАНИЕ: не удалось поднять $SERVICE после отката"
    cache_put "$key" "no-strategy" ""
    return 3
  fi
  log "найдена стратегия: $best"

  merged="$(merge_opt "$CFG" "$best" 2>/dev/null)" || merged=""
  if [ -z "$merged" ]; then
    log "не удалось собрать NFQWS2_OPT"
    restore_config "$backup"
    start_service || log "ВНИМАНИЕ: не удалось поднять $SERVICE после отката"
    cache_put "$key" "no-strategy" ""
    return 1
  fi
  opt_set "$merged" || {
    log "не удалось записать $OPT_VAR в $CFG"
    restore_config "$backup"
    start_service || log "ВНИМАНИЕ: не удалось поднять $SERVICE после отката"
    return 1
  }

  if ! start_service; then
    log "сервис не поднялся с новой стратегией — откат"
    restore_config "$backup"
    start_service || log "ВНИМАНИЕ: не удалось поднять $SERVICE после отката"
    cache_put "$key" "no-strategy" ""
    return 3
  fi

  if verify_direct; then
    printf '%s\n' "$merged" > "$STATE_DIR/$key.opt"
    cache_put "$key" "ok" "$best"
    log "УСПЕХ: стратегия для сети $key применена и проверена"
    return 0
  fi

  log "стратегия применилась, но прямые проверки не прошли — откат"
  restore_config "$backup"
  start_service || log "ВНИМАНИЕ: не удалось поднять $SERVICE после отката"
  cache_put "$key" "no-strategy" ""
  return 3
}

run() { # $1 = force|normal
  local force="${1:-normal}" key cache_opt age status
  need_root "run"
  mkdir -p "$STATE_DIR" || die "нет $STATE_DIR"
  exec 9>"$LOCK" || die "не открыть лок $LOCK"
  flock -n 9 || { log "уже выполняется, пропуск"; exit 0; }

  WAN="${WAN_IFACE:-$(wan_iface)}"
  [ -n "$WAN" ] || die "не определён WAN-интерфейс"
  [ -x "$BLOCKCHECK" ] || die "нет $BLOCKCHECK (zapret2 не установлен?)"
  if [ "${ZAPRET_VERSION:-}" != 2 ]; then
    die "нужен zapret2 (/opt/zapret2): маркеры <HOSTLIST> есть только там"
  fi

  key="$(netkey)"
  case "$key" in
    ""|*unknown*) log "ключ сети не определён ($key) — пропуск"; exit 0 ;;
  esac
  log "сеть: $key, WAN: $WAN"

  # Страховка: какой бы путь ни выбрали, сервис не остаётся остановленным.
  trap 'if ! systemctl is-active --quiet "$SERVICE"; then systemctl start "$SERVICE" >/dev/null 2>&1 || true; fi' EXIT INT TERM

  status="$(cache_get "$key" status || true)"
  if [ "$status" = "ok" ] && [ "$force" != "force" ]; then
    cache_opt="$STATE_DIR/$key.opt"
    if [ -f "$cache_opt" ] && [ "$(opt_get)" = "$(cat "$cache_opt")" ]; then
      if verify_direct; then
        log "кэш работает — ничего не меняю"
        exit 0
      fi
      log "кэш перестал работать -> переподбор"
    else
      log "конфиг отличается от кэша -> переподбор"
    fi
  elif [ "$status" = "no-strategy" ] && [ "$force" != "force" ]; then
    age="$(cache_age "$key")"
    if [ "$age" -lt "$NO_STRATEGY_TTL" ]; then
      if verify_direct; then
        cache_put "$key" "ok" ""
        log "обход заработал сам — кэш обновлён"
        exit 0
      fi
      log "в кэше «нет стратегии» ($(( (NO_STRATEGY_TTL - age) / 60 )) мин до переподбора) — пропуск"
      exit 0
    fi
    log "TTL «нет стратегии» истёк -> переподбор"
  fi

  scan_and_apply "$key"
  exit $?
}

case "${1:-run}" in
  run)
    run normal
    ;;
  rescan|force)
    run force
    ;;
  show)
    for f in "$STATE_DIR"/*.conf; do
      [ -e "$f" ] || continue
      printf '%-40s %s (%s)\n' "$(basename "$f" .conf)" \
        "$(sed -n 's/^status=//p' "$f")" \
        "$(date -d "@$(sed -n 's/^updated=//p' "$f" | head -n1)" '+%F %T' 2>/dev/null || echo '?')"
    done
    ;;
  netkey)
    netkey
    echo
    ;;
  parse)
    [ -n "${2:-}" ] || die "укажи лог blockcheck: $0 parse <log>"
    parse_best "$2"
    ;;
  segment)
    shift
    build_segment "$@"
    ;;
  classify)
    [ $# -ge 2 ] || die "укажи сегмент: $0 classify <segment>"
    segment_class "$2"
    ;;
  merge)
    shift
    [ $# -ge 1 ] || die "укажи конфиг: $0 merge <cfg> <args…>"
    merge_opt "$@"
    ;;
  *)
    sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
