#!/usr/bin/env bash
# zapret2-migrate.sh — миграция с legacy zapret1 на zapret2 и откат.
#
#   sudo bash zapret2-migrate.sh --plan                 # только чтение
#   sudo bash zapret2-migrate.sh --migrate              # выполнить миграцию
#   sudo bash zapret2-migrate.sh --migrate --fresh      # принять только что
#                                                       # установленный zapret2
#   sudo bash zapret2-migrate.sh --rollback <backup>    # ручной откат
#
# Порядок миграции:
#   no-op (уже управляем) / чужой zapret2 (ничего не трогаем) → бэкап zapret1 в
#   /var/backups/omavpn/zapret1-<ts>/ → отключение legacy-автотюна → stop/disable
#   zapret.service → принятие zapret2 (zapret-setup.sh --adopt-zapret2) →
#   zapret2-strategy-install.sh → проверка привязки WAN и is-active.
# Без WAN конфиг не принять: пишем marker и phase=pending — привязку доделает
# check-wan при старте службы.
#
# --fresh (или Z2_FRESH_INSTALL=1) — единственный режим, где чужой /opt/zapret2
# без marker принимается: он только что поставлен пакетом по нашей инициативе.
# Бэкап тогда идёт в /var/backups/omavpn/zapret2-<ts>/ и хранит исходные config
# и exclude zapret2. Без --fresh foreign остаётся запретом. Признак установщика
# обязателен: Z2_FRESH_OK=1 или install_phase=pending|fresh в пользовательском
# кэше (пишет omavpn-zapret2-install). Без него — отказ, код 2, без записи.
#
# Любой сбой → откат в обратном порядке через restore.sh из бэкапа. Неудачный
# откат → phase=failed, rollback=failed, путь бэкапа в reason. Неполный бэкап →
# phase=failed, backup=partial:<путь>: установка стоп, копию не удаляем.
#
# Все внешние команды вынесены в переменные, чтобы тесты подменяли их через
# PATH и Z2_SYSTEMCTL/Z2_PACMAN/Z2_SETUP_SCRIPT/Z2_STRATEGY_SCRIPT.
set -euo pipefail
# Кэш пользователя из окружения (тесты, ops) запоминаем до source: state-скрипт
# подставляет значение по умолчанию от HOME, а под sudo HOME — это /root.
_Z2_CACHE_ENV="${Z2_CACHE_DIR:-}"
_HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=/dev/null
. "$_HERE/zapret-env.sh"
# shellcheck source=/dev/null
. "$_HERE/zapret2-wan.sh"
# shellcheck source=/dev/null
. "$_HERE/zapret2-state.sh"

Z2_SYSTEMCTL="${Z2_SYSTEMCTL:-systemctl}"
Z2_SETUP_SCRIPT="${Z2_SETUP_SCRIPT:-$_HERE/zapret-setup.sh}"
Z2_STRATEGY_SCRIPT="${Z2_STRATEGY_SCRIPT:-$_HERE/zapret2-strategy-install.sh}"
Z2_BACKUP_ROOT="${Z2_BACKUP_ROOT:-/var/backups/omavpn}"
Z2_LOCK="${Z2_LOCK:-/run/omavpn-zapret2-migrate.lock}"
Z2_TS="${Z2_TS:-$(date +%Y%m%d-%H%M%S)}"
# 1 — принимать только что установленный пакет (--fresh / Z2_FRESH_INSTALL=1).
FRESH="${Z2_FRESH_INSTALL:-0}"

# restore.sh запускается отдельным bash: ему нужны те же systemctl и каталог
# состояния, что и мигратору.
export Z2_SYSTEMCTL ZAPRET2_STATE_DIR

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { echo "zapret2-migrate: $*" >&2; exit 2; }

need_root() {
  [ "$(id -u 2>/dev/null || echo 1)" -eq 0 ] || die "нужен root: sudo bash $0 $1"
}

take_lock() {
  local dir
  dir="$(dirname "$Z2_LOCK")"
  mkdir -p "$dir" 2>/dev/null || true
  exec 9>"$Z2_LOCK" || die "не удалось открыть lock $Z2_LOCK"
  flock -n 9 || die "миграция уже выполняется ($Z2_LOCK)"
}

is_active_unit() { "$Z2_SYSTEMCTL" is-active --quiet "$1" >/dev/null 2>&1; }
is_enabled_unit() { "$Z2_SYSTEMCTL" is-enabled --quiet "$1" >/dev/null 2>&1; }

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/ }"
  printf '%s' "$s"
}

json_bool() { if "$@" >/dev/null 2>&1; then printf 'true'; else printf 'false'; fi; }

# --- авторизация --fresh ----------------------------------------------------

# Домашний каталог того, кто запустил мигратор: под sudo/pkexec HOME указывает
# на root, а отметку об установке пишет пользователь.
z2_caller_home() {
  local user="" home=""
  if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
    user="$SUDO_USER"
  elif [ -n "${PKEXEC_UID:-}" ]; then
    user="$(getent passwd "$PKEXEC_UID" 2>/dev/null | cut -d: -f1 || true)"
  fi
  if [ -n "$user" ]; then
    home="$(getent passwd "$user" 2>/dev/null | cut -d: -f6 || true)"
  fi
  printf '%s\n' "${home:-${HOME:-}}"
}

# Кэш пользователя: явный Z2_CACHE_DIR → кэш запустившего → кэш текущего HOME.
z2_caller_cache_dir() {
  local home
  if [ -n "$_Z2_CACHE_ENV" ]; then
    printf '%s\n' "$_Z2_CACHE_ENV"
    return 0
  fi
  home="$(z2_caller_home 2>/dev/null || true)"
  if [ -n "$home" ] && [ "$home" != "${HOME:-}" ]; then
    printf '%s\n' "$home/.cache/omavpn"
  else
    printf '%s\n' "${XDG_CACHE_HOME:-${HOME:-/root}/.cache}/omavpn"
  fi
}

# --fresh — не самодостаточное право трогать чужой /opt/zapret2. Признак даёт
# установщик: переменной Z2_FRESH_OK=1 (прямой вызов) или отметкой
# install_phase=pending|fresh в кэше пользователя (переживает sudo/pkexec).
z2_fresh_authorized() {
  local dir phase
  case "${Z2_FRESH_OK:-0}" in
    1|yes|true) return 0 ;;
  esac
  dir="$(z2_caller_cache_dir 2>/dev/null || true)"
  [ -n "$dir" ] || return 1
  # Читаем чужой кэш в подоболочке: глобальный Z2_CACHE_DIR не подменяем.
  phase="$(Z2_CACHE_DIR="$dir" z2_user_state_get install_phase 2>/dev/null || true)"
  case "$phase" in
    pending|fresh) return 0 ;;
  esac
  return 1
}

# Что будет делать --migrate. Единая точка правды для плана и запуска.
z2_action() {
  if z2_managed_config; then
    printf 'noop\n'
  elif z2_foreign; then
    # Чужой zapret2 без marker принимается только явным --fresh: его поставил
    # наш установщик, который и передаёт этот флаг.
    if [ "$FRESH" = 1 ] && ! z2_legacy_any; then printf 'fresh\n'
    else printf 'foreign\n'; fi
  elif ! z2_legacy_any; then
    if z2_zapret2_any; then printf 'foreign\n'; else printf 'none\n'; fi
  elif ! z2_zapret2_dir; then
    printf 'install_required\n'
  else
    printf 'migrate\n'
  fi
}

# Бэкап fresh-установки — это исходный zapret2, а не legacy: отдельный префикс,
# чтобы каталоги не путались.
z2_backup_dir() {
  local kind=zapret1
  if [ "$FRESH" = 1 ] && ! z2_legacy_any; then kind=zapret2; fi
  printf '%s/%s-%s\n' "$Z2_BACKUP_ROOT" "$kind" "$Z2_TS"
}

cmd_plan() {
  local action legacy_pkg="" legacy_unit="" z2_unit="" z2_pkg="" z2_ver=""
  local wan=0 pick=false
  action="$(z2_action)"
  legacy_pkg="$(z2_legacy_package 2>/dev/null || true)"
  legacy_unit="$(z2_legacy_unit 2>/dev/null || true)"
  z2_unit="$(z2_zapret2_unit 2>/dev/null || true)"
  z2_pkg="$(z2_zapret2_package 2>/dev/null || true)"
  [ -n "$z2_pkg" ] && z2_ver="$(z2_pkg_version "$z2_pkg" 2>/dev/null || true)"
  if [ "$action" = migrate ] && zapret2_wan >/dev/null 2>&1; then
    pick=true
  fi
  if zapret2_wan >/dev/null 2>&1; then wan=1; fi
  printf '{"action":"%s","legacy":{"package":"%s","dir":%s,"unit":"%s","process":%s,"autotune":%s},' \
    "$action" "$(json_escape "$legacy_pkg")" "$(json_bool z2_legacy_dir)" \
    "$(json_escape "$legacy_unit")" "$(json_bool z2_legacy_process)" \
    "$(json_bool z2_autotune_any)"
  printf '"zapret2":{"dir":%s,"unit":"%s","package":"%s","version":"%s","managed":%s,"marker":%s},' \
    "$(json_bool z2_zapret2_dir)" "$(json_escape "$z2_unit")" \
    "$(json_escape "$z2_pkg")" "$(json_escape "$z2_ver")" \
    "$(json_bool z2_managed_config)" "$(json_bool z2_has_marker)"
  printf '"backup_dir":"%s","wan":"%s","needs_reboot":false,"needs_strategy_pick":%s}\n' \
    "$(json_escape "$(z2_backup_dir)")" "$([ "$wan" = 1 ] && echo yes || echo no)" "$pick"
}

# --- бэкап ------------------------------------------------------------------

back=""

add_file() { # $1 — исходный путь, $2 — путь внутри бэкапа
  local src="$1" rel="$2"
  [ -e "$src" ] || [ -L "$src" ] || return 0
  mkdir -p -- "$back/$(dirname "$rel")" || return 1
  cp -a -- "$src" "$back/$rel" || return 1
  printf '%s\t%s\n' "$src" "$rel" >>"$back/files.tsv" || return 1
}

make_backup() {
  local unit hook u path z2cfg z2excl legacy_active=no legacy_enabled=no
  local autotune_units="" autotune_enabled="" autotune_active=no
  back="$(z2_backup_dir)"
  mkdir -p -- "$back" || return 1
  : >"$back/files.tsv" || return 1

  legacy_active="$(is_active_unit zapret.service && echo yes || echo no)"
  legacy_enabled="$(is_enabled_unit zapret.service && echo yes || echo no)"
  z2cfg="$(z2_config)"
  z2excl="${ZAPRET_EXCLUDE:-$ZAPRET2_DIR/ipset/zapret-ip-exclude.txt}"
  hook="$(z2_autotune_hook 2>/dev/null || true)"

  for u in $(z2_autotune_units 2>/dev/null || true); do
    autotune_units="${autotune_units}${autotune_units:+ }$u"
    is_enabled_unit "$u" && autotune_enabled="${autotune_enabled}${autotune_enabled:+ }$u"
    is_active_unit "$u" && autotune_active=yes
  done

  # config и исключения zapret1: без них откат бессмысленен.
  add_file "$ZAPRET1_DIR/config" config || return 1
  add_file "$ZAPRET1_DIR/ipset/zapret-ip-exclude.txt" exclude || return 1
  # Юнит и drop-in (имена файлов сохраняем: restore.sh кладёт их по записанным
  # абсолютным путям из files.tsv).
  unit="$(z2_legacy_unit 2>/dev/null || true)"
  if [ -n "$unit" ]; then
    add_file "$unit" "units/$(basename "$unit")" || return 1
    if [ -d "$unit.d" ]; then
      for path in "$unit.d"/*.conf; do
        [ -e "$path" ] || continue
        add_file "$path" "units/$(basename "$unit").d/$(basename "$path")" || return 1
      done
    fi
  fi
  for u in $autotune_units; do
    path="$(z2_find_unit "$u")" || continue
    add_file "$path" "units/$u" || return 1
  done
  if [ -n "$hook" ]; then add_file "$hook" "nm/90-zapret-autotune" || return 1; fi
  add_file "$Z2_AUTOTUNE_CONF" "autotune.conf" || return 1

  # Копия zapret2 до принятия: restore.sh вернёт её, а не пакетный дефолт.
  if [ -e "$z2cfg" ]; then
    mkdir -p -- "$back/zapret2" && cp -a -- "$z2cfg" "$back/zapret2/config" || return 1
  fi
  if [ -e "$z2excl" ]; then
    mkdir -p -- "$back/zapret2" && cp -a -- "$z2excl" "$back/zapret2/exclude" || return 1
  fi

  {
    printf 'format=1\n'
    printf 'created=%s\n' "$Z2_TS"
    printf 'legacy_dir=%s\n' "$ZAPRET1_DIR"
    printf 'legacy_service=zapret.service\n'
    printf 'legacy_active=%s\n' "$legacy_active"
    printf 'legacy_enabled=%s\n' "$legacy_enabled"
    printf 'autotune_units=%s\n' "$autotune_units"
    printf 'autotune_enabled=%s\n' "$autotune_enabled"
    printf 'autotune_active=%s\n' "$autotune_active"
    printf 'nm_hook=%s\n' "$hook"
    printf 'zapret2_config=%s\n' "$z2cfg"
    printf 'zapret2_exclude=%s\n' "$z2excl"
  } >"$back/manifest" || return 1

  write_restore_script || return 1
  return 0
}

write_restore_script() {
  cat >"$back/restore.sh" <<'RESTORE'
#!/usr/bin/env bash
# restore.sh — откат миграции zapret2 обратно на zapret1 по этому бэкапу.
# Сгенерирован zapret2-migrate.sh. Запускать от root:
#   sudo bash <backup>/restore.sh
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
SYS="${Z2_SYSTEMCTL:-systemctl}"
STATE_DIR="${ZAPRET2_STATE_DIR:-/etc/omavpn}"
rc=0
note() { echo "restore: $*" >&2; }
mget() { sed -n "s/^$1=//p" "$DIR/manifest" 2>/dev/null | head -n1; }

# 1. Гасим zapret2 и наш автоподбор.
"$SYS" stop zapret2.service >/dev/null 2>&1 || true
"$SYS" disable zapret2-strategy.timer >/dev/null 2>&1 || true
"$SYS" stop zapret2-strategy.service >/dev/null 2>&1 || true

# 2. Снимаем marker: иначе check-wan посчитает пакетный конфиг своим.
rm -f -- "$STATE_DIR/zapret2.managed" || rc=1

# 3. Возвращаем config и исключения zapret2, какими они были до принятия.
z2cfg="$(mget zapret2_config)"
z2excl="$(mget zapret2_exclude)"
if [ -f "$DIR/zapret2/config" ] && [ -n "$z2cfg" ]; then
  cp -a -- "$DIR/zapret2/config" "$z2cfg" || rc=1
fi
if [ -f "$DIR/zapret2/exclude" ] && [ -n "$z2excl" ]; then
  cp -a -- "$DIR/zapret2/exclude" "$z2excl" || rc=1
fi

# 4. Возвращаем файлы zapret1: config, исключения, юниты, drop-in, NM-хук.
if [ -f "$DIR/files.tsv" ]; then
  while IFS=$'\t' read -r dst rel; do
    [ -n "$dst" ] || continue
    [ -e "$DIR/$rel" ] || [ -L "$DIR/$rel" ] || continue
    mkdir -p -- "$(dirname "$dst")" || { rc=1; continue; }
    cp -a -- "$DIR/$rel" "$dst" || rc=1
  done <"$DIR/files.tsv"
fi

# 5. Снимаем отложенный NM-хук и возвращаем legacy-автотюн.
hook="$(mget nm_hook)"
[ -n "$hook" ] && rm -f -- "$hook.omavpn-disabled"
for u in $(mget autotune_enabled); do
  "$SYS" enable --now "$u" >/dev/null 2>&1 || rc=1
done

# 6. Поднимаем zapret1 в прежнем состоянии и проверяем, что он жив.
if [ "$(mget legacy_enabled)" = yes ]; then
  "$SYS" enable zapret.service >/dev/null 2>&1 || rc=1
fi
if [ "$(mget legacy_active)" = yes ]; then
  "$SYS" start zapret.service >/dev/null 2>&1 || rc=1
  "$SYS" is-active --quiet zapret.service >/dev/null 2>&1 || rc=1
fi
if [ "$rc" -eq 0 ]; then note "zapret1 восстановлен"; else note "откат неполный"; fi
exit "$rc"
RESTORE
  chmod 0755 "$back/restore.sh" || return 1
}

# --- шаги миграции ----------------------------------------------------------

disable_legacy_autotune() {
  local u hook
  for u in $(z2_autotune_units 2>/dev/null || true); do
    "$Z2_SYSTEMCTL" disable --now "$u" >/dev/null 2>&1 || true
  done
  hook="$(z2_autotune_hook 2>/dev/null || true)"
  if [ -n "$hook" ] && [ -e "$hook" ]; then
    mv -f -- "$hook" "$hook.omavpn-disabled" || return 1
  fi
  return 0
}

fail_early() { # сбой до бэкапа: откатывать нечего
  z2_state_write failed "$1" "" "" "" "" || true
  z2_user_note_failure false || true
  echo "ОШИБКА: $1" >&2
  exit 1
}

fail() { # $1 — причина; откат по бэкапу, состояние фиксируется всегда
  local msg="$1"
  echo "ОШИБКА: $msg" >&2
  if [ -n "$back" ] && [ -f "$back/restore.sh" ] && bash "$back/restore.sh"; then
    z2_state_write failed "$msg; откат выполнен" "" "" "$back" ok || true
    z2_user_note_failure false || true
  else
    z2_state_write failed "$msg; откат не удался, бэкап: $back" "" "" "$back" failed || true
    z2_user_note_failure true || true
  fi
  exit 1
}

cmd_migrate() {
  local action phase pkg ver wan=0 reason="migrated-from-zapret1"
  action="$(z2_action)"
  case "$action" in
    noop)
      pkg="$(z2_zapret2_package 2>/dev/null || true)"
      ver=""; [ -n "$pkg" ] && ver="$(z2_pkg_version "$pkg" 2>/dev/null || true)"
      z2_state_write adopted "already-managed" "$pkg" "$ver" "" "" || true
      z2_user_note_success || true
      say "zapret2 уже под управлением omavpn — ничего не меняю"
      return 0 ;;
    foreign)
      z2_state_write foreign "unmanaged-zapret2" "" "" "" "" || true
      say "найден чужой zapret2 без метки omavpn — не трогаю"
      return 0 ;;
    fresh)
      # Без признака установщика — отказ: состояние не пишем, ничего не трогаем.
      z2_fresh_authorized || die "отказ: --fresh без подтверждения установщика" \
        "(нужен Z2_FRESH_OK=1 или install_phase=pending в кэше пользователя)"
      say "принимаю свежеустановленный zapret2 (--fresh)" ;;
    none)
      say "ни zapret1, ни zapret2 не найдены — мигрировать нечего"
      return 0 ;;
    install_required)
      fail_early "пакет zapret2 не установлен: сначала поставь zapret2-bin" ;;
  esac

  z2_user_note_attempt || true
  say "бэкап → $(z2_backup_dir)"
  if ! make_backup; then
    # До изменений дело не дошло, поэтому откатывать нечего, а уже скопированное
    # не удаляем: restore.sh из неполного бэкапа может пригодиться. В состоянии
    # путь помечаем partial, чтобы это было видно в панели и в сообщении.
    z2_state_write failed "backup-partial" "" "" "partial:$back" "" || true
    z2_user_note_failure true || true
    echo "ОШИБКА: бэкап неполный, установка остановлена; частичная копия: $back" >&2
    exit 1
  fi

  say "отключаю legacy-автотюн"
  disable_legacy_autotune || fail "не удалось отключить legacy-автотюн"

  if [ -n "$(z2_legacy_unit 2>/dev/null || true)" ]; then
    say "останавливаю zapret.service"
    "$Z2_SYSTEMCTL" stop zapret.service || fail "не удалось остановить zapret.service"
    "$Z2_SYSTEMCTL" disable zapret.service >/dev/null 2>&1 || true
  fi

  if zapret2_wan; then
    wan=1
  fi
  if [ "$wan" = 1 ]; then
    say "принимаю zapret2 (zapret-setup.sh --adopt-zapret2)"
    bash "$Z2_SETUP_SCRIPT" --adopt-zapret2 || fail "принятие zapret2 завершилось с ошибкой"
  else
    say "WAN не найден: записываю marker, привязку доделает check-wan при старте"
    zapret2_mark "$(z2_config)" || fail "не удалось записать marker zapret2"
  fi

  say "ставлю автоподбор стратегии zapret2"
  bash "$Z2_STRATEGY_SCRIPT" || fail "zapret2-strategy-install.sh завершился с ошибкой"

  if [ "$wan" = 1 ]; then
    zapret2_wan || fail "WAN пропал во время миграции"
    zapret2_scope "$(z2_config)" check || fail "привязка WAN в конфиге zapret2 не сошлась"
    is_active_unit zapret2.service || fail "zapret2.service не запустился"
    if [ "$action" = fresh ]; then phase=adopted; else phase=migrated; fi
  else
    z2_has_marker || fail "marker zapret2 не записан"
    phase=pending
  fi

  pkg="$(z2_zapret2_package 2>/dev/null || true)"
  ver=""; [ -n "$pkg" ] && ver="$(z2_pkg_version "$pkg" 2>/dev/null || true)"
  [ "$action" = fresh ] && reason="fresh-install-adopted"
  z2_state_write "$phase" "$reason" "$pkg" "$ver" "$back" "" || \
    fail "не удалось записать состояние миграции"
  z2_user_note_success || true

  if [ "$phase" = pending ]; then
    say "готово: zapret2 принят, привязка WAN будет восстановлена при старте службы"
  elif [ "$action" = fresh ]; then
    say "готово: свежий zapret2 принят, бэкап $back"
  else
    say "готово: zapret1 → zapret2, бэкап $back"
  fi
}

cmd_rollback() {
  local dir="${1:-}"
  { [ -n "$dir" ] && [ -f "$dir/restore.sh" ]; } || die "укажи каталог бэкапа с restore.sh"
  if bash "$dir/restore.sh"; then
    z2_state_write failed "manual-rollback" "" "" "$dir" ok || true
    z2_user_note_success || true
    say "откат выполнен по бэкапу $dir"
  else
    z2_state_write failed "manual-rollback-failed; бэкап: $dir" "" "" "$dir" failed || true
    z2_user_note_failure true || true
    die "откат не удался, бэкап сохранён: $dir"
  fi
}

args=()
for a in "$@"; do
  case "$a" in
    --fresh) FRESH=1 ;;
    *) args+=("$a") ;;
  esac
done
set -- "${args[@]}"

case "${1:-}" in
  --plan)
    [ "$#" -eq 1 ] || die "использование: $0 --plan"
    cmd_plan ;;
  --migrate)
    [ "$#" -eq 1 ] || die "использование: $0 --migrate [--fresh]"
    need_root --migrate
    take_lock
    cmd_migrate ;;
  --rollback)
    [ "$#" -eq 2 ] || die "использование: $0 --rollback <каталог бэкапа>"
    need_root --rollback
    take_lock
    cmd_rollback "$2" ;;
  *)
    sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
    exit 2 ;;
esac
