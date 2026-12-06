# zapret: DPI-обход и автотюн

Каталог со скриптами обхода блокировок Discord/YouTube (zapret/nfqws) и
автоматического подбора стратегии под текущую сеть.

**Версии.** Скрипты версионно-осознанные: общий слой `zapret-env.sh`
автоматически выбирает **zapret2** (`/opt/zapret2`, ядро `nfqws2`,
`NFQWS2_OPT`/`NFQWS2_ENABLE`, `zapret2.service`, `blockcheck2.sh`) при его
наличии, иначе откатывается на zapret1 (`/opt/zapret`, `nfqws`). Переопределение
для тестов/ops: `ZAPRET_FORCE_VERSION=2|1`, `ZAPRET_DIR_OVERRIDE=<dir>`.

Полная документация — [../docs/zapret.md](../docs/zapret.md).

## Файлы

| Файл | Запуск | Назначение |
|---|---|---|
| `zapret-env.sh` | подключается | выбор версии zapret и общих путей/переменных |
| `zapret-autotune` | от root (сервис) | подбор/применение стратегии, кэш по сетям, откат на VPN |
| `zapret-autotune-install.sh` | `sudo bash` | установка сервиса, таймера, NM-хука |
| `zapret-blockcheck.sh` | `sudo bash` | глубокий перебор штатным `blockcheck(2).sh` |
| `zapret-setup.sh` | `sudo bash` | базовый конфиг zapret + исключение серверов omavpn |
| `zapret-hostlist.sh` | `sudo bash` | режим hostlist + списки Discord/YouTube |
| `zapret-strategy.sh` | `sudo bash` | ручное переключение/перебор пресетов |

## Порядок установки

```bash
yay -S zapret-git            # или установка zapret2 (bol-van/zapret2)
sudo bash zapret-setup.sh
sudo bash zapret-hostlist.sh
sudo bash zapret-autotune-install.sh
```

Управление:

```bash
sudo zapret-autotune run|rescan|tune-wan
zapret-autotune show
```
