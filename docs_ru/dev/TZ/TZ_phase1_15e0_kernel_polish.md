<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ подэтапа 1.15е-0 — допилы ядра перед слоем запросов

> **Статус: утверждено архитектором 12.10.2026 (вопросы §7 закрыты), код идёт по этому ТЗ.** Три малые работы по вердиктам архитектора (обсуждение после сдачи 1.15д): **А** — упавшая фоновая задача
> ядра не молчит; **Б** — функции состояния модулей знают, в каком контексте захвата их зовут; **В** — регламентированное
> изменение настроек ядра извне (`kernel_config_*`). Каждая — тесты до кода, отдельный коммит. Маркер `CURRENT.toml`:
> `area = "kernel"`, `tz = "TZ_phase1_15e0_kernel_polish"`; фикстуры модулей под новые сигнатуры Б и модуль `bootstrap`
> (его восемь функций) — коммит под `area = "modules"`. Канон правится архитектором после кода по §6.

Плашка дисциплины (`CLAUDE.md`) действует целиком; особо п.11 (имена по файлам) и п.18 (DRY: сначала поиск готового).

## 0. Что прочитать

`general-coding` §4 (ошибки никогда не молчат), §10; `kernel` §3 (подсистемы, `_start`), §7 (`ModuleContext`, двери), §8;
`modules` §4 (восемь функций), §7 (настройки модуля); `snapshots` §2–§3, §5 (сторона модуля); `events-manager`
(события с вето). Канон: 040 §5.4 (язык), 060 (восемь функций; настройки модуля), 090 §2–§3, 080 (оповещения).
Код: `kernel/tasks.py`, `sync/tasks.py` (`TaskHandle`, `_finish`, `on_done`), все 16 мест постановки задач
(`grep -rn "schedule_or_defer_kernel_task(\|spawn_kernel_task(\|spawn_detached_kernel_task(" kernel/`);
`kernel/snapshots/capture.py` (`StateCollector.module_records`, `tool_records`), `kernel/modules/manager.py`
(`call_state`, `collect_states`), `kernel/snapshots/context.py` (`CaptureContext`, `CaptureSettings`);
`kernel/settings.py` (`*_SETTING_SPECS`, `KernelSettings`, валидаторы), `kernel/lib/toml_update.py` (`update_values`),
`kernel/modules/manager.py` (`kernel_update_module_settings_async` — образец записи TOML актами `fs.file.*`),
`kernel/launch_config.py` (`settings_path`), `kernel/language.py`, `launch/main.py` (`_settings`).

## 1. А — упавшая фоновая задача ядра не молчит

**Что не так.** `schedule_or_defer_kernel_task` / `spawn_kernel_task` принимают ручку `TaskHandle(name, on_done=None)`.
Если у ручки нет `on_done` и результата никто не ждёт (`result`/`join`), исключение тела остаётся в ручке навсегда:
ни оповещения, ни падения. Так ставятся команды каскада снимков (закрыто точечно в 1.15д), волны лока
(`_handle_request_async` и др.), оповещения из потоков, насос stderr ребёнка и др.

**Что сделать.**
1. `sync/tasks.py: TaskHandle` — новое необязательное поле `on_failed` (вызываемое `(handle)`), зовётся из `_finish`
   после `on_done` при `_error`, кроме отмены (`CancelledError` — штатный финал, не падение). Слой `sync` ядра не
   знает — поле общее.
2. `kernel/tasks.py: schedule_kernel_task` — единственная точка постановки задач ядра: если у ручки нет своего
   `on_failed`, ставится ядерный по умолчанию: оповещение ERROR `kernel.task_failed` с именем задачи, классом и текстом
   ошибки, источник — `kernel`. Оповещение — из потока цикла (мы в done-callback), под замком не нужно
   (`kernel_notify_atomic` сам атомарен). Ручка с `on_done`, который сам разбирает ошибку (тела тулов, события,
   операции блоков), ставит `on_failed=None` явно через новый аргумент ручки `handles_failure=True` — чтобы не было
   двойного доклада; перечень таких мест — по грепу выше, каждое решается при чтении.
3. Точечный перехват в `MirrorContexts._handle_async` (ERROR `snapshots.mirror_failed`, 1.15д) **остаётся**: он
   содержательный (действие и id контекста), общий — страховка.
4. Остановка ядра: задача, упавшая после `kernel_shutdown_async`, оповещения не рождает (кольцо мертво) — молчание
   легально только здесь.

**Тесты** (`tests/contract/kernel/kernel_lock_and_context/test_tasks.py` или рядом с существующими тестами задач):
задача без `on_done` упала → ровно одно ERROR `kernel.task_failed` с именем; задача с `handles_failure=True` →
оповещения нет; отменённая → нет; упала после остановки → нет; `spawn_detached_kernel_task` — тот же путь.

## 2. Б — описание захвата в функциях состояния модулей

**Что не так.** Модуль получает свои прошлые объекты (память — на контекст), но не знает, какой это контекст, чей, с
какими настройками: трансляционный контекст GUI на 2 Гц и контекст трассировки требуют разной работы. Это базовая
информация, нужная любому модулю; как ею пользоваться (например, фоновый слепок дерева файлов по таймеру и сторожу
ФС) — дело модуля.

**Что сделать.**
1. `kernel/snapshots/model.py`: неизменяемый `CaptureInfo(context_id: str, owner: str, kind: 'I'|'P', number: int,
   base: int | None, through: bool, selection: tuple[str, ...] | None, bodies: str, cascade_id: str)` — снимок полей
   контекста на момент атомарной фазы; живых объектов и ссылок на контекст нет (постулат снимков). `selection` —
   тексты id комнат выборки либо `None` (весь мир). Экспорт из `kernel.snapshots`.
2. Сигнатуры восьми функций (060): `get_i_state(ctx, capture, tool_activities)`,
   `get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list)`, `get_tool_i_state(ctx, capture, tool_activity)`,
   `get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list)`; `restore_state` и `restore_tool_state` — без
   изменений (параметры загрузки уже есть). Совместимости нет: `PROTOCOL_FUNCTIONS` и проверка арности при загрузке
   модуля (если есть) — под новые сигнатуры.
3. `capture.py: StateCollector.module_records/tool_records` строят один `CaptureInfo` на кадр и передают его вторым
   аргументом через `collect_states`/`call_state` (там аргументы после `ctx` — уже кортеж).
4. Под `area = "modules"`: `modules/bootstrap/main.py` и все фикстуры `tests/_dummies/**` с этими функциями
   (`grep -rln "def get_i_state" tests/_dummies modules`) — новые сигнатуры; фикстура `snapshots/stateful` кладёт
   `capture.context_id` и `capture.kind` в своё состояние — на этом стоит тест.

**Тесты** (`tests/contract/kernel/snapshots/test_module_state.py` или где живут тесты опроса): два контекста (один
`through`, выборка одной комнаты) — модуль видит в I и P разные `context_id`, верные `kind`, `number`, `selection`,
`bodies`; у зеркала в ребёнке — `cascade_id` головного и `owner='kernel'` (тест стороны ребёнка на канале в памяти);
`CaptureInfo` — значение набора 078 по полям, неизменяем; старая сигнатура (без `capture`) у фикстуры → загрузка
модуля отказывает с диагностикой либо ERROR `snapshots.module_state_failed` с текстом про арность (решить при чтении
загрузчика: лучше отказ при загрузке).

## 3. В — изменение настроек ядра извне: `kernel_config_*`

**Принцип (вердикт).** Ядро *может* писать свои настройки; модули — нет. Модуль просит ядро ручкой, ядро проверяет и
либо делает, либо отказывает с причиной. У каждой настройки — класс изменяемости. Ручка **одна**:
`kernel_config_async(**changes)` — имена ключей ровно как в `global_settings.toml`, исход — структура с причинами, не
`bool`. Префикс `kernel_config_` — правило имени для всего, что конфигурирует ядро (будущие ручки-действия —
`kernel_config_<что>_async`); линтер это проверяет.

**Что сделать.**
1. `kernel/settings.py`: у каждой записи `*_SETTING_SPECS` третий элемент — класс: `CONFIG_LIVE` (применяется сразу
   и пишется в файл), `CONFIG_RESTART` (пишется, действует после перезапуска), `CONFIG_FIXED` (извне не меняется).
   Исходная раскладка этого захода: `kernel_language` — `restart`; `debug` — `live`; `lock_quantum`,
   `notification_ring`, `act_max_objects`, `act_max_bytes`, `kernel_integrity_check`, пути и имена сегментов —
   `fixed`; **все остальные — `restart`**; `live` сверх `debug` — только там, где у подсистемы есть крючок применения
   (в этом заходе крючок есть у `debug`: сторожа читают `kernel.settings.debug` на лету — проверить по коду, иначе
   `restart`). Умолчание по умолчанию — `restart`, потому что чтение один раз при старте — норма всех настроек.
   Групп у ручки нет: применение «сразу» ядро раздаёт подсистемам внутри по имени настройки (крючок
   `_apply_config(changes)` у подсистемы-владельца; у `Kernel` — для своих полей).
2. Подсистема `KernelConfig` (`kernel/config.py`, `KernelSubsystem`, имя `config`; в `SUBSYSTEMS` после `acts` и
   `notifications`/`events` — ей нужны акты записи и события): дверь `kernel_config_async(**changes) →
   ConfigOutcome(applied: tuple, pending: tuple, refused: tuple[(имя, причина)], persisted: bool)`: неизвестное имя →
   `KernelConfigError` (вызов целиком, до любой записи) → валидация значений теми же валидаторами, что при старте
   (`KernelSettings` собирается заново из «текущие + изменения»: инварианты вроде самоотпуска лока проверяются целиком;
   невалидно — отказ целиком, файл не тронут) → класс: `fixed` → в `refused`, остальное дальше → событие
   `config_changing_atomic` (нагрузка: изменения, инициатор; вето → весь вызов отказ с причиной вето — права решает
   модуль безопасности, ядро прав не знает) → запись: есть `settings_path` (конфигурация запуска) → мини-писатель
   `update_values` через акты `fs.file.read`/`fs.file.write` (образец — `kernel_update_module_settings_async`),
   `persisted=True`; нет файла (встроенное ядро) → ничего не пишется, `persisted=False`, значения `restart` ложатся в
   `pending` в памяти — хозяин читает `kernel_config_pending_atomic()` и сохраняет сам → `live`: крючок подсистемы
   `_apply_config(changes)` и подмена значения в живом `KernelSettings` → событие `config_changed_atomic`
   (применено / после перезапуска / не записано на диск).
3. `kernel_config_pending_atomic() → {имя: значение}` — что вступит после перезапуска (ведётся в памяти с момента
   старта: всё `restart`, что прошло через ручку, записано оно в файл или нет); при старте пусто. Модуль gui кладёт это в своё
   `get_p_state` — фронтенд показывает «после перезапуска станет …».
4. `ModuleContext`: `kernel_config_async` и `kernel_config_pending_atomic` — двери контекста (`@async_door` /
   `@atomic_door`), идентичность инициатора — из кадра; протокол `ModuleContextProtocol` — те же.
5. Коды оповещений: `config.changed` (INFO: группа, имена, применено/после перезапуска, инициатор), `config.refused`
   (WARNING: причина) — помимо событий, чтобы было видно оператору.
6. Линтер: правило имени — публичные двери изменения настроек ядра только с префиксом `kernel_config_` и классом
   `_async` (запись файла — акт); `kernel_config_pending_atomic` — исключение по имени.

**Тесты** (`tests/contract/kernel/kernel_config/`): `restart`-настройка → файл обновлён (комментарии целы), живое
значение прежнее, `pending` показывает новое; `live` (`debug`) → применено сразу, файл обновлён, `pending` пусто;
`fixed` → отказ с причиной, файл не тронут; чужое имя в группе → `KernelConfigError`; невалидное значение → отказ,
файл не тронут; инвариант (`world_lock_self_release` меньше суммы) → отказ целиком; вето события → отказ с причиной
вето, файл не тронут; нет `settings_path` (встроенное ядро) → `restart` применяется в `pending`, `persisted=False`, `live` применён; событие `config_changed_atomic` и INFO `config.changed`
ровно один раз; через `ModuleContext` — инициатор в нагрузке события — имя модуля; выгруженный контекст → ошибка
«контекст мёртв». Стенд: процесс с `global_settings.toml` → `kernel_config_async(kernel_language='en')` →
перезапуск → `Kernel.language == 'en'`.

## 4. Чего в заходе нет

Настройки модулей (как были); права на изменение (модуль безопасности — вето событием); GUI-часть; `live`-крючки у
подсистем сверх `debug` (добавляются, когда нужны: своп, таймауты лока — отдельными малыми правками с тестами).

## 5. Чеклист

1. Тесты до кода по частям А, Б, В; падавшие чинились в коде.
2. Все места постановки задач перечитаны, `handles_failure` — только там, где `on_done` сам докладывает.
3. Б: ни одного живого объекта в `CaptureInfo`; сигнатуры во всех фикстурах и `bootstrap`; навыки `modules` §4,
   `snapshots` §5 — новые сигнатуры.
4. В: ни одной записи файла мимо актов; валидаторы — те же, что при старте (без копий); одна дверь;
   `KERNEL_ONLY_DOORS`/`CONTEXT_SHAPED_DOORS` и contract-тест полноты контекста зелёные; навык `kernel` §7, новый
   раздел в навыке `modules` «как попросить ядро сменить настройку».
5. Линтер, реестры, SPDX, сторож, прогон 3.11/3.13/3.13t; отчёт `phase1_15e0_report.md`.

## 6. Правки канона после кода (архитектор; текст — в чат при сдаче)

- 080 / 040 §1.2: код `kernel.task_failed` — упавшая фоновая задача ядра без своего обработчика.
- 060: сигнатуры четырёх функций состояния с аргументом `capture`; «модуль настройки ядра не пишет — просит ручкой
  `kernel_config_*`».
- 090 §2–§3: `CaptureInfo` и его поля; что модуль вправе по нему решать.
- 040 §5.4 (язык): настройка `kernel_language` класса «после перезапуска», меняется через `kernel_config_async`;
  новый §5.5 «Настройки ядра — классы изменяемости, ручка `kernel_config_async`, события `config_changing_atomic`
  (вето) / `config_changed_atomic`, `kernel_config_pending_atomic`, файл пишет только ядро актами; встроенное ядро без
  файла — `pending` в памяти, хозяин сохраняет сам».
- 070 §2/§3: чтение настроек при старте — как было; запись — ядро актами после старта актов.

## 7. Вопросы до старта — закрыты вердиктами 12.10.2026

В1 — раскладка классов как в §3 п.1 (`live` только с крючком применения). В2 — одна ручка `kernel_config_async`, групп
нет. В3 — встроенное ядро без файла: `live` применяется, `restart` — в `pending` в памяти с `persisted=False`, отказа
нет; хозяин сохраняет сам.
