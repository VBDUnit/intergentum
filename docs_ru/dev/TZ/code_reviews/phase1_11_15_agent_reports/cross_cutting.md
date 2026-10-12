<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Сквозное ревью (кросс-подсистемное): `kernel/`, `sync/`, `modules/`, `tools/lint/`, `tools/registries/`, `tests/` после `ebf5405`

Режим — только чтение; код не менялся; `python tools/lint/run.py` — 777 файлов, 45 правил, 0 нарушений; `python tools/update_registries.py` — после прогона `git status` пуст (R-10 закрыт).

## §0. Что прочитано / не прочитано

**Прочитано построчно**: `docs_ru/dev/discipline_plate.md`; навыки `general-coding` (§8, §9, §10, §13), `kernel` (§3, §9, §16–17), `linters` (§5–9); `docs_ru/dev/TZ/code_reviews/phase1_revision_review2.md` целиком; `MECHANISMS.md`, `LINT_RULES.md`; `tools/lint/{core,rules_imports,rules_reuse}.py`, `tools/registries/{mechanisms,libs,lint_rules,snapshot_records,update_registries}.py`; `kernel/transport/*` (кроме `native_protocol.py`, `text_protocol.py`), `kernel/channels/*` целиком, `kernel/world_lock/*` целиком, `kernel/rooms/*` целиком, `kernel/workers/{pool,worker}.py` целиком, `executor.py` и `tasks.py` частично, `kernel/snapshots/{transport,cascade}.py` целиком и `manager.py` фрагментами (замер под freeze, кадры детей, `_registry`), `kernel/bootlog.py`, `kernel/tasks.py`, `kernel/registry.py` (эмиты), `kernel/action_context.py`, `kernel/system_acts.py` (шапка), `sync/{mailbox,world,os_world}.py`, `sync/async_pool.py` (шапка), `kernel/kernel.py` (прицеп цикла), `tests/__main__.py`, `tests/_dummies/process_rooms/child_set/stand_rooms/flow.py` против `modules/bootstrap/handlers/projection.py`, `tests/stand/{bootstrap,process_rooms}/_support.py`, `tests/chaos/transport/*`, `tests/contract/repo/test_registry_generators.py`, выборочно AST-тесты. Греп-проходы по всему `kernel/`, `sync/`, `modules/`, `tests/` — на `: object`, литералы перечислений, внешний мир, `except … pass`, `lambda: True`, приватный доступ, импорты в телах функций, `sleep`, `ast.parse`.

**Не прочитано** (ушло другим ревьюерам): `kernel/serialization/*`, `kernel/snapshots/{capture,load,materialize,records,journal}.py`, `kernel/multimodal/*`, `kernel/render/*`, `kernel/modules/*` (только грепы на внешний мир), `kernel/globals/*` (только заявка `globals.fat`), `sync/{interprocess,shared_memory,processes}.py` (только грепы часов и ОС), `native_protocol.py`/`text_protocol.py`, `modules/bootstrap/handlers/lifecycle.py`, тела тестов стендов снимков.

## §З. Закрытие второго ревью (по текущему коду)

| ID | Статус | Что по коду |
|---|---|---|
| R-01 | закрыта | `Kernel.try_defer_task` + `_attach_event_loop` под одним `_loop_lock` (`kernel/kernel.py:485–497`, `:513–526`); дверь зовёт только публичное. |
| R-02 | закрыта иначе | Арбитр имени снят вовсе: владелец — поле записи `MetaRecord`, инвариант держится одним захватом словаря (`kernel/entities/meta.py:14–22`, `:434`). Вариант «В» (не А и не Б). Тест `test_semilocal_name_race_has_one_holder` по-прежнему без потоков (см. T-02). |
| R-03 | закрыта | `emit_registry_before` / `emit_registry_after` (`kernel/registry.py:98–116`): «после» — предупреждение, не ошибка. |
| R-04 | закрыта | `set_from_thread` у `AsyncAutoResetEvent`/`AsyncManualResetEvent` (`sync/async_floor.py:415`, `:476`); `call_soon_threadsafe` остался только в слое. |
| R-05 | закрыта | Ждуны смерти адресно по id: `_death_waiters.get_or_add(activity_id → AsyncManualResetEvent)` (`kernel/activities/manager.py:1136–1145`). |
| R-06 | закрыта для старого кода, **воспроизведена в новом** | Время — `datetime.datetime \| None` везде (events/model, activity, tools/model, message, notifications), `*_id` — `Identifier`. Новые `object`: см. X-10. |
| R-07 | закрыта иначе | Импорт `system_acts` поднят на верх модуля (`meta.py:43`); метка `entered` в записи скоупа **оставлена** (`:216–219`) — вопрос ревью (снять или подавать снаружи) не решён, строки в арх 011 §4 нет. |
| R-08 | помечена, не решена | `# CANON-QUESTION` стоит (`kernel/lib/values.py:15`); в концепте 040 §3.2 строки нет. |
| R-09 | закрыта | Описание операции — лямбда, `visible_name` не трогается до сборки нагрузки (`activities/manager.py:1409`, `:1415`). |
| R-10 | закрыта | Пропуск `_`/`.`-папок (`tools/registries/libs.py:24–25`) + тест генератора; `git status` после реестров пуст. |
| R-11 | закрыта частично | `kernel/registry.py` в `KERNEL_SECTIONS`; но список источников по-прежнему ручной (`mechanisms.py:18–25`), предложение «пометка в файлах» не исполнено; новые двери не в реестре — см. X-24. |
| R-12 | не закрыта | `ConcurrentDict.add` (`sync/collections_concurrent.py:124`) потребителей в ядре не имеет (мета — через `update_or_remove_many`). |
| R-13 | закрыта | `r"""` (`kernel/lib/wildcards.py:3`). |
| R-14 | не закрыта, **разрослась** | `kernel_find_activity_atomic` заведён (`activities/manager.py:357`, с ссылкой на S-14), но пары «exists → get» остались: `tools/manager.py:563`, `:825`, `:1077`, плюс новые `rooms/manager.py:150–155` (`_shell`), `snapshots/cascade.py:77–80` (`_in_selection`). |
| R-15 | закрыта каноном | Арх 060 (:55): «каноническое имя модуля — строчная латиница»; `identity_of` — одно место вывода (`action_context.py:107`). |
| R-16 | закрыта | `kernel.try_defer_task` / `kernel_attach_event_loop_non_atomic` публичные; детектор линтера расширен на `kernel._x` и `self._kernel._x` (`rules_reuse.py:142–145`). Но остаётся слепое пятно глубже — X-08. |
| R-17 | закрыта | Язык разрешается на границе дерева/контекста через язык системы; `prose(params, language)` — язык обязателен (`rules/model.py:143–152`). |
| R-18 | закрыта частично | Поле честно переименовано `elapsed_ticks: int` с комментарием «не секунды» (`tools/model.py:251`); в снимок по-прежнему едут такты (`tools/manager.py:1107`, `:1142`) — зависимость смысла числа от `tools_timeout_tick` при восстановлении осталась. |
| R-19 | закрыта | `CURRENT.toml` → `TZ_phase1_15e_requests_layer`. |
| T-01 | закрыта для девяти названных; **класс воспроизведён** | Названных файлов с `getsource` нет (`test_time_is_datetime.py` снят). Но теперь 10 файлов парсят исходники `ast.parse` — X-23. |
| T-02 | не закрыта | `test_semilocal_name_race_has_one_holder` (`test_meta_public_api.py:84–97`) по-прежнему без потоков. |
| T-04 | закрыта | `test_lazy_chunk_id.py:12–20` — ассерт про `append` вернулся. |
| T-05 | закрыта для sync | `die_holding`/`expect_exhausted`/`wait_until` — один `tests/contract/sync/_support.py`; новые дубли в новых папках — X-21. |
| S-01 | закрыта | Часы heartbeat — только `world.monotonic()` поставщика (`sync/shared_memory.py:662…855`, `sync/interprocess.py:145…691`); `GlobalStore` требует `World` (`store.py:78–80`); арх 006 (:83) — монотонные. |
| S-02 | закрыта иначе | `fs.file.info` → `datetime` (`fs/__init__.py:70`, `_local(st.st_mtime)`), `block.stat` → `FileStamp(size, mtime_ns)`: два типа остались, но оба именованы и честны; отпечаток — именованный кортеж. |
| S-03 | закрыта; **воспроизведена в другом месте** | `ActionFrame.activity/room: Identifier \| None` с проверкой типа (`action_context.py:42–53`); парсеров текста в кадре нет. Новое: `channel.source` — текст, разбирается `RoomId(source)` в двух местах — X-09. |
| S-04 | закрыта | `KINDS[kind]` с `IdentifierError` (`identifiers.py:231–235`). |
| S-05 | закрыта | `current_module()` документирован как структурный факт, «кто» — `current_identity()`; карантин — `current_identity()` (`quarantine.py:39–41`). Но четыре статических `_identity()` — обёртки над `current_identity()` — живут (`rules/engine.py:128`, `tools/manager.py:183`, `acts/manager.py:155`, `acts/quarantine.py:39`) — навык `kernel` §3 называет именно это дублированием. |
| S-06 | закрыта | `identity_of(module)` в engine/acts/tools; новые копии `module.casefold()` — X-29. |
| S-07 | закрыта | `module_of_identity(read.initiator)` (`globals/manager.py:276`, `:287`). |
| S-08 | закрыта | `SEVERITY_*` в `notifications.py:27–33`, литералов вне владельца 0, правило линтера `enumeration_literal_outside_owner`. |
| S-09 | закрыта | `FRAME_*` (`action_context.py:22–34`), правило линтера. |
| S-10 | не закрыта | Три словаря «синхронно ли» остались: `acts/model.py:19–20` (`SYNC='sync'`), `rules/model.py:35–36` (`SYNC_KIND='sync'`), `events/model.py:22` (`FORM_SYNC='sync'`). Константы есть, понятие по-прежнему тройное. |
| S-11 | закрыта частично | `KERNEL_PREFIX` — один владелец (`lib/names.py:12`) + линтер; `'raise'/'refuse'/'warn'` в `blocks/manager.py:272…1086` (8 мест) как были; `'writer'/'reader'` — не проверял. |
| S-12 | закрыта | `KERNEL_OWNER` алиасов нет; `KIND_KERNEL` в store — другое понятие. |
| S-13 | закрыта | `CheckContext.language: str \| None` с проверкой; функция языка — только у окружения дерева. |
| S-14 | закрыта частично | Конвенция записана у `kernel_find_activity_atomic` («find → объект или None, get → ошибка»); в навык `kernel` §9 строкой не внесена; в новом коде стиль «None» выдержан (`world_channel_of_source`, `planned_launch`, `exit_code_of`, `MirrorContexts.get`). |
| S-15 | закрыта | Все результаты встроенных актов — `namedtuple` в `kernel/acts/results.py:13–31`. |
| S-16 | закрыта | `self._env.clock = system_acts.monotonic` (`rules/engine.py:91`). |
| S-17 | закрыта | В `system_acts` одна форма времени сущностей (`local_datetime`) + `wall_clock_text` только для boot-лога; `local_time`/`local_day_time` сняты. |
| S-18 | не закрыта | `Slot`: `last_cool_tick=None`, `failed_until_tick=0`, `warn_tick=-1` (`blocks/block.py:193–195`). |
| S-19 | закрыта частично | `tool_name: str \| None = None` у комнаты (`activity.py:208`); `CHUNK_SIZE = 1 << 20` один (`fs/__init__.py:28`); `ProcessIdentity.start_token: int = 0` — оставлено и теперь задокументировано как «0 — ОС жетона не отдаёт» (`sync/world.py:39`); `ToolChanges` — 13 полей `object = ABSENT` как были (`tools/model.py:163–174`). |
| A-01 | закрыта | `sys.stderr` в `notifications.py` — узаконено (`PRE_ACTS_WORLD_FILES`). |
| A-02 | закрыта | `BootLogger`: прямая запись до `rebind_to_acts`, после — очередь + писарь актом `fs.file.append` (`kernel/bootlog.py`). Две оговорки — X-03, X-12. |
| A-03 | закрыта иначе | Поставщик `World` (`sync/world.py`) + `sync/os_world.py` + `system_acts.world()`; линтер `sync_world_outside_provider`. Белый список — **не отдельный md-файл**, а абзац в концепте 041 правило 1 (:556–557) и в арх 006 (:83). Расхождение линтера с каноном — §2 п.1. |
| A-04 | закрыта | `LOCALE_ACT_NAME` в `kernel/acts/names.py:30`, ядро зовёт по нему (`kernel.py:312`). |
| A-05 | закрыта | Четыре слоя (`WORLD_MODULES`, `OS_PURE`, `DYNAMIC_IMPORT_CALLS`, `act_body_import_outside_acts`) в `rules_imports.py`. Остаточные дыры — X-26. |
| A-06 | закрыта | Регистр путей — по акту `sys.platform` (`blocks/manager.py:160–170`). |

## §1. Находки

### X-01. Пять копий «подождать выход → убить дерево → подождать ещё» (Б)
- **Где**: `kernel/rooms/remote.py:119–123` (`run_async`), `:149–153` (`reap_async`); `kernel/transport/child_process.py:202–204` (`close_async`); `kernel/workers/worker.py:193–196` (`_died`), `:262–266` (`_stop`). Везде: `code = await child.wait_async(t); if code is None: await child.kill_async(tree=True); code = await child.wait_async(t)`.
- **Канон**: плашка п.18; арх 075 §1 — `ChildProcess` владеет «живость, ожидание, принудительное завершение».
- **Предложение**: один метод владельца — `ChildProcess.terminate_async(timeout, *, tree) → код выхода` (вежливо → убить → дождаться); четыре внешних места зовут его; `close_async` — через него же.

### X-02. Два стека «канал байт поверх актов stdio → читатель единиц → очереди» (Б)
- **Где**: (1) `kernel/transport/act_channel.py::ActStdioChannel` (акты `stdio.read.*`/`write`/`close` асинхронной ступени) + `kernel/transport/transceiver.py::Transceiver._read_loop/_dispatch/_pop` (задача цикла, декодер, `KIND_ERROR` → оповещение, `finish()` на EOF, закрытие с причиной); (2) `kernel/channels/endpoint.py::ActEndpoint` (те же пять актов, синхронные близнецы `*_sync`) + `kernel/channels/node.py::WorldChannel._read_units/_dispatch/_pop` (поток ОС, тот же декодер, тот же разбор `KIND_ERROR`, тот же `finish()` на EOF, те же причины закрытия). Третий читатель — `ChildProcess._pump_stderr` (`child_process.py:118–137`) поверх `ActStdioChannel` с собственной нарезкой на строки.
- **Что**: `ActStdioChannel` и `ActEndpoint` — один объект с одинаковым набором состояний (`_reader_talon`, `_write_closed`, `_read_closed`, `_closed`), различие — ступень акта; `Transceiver` и `WorldChannel` — один алгоритм «порция → `decoder.feed` → единицы → по роду в очередь», различие — этаж (задача / поток). Причины расхождений уже видны: `Transceiver` при `TransportClosedError` закрывается `CLOSE_CLOSED`, `WorldChannel` — `CLOSE_THREAD_FAILED`; у `WorldChannel` есть сброс при переполнении буфера владельца, у `Transceiver` нет.
- **Канон**: арх 075 §1 таблица — `Transceiver` «одна задача чтения, две очереди», арх 030 §4.2 шаги 3 и 7 говорят о **приёмопередатчике** у комнаты; код комнат использует `WorldChannel` (§2 п.3).
- **Предложение**: конечная точка — одна, с двумя парами методов (`read_step`/`write_all` синхронно и `*_async`), ступень акта выбирается именем (`act_names` + суффикс); разбор единиц — одна функция `dispatch_units(units, on_message, on_object, on_error)` без знания этажа, оба читателя зовут её. Либо вердикт: `Transceiver` — только для воркеров (сторона без ядра), и тогда убрать его из канона комнат.

### X-03. «Задача + ждать с дедлайном по лямбде над `monotonic`» ×5 и две копии `deadline_sanity` (Б)
- **Где**: `child_process.py:93–95`, `workers/worker.py:208–210`, `:339–341`, `channels/requests.py:230–234`, `rooms/manager.py:63–66` — везде `deadline = system_acts.monotonic() + t; await handle.result_async(lambda: system_acts.monotonic() < deadline, quantum)`; `kernel/bootlog.py:32–40` `_deadline_sanity` — копия `kernel/acts/builtin/_shared.py:38–41` `deadline_sanity` (которая числится в `MECHANISMS.md` «Помощники тел актов»); `bootlog._deadline_sanity` при отсутствии часов возвращает `lambda: True` (:36) — аттрактор, названный в навыке `general-coding` §9 буквально.
- **Предложение**: `TaskHandle.result_async(sanity, quantum, *, deadline=None)` в `sync/tasks.py` (слой — владелец ожиданий), либо `deadline_sanity(seconds, clock)` в `sync/base.py` рядом с `SpinWait`; `_shared` и `bootlog` — импорт. Для boot-лога без часов — не `lambda: True`, а честный `holders_alive_sanity`/предикат «писарь жив».

### X-04. Держатель «замри» ставится без замка из потоков читателей: два «замри» подряд дают мир, который стоит, но «не замер» (А/?)
- **Где**: `kernel/world_lock/manager.py:419–431` (`_on_freeze`: `holder = self._holder; if holder is not None and not holder.finished: …; self._holder = FreezeHolder(...)`), `:433–435` (`holder_finished`: `if self._holder is holder: self._holder = None`), `:436–445` (`_to_holder`). Обработчик — поточный (`threaded=True`, :100), зовётся в потоке читателя **каждого** канала (вверх и вниз): два «замри» от двух инициаторов приходят по разным каналам в разных потоках.
- **Чередование** (нужен протухший грант: арбитр отдал грант следующему, а прежний держатель этого не знает — `_check_own_token` сверяет с арбитром только у корня, :262–264): T1 (читатель канала вверх, токен A) читает `_holder is None`; T2 (читатель канала вниз, токен B) читает `_holder is None`; T1 ставит `holder_A`, стартует поток; T2 ставит `holder_B` (перезапись), стартует поток. `holder_A` берёт `KernelLock`, `holder_B` ждёт на нём. Инициатор A шлёт «делай X»: `_to_holder` видит `_holder is holder_B`, токен не совпал → `NotFrozenError` → A считает мир не замёрзшим, хотя его замок держит `holder_A` до самоотпуска; `holder_finished(holder_A)` поле не сбросит (там `holder_B`), и `holder_B`, дождавшись замка, работает уже после того, как B, возможно, получил «не замер» от других миров.
- **Канон**: арх 040 §5б — лок эксклюзивен; арх 006 §5 — составные операции одним захватом; плашка п.16.
- **Предложение**: `_holder` — `Atomic`-ячейка с `compare_exchange(None → holder)` (как `_closed` у `WorldChannel`), либо один `ReadWriteDict` на одну запись с `try_add`; второе «замри» при занятом поле — отказ с тем же WARNING `world_lock.double_freeze`. Contract-тест: два поточных обработчика «замри» с разными токенами из двух потоков ×1000 — ровно один держатель, второму всегда отказ.

### X-05. Потолок ящиков запросов — «проверить, потом положить» двумя захватами из разных потоков (В)
- **Где**: `kernel/channels/manager.py:489–495` (`_open_box`: `self._boxes.size() >= limit` → `self._boxes.set(...)`); зовётся и из цикла (`kernel_request_async`), и из потоков тел актов (`request_from_thread`, заявка `globals.fat` — `globals/manager.py:189`). N потоков одновременно проходят проверку — потолок превышается на N−1. Та же пара у `RequestDispatcher.register` (`requests.py:122–125`, `contains` → `set`; `try_add` у `ReadWriteDict` есть, `collections_rw.py:98`).
- **Предложение**: `try_add` для регистрации; для потолка — `ConcurrentDict.add_or_update`/счётчик `Atomic` с `compare_exchange`.

### X-06. Своя проверка «я в потоке цикла?» через приватный `asyncio._get_running_loop()` при наличии `sync.base.in_loop_thread()` (Б)
- **Где**: `kernel/channels/manager.py:209`, `kernel/tasks.py:78`, `kernel/kernel.py:507` — ядро зовёт приватное API asyncio напрямую; `sync/base.py:102–104` уже даёт `in_loop_thread()`. (В самом слое — `sync/threads.py:112`, `tasks.py:158,167`, `async_pool.py:62` — законно, это слой.)
- **Предложение**: ядро — только `in_loop_thread()`; для `kernel.py:507` (нужен сам цикл) — `sync.base.running_loop_or_none()` одной функцией слоя.

### X-07. Импорты в телах функций «ради кольца» — 60 в `kernel/`, в новых подсистемах — системно (Б)
- **Где** (новое): `world_lock/manager.py:186` (`SCOPE_ROOT`), `:199` (`import asyncio`), `:305` (`SCOPE_TREE`), `:456` (`REQUEST_ID_BYTES, SCOPE_WORLD, WorldRequest`); `snapshots/manager.py` `_misrouted` — три импорта (`kernel.tasks`, `kernel.atomic`, `sync.tasks`) в теле; `rooms/remote.py:103`, `:116`; `rooms/launch.py:24` (`from kernel.workers.worker import ROOT` — **комнаты зависят от воркеров ради константы «корень репозитория»**), `:60`; `transport/transceiver.py:30–33` (`_severities()` — ленивый импорт констант уровней), `:82`; `transport/child_process.py:38`; `transport/protocol.py:106` (`describe_losses` импортирует `kernel.entities.chunks` — при шапке модуля «лист: ядра не импортирует», :7; тест `test_layer_purity` этого не ловит — его список `OUTSIDE_WORLD_MODULES` из трёх имён).
- **Канон**: навык `general-coding` §9 (аттракторы), §5.3 (слои); арх 040 §6.3 (чистые утилиты — в `kernel/lib/`).
- **Предложение**: `ROOT`/`system_root()` — в `kernel/launch_config.py` или `kernel/lib/paths.py` (сейчас `ROOT = dirname(dirname(dirname(__file__)))` в `workers/worker.py:64`); `SCOPE_*` уже вынесены в `channels/scopes.py` — world_lock импортирует их оттуда вверху; `describe_losses` переехать на сторону с ядром (`channels/node.py` и `transceiver`) или проверять «бинарность» через свойство чанка/паспорт без импорта классов; `_severities()` — константы уровней вынести в модуль без зависимостей (сейчас `notifications.py` тянет `sys`-поток, оттого и ленивость).

### X-08. Приватный доступ к чужой подсистеме на два уровня — линтер слеп (Б)
- **Где**: `snapshots/manager.py:340`, `:344`, `:505` (`self._kernel.activities._registry`), `snapshots/cascade.py:50` (`self._manager.kernel.activities._registry`), `snapshots/manager.py:467` (`kernel.world_lock._run_locked(...)` — исполнительная фаза лока зовётся приватным методом из другой подсистемы), `rooms/remote.py:96` (`self.child._handles` — талоны процесса из `ChildProcess`), `:67` (`channel._quantum`), `rooms/manager.py:125`, `:134`, `:142` (`shell._set_shell_state` — метод живой сущности с подчёркиванием из менеджера комнат), `channels/manager.py:613` (`self._context._kill()`), `multimodal/router.py:81,104,121`, `tokens.py:79` (`self._manager._registry`).
- **Детектор** (`tools/lint/rules_reuse.py:123–148`) ловит только `self._<поле-подсистема>._y`, `self._kernel._y`, `kernel._y` и псевдонимы полей; `kernel.<подсистема>._y`, `self._kernel.<подсистема>._y`, `obj._y` для параметров и локальных — не ловит.
- **Что показательно**: в `snapshots/load.py:76–80` уже есть `_Lookup` — «реестр для `Selection` поверх **двери** менеджера активностей»; менеджер и каскад снимков идут в `_registry` напрямую — две дороги к одному.
- **Предложение**: `Selection` принимает `_Lookup`-подобный объект через дверь везде; `_run_locked` → публичная `kernel_run_under_world_lock_long_atomic(token, operation, arguments, *, local, abort_on_incomplete)` (имя — по конвенции 040 §1); `_set_shell_state` → метод без подчёркивания с гейтом «только менеджер комнат под `KernelLock`»; детектор: любая `Attribute` с приватным именем, чей владелец — выражение, начинающееся с `kernel`/`self._kernel`/`self._manager.kernel` на любой глубине, плюс параметры с аннотацией/именем сущности.

### X-09. Источник канала — текст, разбираемый в `RoomId` в двух местах с ловлей `IdentifierError` (Б, повтор S-03)
- **Где**: `WorldChannel.source` — `room_id.value` (строка; `rooms/remote.py:98` `source=self.room_id.value`); разбор: `rooms/manager.py:159–163` (`_shell_of_source`), `snapshots/cascade.py:72–76` (`_in_selection`) — оба `try: RoomId(source) except IdentifierError: return None/False`. Третий разбор текста — `world_lock/manager.py:272–276` (`item.value if isinstance(item, Identifier) else item`) + `activities.exists_by_text`.
- **Предложение** (как S-03): `source: RoomId | str` с типом — `Identifier` для тел комнат, строка только для `uplink`/тестов; тогда `isinstance(source, RoomId)` вместо двух парсеров; текст — только на проводе (078), с разбором в одном месте (`channels/kinds.py`, где уже есть `RoomId(room)` для `LaunchParams`).

### X-10. `object` у полей с известным типом — в новом коде (Б, повтор R-06)
- `kernel/includes/cache.py:19–22`: `text: object` (`str | None`), `encoding: object` (`str`), `size: object` (`int`), `modified: object` — туда кладётся `FileInfo.modified`, то есть `datetime` (`includes/driver.py:82`); `kernel/snapshots/materialize.py:78` `created: object` (датa создания активности — `datetime | None`); `kernel/snapshots/model.py:228` `activity_id: object = None` (`Identifier`); `kernel/snapshots/load.py:73` `room_id: object = None` (`RoomId | None`).
- **Плюс «вразнобой» идентичности мира**: внутри — кортеж (`WorldRequest.initiator: tuple`, `check_world_identity` нормализует список в кортеж, `kinds.py:57–65`), в нагрузке лока — список (`world_identity_value()` → `list`, `channels/manager.py:426`), обратно — `tuple(payload[KEY_WORLD])` руками в `world_lock/manager.py:202`, `:379`. Три представления одного понятия.
- **Предложение**: `datetime.datetime | None`, `str`, `int`, `Identifier | None` по месту; `WorldIdentity` — именованный кортеж со своим видом структурного слоя (как `Record`), едущий по 078 без list↔tuple по рукам. Правило навыка §8.3 про `object` уже есть — осталось правило линтера (прошлое ревью, §8 п.2).

### X-11. Литералы перечислений вне владельца в новом коде; таблица линтера — ручная (Б)
- **Где**: `kernel/rooms/remote.py:133` `reason not in (None, 'eof')` при живой `CLOSE_EOF` (`transport/errors.py`); `kernel/channels/manager.py:125–126` `name='uplink'` рядом с `SOURCE_UPLINK` (имя канала и источник — одно слово, два смысла); `kernel/modules/context.py:769` `'uplink'`; четырнадцать мест собирают имя акта-близнеца конкатенацией `act_names.X_ACT_NAME + '_async'` (`includes/driver.py:75,80`, `snapshots/storage.py:89–91,127–128`, `snapshots/delivery.py:82–83`, `config.py:132–133`, …) — имя сущности строится строкой, а не берётся из файла имён (плашка п.11).
- **Линтер**: `ENUMERATION_OWNERS` (`rules_reuse.py:175–185`) — ручной список из пяти перечислений; новые (`CLOSE_*`, `PROTOCOL_*`, `MODE_*`, `SCOPE_*`, `ROUTE_*`, `STOP_*`, `OUTCOME_*`, `REPORT_*`, `ACTION_*`, `COHERENCE_*`, `ISOLATION_*`, `SHELL_*`) не покрыты — тот же класс дефекта, что R-11 у реестра механизмов.
- **Предложение**: `async_twin(name)` в `kernel/acts/names.py` (одна функция) или явные константы близнецов; таблицу владельцев строить из кода (модуль, где `X = 'литерал'` объявлен как константа верхнего уровня с префиксом перечисления), а не руками.

### X-12. Молчаливые ветки и «на всякий случай» в новом коде (В)
- `transport/channel.py:144–146`, `:157–159` (`except OSError: pass` при `os.close`), `channels/endpoint.py:85`, `:96` и `child_process.py:187` (`except TalonError: pass` — «уже погашен владельцем»), `workers/worker.py:259–260` (`except TransportError: pass`), `rooms/remote.py:146` (`except TransportClosedError: pass`). Все с комментарием-обоснованием; но «талон уже погашен» в трёх местах говорит о том, что двойное закрытие — норма протокола, и тогда акт `stdio.close` должен быть идемпотентным по контракту, а не ловиться трижды.
- `bootlog.py:36` `lambda: True` (X-03); `bootlog.flush` — `SpinWait`-цикл по счётчику `_busy` вместо события/ящика слоя (`:131–137`); при падении писаря (исключение акта) `_busy` не обнуляется и каждый `flush` ждёт 5 с.

### X-13. Копии мелких помощников (Б)
- `_identity()` ×4 (см. S-05 в таблице) — навык `kernel` §3 прямо: «менеджер, у которого появился собственный `_identity`… — дублирует ядро»; `_now()` (`activities/manager.py:221`); `_poke()` ×2 (`multimodal/manager.py:115`, `tools/manager.py:904`); оповещение «из потока — задачей цикла»: `channels/manager.py:203–215` (`_safe_notify`), `snapshots/manager.py:~195–205` (`_misrouted` — та же постановка задачи для одного оповещения), `world_lock/manager.py:137–139` (`note`), `transport/transceiver.py:135–139` (`_notify`) — четыре формы одного «оповестить, не держа замок»; постановка задачи с отсоединённым контекстом `schedule_or_defer_kernel_task(kernel, TaskHandle(f'…'), fn, args, context=detached_context(), reason=…)` — 11 мест (`channels/manager.py` ×3, `node.py`, `requests.py`, `cascade.py`, `world_lock/manager.py::_later`, `snapshots/manager.py`, `workers/worker.py`, …) — у `kernel/tasks.py` есть `spawn_detached_kernel_task`, но нет «отложить-или-поставить отсоединённо».
- **Предложение**: `KernelSubsystem._notify_from_thread(severity, code, text)` (одна реализация: в цикле — сразу, из потока — задачей); `schedule_or_defer_detached_kernel_task(kernel, name, fn, args, *, reason)` в `kernel/tasks.py`; четыре `_identity` снять.

### X-14. Два потока ОС рождаются под `KernelLock` внутри `_atomic` (?)
- **Где**: `channels/manager.py:233–247` (`kernel_attach_world_channel_atomic` → `WorldChannel(...)` → `node.py:104–105` `spawn_thread` ×2) плюс `send_object_to(SubtreeReport…)` — сериализация 078 под замком; при занятом имени — `endpoint.close()` (акт `stdio.close`) тоже под замком.
- **Канон**: арх 040 §2 — атомарная операция «микросекунды, без ожиданий». Старт потока — это системный вызов (`clone`), десятки–сотни микросекунд, под свободно-поточной сборкой — больше. Комментарий в коде объясняет, почему под замком (перепись миров не меняется под «замри»), но не почему потоки нельзя поднять до захвата.
- **Предложение**: конструировать `WorldChannel` с потоками **до** атомарной операции (объект без ссылки из реестра безвреден), а под замком только `set` в коллекцию и переходы оболочки; при отказе — закрыть снаружи. Вердикт архитектора: допустимо ли `spawn_thread` под `KernelLock` вообще.

### X-15. Корневой путь репозитория — четыре независимых вычисления от `__file__` (В)
- `kernel/workers/worker.py:64` (`ROOT`), `tools/lint/core.py:16`, `tests/__main__.py`, `tests/base.py` (через `ROOT`), `kernel/rooms/launch.py::system_root()` → импорт из воркера. В ядре — одно место (`launch_config` или `lib/paths`), оснастка — своё.

### X-16. Реестр механизмов: ручной список источников, новые двери не в нём; `Mailbox` в реестре без описания (Б, R-11 частично)
- **Где**: `tools/registries/mechanisms.py:18–25` — `KERNEL_SECTIONS` руками: нет `kernel/system_acts.py` (единственная дверь времени/случайности/pid — названа в брифе и навыке `kernel` §3 п.2), `kernel/subsystem.py` (`KernelSubsystem._notify`), `kernel/acts/scope.py` (`unrestricted_acts_scope`), дверей слоя запросов (`kernel_request_async`, `register_request_handler`). `Mailbox` попал через `sync.__all__`, но строка «Что это» — «—» (`MECHANISMS.md:74`): класс без докстринга — реестр не говорит, что это. Тест `test_registry_generators.py::test_registry_scaffold_is_a_known_mechanism` проверяет фиксированный список имён — он не заметит пропуска новой двери.
- **Предложение**: из R-11 — пометка в файлах (`#: MECHANISM: <секция>`), генератор собирает; тест — «каждый файл ядра, упомянутый в навыках как механизм, присутствует».

### X-17. Белый список линтера шире белого списка канона (Б) — см. §2 п.1.

### X-18. Дамми-набор процессных комнат — параллельная реализация детской стороны bootstrap (Б)
- **Где**: `tests/_dummies/process_rooms/child_set/stand_rooms/flow.py:150–265` против `modules/bootstrap/handlers/projection.py:20–180`: те же обработчики (`on_root_feed_added`/`_on_root_feed_added`, `on_root_tool_finished`/`_on_tool_finished`, `add_from_channel`, `delete_root_room`, `reader`, `owner_objects`, `writer`/`flush`), но старой формы: `OUTBOX` — список с `pop(0)`, писарь — опрос `asyncio.sleep(QUANTUM)` (:197–200), дедуп по `SENT`, нет политики переполнения, нет `_keep_alive`, нет `ApplySnapshot`. Стенд `tests/stand/process_rooms` гоняет ядро против **этого** ребёнка, стенд `tests/stand/bootstrap` — против настоящего модуля. Две правды «что делает ребёнок на `Finish`, на EOF, на финал тула».
- **Предложение**: `child_set` собирается из `modules/bootstrap` + тулы стенда (как `tests/stand/bootstrap/_support.py` уже делает), `flow.py` остаётся только тулами; протокол ребёнка проверяется один раз.

### X-19. Тестовые помощники — дубли в новых папках и копия продакшн-логики (В)
- `_within(coro, seconds)` ×2 (`tests/contract/kernel/transport_075/test_transceiver.py:17`, `tests/stand/transport/test_child_process.py:29`); `wait_until` (sync, `SpinWait`) и `wait_until_async` (process_rooms, `asyncio.sleep(STEP)`) — две лестницы ожидания; `tests/stand/bootstrap/_support.py:39–46` `_process_alive` — копия `sync/processes.py::PosixProcessInspector.is_alive` (`os.kill(pid, 0)` с теми же двумя исключениями) при наличии `sync.os_world().process_alive`; 15 фабрик `make_<область>_kernel` — приемлемо как шаблон, но единого `make_kernel(**subsystems)` нет.

### X-20. Тесты «поспать и утверждать» (В/Б)
- `tests/contract/kernel/snapshots/test_cascade_child.py:46`, `:80`, `test_cascade_parent.py:141`, `process_rooms/test_cascade_kinds.py:150` — `sleep(0.2)` → «ничего не произошло» (негативные, допустимо, но при зависании цикла на CI 0,2 с молчания ≠ отсутствие реакции); `worker_pool/test_pool.py:64` — `sleep(0.2)` чтобы задача «успела уйти в воркер» до `close_async(emergency=True)` — позитивная зависимость от тайминга: при медленном спавне процесса задача ещё не стартовала, и смысл теста (убить занятого) не проверяется; `test_lease.py:183–185`, `test_arbiter_and_grants.py:200` — аналогично. Правильная форма — событие `WORKER_TASK_STARTED` как условие `wait_until_async`.

### X-21. Десять тестов парсят исходники `ast.parse` — дублируют линтер слабее него (Б, класс T-01)
- `transport_075/test_layer_purity.py` (`OUTSIDE_WORLD_MODULES = ('subprocess','select','socket')` против 23 модулей у линтера), `test_descriptor_channel.py:28`, `worker_pool/test_layer_purity.py` (`FORBIDDEN_IN_WORKERS`, `LAZY_IMPORT_FUNCTION`), `multimodal_manager/test_layer_purity.py`, `sync/test_layer_isolation.py`, `repo/test_stdlib_only.py` (= `third_party_import`), `kernel_lock_and_context/test_kernel_assembly.py:115`, `identifiers_and_tracked_objects/test_tracked_objects.py:135`, `structural_serialization/test_registry.py:74–150`, `serialization_078/test_golden_fuzz_isolation.py:115`. Линтер (`rules_imports.py`) с его `KERNELLESS_SIDE_FILES`/`DYNAMIC_IMPORT_FILES` уже знает эти исключения; тесты держат параллельные, более узкие списки.
- **Предложение** (как в прошлом ревью): один contract-тест «линтер зелёный на дереве» + недостающие правила (например, «пакет X не импортирует Y» как данные `rules_placement`), AST-сторожа снять.

### X-22. Сторож «exists → get» разросся (Б, R-14) — см. таблицу; плюс `module.casefold()` вместо `identity_of` в `channels/manager.py:564`, `:600` (S-06-класс).

### X-23. Линтер внешнего мира — остаточные дыры (В)
- Пропускает: `datetime.date.today()`, `datetime.datetime.today()` (в `WORLD_PREFIXES` только `now/utcnow`); `asyncio.create_subprocess_exec/_shell`, `asyncio.open_connection`, `asyncio.start_server` (в `WORLD_MODULES` только импорт `asyncio.subprocess`); `io.open`, `codecs.open`, `builtins.open`; `sys.argv`, `sys.executable`, `sys.platform` (вне `PROCESS_STREAMS`; в `kernel/kernel.py` упоминания только в докстрингах, но детектора нет); `getattr(os, 'kill')`. Остальное из A-05 закрыто. Область `launch/` и `sync/` — вне правила по канону.

### X-24. Повторы «ждать квантом на событии» вместо примитива очереди/ящика (В)
- `channels/node.py:325–335` (`_pop`: `try_dequeue` → `AsyncAutoResetEvent.wait` → `WaitExhaustedError: continue`), `:384–395` (`_write_units`), `:430–437` (`drain_and_close_async`), `rooms/remote.py:60–70` (`_sender`, та же пара очередь+событие) — четыре копии того, что у слоя есть как `AsyncQueue.dequeue(sanity, quantum)` (им пользуется `Transceiver._pop`, `transceiver.py:194`) и `Mailbox`. Потерянных побудок нет (AutoReset защёлкивается), но четыре реализации одного примитива.

## §2. Канон ↔ код

| Канон | Код | Суть |
|---|---|---|
| Концепт 041 правило 1 (:556–557): белый список — boot до актов, тела актов, два файла `sync/`, `kernel/transport/channel.py`, `kernel/workers/executor.py` | `tools/lint/rules_imports.py:62–64` `KERNELLESS_SIDE_FILES` + `kernel/serialization/structural/detached.py`; `DYNAMIC_IMPORT_FILES` + `kernel/modules/loader.py`, `kernel/acts/__init__.py`; `BASE64_IDENTIFIER_FILES` + `text_protocol.py`; область `launch/` | Линтер освобождает больше мест, чем перечисляет канон (`LINT_RULES.md` честно пишет «строка канона — в списке правок ТЗ»). Вердикт A-03 требовал отдельный md-файл канона — его нет, список инлайн в двух документах (041, 006). |
| Арх 075 §1, арх 030 §4.2 шаги 3, 7, арх 040 §5а :317–318 — комнаты и рассылка через **приёмопередатчик** (`Transceiver`) | `kernel/rooms/remote.py`, `kernel/channels/node.py` — `WorldChannel` (потоки, не задачи) | Канон описывает сущность, которой комнаты не пользуются; `Transceiver` живёт только у воркеров. Навык `kernel` §3 уже описывает `WorldChannel`. Терминологию канона 030/040 надо привести к коду или код — к канону (X-02). |
| Арх 040 §5а (:610) — слой запросов описан | `kernel/channels/requests.py:4`, `channels/manager.py:15` — докстринги «арх 040 §5а — правится после кода» | Устаревшая пометка в коде. |
| Арх 011 §4 — запись скоупа: эпоха; про метку времени молчит | `meta.py:216–219` — `entered: datetime` | R-07 без вердикта. |
| Концепт 040 §3.2 | `kernel/lib/values.py:15` `# CANON-QUESTION` | R-08 без вердикта. |
| Арх 040 §2 — атомарная операция без ожиданий | `kernel_attach_world_channel_atomic` стартует два потока ОС и сериализует доклад | X-14, вердикт. |
| Навык `kernel` §9 (конвенция «не нашёл») | Строки в навыке нет; конвенция — только в докстринге `kernel_find_activity_atomic` | S-14 частично. |

## §3. Тесты области

**Сильные**: `tests/__main__.py` — честный раннер: реестры → нулевой слой → сторож канона → слои; сторож зависания со стеками потоков **и** задач цикла; шарды по кругу; «flaky» как класс запрещён. `test_registry_generators.py` — чистое/грязное дерево. `tests/chaos/transport` — смерть ребёнка посреди единицы, мусор в канале, большие единицы в обе стороны с `tracemalloc`-пиком — настоящие сценарии деградации. `tests/stand/*` — настоящие процессы (`python -m launch.main`) и два ядра в одном тесте (`ProcessRoomStandCase.make_parent`).

**Слабые**: X-18 (дамми — параллельный bootstrap), X-19 (дубли помощников, копия `is_alive`), X-20 (сон как синхронизация), X-21 (10 AST-сторожей вместо правил линтера), T-02 не закрыта (гонка меты без потоков). Негативных тестов на X-04 (два «замри» из двух потоков) и X-05 (потолок ящиков из N потоков) нет. `tests/_dummies` (3,5 тыс. строк) в остальном — честные фикстуры: модули по 40–60 строк, импортируют только публичные сущности ядра (`Message`, `TextChunk`, `AREA_*`, `SingleShotSession`), единственная копия продакшн-логики — `stand_rooms/flow.py`.

**Прогон**: `python -m tests` целиком не запускался (бриф — отдельные модули); линтер и реестры — запущены.

## §4. Что сделано хорошо

- `Mailbox` — композиция примитивов, две тропы, дедлайн как штатный исход; на нём стоят и ящик запросов, и держатель лока, и кадры замера — переиспользование состоялось. Ящик запросов `RequestBox` — одна реализация «ответ по id с переписью» для всех межмировых разговоров; мировой лок, факты процессов, `bodies.adopted`, `globals.fat` действительно ездят через него, своих ящиков больше нет (`AckCollector` снят).
- `ChildProcess` — единственное место запуска процесса; `proc.spawn` с группой и `kill(tree)` в акте; живость — только актами.
- Поставщик `World` + `os_world` + `system_acts.world()` — вердикт A-03 исполнен чисто: примитивы слоя действительно не знают ОС, линтер `sync_world_outside_provider` держит это.
- `BootLogger` — атомарная подмена лямбды записи под своим замком, писарь — поток с квантом; `rebind_direct` дописывает остаток актом.
- `WaveDedupWindow` — «видел? — запомнить» одним захватом, уровень замка по иерархии.
- `Arbiter` — чистая логика без часов и замков, проверяема без ядра.
- `WorldChannel._dispatch` — решение «в цепочку или напрямую» неделимо с её опустошением под `_chain_lock`; `_closed` — `compare_exchange`.
- Линтер: четыре слоя запрета внешнего мира, `act_body_import_outside_acts`, `dynamic_import`, `sync_world_outside_provider`, `enumeration_literal_outside_owner`, `foreign_private_access` (расширен на `kernel._x`) — всё из вердиктов второго ревью, каждое с парой фикстур и адресом канона; «про белый список в диагностике — ни слова» выполнено.
- Константы уровней и видов кадров — ноль литералов вне владельцев (проверено грепом).

## §5. Вопросы архитектору

1. **Две сущности «канал поверх актов stdio» и два читателя единиц (X-02).** В системе есть приёмопередатчик (`Transceiver`, задача цикла — для воркеров) и узел канала мира (`WorldChannel`, два потока ОС — для комнат и родителя), под каждым — своя конечная точка над одними и теми же актами (асинхронная и синхронная ступени). Канон (арх 030, 075, 040 §5а) описывает комнаты через приёмопередатчик, код — через узел канала. Варианты: (а) узаконить две сущности в каноне с разграничением «воркер / мир» и свести общее (конечная точка, разбор единиц) в одно; (б) оставить одну сущность — узел канала, приёмопередатчик снять, воркеры перевести на него (тогда сторона без ядра получает потоки вместо задачи — это против её простоты). Рекомендую (а): разные этажи оправданы (мир живёт при замороженном цикле, воркер — нет), но конечная точка и разбор единиц должны быть одни.
2. **Старт потоков ОС под глобальным замком (X-14).** Присоединение канала мира — атомарная операция, внутри неё рождаются два потока и сериализуется доклад. Допустимо ли это по правилу «атомарная — микросекунды», или потоки поднимать до захвата, а под замком — только запись в коллекцию? Рекомендую второе.
3. **Держатель «замри» без замка (X-04).** Два «замри» с разными токенами из двух потоков могут оба пройти проверку «мир свободен». Это возможно только после протухания гранта у арбитра, когда прежний держатель ещё не знает об этом. Варианты: (а) `compare_exchange` на поле держателя (дёшево, локально); (б) считать, что протухание — аварийный путь и рассинхрон допустим с предупреждением. Рекомендую (а) плюс contract-тест.
4. **Белый список внешнего мира (X-17, §2 п.1).** Вердикт A-03 говорил об отдельном файле канона; сейчас список — абзацы в концепте 041 и арх 006, а линтер освобождает ещё три файла и область `launch/`, про которые канон молчит (`detached.py`, `loader.py`, `text_protocol.py`). Либо завести файл и привести линтер к нему, либо дописать абзац 041 — но одно место правды.
5. **Метка времени в записи скоупа меты (R-07) и `True ≠ 1` при поиске (R-08)** — оба вопроса второго ревью всё ещё без вердикта; код помечен.
6. **Идентичность мира как тип (X-10).** Сейчас это кортеж внутри, список на проводе и ручные `tuple(...)` при разборе. Завести именованный тип со своим видом сериализации (как `Record`) — рекомендую; альтернатива — оставить кортеж и запретить `world_identity_value()`.
7. **Реестр механизмов (X-16).** Список источников — руками, новые двери (`system_acts`, `KernelSubsystem`, слой запросов) не попали. Исполнить предложение R-11 (пометка в файле) или расширить ручной список — рекомендую первое, иначе каждый заход будет забывать.
