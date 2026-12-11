## TL;DR

> **Статус после аудита:** B1–B11 исправлены в PR #20
> (`fix/no-tun-without-wan`). Регрессии включены в
> `tests/test_network_state_followup_audit.py` и `tests/test_net_handover_watch.py`;
> актуальное поведение описано в `CHANGELOG.md`. Текст ниже сохранён как
> исходный отчёт аудита, а не как список открытых задач.


Аудит ветки `fix/no-tun-without-wan`, HEAD `84a4cd3`, 2026-12-10.
Рабочий код не изменён. PR #19/#20 не переоткрываются; дополнительно учтён
`84a4cd3`. Подтверждено 11 групп дефектов, P0 не установлен:

- **P1 B1:** guard обходит явный off; net-rebuild сохраняет окно off → restart.
- **P1 B2:** «физический WAN» допускает Docker/bridge/veth и linkdown.
- **P2 B3:** IPv4/main-only гейт снимает TUN при IPv6/policy WAN и блокирует proxy.
- **P1 B4:** положительные HTTP-пробы не доказывают путь TUN; proxy guard вообще не пробует трафик.
- **P1 B5:** down и dhcp6-change не запускают снятие/восстановление TUN.
- **P1 B6:** preflight-ошибка раньше проверки WAN оставляет прежний мёртвый TUN.
- **P1 B7:** повторный sing-box создаётся без новой проверки WAN.
- **P2 B8:** неудачная смена выбора оставляет session-on с прежним профилем/режимом.
- **P1 B9:** прерывание старта оставляет отделённые процессы; process-only остановка worker оставляет restart-writer.
- **P1 B10:** агент и CLI перезаписывают общий state.json без общей транзакции.
- **P2 B11:** после неудачного restart нет ограничения частоты следующих сетевых ремонтов.

### Границы доказательства

Проверки — sandbox, fake ip/curl/systemctl/logger/runuser, временные файлы и
безвредные процессы sleep. Реальные VPN, интерфейсы, NM, systemd и подписка
не менялись. IPv6/policy-route — модель маршрутизации, не end-to-end IPv6.
Успех fake HTTP означает только проверку алгоритма принятия решения.

До начала работы уже существовал незакоммиченный `tests/test_network_state_audit.py`.
Он сохранён без правок. Добавлен независимый
`tests/test_network_state_followup_audit.py` (далее **F**).
Подтверждённые отрицательные контракты в F помечены `xfail(strict=True)`:
это не исправления и не зелёная приёмка. `--runxfail` воспроизводит отказы.

## Где решается, можно ли создавать/оставлять TUN

| Точка | Решение и граница |
|---|---|
| `bin/omavpn:4298`, `:4309` | WAN = не omavpn0/lo в IPv4 main. Не проверяет физичность, linkdown, RPDB, IPv6. |
| `bin/omavpn:4510–4637` | preflight и запись выбора выполняются раньше WAN-гейта. |
| `bin/omavpn:4684` | последняя проверка WAN перед циклом создания sing-box; **не внутри** каждой попытки. |
| `bin/omavpn:4714`, `:4746`, `:5655` | HTTP SOCKS + обычный HTTP; route_via_tun проверяется для сервера, но не для HTTP-пробы. |
| `bin/omavpn:4379` | is_on проверяет процессы, не трафик. Это локальный статус, не health-доказательство. |
| `bin/omavpn:4402`, `:4424`, `:4457` | off/suspend останавливают процессы по pid; suspend перепроверяет WAN под ctrl.lock. |
| `bin/omavpn-net-rebuild:41`, `:92`, `:129`, `:138`, `:159`, `:182`, `:189` | WAN → suspend либо сессия/анти-флап/пробы → безусловный restart. |
| `bin/omavpn-guard:315`, `:338`, `:708`, `:715`, `:1637`, `:1679`, `:1810` | health/intent/backoff; start/restart без условного поколения сессии, в том числе из ветки off. |
| `lib/omavpn_core/supervisor.py:640`, `:984`, `:1060–1114` | FSM и отдельный opt-in local recovery. Последний использует guard.lock и expect-session/profile/node/mode под CLI ctrl.lock; не даёт разрешения частично живому стеку. |
| `lib/omavpn_core/liveness.py:211–226` | дешёвая локальная доступность процессов/интерфейса, сознательно не доказательство трафика. |
| `lib/omavpn_core/api.py:1803`, `panic.py:171`, `:263` | panic отключает autoconnect/local_recovery, вызывает VPN off; общей отмены bash-ремонтов нет. |
| `bin/omavpn:5860`, `:5902` | reset отдельно убивает известных writers и удаляет inode ctrl.lock; полная гонка reset не воспроизведена. |
| `system/95-omavpn-net:19`, `system/omavpn-net-sleep:7` | события запуска worker; net-rebuild.service ограничен 120 с и KillMode=process. |
| `zapret/zapret2-wan.sh:70–88` | отдельная проверка физического device, адреса, linkdown, IPv4/IPv6; не переносить дефекты VPN-гейта на исправленный zapret2. |

## B1. Явный off не является безусловным запретом для всей автоматики — P1

- **Сценарий:** session=off, Telegram сломан и локальный restart не помог; либо off публикуется после последнего чтения session_now в worker.
- **Ожидание:** автоматика не включает VPN без нового ручного on.
- **Факт:** guard намеренно доходит до vpn_up из ветки want=off; worker после финального чтения делает безусловный restart. Оба старта без generation-CAS.
- **Где:** `bin/omavpn-guard:1777–1812`, `:708–723`; `bin/omavpn-net-rebuild:182–189`.
- **Доказательство:** F::`test_guard_explicit_off_is_not_permission_to_start`, F::`test_worker_off_after_last_session_read_wins`. Во втором тесте детерминированная подстановка off в logger задаёт конкретный interleaving, а не случайный sleep.
- **Минимальный фикс:** отделить явный off от auto-намерения; убрать VPN fallback при явном off; автоматический restart/start должен проверять сессию/поколение под ctrl.lock. Текущий expect-session путь запрещает живые процессы: нельзя просто передать ему те же флаги без условного restart-контракта.
- **Риск регрессии:** потеря желательного VPN-fallback в auto; не смешивать auto с явным off.

## B2. Нефизический или linkdown default принимается за WAN — P1

- **Сценарий:** единственный default через docker0, br-audit, veth123 или wlan0 linkdown.
- **Ожидание:** эти записи сами по себе не разрешают TUN.
- **Факт:** CLI возвращает true, worker оставляет туннель. Отбрасываются только omavpn0/lo.
- **Где:** `bin/omavpn:4280–4306`; `bin/omavpn-net-rebuild:41–56`.
- **Доказательство:** F::`test_cli_rejects_non_wan_default`, F::`test_worker_rejects_non_wan_default` (8 случаев).
- **Минимальный фикс:** проверять устройство/нижний физический линк, up/carrier/адрес и linkdown; общая семантика CLI и worker. Не ограничиваться расширением blacklist имён.
- **Риск регрессии:** физический WAN через bridge/bond/VLAN; разрешать проверенную цепочку нижних интерфейсов, не запрещать любой bridge автоматически.

## B3. IPv4 main обязателен даже при другом пригодном WAN и в proxy — P2

- **Сценарий:** только IPv6 WAN; пригодный default в policy table; mode=proxy без IPv4 default.
- **Ожидание:** учитывать реально выбранный физический egress; proxy не зависит от TUN-гейта.
- **Факт:** worker вызывает suspend при доступном ином WAN; proxy CLI падает до своей SOCKS-проверки. Поддержка полноценного IPv6 дополнительно ограничена curl -4 и DNS ipv4_only.
- **Где:** `bin/omavpn:4281`, `:4637`, `:3878`; `bin/omavpn-net-rebuild:56`, `:147–150`.
- **Доказательство:** F::`test_worker_recognizes_wan_outside_ipv4_main`, F::`test_proxy_start_without_ipv4_default`.
- **Минимальный фикс:** TUN-гейт только для tun; проверка адресных семейств и выбранного RPDB egress. Для IPv6 явно решить поддержку или честно объявить ограничение; одной команды ip -6 недостаточно.
- **Риск регрессии:** не принять любой default в неиспользуемой таблице за действующий WAN; не ломать IPv4 SOCKS-only.

## B4. Ложное здоровье трафика — P1

- **Сценарий:** в таблицах есть лишь посторонняя подсеть omavpn0, probe идёт через wlan0 и получает 200; в proxy xray жив, но нода не передаёт трафик.
- **Ожидание:** здоровье TUN требует проверенного пути; proxy требует SOCKS-трафика.
- **Факт:** worker принимает любую строку маршрута через TUN, CLI принимает обычный curl=200; guard proxy возвращает успех только по running+PID. Проверка server route защищает от петли к серверу, но не от обхода TUN health-пробой.
- **Где:** `bin/omavpn-net-rebuild:159–176`; `bin/omavpn:5655–5670`; `bin/omavpn-guard:315–325`.
- **Доказательство:** F::`test_worker_does_not_confuse_direct_http_with_tun`, F::`test_cli_tun_probe_requires_tun_path`, F::`test_guard_proxy_probe_must_observe_traffic`.
- **Минимальный фикс:** проверять путь конкретной пробы/семейства вместе с HTTP; proxy использовать уже имеющуюся vpn_traffic_ok. Если нужно доказать именно proxy-outbound sing-box, обычный final=direct probe этого тоже не доказывает.
- **Риск регрессии:** split-routing normal закономерно выпускает часть доменов direct; выбирать специальную пробу, а не объявлять рабочий split-mode сломанным.

## B5. Потеря маршрута не запускает worker — P1

- **Сценарий:** NM down, dhcp6-change (добавочно vpn-down).
- **Ожидание:** событие вызывает проверку WAN и, при его потере, снятие TUN.
- **Факт:** dispatcher выходит; оставленный TUN не снимается этим механизмом. Таймер guard — не гарантированный быстрый fallback и может находиться в backoff.
- **Где:** `system/95-omavpn-net:19–24`.
- **Доказательство:** F::`test_dispatcher_route_loss_notifies_worker`.
- **Минимальный фикс:** обрабатывать нужные loss/IPv6 события с coalescing и физическим гейтом. Продумать событие, пришедшее пока oneshot уже активен: повторный systemctl start сам по себе не очередь.
- **Риск регрессии:** storm событий и реакции на собственный TUN; фильтровать источники, объединять события.

## B6. Preflight отказывает до аварийной очистки — P1

- **Сценарий:** прежний TUN без WAN; restart встречает отсутствующий бинарь, подписку/ноды или отклонённый конфиг.
- **Ожидание:** ранний отказ не оставляет TUN, перехватывающий трафик без выхода.
- **Факт:** исключение раньше wait_default_route и try/except; suspend/stop не вызываются.
- **Где:** `bin/omavpn:4570–4622`, `:4637`, `:4755`.
- **Доказательство:** F::`test_preflight_failure_still_releases_dead_tun` (5 причин).
- **Минимальный фикс:** аварийная проверка WAN/снятие старого tun под ctrl.lock до preflight либо единый failure-cleanup с различением здорового старого VPN и мёртвого TUN.
- **Риск регрессии:** нельзя гасить здоровый VPN только из-за невалидного нового профиля.

## B7. WAN проверяется один раз перед всеми retry — P1

- **Сценарий:** первая попытка sing-box не передаёт трафик, WAN исчезает перед второй.
- **Ожидание:** без WAN вторая попытка не создаёт TUN.
- **Факт:** повторный spawn sing-box выполняется при WAN=false. Общий except затем очищает процессы при штатном завершении, но инвариант уже нарушен, а таймаут усугубляет B9.
- **Где:** `bin/omavpn:4684–4695`, `:4738–4743`.
- **Доказательство:** F::`test_retry_rechecks_wan_before_each_singbox_spawn`.
- **Минимальный фикс:** WAN-гейт непосредственно перед каждой попыткой, включая stack fallback; перепроверка после старта перед фиксацией успеха.
- **Риск регрессии:** короткие DHCP-переходы; ожидание должно оставаться в общем ограниченном бюджете.

## B8. Session-on может описывать уже другой выбор — P2

- **Сценарий:** разрешена сессия profile=1/node=3/proxy; явный on выбирает 0/-1/tun, но WAN не приходит.
- **Ожидание:** сохранённое намерение соответствует новому принятому выбору либо выбор целиком откатывается.
- **Факт:** settings обновляются, а _ensure_session_on ничего не делает при прежнем state=on. Session tuple остаётся старым; безопасный local recovery блокируется mismatch-проверкой.
- **Где:** `bin/omavpn:4442–4452`, `:4627–4642`; `lib/omavpn_core/supervisor.py:1092–1100`.
- **Доказательство:** F::`test_failed_new_selection_session_matches_settings`.
- **Минимальный фикс:** согласованно записывать новое явное намерение/поколение и tuple; автоматический retry не должен случайно менять поколение или выбор.
- **Риск регрессии:** stale автоматический writer может легализовать чужой выбор, если переписывать session при каждом отказе без проверки происхождения.

## B9. Отмена oneshot/start не транзакционна — P1

- **Сценарий:** SIGTERM CLI во время проверки после spawn; отдельно — сигнал только главному PID net-rebuild, как при KillMode=process.
- **Ожидание:** отменённый незавершённый старт убирает детей; остановленный worker больше не выполняет ремонт.
- **Факт:** CLI погибает, оба отделённых процесса продолжают жить; при process-only остановке worker продолжает жить его restart-CLI. В тестах вместо VPN работают sleep. Реальный systemd-manager timeout не запускался.
- **Где:** `bin/omavpn:4103–4110`, `:4755`; `system/omavpn-net-rebuild.service:9–12`; `bin/omavpn-net-rebuild:189`; `bin/omavpn-guard:710`, `:717`.
- **Доказательство:** F::`test_sigterm_during_start_cleans_detached_children`, F::`test_process_only_unit_kill_does_not_leave_restart_writer`.
- **Минимальный фикс:** отделить владение долгоживущим VPN от cgroup oneshot; cleanup/trap и отмена управляющих детей при незавершённом старте. Нужен контракт отмены, а не только except Exception.
- **Риск регрессии:** простая замена KillMode=control-group убьёт и успешно поднятый VPN после oneshot. SIGKILL не лечится Python finally.

## B10. CLI runtime и снапшот агента имеют одного незащищённого владельца файла — P1

- **Сценарий:** агент прочитал snapshot; CLI выполнил suspend; агент сохранил старый snapshot. Отдельно первый запуск агента над CLI-only файлом без schema=2.
- **Ожидание:** running/last_error/last_heal не теряются и не откатываются.
- **Факт:** старый running=true и пустой last_error возвращаются после suspend; CLI-only поля полностью теряются при переходе к initial_state. Atomic rename исключает половину JSON, но не lost update.
- **Где:** `lib/omavpn_core/supervisor.py:465`, `:546`; `lib/omavpn_core/state.py:247–249`, `:267–297`; `bin/omavpn:4412–4438`.
- **Доказательство:** F::`test_agent_stale_snapshot_cannot_undo_cli_suspend`, F::`test_first_agent_save_does_not_drop_cli_runtime`.
- **Минимальный фикс:** выделить CLI-owned runtime либо согласовать обновление owned-полей в короткой общей транзакции. Не держать ctrl.lock во время всего тяжёлого сбора агента.
- **Риск регрессии:** совместимость старых читателей state.json и порядок ctrl/settings locks.

## B11. Неудачные сетевые ремонты не имеют собственного backoff — P2

- **Сценарий:** четыре последовательных быстрых NM-события, каждый restart падает.
- **Ожидание:** повтор разрешён скоро после временного отказа, но частота полного ремонта ограничена.
- **Факт:** все четыре события выполняют restart; MARK удаляется после каждого отказа. Guard-backoff не применяется к net-rebuild.
- **Где:** `bin/omavpn-net-rebuild:138–143`, `:195–199`.
- **Доказательство:** F::`test_failed_worker_repairs_are_rate_limited`.
- **Минимальный фикс:** отдельный короткий failure-retry deadline и счётчик, а не возврат прежнего 60-секундного success-антифлапа после любой ошибки; reset при достоверной смене сети/suspend.
- **Риск регрессии:** слишком длинная пауза снова потеряет единственное событие возвращения WAN. Сохранить право отложенной повторной попытки.

## Матрица сценариев

«Покрыт» означает проверку логики sandbox, **не** доказательство настоящей
доставки пакетов или поведения kernel/systemd в интеграции.

| Сценарий | Результат | Основание/предел |
|---|---|---|
| Wake: WAN через 0/2/5/20/40 с × missing/empty/rotated/old/fresh log | Покрыт | pre-existing audit::test_wake_wait; 25 случаев. Suspend на 3 с fresh-error или 20 с; при 40 с возврат требует нового event/таймера. |
| wlan0 → enu1 → wlan0 | Покрыт частично | F::test_interface_handover_healthy_stack_is_unchanged; снимки каждого интерфейса, не реальный NM handover. |
| Default только omavpn0 | Покрыт | existing audit + test_review_411_issue13::test_net_rebuild_suspends_tun_when_only_own_default_exists. |
| TUN + физический main, разные metric; lo | Покрыт | existing audit::test_default_metrics_and_loopback; наличие подходящей записи, не оптимальность выбора metric. |
| Действующий physical WAN вне IPv4 main; IPv6-only | Баг B3 | Нет end-to-end IPv6. |
| Docker/bridge/veth/linkdown default | Баг B2 | CLI + worker. |
| DNS не отвечает при запуске | Покрыт частично | F::test_start_failure_stops_both_workers[dns] моделирует failed HTTP; реальный DNS bootstrap/getaddrinfo budget не измерен. |
| WAN исчез во время restart до первого TUN | Покрыт | existing audit::test_start_rechecks_wan_before_creating_tun. |
| WAN исчез между retry | Баг B7 | Повторный spawn без WAN. |
| WAN вернулся перед suspend | Покрыт | F::test_suspend_returned_wan_is_noop и existing audit; фикс 84a4cd3. |
| State missing/broken/stale × session missing/broken/off при TUN без WAN | Покрыт частично | 12 existing audit::test_orphan_removed_without_wan: доказан вызов suspend, не фактическое снятие orphan без pid. |
| Sing-box мёртв ± TUN; xray жив; оба мертвы; fake running=true | Покрыт | existing audit::test_worker_health, review_411_issue13; агент различает dead/partial/unknown. |
| Процессы и интерфейс живы, трафика нет | Покрыт частично / Баг B4 | HTTP failure запускает worker; proxy guard слеп. |
| HTTP=200, но probe обходит TUN | Баг B4 | Не путать с допустимым final=direct внутри самого sing-box. |
| Session off уже перед worker / off во время HTTP | Покрыт | existing audit; повторное чтение исправлено 84a4cd3. |
| Off после последнего чтения worker; guard после explicit off | Баг B1 | Условие должно проверяться в CLI под локом. |
| Ручной off пока ctrl.lock занят | Не покрыт новой гонкой | Код намеренно возвращает busy, не ставит off в очередь; успешный off не отменён одновременно выполняющимся CLI writer. |
| On без WAN, session отсутствует/off | Покрыт | F::test_initial_no_wan_really_preserves_session. |
| Смена профиля/ноды/режима в ходе лечения | Покрыт частично / Баг B8 | Агент отвергает stale tuple/generation; bash-restart без CAS, failed new selection рассогласован. |
| suspend и on одновременно; guard + worker одновременно | Не покрыт полной гонкой | CLI ctrl.lock проверен существующими тестами; нет общего cancellation-контракта и очереди между всеми orchestrators. |
| Агент restart при активном TUN | Покрыт частично / Баг B10 | test_fix_tun_health::test_agent_unit_keeps_vpn_on_restart — unit-конфигурация; state гонка подтверждена отдельно. |
| Таймаут/TERM посреди restart | Баг B9 | Два безопасных process-теста; реальный systemd timeout не запускался. |
| Сон посреди restart | Не покрыт | Нет настоящего suspend/kernel integration. |
| Panic во время ремонта | Покрыт частично | test_liveness_final::test_panic_disables_local_recovery; guard-off нарушение B1; полный конкурентный panic не запускался. |
| Reset во время ремонта | Не покрыт | Удаление inode ctrl.lock и неполный перечень writers требуют отдельного теста. |
| Анти-флап success, reset после suspend | Покрыт | existing audit; failure без паузы — B11. |
| Guard backoff насыщается и сбрасывается на смене сети | Покрыт | F::test_guard_backoff_is_bounded_and_reset_on_network_change + existing audit same-network test. |
| Proxy без WAN / proxy без трафика | Баг B3 / B4 | TUN-зависимость и слепое здоровье — разные причины. |
| strict_route=true и сохранность main physical default | Не покрыт kernel-тестом | Генерируется auto_route/strict_route, фактические правила версии sing-box не проверены. |
| Нет cap_net_admin | Покрыт частично | Симулированный failed wait_iface очищает оба worker; получение caps реальным ядром не запускалось. |
| Нет xray/sing-box/подписки/серверов | Баг B6 | Старый TUN не очищается на preflight. |
| last_error устарел/пуст; агент и CLI пишут параллельно | Баг B10 | Детерминированный read → suspend → save. |
| DNS после снятия TUN, 172.19.0.2 | Не покрыт end-to-end | F::test_suspend_does_not_rewrite_dns_settings_or_restart_tg_unit: только отсутствие side effects. В коде нет записи system resolver на этот адрес; наличие реального чужого stale DNS не проверялось. |
| Telegram bridge/unit после снятия TUN | Покрыт частично | Suspend останавливает только xray/sing-box, unit не трогает; доступность Telegram после этого не проверена. |
| zapret2 WAN-wait/смена WAN/ручной stop | Покрыт существующими тестами | test_zapret_scripts/test_zapret2_state; новых дефектов PR #19 не заявлено. |

## Не подтвердившиеся гипотезы

1. Начальный on без WAN теряет session-on: **не подтвердилось**. Падение
   pre-existing test_initial_no_wan_preserves_requested_start — дефект теста:
   _prepare_cmd_on по умолчанию заменяет _session_on на no-op. Новый тест
   использует patch_session=False и проходит. Исходный файл не исправлялся.
2. Любой failed restart закрывает сессию: уже исправлено 84a4cd3; existing
   test_failed_auto_restart_preserves_session проходит.
3. Suspend снимает VPN несмотря на уже вернувшийся WAN: не подтвердилось,
   повторная проверка под ctrl.lock работает. Непригодный default — отдельный B2.
4. Старый/ротированный/пустой singbox.log сам по себе всегда форсирует
   route_lost: не подтвердилось в проверенной матрице; fresh error — форсирует.
5. Worker всегда поднимает явный session-off или off во время HTTP: не
   подтвердилось для этих двух интервалов. B1 — более позднее окно.
6. Guard теряет backoff на той же сети или превышает часовой потолок: не
   подтвердилось; смена net_key корректно сбрасывает backoff.
7. Перезапуск агента обязан убивать активный VPN по cgroup: конфигурация
   KillMode=process уже защищена существующим тестом; это не доказывает
   корректную отмену незавершённого старта (B9).
8. Suspend сам записывает 172.19.0.2 в системный resolver или перезапускает
   Telegram unit: не обнаружено; настоящий DNS fail-open ещё требует интеграции.

## Теоретические риски — не выдаются за новые подтверждённые баги

- Потерянное NM up, пришедшее пока systemd oneshot active: start не является
  очередью следующего прогона; требует теста настоящего manager или его модели.
- Если suspend отказал по busy ctrl.lock, worker логирует ошибку и выходит 0;
  повторная попытка не гарантирована этим worker. Нужен полный interleaving.
- Reset удаляет lock inode, не включая net-rebuild в RESET_UNITS и suspend в
  RESET_CLI_PATTERNS; гонка с живым writer пока не доказана тестом.
- Orphan/persistent TUN без достоверного pid может пережить вызов suspend:
  проверена только маршрутизация решения к suspend, а не kernel teardown.
- Wall-clock anti-flap/backoff, DNS bootstrap latency, потеря carrier без NM
  события, одновременные несколько metrics — нужны дополнительные испытания.
- local liveness=ok означает процессы/интерфейс, а не проверенный интернет;
  не использовать этот локальный сигнал как замену сетевому health.

## Результаты прогона

- Исходный полный набор: **1598 passed, 15 failed**, 86.93 с.
- Полный набор с новым аудитом: **1607 passed, 31 xfailed, 15 failed**, 84.75 с.
- Только F: **9 passed, 31 xfailed**.
- Только F с `--runxfail`: **31 failed, 9 passed** — все 31 являются
  проверками нарушенных инвариантов из B1–B11, не ошибками setup.
- Все 15 обычных падений полного набора расположены в ранее существовавшем
  `tests/test_network_state_audit.py`; 14 относятся к подтверждённым группам,
  одно — ложнопадающий тест с no-op `_session_on`, описанный выше.
- Следовательно, **полный набор не зелёный**. Strict xfail нового аудита не
  следует трактовать как исправление продукта.

## Повторный прогон

```bash
# Если окружение ещё не создано:
uv venv /tmp/omavpn-audit-venv
uv pip install --python /tmp/omavpn-audit-venv/bin/python pytest

P=/tmp/omavpn-audit-venv/bin/python
$P -m pytest -q tests/
$P -m pytest -q tests/test_network_state_followup_audit.py
$P -m pytest -q --runxfail tests/test_network_state_followup_audit.py
$P -m pytest -q --runxfail tests/test_network_state_followup_audit.py -k 'sigterm or process_only'
# Не считать заранее существовавшие тесты изменениями аудита:
$P -m pytest -q tests/ --ignore=tests/test_network_state_audit.py
```

Логи этой сессии: `/tmp/omavpn-full-audit.log` (исходный полный прогон),
`/tmp/omavpn-full-audit-final.log` (после добавления F),
`/tmp/omavpn-followup-reproduce.log` (`--runxfail`).

## Следующий шаг — после согласования

Сначала согласовать точечный PR: явный off/CAS (B1), владение runtime (B10),
отмена старта (B9), физический WAN и teardown (B2/B5/B6/B7). Затем B3/B4/B8/B11.
Сохранить функциональность PR #19/#20 и 84a4cd3; не возвращать потерю session
или длинный success-антифлап на каждый failed restart.

Отдельным разрешённым этапом — rootless namespaces + частный systemd manager,
эмуляция WAN/DNS и проверка пакетов до/после снятия TUN. На живом desktop
ничего не запускать без отдельного разрешения.
