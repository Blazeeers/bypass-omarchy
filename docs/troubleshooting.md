# Диагностика

## Быстрая проверка «всё ли живо»

Самый быстрый способ — **виджет «Обходы»** в панели (иконка-щит, справа): цвет
щита и список показывают состояние VPN, zapret, tg-ws-proxy и бота; кнопка
«Проверить доступность» прогоняет живые запросы. Ниже — то же самое из терминала.

```bash
systemctl is-active zapret.service zapret-autotune.timer
omavpn --json status | python3 -m json.tool | head
zapret-autotune show
curl -s -o /dev/null -w 'youtube %{http_code}\n' https://www.youtube.com/
curl -s -o /dev/null -w 'discord %{http_code}\n' https://discord.com/
curl -s -o /dev/null -w 'max %{http_code}\n' https://max.ru/
journalctl --user -u telegram-inbox-bot -n 5
```



## Агент «недоступен» / сеть вот-вот изменится — сначала профиль

Сообщение панели «агент недоступен: /run/user/1000/omavpn/agent.sock»
означает, что RPC-соединение панели с агентом в этот момент не открыто, а не
обязательно что процесс мёртв. Проверить и сохранить картину целиком до
переключения Ethernet ↔ Wi‑Fi, сна или перезапуска помогает локальный профиль:

```bash
./omavpn-profile --label ethernet-before-wifi   # прямо из корня checkout, без установки/сети
# после install.sh:
omavpn-profile --label ethernet-before-wifi
# или то же через omavpnctl:
omavpnctl profile --label ethernet-before-wifi
```

Профиль пишется в `~/.local/state/omavpn/profiles/<UTC-время>-<метка>/`
(плюс `.tar.gz` рядом и ссылка `latest`). Он работает **без запущенного
агента и без сети**, занимает около секунды, не меняет маршруты/службы и не
читает секреты (ссылка подписки, `sub.json`, конфиги `singbox.json`/`xray.json`
и пароли NetworkManager исключены; остальной текст маскируется).

Внутри:

* `summary.txt` — короткая человекочитаемая сводка: сокет и RPC-пробы, сон
  процесса агента и его fd/потоков, default-маршруты и интерфейсы, состояние
  VPN/zapret/health, последние события;
* `agent.json`, `network.json`, `report.json`, `files.json`, `system.json` —
  структурированные данные, включая `/proc/net/unix` и соединения на сокет;
* `commands/` — вывод `ip`, `nmcli`, `iw`, `resolvectl`, `systemctl show`,
  `journalctl`, `ps`, `ss` (у каждой команды таймаут 2–3 с); в `ps_all` для
  всех процессов только имя `comm`, полные командные строки — лишь для
  процессов omavpn-контура в `ps_omavpn` (с маскировкой секретов);
* `files/` и `logs/` — маскированные копии state/settings/кэшей и хвосты
  `agent.log`, `singbox.log`, `xray.log`.

Полезные флаги: `--output DIR` — свой каталог, `--no-archive` — без архива,
`--live` — дополнительно сетевые проверки отчёта поддержки (по умолчанию
сеть не трогается), `--no-system` — только файлы omavpn и опрос сокета.

Если в `summary.txt` RPC `jobs.list`/`status.snapshot` отвечают `ok`, а
панель пишет «недоступен», проблема на стороне соединения панели (например,
после сна/перерисовки QML): перезапуск агента не нужен, достаточно проверить
`ss -xpn | grep agent.sock` и перезапустить панель/оболочку.

Панель больше не держит старый снимок как живой: при пропущенном событии
`state` транспорт сам запрашивает `status.snapshot`, хвостовой `state` из
серии быстрых изменений не теряется на дросселе, а если агент действительно
не отвечает дольше 30 с, шапка и виджет показывают «данные устарели» вместо
старых значений.

---

## YouTube не открывается, хотя VPN включён

Сначала — **идёт ли сейчас скан автотюна**: на время скана он выводит
Discord/YouTube напрямую (чтобы их видел nfqws), и они недоступны, пока не
завершится.

```bash
systemctl is-active zapret-autotune.service   # activating = идёт скан
tail -20 /var/log/zapret-autotune.log
```

Другие причины и что смотреть:

1. **Режим сети.** `zapret-autotune show`. Если `vpn` — Discord/YouTube должны
   идти через туннель. Проверь `~/.config/omavpn/direct_domains.txt` (в режиме
   `vpn` там только `max.ru`).
2. **VPN реально работает.** `omavpn --json status`, `omavpn check`. Если узел
   мёртв — `omavpn nodes`, выбери живой `omavpn profile N` / `omavpn node M`.
3. **Зависший/битый кэш.** `sudo zapret-autotune rescan`.
4. **Фантомная сеть.** Если в логе `net-unknown-` — обнови автотюн
   (`sudo bash zapret/zapret-autotune-install.sh`): в актуальной версии запуск
   на неопределённой сети пропускается.

---

## Бот не получает сообщения / файлы

Проверь VPN и API:

```bash
journalctl --user -u telegram-inbox-bot -n 20
curl -s -o /dev/null -w '%{http_code}\n' --max-time 10 https://api.telegram.org/
```

Ошибки `Temporary failure in name resolution` или `Network is unreachable`
означают, что нет рабочего туннеля (Bot API ходит только через VPN). Включи/почини
VPN (`omavpn on`, смени профиль).

---

## zapret не обходит

С 4.0.2 обход ставится пакетом `zapret2-bin` из AUR, а zapret1 переводится на
него автоматически. Состояние миграции: `bypass-status | jq .zapret2`; где
бэкап, как откатиться и что делать без AUR-хелпера — `docs/zapret2.md`.

```bash
systemctl status zapret.service
journalctl -u zapret.service -n 50
pgrep -a nfqws                 # nfqws должен быть запущен
grep -m1 NFQWS_OPT /opt/zapret/config
```

- Убедись, что `MODE_FILTER=hostlist` и `IFACE_WAN` — твой реальный интерфейс.
- Списки доменов: `/opt/zapret/ipset/list-google.txt` и
  `zapret-hosts-user.txt` (скрипт `zapret-hostlist.sh`).
- Серверы VPN должны быть в `/opt/zapret/ipset/zapret-ip-exclude.txt` (иначе
  zapret сломает туннель) — пересоздаётся `zapret-setup.sh`.
- Перебор стратегий вручную: `sudo bash zapret/zapret-strategy.sh scan`.
- Глубокий перебор: `sudo bash zapret/zapret-blockcheck.sh standard`
  (10–30 мин, VPN выключится; лог `/var/log/zapret-blockcheck.log`).
- Если `blockcheck` не находит ничего — в этой сети обход zapret невозможен,
  правильный режим `vpn`.

Ручное выключение обхода не отменяется: если `zapret2.service` остановлен
(`systemctl stop zapret2` или действие `zapret.stop` из панели), таймер
`zapret2-strategy.timer` и автоподбор больше его не поднимают. Сервис был
выключен до прогона — новая стратегия и привязка WAN сохраняются (в конфиг и
кэш), но запуска нет. Вернуть обход можно только явно: `zapret.start` /
`sudo systemctl start zapret2`.

`zapret.start` из панели (и `omavpn zapret start`) теперь включает и автозапуск
(`systemctl enable --now`), поэтому после перезагрузки обход возвращается сам.
`zapret.stop` снимает автозапуск (`disable --now`), так что ручное выключение
по-прежнему переживает ребут. Если служба запускалась вручную через
`systemctl start` и осталась `disabled` — выполните `sudo systemctl enable
zapret2`, иначе следующий ребут снова её выключит.

Кэш «нет стратегии» (6 часов) больше не запирает обход после ребута: запись,
сделанная до текущей загрузки, перепроверяется. Принудительный переподбор —
кнопка «Подобрать стратегию заново» в карточке диагноза или
`sudo zapret2-strategy rescan`.

---

## VPN не поднимается / медленный

```bash
omavpn --json status | python3 -m json.tool
omavpn check        # IP через туннель; прямой — best-effort
tail -40 ~/.local/state/omavpn/xray.log
tail -40 ~/.local/state/omavpn/singbox.log
```

- `omavpn check` измеряет выход через туннель (SOCKS → `cdn-cgi/trace`) и
  печатает `proxy_ip`/`loc`. Прямой IP — **best-effort**: при поднятом TUN обычный
  запрос ушёл бы в туннель, поэтому он берётся через WAN-интерфейс
  (`curl --interface`), а если интерфейс не определился — честно пишет «прямой
  IP не измерен» и `changed: false`. Это не ошибка VPN: судить о работе туннеля
  надо по `ok` (trace прошёл) и полю `proxy_ip`.
- Мёртвый узел: посмотри `omavpn nodes`, проверь доступность адресов и смени
  профиль/ноду (`omavpn profile N`, `omavpn node M`).
- Перезапуск: `omavpn restart`.

---

## OpenCode / агенты: `ECONNRESET` при работе VPN

Ошибка вида `Connection lost while reading the response: ECONNRESET` у
OpenCode/агента с DeepSeek возникает, когда TUN перехватывает запрос к API и
его обрывает перезапуск/`heal` sing-box или Xray. Критичные домены нужно
выводить из TUN целиком — через `route_exclude_address`, а не просто правилом
`direct` внутри sing-box.

DeepSeek API (`api.deepseek.com`, `deepseek.com`, `deepseek.ai`) выведен так по
умолчанию. Добавить свой домен/сеть:

```bash
printf '%s\n' 'example.org' >> ~/.config/omavpn/direct_outside_tun.txt
omavpn restart   # применит изменения; уже выведенные из TUN соединения не рвутся
```

Проверить, что адрес идёт мимо TUN (в выводе не должно быть `dev omavpn0`):

```bash
ip=$(getent ahostsv4 api.deepseek.com | awk 'NR==1{print $1}')
ip route get "$ip"
```

Если для домена стоит ручной `omavpn route set <домен> proxy`, он сильнее
списка вне TUN и вернёт домен в туннель. В сценарии «Максимум» исключения вне
TUN также отключаются.

## Steam Remote Play лагает / пропал звук

Симптом: стрим идёт через далёкий релей (например `country AE`, RTT 170+ мс),
картинка дёргается, звук пропадает — хотя хост в своей сети и прямой канал до
релея быстрый.

Причина: `api.steampowered.com` (метод `ISteamApps/GetSDRConfig`) уходил в
туннель, конфиг SDR падал по таймауту, и клиент выбирал релей наугад. Домены
SDR и подсети релеев Valve встроены как «напрямую», поэтому это не требует
правки файлов; профиль лишь закрепляет их явно.

```bash
grep -c "Failed to get SDR network config" ~/.steam/steam/logs/remote_connections.txt
grep -m5 "Timed out downloading\|GetSDRConfig" ~/.steam/steam/logs/remote_connections.txt
ss -tin | grep -A1 -m3 "155.133\."      # RTT до текущего релея
omavpn --json route list | python3 -m json.tool   # steampowered.com → direct
```

- Включи профиль «Steam Remote Play» (панель → Профили). Он ставит
  `steampowered.com`, `steamcommunity.com`, `steamusercontent.com` напрямую
  и не трогает туннель целиком.
- Если в `route list` домен уже `direct` с источником `always`, профиль не
  нужен: встроенный `ALWAYS_DIRECT_DOMAINS` его и так держит.
- RTT в `ss -tin` — до релея Valve; через туннель он выше прямого в разы.
  Если релей по-прежнему далёкий — переподключи стрим: клиент кэширует
  выбранный релей до конца сессии.

---

## Telegram Desktop (tg-ws-proxy)

```bash
pgrep -af tg-ws-proxy
ss -lntp | grep 1443
tail -30 ~/.config/TgWsProxy/proxy.log
```

- Нет трея — нужен `libayatana-appindicator` (на Omarchy обычно есть).
- Не подключается — перепроверь прокси в Telegram (`127.0.0.1:1443`, secret из
  `~/.config/TgWsProxy/config.json`).
- Фото/видео не грузятся — поправь DC→IP в настройках прокси Telegram (см.
  [telegram.md](telegram.md)).
- Бот/скрипт не достучался до `api.telegram.org` — нужен VPN: Bot API идёт через
  встроенный вход Xray `127.0.0.1:10810` (`HTTPS_PROXY`), а он поднимается только
  вместе с туннелем. Занятый порт виден так: `ss -ltnp | grep :10810`; health-строка
  «Telegram API (VPN)» объясняет причину.

---

## Полный сброс автотюна

```bash
sudo systemctl stop zapret-autotune.service
sudo rm -f /var/lib/zapret-autotune/*.strategy /var/lib/zapret-autotune/*.opt
sudo bash zapret/zapret-autotune-install.sh
```

## Где логи

| Лог | Что |
|---|---|
| `/var/log/zapret-autotune.log` | автотюн (выбор стратегии по сетям) |
| `/var/log/zapret-blockcheck.log` | глубокий перебор blockcheck |
| `journalctl -u zapret.service` | сам zapret/nfqws |
| `~/.local/state/omavpn/{xray,singbox}.log` | VPN-движки |
| `~/.config/TgWsProxy/proxy.log` | tg-ws-proxy |
| `journalctl --user -u telegram-inbox-bot` | бот |
