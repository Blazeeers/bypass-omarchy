# Shared by the managed zapret2 setup and strategy runner.
ZAPRET2_MANAGED='# Managed by omavpn zapret2'
# Признак «конфиг наш» живёт вне пакетных файлов: `pacman -Syu` перезаписывает
# /opt/zapret2/config вместе с меткой в нём. Файл в /etc принадлежит нам и
# переживает обновление; путь переопределяется для тестов.
ZAPRET2_STATE_DIR="${ZAPRET2_STATE_DIR:-/etc/omavpn}"

zapret2_marker_file() {
  printf '%s/zapret2.managed' "$ZAPRET2_STATE_DIR"
}

# Записать признак владения. Best-effort: без прав на /etc конфиг всё равно
# настроен, поэтому вызывающий не должен падать из-за этого.
zapret2_mark() { # $1 — путь к конфигу
  local dir file tmp
  dir="$ZAPRET2_STATE_DIR"
  file="$dir/zapret2.managed"
  mkdir -p "$dir" 2>/dev/null || return 1
  tmp="$(mktemp "$dir/.zapret2.managed.XXXXXX" 2>/dev/null)" || return 1
  {
    printf 'config=%s\n' "$1"
    printf 'marker=%s\n' "$ZAPRET2_MANAGED"
    printf 'updated=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  } >"$tmp" 2>/dev/null || { rm -f "$tmp"; return 1; }
  chmod 0644 "$tmp" 2>/dev/null || true
  [ "$(id -u 2>/dev/null || echo 1)" = 0 ] && chown root:root "$tmp" 2>/dev/null
  mv -f "$tmp" "$file" 2>/dev/null || { rm -f "$tmp"; return 1; }
  return 0
}

zapret2_managed() {
  [ "${ZAPRET_VERSION:-}" = 2 ] && [ -f "$1" ] && [ ! -L "$1" ] &&
    grep -Fxq "$ZAPRET2_MANAGED" "$1"
}

# Наши прошлые версии (4.0.0/4.0.1) ставили скрипт, юниты и NM-хук без метки.
# Узнаём их по характерным строкам содержимого: апгрейд должен заменять свой
# файл с бэкапом, а не упираться в «неуправляемый». Чужой файл не подходит ни
# под одну подпись и по-прежнему блокирует установку.
zapret2_legacy_owned() { # $1 — путь
  local p="${1:-}"
  [ -n "$p" ] && [ -f "$p" ] && [ ! -L "$p" ] && [ -r "$p" ] || return 1
  case "$p" in
    */zapret2-strategy)
      grep -Fq 'zapret2-strategy — автоматический подбор' "$p" 2>/dev/null ||
        grep -Fq 'Pick a working zapret2 desync strategy' "$p" 2>/dev/null ;;
    */zapret2-strategy.service)
      grep -Fq 'Description=Pick a working zapret2 desync strategy' "$p" 2>/dev/null ;;
    */zapret2-strategy.timer)
      grep -Fq 'Description=Periodic zapret2 strategy auto-pick' "$p" 2>/dev/null ;;
    */90-zapret2-strategy)
      # Подпись 4.0.2 (physical) и подпись версии от 6 декабря (хук по $2).
      grep -Fq '/usr/local/bin/zapret2-strategy physical' "$p" 2>/dev/null ||
        grep -Fq 'Подбор стратегии zapret2 при появлении/смене физической сети' \
          "$p" 2>/dev/null ;;
    *) return 1 ;;
  esac
}

# Управляемый конфиг, даже если метку в нём стёрло обновление пакета: тогда
# доказательством служит marker-файл, указывающий ровно на этот конфиг.
zapret2_adopted() { # $1 — путь к конфигу
  local cfg="${1:-${ZAPRET_CONFIG:-}}"
  [ "${ZAPRET_VERSION:-}" = 2 ] || return 1
  [ -n "$cfg" ] && [ -f "$cfg" ] && [ ! -L "$cfg" ] || return 1
  [ -f "$(zapret2_marker_file)" ] || return 1
  grep -Fxq "config=$cfg" "$(zapret2_marker_file)" 2>/dev/null
}

zapret2_physical() {
  [[ "${1:-}" =~ ^[[:alnum:]_.-]{1,15}$ ]] &&
    [ -e "/sys/class/net/$1/device" ]
}

zapret2_default() { # family, optional requested interface
  local dev via
  while read -r dev via; do
    zapret2_physical "$dev" || continue
    [ -z "${2:-}" ] || [ "$dev" = "$2" ] || continue
    ip "-$1" -o addr show dev "$dev" scope global up 2>/dev/null |
      awk '!/ tentative | dadfailed / && NF {ok=1} END {exit !ok}' || continue
    printf '%s %s\n' "$dev" "$via"
    return 0
  done < <(ip "-$1" -o route show default 2>/dev/null | awk '$1=="default" {
    d=v=""; for(i=1;i<NF;i++) {if($i=="dev") d=$(i+1); if($i=="via") v=$(i+1)}
    if(d!="" && $0 !~ / linkdown( |$)/) print d, v
  }')
  return 1
}

zapret2_wan() {
  local route4 route6
  route4="$(zapret2_default 4 "${WAN_IFACE:-}")" || route4=""
  route6="$(zapret2_default 6 "${WAN_IFACE:-}")" || route6=""
  WAN4="${route4%% *}"
  WAN6="${route6%% *}"
  WAN_ROUTE4="$route4"
  WAN_ROUTE6="$route6"
  WAN="${WAN4:-$WAN6}"
  WAN_FAMILY=4
  [ -n "$WAN4" ] || WAN_FAMILY=6
  WAN_GATEWAY="${route4#* }"
  [ -n "$WAN4" ] || WAN_GATEWAY="${route6#* }"
  [ -n "$WAN" ]
}

zapret2_scope() { # config, print effective scoped variables or update them
  local rc
  python3 - "$1" "$2" "$WAN4" "$WAN6" "$ZAPRET2_MANAGED" <<'PY'
import os, re, stat, sys, tempfile
from pathlib import Path
name, mode, wan4, wan6, marker = sys.argv[1:]
assert wan4 or wan6
path = Path(name)
text = path.read_text()
values = {"IFACE_WAN": f'"{wan4 or wan6}"', "IFACE_WAN6": f'"{wan6 or wan4}"',
          "DISABLE_IPV4": str(int(not wan4)), "DISABLE_IPV6": str(int(not wan6)),
          "INIT_APPLY_FW": "1", "NFQWS2_ENABLE": "1"}
if mode == "setup":
    values["MODE_FILTER"] = "none"
    if marker not in text.splitlines():
        text = text.rstrip("\n") + "\n" + marker + "\n"
for key, value in values.items():
    pattern = rf"^[ \t]*{key}=([^\n]*)$"
    entries = re.findall(pattern, text, re.M)
    if mode == "check":
        if entries not in ([value], [value.strip('"')]):
            sys.exit(1)
    else:
        text = re.sub(pattern + r"\n?", "", text, flags=re.M)
        text = text.rstrip("\n") + f"\n{key}={value}\n"
if mode != "check":
    info = path.stat()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".omavpn-zapret2-")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
            os.fchown(out.fileno(), info.st_uid, info.st_gid)
            os.fchmod(out.fileno(), stat.S_IMODE(info.st_mode))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
PY
  rc=$?
  [ "$rc" -eq 0 ] || return "$rc"
  # Метка в config остаётся для совместимости, но истина — marker-файл.
  if [ "${2:-}" = setup ]; then
    zapret2_mark "$1" || true
  fi
  return 0
}
