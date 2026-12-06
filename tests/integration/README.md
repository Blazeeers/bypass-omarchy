# Живые проверки

`smoke_live.sh` проверяет уже установленный bypass на реальной машине:

- root-owned `/usr/local/libexec/omavpn/{omavpn,xray,sing-box}`;
- `cap_net_admin` только на root-owned `sing-box`, не на пользовательском;
- агент отвечает, VPN `on`, health `ok`;
- IP серверов из `route_exclude_address` не уходят в `omavpn0`;
- `zapret.service` замаскирован, `zapret.start` при TUN возвращает
  `disabled_by_vpn`;
- root-хук только запускает user-юнит `omavpn-net-rebuild`, polkit-правило на месте;
- YouTube/Discord/Google отдают 2xx.

Запуск:

```bash
./tests/integration/smoke_live.sh
```

Скрипт ничего не перезапускает и не меняет; при отсутствии `jq`/`curl`
сообщает об этом. Для проверки polkit-файла нужен `sudo -n` (на этой машине
NOPASSWD уже настроен).

Интеграционный прогон с реальным systemd/TUN/nft в отдельной VM — следующий
шаг; в CI он не запускается, потому что требует root и сеть.
