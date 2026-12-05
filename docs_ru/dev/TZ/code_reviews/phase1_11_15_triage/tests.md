<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Триаж находок ревью по тестам (1.11а–1.15е), коммит `192d03a`

Источники: консолидация `docs_ru/dev/TZ/code_reviews/phase1_11_15_review.md` §5, §8 (вопросы 11, 22–24), оригинал
`phase1_11_15_agent_reports/tests.md`. Канон тестов: `.claude/skills/general-coding/SKILL.md` §13 (строки 245–275),
`tests/__main__.py`, `tests/base.py`. Код не менялся. Запущено: `tests.stand.requests.test_requests_stand` (один раз),
`tests.contract.kernel.snapshots.test_facts`, `tests.contract.kernel.world_lock.test_settings_and_layout` под
`-W error::ResourceWarning`.

**Итог по вердиктам** (25 строк таблицы):
- подтверждено, чинить — 15;
- подтверждено, правка только в ТЗ или вместе с другой находкой — 3 (C-2, C-5, «дыры»);
- так задумано — 1 (C-1, стендовая часть);
- опровергнуто — 0;
- нужен вердикт архитектора — 7 строк, 6 вопросов: T-02 (класс), T-06 и T-10 (один вопрос), T-08, T-11, T-15,
  сторона сборщика в T-16. В §4 к ним добавлен вопрос C-6. Опровергнутых
нет; две поправки к ревью: `CHILD_DEADLINE` — не ×4 с тремя значениями, а ×10 с семью; у T-05 из двух мест бутстрап-
стенда настоящая гонка с красным исходом — только `:149` (сирота), `:138` кончается выходом 0 и при проигранной гонке.

---

## 1. Таблица

| № | ур. | вердикт | адрес | суть | форма правки | риск / что охраняет | какие тесты написать |
|---|---|---|---|---|---|---|---|
| T-01 | А | подтверждено, чинить | `tests/contract/kernel/snapshots/test_facts.py:56` | `assertTrue(... .is_degenerate or True)` всегда истинно. Детерминированно проверить «P сразу после I вырожден» нельзя: таймер фактов с `PERIOD=0.05` (`:19`) может тикнуть между кадрами | убрать строку; если нужен сдвиг курсора, вызвать без ассерта и с комментарием. Вырожденный P проверять там, где фактов нет (контекст без `facts`): там это детерминированно | риска нет, ассерт ничего не охранял | «P без изменений вырожден» на контексте без фактов (если такого теста ещё нет в `snapshots/test_frames.py`) |
| T-02.1 | Б | подтверждено, чинить (часть с файлом) | `tests/contract/kernel/world_lock/test_settings_and_layout.py:49` | `open(manager.__file__).read()` без `with`: при `-W error::ResourceWarning` в выводе есть «unclosed file …/world_lock/manager.py». Тот же дефект: `tests/contract/kernel/transport_075/test_acts.py:123,125` (`open(witness).read()` дважды) | `with open(...) as f`. Сам грёп подстрок заказан ТЗ 1.15е §3 п.5 (строка 438: «`AckCollector` и `_pending` в коде отсутствуют (тест-грепом по модулю)»), поэтому снимать его или нет — по вопросу 22 | без риска | — |
| T-02 (класс) | Б/? | нужен вердикт архитектора | 9 мест, ниже таблица §8 | AST- и текстовые грёпы исходников. Их прямо заказали ТЗ 1.11а §3 п.12 («тест по исходнику»), 1.11б §4 п.11, 1.11в §4 п.7, 1.11г §4 п.11, 1.15 §3 1.15а п.9, 1.15е §3 п.5. Второе ревью (T-01, принято в `phase1_revision_review2_report.md:41`) велит переносить их в линтер. Две правды | по вердикту: в линтер то, чего в линтере нет (§8), дубли снять. П.7–8 (реестры) — в `tests/contract/repo/test_registry_generators.py` | правило линтера бьёт по всему ядру. Новое правило может дать нарушения в файлах, которые сейчас зелёные: перед включением прогнать `tools/lint/run.py` | пара фикстур `tests/lint/<id>/{good,bad}.py` на каждое новое правило |
| T-02.7–8 | Б | подтверждено (тавтология в полном прогоне) | `snapshots/test_golden.py:54-62`, `integrity/test_kernel_integrity.py:52-57` | `tests/__main__.py:114` (`_zero_layer` → `update_registries`) перегенерирует реестры до discovery, поэтому в `python -m tests` тест сравнивает файл с самим собой. Смысл есть только при одиночном запуске | вариант 1: тест зовёт генератор в режиме «сравнить, не писать» и сверяет с файлом. Вариант 2: перенести в `contract/repo/test_registry_generators.py` | без риска | — |
| T-03 | Б | подтверждено, чинить (дубли) / вопрос 22 (остальное) | `data_units/test_activities_public_contract.py:16-22`; `process_rooms/test_boot_record.py:68-70`, `test_launch_config.py:44-47`, `test_broadcast.py:101-107`, `test_shell_states.py:74-81`; `kernel_lock_and_context/test_type_honesty.py`, `test_enumeration_constants.py:45-48`; `multimodal_manager/test_two_bodies.py:172-173`; `block_manager/test_body_hold.py:168-170`; `data_units/test_meta_public_api.py:98-103` | тесты «имя есть / имени нет» | `hasattr(ModuleContext, …)` снять: их полностью покрывает `modules_manager/test_context.py:76-100`, который проверяет полноту и сигнатуры дверей и отсутствие `KERNEL_ONLY_DOORS` (`kernel_set_global_variable_atomic` есть в `kernel/modules/context.py:76`). проверка маркера операции на значение `atomic` покрывает правило `decorator_postfix_match`. Остальное — по §8 | снятие ничего не открывает, всё дублировано | — |
| T-04 | А | подтверждено, чинить | `modules_manager/test_unload_and_shutdown.py:110-124`; `data_units/test_meta_public_api.py:24-26` | подмена приватного `subsystem._shutdown_async` и `meta._store` (против §13.6 «мокать функции ядра») | порядок остановки уже наблюдаем штатно: `Kernel.shutdown_order()` (`kernel/kernel.py:414`) и `start_order()`. Ассерт: `kernel.shutdown_order() == tuple(reversed(kernel.start_order()))` плюс `pool.is_closed`. Асинхронная фаза идёт по тому же `reversed(self._started)` (`kernel.py:465-466`). Обёртку `_PublicOnly` снять: статически то же стережёт `sync_private_access` (`rules_reuse.py:151`) | асинхронная фаза перестанет наблюдаться отдельно от синхронной. Если её порядок — контракт, нужен наблюдаемый признак (вопрос 7 оригинала) | — (правка самого теста) |
| T-05 | А | подтверждено, чинить | `stand/bootstrap/test_bootstrap_stand.py:149` (гонка), `:138`, `:69`; `stand/snapshots/test_freeze_stand.py:62,85` | сон вместо синхронизации. Механизм для `:149`: §2 | ждать наблюдаемого состояния: `shell_state == SHELL_ATTACHED` (помощник `_attached`, `stand/requests/test_requests_stand.py:34-38`, вынести в общий дом, §9). У freeze — ждать, пока у ребёнка заведётся зеркало: первый вложенный кадр `LABEL_CHILD_FRAME` в P-кадре (как `_p_frames_until_child_frame`, `test_requests_stand.py:40-51`) | стенды станут быстрее и устойчивее. Риск: предикат «подключено» должен значить «корневая поднята», а не «канал открыт» | — |
| T-06 | А/? | нужен вердикт архитектора (вопрос 23) | `stand/snapshots/test_capture_stand.py:32-35,113-115`; `test_chaos_oracle_stand.py:461-463`; `stand/world_lock/test_world_lock_stand.py:95` | 30-секундный стенд с порогами в мс (медиана 10, p95 30) лежит в `FAST_LAYERS` (`tests/__main__.py:49`) | по вердикту: пороги в slow/soak, в быстром слое — функциональная короткая версия | обратная сторона: замер перестанет ловить регрессии производительности на каждом прогоне | короткий функциональный стенд «журнал не копится» (5 с, без порогов) |
| T-07 | Б | подтверждено, чинить (по месту) | `worker_pool/test_lease.py:150-162` (`b[0] < max(a1[1],a2[1])`: красный, если третий воркер спавнится дольше 0,8 с); `multimodal_manager/test_delete.py:33-39` (`sleep(0.2)`, затем `assertFalse(deleting.done())`: красный, если работа на 0,8 с кончилась раньше); `test_chain_matrix.py:586-588`; `worker_pool/test_worker_process.py:113-118,160-169`; окна в `cascade_*`, `arbiter_and_grants:200`, `freeze_holder:59,112` | окна «за N мс не случилось» и ожидания, основанные на «успеет». Опросы с дедлайном (`transport_075/test_acts.py:123-137`, `pool_events.py:92-98`) §13.6 допускает как оснастку наблюдения, это вопрос дублей (T-09), не нарушение | для «идёт одновременно» — ворота: тело ждёт на событии, тест убеждается, что вошли оба. Для «ждёт работающего» — тело-заглушка держится до явного сигнала теста, а не 0,8 с. Для негативных окон — одна константа «окно тишины» с физикой | правки только в тестах. Фикстуры воркеров `samples`/`objects` получат ворота | — (сами тесты) |
| T-08 | Б | нужен вердикт архитектора (вопрос 11 консолидации) | `tests/_dummies/process_rooms/child_set/stand_rooms/flow.py` (265 строк: `OUTBOX`, `SENT`, `PUMPING`, ожидание `launch_params`, опрос `asyncio.sleep(QUANTUM)` в `:34,49,98,116`); пользуются `stand/process_rooms/_support.py`, `stand/world_lock/test_world_lock_stand.py`, `chaos/process_rooms` (через `stand.process_rooms._support`) | вторая, упрощённая реализация стороны ребёнка | по вердикту: (а) дверь ядра «проекция ленты в канал», фикстура удаляется; (б) `child_set` → настоящий `modules/bootstrap` + тулы `stand_*` | стенды world_lock/freeze/child_worlds/chaos начнут гонять бутстрап. Его дефекты (CH-xx) станут красными там | — |
| T-09 | Б | подтверждено, чинить | таблица §9 | дубли помощников. Поправка к ревью: `CHILD_DEADLINE` объявлен в 10 местах с 7 значениями (`DEADLINE*2/3/4`, `10.0`, `60.0`, `90.0`) | общий дом, §9 | импорт `tests/base.py` из ядра сейчас не нужен (base без ядра). Ядровые помощники — в новый пакет `tests/_support/`, а не в `base.py` | — |
| T-10 | Б | нужен вердикт архитектора (вопрос 23) | `tests/__main__.py:51` `SLOW_LAYERS=('e2e','soak','chaos')`; `.github/workflows/ci.yml:70` без `--slow` | восемь коротких chaos-тестов не исполняются ни в CI, ни на заявленной проверке перед вливанием: CI теперь ручной (`ci.yml:8-12`), проверка — локальный `python -m tests`, тоже без `--slow` | перенести `chaos` в `FAST_LAYERS` или завести задание с `--slow` | +~минута к быстрому прогону | — |
| T-11 | В | нужен вердикт архитектора | `kernel/serialization/structural/registry.py:154-160` `forget_for_tests`; зовётся из `structural_serialization/test_registry.py:104-106` | в боевом коде функция, существующая только ради тестов. Реестр видов глобален на процесс | по вердикту | — | — |
| T-12 | В | подтверждено, чинить | `transport_075/test_acts.py:43,114`; `worker_pool/test_worker_process.py:83` (уборки нет); `sync/test_debug_mode.py:42` (убирается файл, каталог остаётся); `stand/bootstrap/_support.py:19` `PARENT_SWAP='/tmp'` | временные каталоги без уборки | один помощник `tmp_dir()` с `addCleanup(shutil.rmtree, …, ignore_errors=True)` (сейчас две копии: `block_manager/_support.py:52`, `data_units/_support.py:66`). Своп детей бутстрапа — подкаталог `/tmp/intergentum-boot-<pid>` с уборкой | без риска. Своп контейнера: каталог должен быть внутри доступного контейнеру `/tmp` | — |
| T-13 | В | подтверждено, чинить (названия и докстринги) | `stand/bootstrap/test_embedded.py:57-61`; `multimodal_manager/test_delete.py:55-76`; `data_units/test_meta_public_api.py:84-87` | «одновременность» корутинами в одном потоке. Докстринг `test_semilocal_name_race_has_one_holder` обещает «одновременно», код последовательный. Настоящая гонка уже есть: `test_meta_ownership.py:103` | переименовать и поправить докстринги. Для `start_root_room` — версия с потоками через `spawn_thread` и ворота (защита по построению — `Atomic` `START_CLAIM`, `modules/bootstrap/state.py:61`) | без риска | потоковая версия «пинки из разных потоков — одна комната» |
| T-14 | В | подтверждено, чинить | `tests/base.py:27-45` | `assert_silent`/`dummy_time` бросают `NotImplementedError`, вызовов нет (греп). `assert_no_warnings` — 4 копии | `assert_silent` заменить настоящим `assert_no_warnings(kernel, allowed=())` в общей примеси тестов. Ядро в него приходит аргументом, импорта ядра в base не нужно. `dummy_time` — долг §13.3-2 (затенение `sys.time.now`): либо реализовать, либо снять и записать долг в план | без риска | contract на сам помощник (WARNING в кольце → провал, код в `allowed` → проход) |
| T-15 | ? | нужен вердикт архитектора | skill `general-coding` §13.3-3 (строка 254: «Открыть файл напрямую… тоже запрещено: внешний мир и в тестах только через акты») против `tests/__main__.py:313-316` (вердикт фазы 0: `tools/` и `tests/` — оснастка, «читать переменные окружения им можно») | два текста расходятся. Вердикт про окружение, §13 про файлы и процессы | по вердикту | — | — |
| T-16 | А/? | подтверждено, чинить (стенд); нужен вердикт (сборщик, вопрос 24) | `tests/stand/requests/test_requests_stand.py:25,58,110`; `kernel/snapshots/facts.py:168,180-183` | стенд ставит период фактов 0,1 с, дедлайн запроса `processes.list` = min(период, `request_deadline`) = 0,1 с. Межпроцессный ответ под нагрузкой не укладывается, и канон велит слать WARNING. Механизм: §2 | стенд: §2. Сборщик: по вердикту | §2 | §2 |
| C-1 | Б | так задумано (стенд) / подтверждено (chaos «мусор в stdout воркера») | ТЗ 1.11г §4; нет `tests/stand/multimodal`, `tests/chaos/multimodal` | полный стенд вынесен в `tests/soak/kernel/multimodal_manager/test_chain_matrix_full.py` | ТЗ поправить. Тест на «мусор от внешнего кода в stdout воркера» — дописать (краш кодека покрыт `test_execution.py:133`) | — | chaos: эффектор пишет мусор в stdout воркера → диагностируемая ошибка, пул жив |
| C-2 | В | подтверждено, раскрыто в отчёте | ТЗ 1.11б §4 п.10 (64 МиБ) против `tests/chaos/transport/test_transport_chaos.py:13` `BIG=16 МиБ` | отступление от ТЗ, объявлено в отчёте 1.11б (строки 61, 119), вердикта нет | вердикт или поправка ТЗ | — | — |
| C-3 | Б | подтверждено, чинить | ТЗ 1.15 §3 1.15а п.2/3/6/12; `stand/world_lock/test_world_lock_stand.py` — 4 теста, грепом нет `self_released`/`withdraw`/`expired`/FIFO | эти сценарии закрыты только contract-тестами с `Peer` в памяти | дописать стенды | — | стенд: два просителя в разных процессах (FIFO), протухание гранта, самоотпуск ребёнка, `withdraw` вверх |
| C-4 | Б | подтверждено, чинить | ТЗ 1.15е §3 п.12 (строка 461) против одного теста `test_requests_stand.py:57` | нет трёх уровней процессов, адресного запроса внуку, контейнера, `SIGSTOP`-внука. В отчёте 1.15е (строки 134, 468) это без оговорки | дописать стенды или ТЗ | — | стенд трёх уровней: доклады поддерева у корня, запрос внуку и обратно; `SIGSTOP` внука → `missing`=внук; контейнер (skip без docker) |
| C-5 | В | подтверждено (ТЗ не правлено) | ТЗ 1.14 §4 п.13; докстринг `chaos/process_rooms/test_process_rooms_chaos.py:5` отсылает в стенд и contract | приемлемо, нужна правка ТЗ | — | — | — |
| C-6 | Б | подтверждено, чинить (дыра кода, не только теста) | ТЗ 1.11а §3 п.1 (строка 66); `kernel/serialization/structural/*` — грепом нет `warn_skip`; в базовом слое режим есть (`kernel/serialization/reader.py:340`, `format.py:82`) и покрыт (`serialization_078/test_envelope.py:125`) | у незнакомой метки структурного вида режима `warn_skip` нет вовсе. Тест не написан, потому что нечего проверять | либо реализовать режим в `DetachedUnpackContext`/контексте распаковки, либо вердикт «в структурном слое только `error`» и поправка ТЗ | — | незнакомая метка при `warn_skip`: запись отброшена с предупреждением, поток читается дальше |
| Дыры | — | подтверждено как следствие | список §5 консолидации (TRN-01/02/03, SER-01…04, WP-01, MM-01…05, M-01/02, B-01/04, CH-01…04, snap-01…06, WL-01…05, BL-01, старые-01…03) | у находок А нет тестов, которые падали бы до правки | каждый тест пишется с правкой своей находки (§13.1 «тест, падавший до правки»). Отдельной работы по тестам здесь нет | — | по областям |

---

## 2. Механизмы (гонки и тайминги)

### T-16: провал стенда запросов

**Прогон** `python3 -m unittest tests.stand.requests.test_requests_stand` (машина: 4 ядра, нагрузка 0,9):
`Ran 1 test in 15.426s — OK` (лог: `triage/t16_run.log`). В одиночку зелёный. В полном прогоне ревью был красным.
В том же логе отладочный режим asyncio показывает, что поток цикла родителя блокируется самим тестом на 0,18–0,39 с
(`took 0.385 seconds` на `:80`, `0.338` на `:108`): синхронные `try_capture_p_frame`/материализация в теле теста.

**Цепочка:**
1. `test_requests_stand.py:25,58`: `PERIOD = 0.1` → `parent_kernel(snapshot_facts_period=PERIOD)`.
2. `:77-78`: контекст с `processes=PROCESSES_ALL` запускает таймер `snapshots.facts` с периодом 0,1 с
   (`facts.py:107-112`, первый такт сразу по `poke`).
3. Каждый такт (`facts.py:156-157`) делает `_network_processes_async`. Дедлайн
   `min(self._period or default, settings.request_deadline)` = `min(0.1, 19.92)` = **0,1 с** (`facts.py:168`;
   `kernel/settings.py:294`).
4. Ребёнок должен успеть: принять запрос потоком читателя, передать в свой цикл, выполнить там синхронно акт
   `sys.process.list(('parent','path'))` (`facts.py:189`: обход `/proc`, на машине полного прогона это десятки–сотни
   мс), закодировать ответ и записать его в канал. Тот же канал в это время возит окна холодного тела 3 МиБ
   (`:94`, `chunks.read_window`), и цикл ребёнка обслуживает их же.
5. Не успел → `outcome.missing=(room_…,)`, `pending=1` → `facts.py:180-183` WARNING `snapshots.facts_partial`. Текст
   совпадает с провалом ревью: «не ответили каналы [room_…], недосчитались миров 1».
6. `:110` `assert_no_warnings(kernel)` без `allowed` → провал.

Отвергнутые альтернативы:
- (а) Остановка цикла родителя сама по себе к провалу не ведёт. `Mailbox.wait_async` проверяет предикат до проверки
  дедлайна (`sync/mailbox.py:112-117`), поэтому ответ, пришедший во время остановки, засчитается.
- (б) Такт во время сноса ребёнка исключён: контекст снимается (`:105`) до «стоп» (`:107`), а запрос в полёте живёт
  не дольше 0,1 с.

Итог: стенд проверяет механизм с дедлайном 0,1 с между процессами. Красный исход зависит только от загрузки машины,
дефекта кода за ним нет.

**Канон:** `architecture_090_snapshots.md:27`: «дедлайн — не больше периода сбора… мир, не ответивший к дедлайну, —
слепок без него и WARNING `snapshots.facts_partial`». ТЗ 1.15е строки 350, 456; вердикт §8 В4 (а). То есть сборщик
делает ровно то, что велит канон. Поменять сторону сборщика может только вердикт.

**Правка стенда (чинить):**
1. `PERIOD = 1.0`, а лучше вообще не задавать `snapshot_facts_period`: стенд ждёт ребёнка в перечне предикатом
   `:98-101` до `CHILD_DEADLINE`, частые такты ему не нужны. Дедлайн станет 1 с.
2. `self.assert_no_warnings(kernel, allowed=('snapshots.facts_partial',))` с комментарием: «отдельный неполный такт —
   штатное наблюдение по канону 090; полноту проверяет `:98-101`». Положительный ассерт присутствия ребёнка остаётся,
   поэтому «ребёнок никогда не отвечает» по-прежнему красный. Это §13.5: ожидаемые коды перечисляются явно.

Охраняет: `tests/contract/kernel/process_rooms/requests/test_processes.py:50-54` (WARNING при молчащем ребёнке). Его
правка стенда не трогает.

**Правка сборщика (на вердикт, вопрос 24):** WARNING только если один и тот же мир не ответил K тактов подряд
(или дольше `request_deadline`). Одиночный пропуск — INFO или молча, а в слепке отметка «неполон». Состояние
«пропусков подряд» по миру живёт в задаче такта (один писатель, только цикл), атомарности не требует. Тест
`test_processes.py:50` останется зелёным, если ждёт WARNING до дедлайна: молчащий ребёнок даст его через K тактов.
Риск: правка канона 090 (строка 27).

**Тесты к правке:** contract «один пропущенный такт — без WARNING, K подряд — WARNING `snapshots.facts_partial`»
(можно на `Peer`, который молчит заданное число раз).

### T-05: сон «ребёнок успел» (`stand/bootstrap/test_bootstrap_stand.py:149`)

`kernel/rooms/remote.py:99`: канал регистрируется (`channel_of(room_id)` уже не `None`, и на этом предикате тест
перестаёт ждать). Только после `await encode_object_async(launch)` (`:109`) объект `launch_params` встаёт в очередь
писателя (`:110`). `kernel/channels/node.py:423-425` `close_write()` закрывает сторону записи у конечной точки сразу,
очередь писателя не дописывается.

Чередование:
1. T0: `channel_of` не `None`.
2. Тест спит 0,5 с.
3. Под нагрузкой кодирование или поток писателя не успели: `launch_params` ещё в очереди.
4. T0+0,5: `close_write()` → ребёнок читает EOF до объекта.
5. `modules/bootstrap/handlers/lifecycle.py:136-141`: `TransportClosedError` → `_shutdown(EXIT_ROOT_FAILED)`.
6. `:155` `assertEqual(exit_code, 0)` падает.

Для `:138` (`delete_room`) гонка с тем же предикатом заканчивается иначе. `Finish` идёт той же очередью. Если он
обогнал `launch_params`, ребёнок выходит штатно с 0 (`lifecycle.py:143-145`, «снесли раньше, чем заказали»). Тест
зелёный, но проверяет уже не тот сценарий. Сон в обоих местах заменить предикатом «корневая подключена».

Отдельно для ядра (не тест): `close_write` при непустой очереди теряет уже поставленный заказ. Для сироты это
намеренно («неотправленное теряется» — докстринг `close`), в тестовом сценарии — нет. В отчёт областей каналов, если
там этого ещё нет.

### T-07: окна (кратко)

- `KeyLimitTest`: «ключ b одновременно с a» требует, чтобы третий процесс-воркер стартовал меньше чем за 0,8 с.
  Спавн интерпретатора под нагрузкой — секунды (`worker_pool/_support.py:17`, слова самих авторов).
- `test_delete.py:33-39`: работа 0,8 с против `sleep(0.2)+sleep(0.1)`. Если запуск в воркере задержался или
  ускорился относительно таймингов теста, `deleting.done()` становится истинным, и тест красный при верном коде.

В обоих случаях исход определяется таймингом, а не поведением. Лечение — ворота (`ManualResetEvent` слоя), без
констант времени.

---

## 3. «Так задумано» — источники

- **C-1, стенд мультимодальности в soak.** `docs_ru/dev/TZ/reports/phase1_11d_report.md:199-203`: «Полный стенд в
  тяжёлых средах — медленный слой (решение архитектора «не на каждом прогоне»): … `tests/soak/kernel/multimodal_manager/test_chain_matrix_full.py`».
  Не сделано: поправка ТЗ 1.11г §4.
- **T-02.1, грёп `_pending`/`AckCollector`** заказан ТЗ: `TZ_phase1_15e_requests_layer.md:438`: «`AckCollector` и
  `_pending` в коде отсутствуют (тест-грепом по модулю)». Незакрытый файл ТЗ, разумеется, не заказывал.
- **T-02, AST-тесты чистоты слоя** заказаны ТЗ: 1.11а строка 77 («тест по исходнику»), 1.11б строка 234, 1.11в
  строка 119, 1.11г строка 387, 1.15 строка 637. Но им противоречит принятое T-01 второго ревью, поэтому это вопрос
  22, а не «задумано».
- **T-15:** вердикт фазы 0 (`tests/__main__.py:313-316`) разрешает оснастке только окружение. Про файлы и процессы
  вердикта нет.
- **C-2:** раскрыто в отчёте 1.11б (строки 61, 119: «Chaos-тест на 16 МиБ»). Вердикта об отступлении не найдено.

---

## 4. Вопросы архитектору

1. **Тесты, читающие исходники ядра (T-02, T-03; вопрос 22).**
   - Что это: тесты, которые не запускают систему, а разбирают текст или синтаксическое дерево её файлов и проверяют,
     что там нет запрещённых импортов, слов или имён.
   - Выбор: ТЗ пяти заходов прямо их заказали, а принятая находка второго ревью велит такие проверки делать правилами
     линтера (линтер — проверка кода, которая запускается первой в каждом прогоне).
   - Варианты: (а) все — в правила линтера, тесты снять. По §8 у шести проверок правила нет, нужны новые: «сторона
     без ядра не импортирует ядро», «подсистема не импортирует подсистему выше по слою», запрет `splitlines` в
     транспорте, «импорт по строке — только в одной функции». Проверки-слова («эффектор», «блок», «png») в правило
     не превращаются, их снять. (б) Узаконить AST-тесты как класс. Тогда поправить §13 и T-01: «по тексту — нельзя,
     по дереву импортов — можно».
   - Рекомендация: (а). Правило живёт в одном месте, бьёт по всему ядру, а не по одному каталогу. Грёп слов по
     комментариям и подстрока `_pending` запрещают имя, а не поведение.
2. **Уровень оповещения о неполном перечне процессов сети (T-16; вопрос 24).**
   - Что это: фоновый сборщик раз в период спрашивает дочерние процессы «какие у тебя процессы». Кто не ответил к
     дедлайну (не дольше периода), того нет в перечне, и канон 090 велит предупреждение уровня WARNING.
   - Проблема: на коротком периоде и загруженной машине один такт без ответа — норма. WARNING на норму ломает правило
     §13.5 «тест без WARNING», и тесты вынуждены разрешать этот код.
   - Варианты: (а) оставить, тесты перечисляют код как ожидаемый. (б) WARNING только после K неответов подряд от
     одного мира, одиночный пропуск — INFO. (в) Дедлайн не привязывать к периоду. Это противоречит «не дольше
     периода» и задержит слепок.
   - Рекомендация: (б) и в любом случае правка стенда из §2. Канон остаётся честным: долгое молчание видно, шума нет.
3. **Слои: перф-стенд и chaos (T-06, T-10; вопрос 23).**
   - Что это: 30-секундный стенд замера пауз со строгими порогами в миллисекундах идёт на каждом прогоне. Восемь
     коротких тестов «честной деградации» (краш ребёнка, мусор в канале) помечены медленными и не идут никогда:
     CI ручной, а проверка перед вливанием — `python -m tests` без `--slow`.
   - Варианты: (а) перф — в slow, chaos — в быстрые. (б) Оставить как есть. (в) Пороги перфа включать переменной
     окружения.
   - Рекомендация: (а). Пороги по замеру на общей машине — измерение шума, а chaos по канону §13.4 — проверка
     поведения.
4. **Тестовая фикстура — копия модуля запуска ребёнка (T-08; вопрос 11).** Решение уже сформулировано в вопросе 11
   консолидации. Добавлю факт: стенд world_lock, freeze, child_worlds и chaos процессных комнат гоняют копию, поэтому
   дефекты настоящего бутстрапа (CH-xx) этими стендами не ловятся. Рекомендация консолидации (а) или (б) — любая,
   лишь бы копия ушла.
5. **Функция «снять вид для тестов» в боевом коде (T-11).**
   - Что это: реестр видов структур для сериализации общий на весь процесс. Чтобы тест мог зарегистрировать временный
     вид и убрать его, в боевой модуль добавлена функция «только для тестов».
   - Варианты: (а) узаконить (одна строка в каноне 078/записке структурного слоя). (б) Пользовательские виды
     регистрировать в экземпляре ядра (рождаются и умирают с ним), канонические — неизменяемой таблицей для стороны
     без ядра.
   - Рекомендация: (б), если сторона без ядра обходится каноническими видами. Иначе (а): (б) затронет воркеры.
6. **Внешний мир в тестах (T-15).**
   - Что это: тесты открывают файлы, шлют сигналы процессам, читают `/proc`, зовут `docker`. Навык §13.3-3 это
     запрещает («и в тестах — только актами»), вердикт фазы 0 разрешает оснастке читать окружение.
   - Варианты: (а) разрешить оснастке всё, но там, где акт есть (`proc.alive`, `fs.*`), пользоваться им. (б) Строгий
     запрет, тогда стендам нужны новые акты.
   - Рекомендация: (а). Это заодно схлопнет семь копий «жив ли процесс» в одну через акт.
7. **Структурный слой: режим «пропустить незнакомую метку» (C-6).**
   - Что это: при чтении кадра или сообщения может встретиться запись вида, которого читатель не знает. ТЗ 1.11а
     обещало два режима: ошибка и «пропустить с предупреждением». В коде есть только ошибка.
   - Варианты: (а) реализовать «пропустить», как в базовом слое (там пропуск блоком). (б) Признать, что в
     структурном слое только ошибка, и поправить ТЗ.
   - Рекомендация: (б), если канон 078 не требует (а). Снимок нового формата, прочитанный старым ядром, — повод для
     явной ошибки, а не тихой потери записи.

---

## 5. Группировка по одной правке

- **Общий пакет помощников** (`tests/_support/` + общая примесь тестов в `tests/base.py`): T-09, T-12 (`tmp_dir`), T-14
  (`assert_no_warnings` вместо `assert_silent`), T-05 (`attached` как общий предикат), часть T-07 (ворота, «окно
  тишины»), T-13 (ворота потоков).
- **Ожидание «ребёнок поднял корневую» вместо сна:** T-05 (`:138`, `:149`, `:69`), freeze `:62`, `:85` — один
  предикат.
- **Правила линтера вместо тестов-грёпов:** T-02 (п.2–6), T-03 — один заход после вердикта по вопросу 22.
- **Реестры против кода:** T-02.7–8 — один механизм (реестр перегенерируется до discovery).
- **Слои раннера:** T-06 + T-10 — одна правка `FAST_LAYERS`/`SLOW_LAYERS` и стенда замера.
- **Незакрытые файлы:** T-02.1 + `transport_075/test_acts.py:123,125` — `with open`.
- **Стенды на процессах по ТЗ:** C-3, C-4 и T-16 — общий каркас `BootstrapStandCase` / `parent_kernel`.
- **Приватное ядра в тестах:** T-04 (оба места) — `shutdown_order()` и снятие `_PublicOnly`.

## 6. Зависимость от вердиктов

- Вопрос 22 консолидации → T-02 (класс), T-03 (кроме дублей `test_context`, их снимать при любом вердикте).
- Вопрос 23 → T-06, T-10.
- Вопрос 24 → сторона сборщика в T-16. Сторона стенда чинится независимо.
- Вопрос 11 → T-08. От него же зависит, на чём гоняются C-3/C-4.
- Вопрос 7 оригинала («подсистема остановлена» как наблюдаемый признак) → полнота T-04 для асинхронной фазы.
- Без номера в консолидации, новые здесь: T-11, T-15, C-6 (§4 п.5–7).
- КК-xx канона на тесты напрямую не влияют. Косвенно: правка 090 по вопросу 24 есть правка канона (строка 27
  `architecture_090_snapshots.md`).

---

## 7. Задание (3): какие правила линтера уже покрывают тест-грёпы (T-02, T-03)

Правила — `tools/lint/rules_*.py` (имя правила — первый аргумент `Rule(...)`).

| Тест / проверка | Правило линтера | Покрыто? |
|---|---|---|
| `world_lock/test_settings_and_layout.py:49-51` подстроки `_pending`, `_collector`, `AckCollector`, `send_wave` в `manager.py`; `hasattr(…,'AckCollector')` | — | нет (запрет имени, поведенческой проверки «один ящик» в линтере быть не может). Поведение — `world_lock/test_arbiter_and_grants.py` |
| `multimodal_manager/test_layer_purity.py:30-36` слова `image/`, `'png'`, `modules.` в тексте | `cross_module_import` (`rules_placement.py:139`) ловит `import modules.*` в ядре | частично: импорт — да, слово в тексте — нет (и не надо) |
| `multimodal…:38-42` сторона без ядра (`session.py`, `schema.py`, `errors.py`) не импортирует тяжёлое ядро | — (`external_no_kernel` только для внешней среды модулей, `rules_external.py:240`; `KERNELLESS_SIDE_FILES` в `rules_imports.py:65` — исключение, а не запрет) | **нет** — кандидат в правило «сторона без ядра» с таблицей файлов |
| `multimodal…:44-49` менеджер не импортирует `kernel.rules`; `:51-55` и `worker_pool…:73-79` пул/сериализатор/транспорт не импортируют `kernel.multimodal`/`kernel.workers` | — | **нет** — кандидат в правило «направление слоёв внутри ядра» (таблица «пакет → чего не импортирует») |
| `worker_pool/test_layer_purity.py:41-44` `sync/async_pool.py` не импортирует `kernel`/`modules` | `cross_module_import` (область `sync`) — только `modules.*` | частично: `kernel` из `sync` — **нет** |
| `worker_pool…:46-50` в `kernel/workers` нет `multiprocessing`, `concurrent`, `threading` | `bare_thread_primitives` (`BARE_THREAD_MODULES`, `rules_imports.py:33`, области ядра) | да |
| то же: `subprocess` | `outside_world_outside_acts` | да, кроме `kernel/workers/executor.py` (исключение `KERNELLESS_SIDE_FILES`) |
| то же: `json`, `pickle`, `marshal`, `base64` | `json_outside_protocol`, `forbidden_serializer`, `base64_outside_protocol` | да |
| `worker_pool…:51-52` слово «эффектор» в тексте | — | нет (и не надо) |
| `worker_pool…:54-58` сторона воркера не импортирует ядро | — | **нет** — то же правило «сторона без ядра» |
| `worker_pool…:60-71` `import_module` только в `resolve_callable` | `dynamic_import` (`rules_imports.py:392`), но `executor.py` исключён целиком (`DYNAMIC_IMPORT_FILES`) | частично: вне файла — да, гранулярность «одна функция» — **нет** |
| `transport_075/test_layer_purity.py:37-47` `subprocess`, `select`, `socket` вне `channel.py`; `os.read/write/pipe/...` вне `channel.py` | `outside_world_outside_acts` (`WORLD_MODULES`, запрет `os.*` вне путей) | да |
| то же: голый `open()` во всём транспорте, включая `channel.py` | `outside_world_outside_acts` | вне `channel.py` — да; в `channel.py` — **нет** (файл исключён целиком) |
| то же: `json` нигде, `base64` только в `text_protocol.py` | `json_outside_protocol`, `base64_outside_protocol` (строка границы `kernel/transport/text_protocol.py`, `rules_imports.py:262`) | да |
| `transport…:57-62` `splitlines` в транспорте и телах stdio/proc | — | **нет** — кандидат (канон: skill `general-coding` строка 74) |
| `transport…:64-69` тела актов stdio/proc импортируют из ядра только `kernel.acts` | `act_body_import_outside_acts` — обратное направление | **нет** |
| `transport_075/test_descriptor_channel.py:26-39` `channel.py` не импортирует ядро | — | **нет** — правило «сторона без ядра» |
| `structural/test_registry.py:71-79` публичной функции `register*` в базовом слое нет | — | **нет** (запрет имени; лучше поведенчески: пакет базового слоя не экспортирует, это уже `:78-79`) |
| `structural…:129-144` нет импорта `modules`, `pickle/json/base64/marshal/shelve` | `cross_module_import`, `forbidden_serializer`, `json_outside_protocol`, `base64_outside_protocol` | да — тест полностью дублирует линтер |
| `structural…:146-160` слово «блок»/`block` в публичных именах и строковых аргументах вызовов | — | нет (и не надо; ложные срабатывания «заблокирован», «блокнот») |
| `snapshots/test_golden.py:54-62`, `integrity/test_kernel_integrity.py:52-57` | не линтер — генераторы реестров (`tools/update_registries.py`) | — |
| `unit/test_dummy_module_layout.py:35-36` AST `main.py` дамми | `module_protocol_in_main` — только область `modules/`, `tests/_dummies` не в ней; поведенчески покрыто `stand/modules_manager/test_dummy_stand.py` (загрузка ядром) | дубль поведения |
| T-03 `test_activities_public_contract.py` постфиксы | `kernel_postfix_present`-класс (`rules_postfix.py:168` `RULE_POSTFIX_PRESENT`) | да. Существование имён — нет (и не надо: поведение дверей в своих тестах) |
| T-03 `hasattr(ModuleContext, …)` ×4 файла | не линтер — `modules_manager/test_context.py:76-100` | да, дубль |
| T-03 `test_shell_states.py:76-78` проверка маркера операции на значение `atomic` | `RULE_DECORATOR_MATCH` (`rules_postfix.py:172`) | да |
| T-03 `test_enumeration_constants.py:45-48` нет `KERNEL_OWNER` | `identity_outside_action_context` (литерал `'kernel'` вне `action_context.py`) | частично (ловит использование литерала, не алиас-константу) |
| T-03 `test_type_honesty.py` аннотации полей; `test_two_bodies:172-173`; `test_body_hold:168-170`; `test_meta_public_api:98-103` (имён нет) | — | нет (запреты имён по вердиктам ревью-2; поведенческого смысла нет) |

**Итог по (3).** Полностью дублируют линтер:
- `structural/test_registry.py::test_no_modules_import_no_foreign_serializers`;
- большая часть `transport_075/test_layer_purity.py::test_no_outside_world_outside_descriptor_channel`;
- импорты чужих пулов и сериализаций в `worker_pool/test_layer_purity.py`;
- маркер операции из `kernel/atomic.py` и постфиксы в T-03.

Правила нет, и оно имеет смысл как правило (четыре кандидата):
1. «сторона без ядра не импортирует ядро» — `channel.py`, `executor.py`, `tasks.py`, multimodal `session/schema/errors`, `detached.py`;
2. «направление слоёв внутри ядра» — таблица «пакет → чего не импортирует»;
3. `splitlines` в транспорте;
4. «импорт по строке — только в `resolve_callable`», плюс `open()` в `channel.py` при исключении всего файла.

Правило не нужно (запрет слова или имени): грёпы «эффектор», «блок», `png`, `_pending`, отсутствие имён в T-03.

---

## 8. Задание (2): T-09 — помощник → копии → единственный дом

Сейчас общих мест два: `tests/base.py` (без ядра: `ROOT`, общая примесь тестов, две заглушки) и цепочка `_support`
пакетов, которые импортируют друг друга (`data_units` → `rules_engine` → `text_render_and_fs`;
`transport_075` → `worker_pool` → `multimodal`). Пакета `tests/_support/` нет — его заведение — новое имя.

| Помощник | Копии (файл:строка) | Единственный дом |
|---|---|---|
| `as_module(name)` | `contract/kernel/acts_manager/_support.py:30`, `block_manager/_support.py:38`, `data_units/_support.py:31`, `events_manager/_support.py:29`, `globals_manager/_support.py:33` (тело одно, докстринги разные); остальные пакеты импортируют из `data_units`/`transport_075` | `tests/_support/frames.py` (`as_module`, `as_activity`). Ядро импортируется, поэтому не `base.py` |
| `set_dir`, `module_state` | `contract/kernel/modules_manager/_support.py:24,32`, `process_rooms/_support.py:53,60`, `snapshots/_support.py:32,39` (отличаются только `SETS_DIR`) | `tests/_support/fixtures.py`: `set_dir(group, name)`, `module_state(name)` |
| `within`/`_within` (`wait_for` с дедлайном) | `contract/kernel/worker_pool/_support.py:23`, `multimodal_manager/_support.py:17`, `transport_075/test_transceiver.py:17`, `stand/transport/test_child_process.py:29`; `chaos/transport/test_transport_chaos.py:10` импортирует его **из тестового модуля** `stand.transport.test_child_process` (вместе с `_env`, `_close_as_owner`, `NATIVE_CHILD`, `CHILD_DEADLINE`) | `tests/_support/waiting.py` |
| `CHILD_DEADLINE` | 10 мест, 7 значений: `acts_manager/test_system_world.py:17` (10.0), `structural_serialization/test_detached.py:18` (×4), `globals_manager/_support.py:28` (90.0), `worker_pool/_support.py:18` (×2), `multimodal_manager/_support.py:13` (×2), `sync/test_world.py:17` (10.0), `sync/test_shared_memory.py:27` (60.0), `sync/test_interprocess.py:20` (60.0), `stand/process_rooms/_support.py:21` (×3), `stand/transport/test_child_process.py:20` (×4) | `tests/_support/waiting.py`: `DEADLINE` (сейчас `contract/sync/_support.py:21`) и одна лестница с физикой (`CHILD_DEADLINE` — спавн интерпретатора, `TREE_DEADLINE` — дерево процессов) |
| «ждать предикат до дедлайна» | `contract/sync/_support.py:75` `wait_until` (SpinWait — канонический по §13.6), `process_rooms/_support.py:41` `wait_until_async`, `tools_manager/_support.py:91` `wait_for`, `globals_manager/test_acts_and_events.py:50` `_drain`, `sync/test_async_object_pool.py:57` `_until`; ручные циклы: `transport_075/test_acts.py:123,129,136`, `worker_pool/test_pool_events.py:92-98`, `stand/transport/test_child_process.py:74,166`, `modules_manager/test_public_functions.py:168` | `tests/_support/waiting.py`: `wait_until` (поток) и `wait_until_async` (цикл) |
| «процесс жив/умер» | `os.kill(pid,0)`: `stand/world_lock/test_world_lock_stand.py:133`, `stand/snapshots/test_freeze_stand.py:19`, `stand/bootstrap/_support.py:39`; `/proc/<pid>/stat` (только Linux, без skip): `transport_075/test_acts.py:26`, `worker_pool/test_pool_events.py:17`; через акт `proc.alive`: `worker_pool/test_pool.py:13`, `test_worker_process.py:182` | `tests/_support/processes.py`: `process_alive(pid)`. Для своих детей — акт `proc.alive` (`kernel/acts/names.py:119`); чужой pid (внук) — по вердикту T-15 |
| `_tmp_dir` | `contract/kernel/block_manager/_support.py:52`, `data_units/_support.py:66`; ~18 inline `mkdtemp`, без уборки — `transport_075/test_acts.py:43,114`, `worker_pool/test_worker_process.py:83` | `tests/base.py` метод примеси `tmp_dir(prefix)` с `addCleanup(rmtree)`. Ядро не нужно, это `base` |
| `notifications` / `assert_no_warnings` | `acts_manager/_support.py:190,194`, `block_manager/_support.py:124,128`, `data_units/_support.py:122,126`, `events_manager/_support.py:76,80` (тела одинаковы) | `tests/base.py` общая примесь тестов (ядро — аргументом), вместо заглушки `assert_silent` (T-14) |
| сборщик текстового сообщения | `data_units/_support.py:61` `text_message`, `transport_075/_support.py:88` `text_only`, `process_rooms/_support.py:65` `text` | `tests/_support/messages.py`: одна `text(*parts, author=None, identifier=None, time=None)` |
| случайный токен | `world_lock/_support.py:53` `token_bytes()` + 19 голых `os.urandom(16)` в `process_rooms/{requests/_support,test_broadcast×5,test_buffers_and_threads×2,test_capture,test_channel_split,test_globals_waves×5}`, `world_lock/{_support×3,test_freeze_holder}` | `tests/_support/messages.py` (или `ids.py`): `token_bytes()` |
| писатель TOML настроек | `stand/process_rooms/_support.py:27` `_settings_file`, `stand/bootstrap/_support.py:49` `_toml_value` (+ `kernel_config/test_config.py:31` текстом) | `tests/_support/fixtures.py`: `write_settings(folder, **values)` |
| «ворота N потоков» | `sync/test_concurrent_dict_interlocked.py:20` `_race`, `data_units/test_identifiers.py:85-95`, `test_meta_ownership.py` `_run_owners`, `kernel_lock_and_context/test_task_door.py:171-185`, частично `sync/_support.py` `die_holding` | `tests/_support/gates.py`: `race(n, body)` на `ManualResetEvent` + `spawn_thread` |
| `_attached` (корневая ребёнка подключена) | `stand/requests/test_requests_stand.py:34`, `stand/snapshots/test_nesting_stand.py:20`; нет в `stand/bootstrap` (T-05) | метод общего стенд-кейса `stand/process_rooms/_support.py` `ProcessRoomStandCase` (стенд-оснастка, не `tests/_support`) |
| пары в памяти | `transport_075` `MemoryChannel`, `process_rooms` `MemoryEndpoint` | дубль оправдан (разные интерфейсы). Только `test_shell_states` `Gated` должен строиться через `memory_endpoint_pair`, а не через `_peer` руками |

Правило дома:
- без ядра → `tests/base.py` (общая примесь тестов);
- с ядром → `tests/_support/<тема>.py`;
- стендовая оснастка процессов → `tests/stand/process_rooms/_support.py`;
- из тестового модуля (`test_*.py`) не импортирует никто.
