<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода 1.15е-0 — допилы ядра: `kernel.task_failed`, описание захвата, `kernel_config_async`

> ТЗ — `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_15e0_kernel_polish.md` (утверждено 12.10.2026). Маркер `CURRENT.toml` —
> `area = "kernel"`; правки модуля `bootstrap` (новые сигнатуры функций состояния) закоммичены отдельно под
> `area = "modules"` (`0ebe308`), после чего маркер возвращён (`6c41ac3`). Три части: А — упавшая задача ядра без
> своего доклада; Б — описание захвата вторым аргументом функций состояния модулей; В — изменение настроек ядра
> извне одной ручкой. Код ядра — после тестов (тесты падали до кода по каждой части).

## Сделано

### А. Упавшая задача ядра без своего доклада → ERROR `kernel.task_failed`

- `sync/tasks.py`: `TaskHandle(name, on_done=None, *, handles_failure=False)` — флаг «мой `on_done` сам разбирает ошибку»
  (без `on_done` — ошибка конструктора); `set_failure_handler(on_failed) → bool` — обработчик падения, зовётся из
  `_finish` после `on_done`, только при ошибке (не при отмене), один раз.
- `kernel/tasks.py`: `report_task_failure(kernel, handle)` — ERROR `kernel.task_failed` «задача ядра «имя» упала:
  Класс: текст», источник `kernel`, молчит, если ядро не живо; `schedule_or_defer_kernel_task` ставит обработчик первым
  делом; `spawn_kernel_task(..., kernel=None)` и `spawn_detached_kernel_task(..., kernel=None)` принимают ядро для доклада.
- Ручки, разбирающие ошибку сами: менеджер событий (асинхронные обработчики), тела тулов (`tools.body`) —
  `handles_failure=True`, дубля нет; процессные комнаты зовут `spawn_detached_kernel_task(..., kernel=self._kernel)`.
- Заметка: обработчики волн мирового лока и прочие задачи ядра, у которых своего доклада не было, теперь покрыты
  умолчанием — на полном прогоне в stderr стенда видны `kernel.task_failed` для нарочно убитых воркеров пула
  (`RemoteWorkerDiedError`, `RemoteTaskTimeoutError`): это и есть то молчание, которое заход снимает.

### Б. Описание захвата — второй аргумент функций состояния модулей

- `kernel/snapshots/model.py`: `CaptureInfo(context_id, owner, kind, number, base, through, selection, bodies, cascade_id)`
  (замороженный dataclass со слотами); экспорт из `kernel/snapshots/__init__.py`; строит
  `KernelSnapshotManager._capture_info(context, kind)` (`number = context._number + 1`, `base` — `None` у I,
  `context._number` у P); зеркальный контекст матрёшки — `owner = kernel`, `cascade_id` каскада.
- `kernel/snapshots/capture.py`: `StateCollector.module_records(kind, recorder, tools_of, capture)` /
  `tool_records(..., capture)` передают его вторым аргументом после `ctx` в `get_i_state` / `get_p_state` /
  `get_tool_i_state` / `get_tool_p_state`.
- `kernel/modules/model.py`: `PROTOCOL_ARITY` — число позиционных аргументов каждой из восьми функций;
  `kernel/modules/loader.py` `_accepts` — модуль прежней формы не грузится с причиной «арность не по протоколу»
  (а не падает на первом кадре).
- Фикстуры `tests/_dummies/**` (63 файла) и модуль `bootstrap` — под новые сигнатуры; `snap_counter` пишет
  описание захвата в журнал вызовов; новая фикстура `modules_manager/missing_function/old_arity` (прежние сигнатуры).

### В. Изменение настроек ядра извне — `kernel_config_async`

- `kernel/settings.py`: классы изменяемости `CONFIG_LIVE` / `CONFIG_RESTART` / `CONFIG_FIXED`; таблица исключений
  `CONFIG_CLASS_EXCEPTIONS` (умолчание — `restart`): `debug` — `live`; `lock_quantum`, `notification_ring`,
  `act_max_objects`, `act_max_bytes`, `kernel_integrity_check`, `globals_segment`, `block_swap_dir`,
  `container_bodies_dir` — `fixed`; `KernelSettings.values()` и `KernelSettings.with_changes(**changes)` — новый объект
  «текущие + изменения» тем же конструктором (те же валидаторы и инварианты, что при старте; чужое имя — `TypeError`).
  **Отличие от ТЗ §3 п.1**: там говорилось о третьем элементе каждой спецификации `*_SETTING_SPECS`; сделано таблицей
  исключений, потому что ядровые настройки (`lock_quantum`, `debug`, …) в спецификациях не живут — им всё равно
  нужна была бы отдельная таблица, и два механизма хуже одного; умолчание «всё `restart`» выражено буквально.
- `kernel/config.py` — подсистема `KernelConfig` (имя `config`, в `SUBSYSTEMS` сразу после `events`; свойство
  `Kernel.config`): `kernel_config_async(**changes) → ConfigOutcome(applied, pending, refused, persisted)`;
  `kernel_config_pending_atomic() → {имя: значение}`; `config_class_of(name)`; `KernelConfigError`; события
  `config_changing_atomic` (`ConfigChangingPayload.changes` — кортеж пар, вето → `KernelConfigError` с причиной) и
  `config_changed_atomic` (`ConfigChangedPayload`: `changes`, `applied`, `pending`, `persisted`); оповещения INFO
  `config.changed` («применено сразу: …; после перезапуска: …; записано в файл настроек» / «не записано: ядро без файла
  настроек»), WARNING `config.refused`. Порядок: пустая просьба → ошибка; `with_changes` целиком → ошибка целиком до
  записи; `fixed` → `refused` («извне не меняется: задаётся файлом при запуске»); событие «перед»; запись
  `global_settings.toml` по месту `update_values` (`kernel/lib/toml_update.py`, комментарии целы) актами
  `fs.file.exists` / `fs.file.read_async` / `fs.file.write_async` по `launch_configuration.settings_path`, нет пути —
  `persisted=False`; под замком (`config.commit`): `live` → `Kernel.kernel_replace_settings_atomic(новый)` +
  `_apply_config(live)` каждой подсистеме, `restart` → в ожидающие; событие «после», INFO. Вызовы сериализованы
  `AsyncLock('config.calls')` — два одновременных запроса не затирают друг другу файл (чтение-правка-запись).
- `kernel/subsystem.py`: крючок `_apply_config(changes)` (по умолчанию — ничего); `kernel/lock.py` и
  `kernel/acts/manager.py` перечитывают `settings.guards_measure` при смене `debug`.
- `kernel/kernel.py`: `kernel_replace_settings_atomic(settings)` (в `KERNEL_ONLY_DOORS` — модулю не отдаётся).
- `kernel/modules/context.py` и `protocol.py`: двери `kernel_config_async(**changes)` (`@async_door`) и
  `kernel_config_pending_atomic()` (`@atomic_door`); инициатор события — модуль из кадра.
- Линтер `kernel_config_door` (`tools/lint/rules_placement.py`): семейство `kernel_config_*` объявляется только в
  `kernel/config.py`, `kernel/modules/context.py`, `kernel/modules/protocol.py` и только классом `_async`;
  исключение по имени — `kernel_config_pending_atomic`; фикстуры `tests/lint/kernel_config_door/`.
- Каталог событий `docs_ru/dev/events_catalog_scopes.md` — строки 36–37; реестры перегенерированы.
- Навыки: `kernel` §2, §3, §7, §11; `modules` §4 (сигнатуры, `capture`), §7 («Как попросить ядро сменить его
  настройку»); `snapshots` §5.

## Не сделано

- Стенд «процесс с `global_settings.toml` → `kernel_config_async(kernel_language='en')` → перезапуск процесса →
  `Kernel.language == 'en'`» на настоящем процессе: сделан в одном процессе (`shutdown` ядра → новое ядро по файлу,
  `test_the_file_written_by_the_kernel_starts_the_next_kernel_with_the_new_language`); точка входа читает тот же файл
  тем же `tomllib`, отдельный процессный стенд ничего не добавил бы к проверке, кроме времени прогона.
- Тест «выгруженный контекст → ошибка «контекст мёртв»» для новых дверей отдельно не писался: это свойство двери
  (`_enter` → `_check_alive`), покрытое общим тестом дверей контекста; новые двери входят в проверку полноты.

## Вопросы архитектору

1. **Файл настроек ядра пишет ребёнок.** О чём речь: у каждого процесса системы (корневого и комнат в отдельных
   процессах) своё ядро, и каждому точка входа даёт путь к `global_settings.toml` — один и тот же файл для всех.
   Проблема: если модуль в дочернем процессе попросит `kernel_config_async(...)`, ядро ребёнка запишет общий файл;
   два процесса, пишущие одновременно, не согласованы между собой (замок сериализует вызовы только внутри процесса).
   Варианты: (а) оставить как есть — пишет любой процесс (просто, но гонка между процессами возможна); (б) ядро с
   каналом вверх (не корневое) не пишет: `persisted=False`, `restart` — в ожидающие, а изменение едет корню волной
   рассылки, и пишет только корень (согласовано, но нужен новый вид волны и обработчик у корня — это уже 1.15е,
   слой запросов); (в) ядро ребёнка пишет, но под файловым мьютексом слоя `sync/` (без новой волны, межпроцессная
   согласованность на уровне файла). Рекомендация — (в) сейчас как минимальная честная защита, а (б) — когда
   появится слой запросов 1.15е: там адресный запрос корню и есть естественный путь.
2. **Класс `live` для настроек со своим крючком.** Сейчас `live` — только `debug` (сторожа замка и актов перечитывают
   флаг). Кандидаты на `live` в будущем: период фактов снимков, пороги фонового свопа блоков — у них есть владельцы,
   которые могли бы перечитать значение на следующем такте. Предлагаю заводить `live` по одному, вместе с крючком и
   тестом «применилось без перезапуска», когда появится потребитель (GUI оператора); в этом заходе — не трогать.

## Что нашёл в канонах (правки — отдельным списком «было → стало» в чат)

- 060 «Обязательные функции модуля» — сигнатуры четырёх get-функций без второго аргумента `capture`; 090 §3 «Отдача
  P-кадра» — то же в `get_tool_p_state(ctx, activity, …)` и `get_p_state(ctx, лямбда, …)`; арх-доки модулей
  `typhon_heavy`, `python_scripts`, `shell_commands`, `process_manager`, `typhon_light` — «Сигнатура:
  `get_i_state(ctx, лямбда)`» / `get_p_state(ctx, лямбда, prev_i, prev_p_list)`.
- 040 §1.1 таблица подсистем — нет `KernelConfig`; абзац «Порядок загрузки подсистем ядра» — нет места `config`
  (после событий); §1.3 «Предоставляет» п.5 — настройки модуля есть, настроек ядра извне нет.
- 080 §2 п.2 «Задачи без явного ожидания» — done-callback упомянут, кода оповещения `kernel.task_failed` и правила
  «ручка со своим разбором ошибки объявляет это, иначе доклад по умолчанию» нет.
- 070 §2 п.3 — «запись настроек — собственный мини-писатель TOML ядра» без указания, что настройки ядра пишет
  только ядро по просьбе (`kernel_config_async`), модули — нет.

## Новые имена

- `sync/tasks.py`: `TaskHandle.handles_failure`, `TaskHandle.set_failure_handler` — проверено: у ручки был только
  `on_done`, разбор ошибки в нём — дело каждого вызывающего; общего места «ошибка без разбора» не было.
- `kernel/tasks.py`: `report_task_failure` — одна точка текста доклада; аргумент `kernel=` у `spawn_kernel_task` /
  `spawn_detached_kernel_task`.
- `kernel/snapshots/model.py`: `CaptureInfo`; `KernelSnapshotManager._capture_info`.
- `kernel/modules/model.py`: `PROTOCOL_ARITY`.
- `kernel/settings.py`: `CONFIG_LIVE`, `CONFIG_RESTART`, `CONFIG_FIXED`, `CONFIG_CLASSES`, `CONFIG_CLASS_EXCEPTIONS`,
  `KernelSettings.values`, `KernelSettings.with_changes` — проверено: объект неизменяем, пересборки с изменениями не было.
- `kernel/config.py`: `KernelConfig`, `ConfigOutcome`, `ConfigChangingPayload`, `ConfigChangedPayload`,
  `KernelConfigError`, `config_class_of`, `CONFIG_CHANGING`, `CONFIG_CHANGED`; операции `config.sort`,
  `config.commit`, `config.pending`; `AsyncLock('config.calls')`. Запись файла — образец
  `kernel_update_module_settings_async` и та же либа `update_values`, своего писателя нет.
- `kernel/subsystem.py`: `KernelSubsystem._apply_config`; `kernel/kernel.py`: `kernel_replace_settings_atomic`.
- Линтер: правило `kernel_config_door`; коды оповещений `kernel.task_failed`, `config.changed`, `config.refused`;
  события `config_changing_atomic`, `config_changed_atomic`.

## Тесты

- `tests/contract/kernel/kernel_lock_and_context/test_task_door.py::FailureReportTest` — 6 тестов (доклад один раз с
  именем, классом и текстом; `on_done` без разбора не глушит; `handles_failure` — без дубля; отмена — тишина;
  `spawn_detached_kernel_task(kernel=)`; успех — тишина).
- `tests/contract/kernel/snapshots/test_modules.py::CaptureInfoTest` (2), `test_cascade_child.py::
  test_mirror_capture_info_carries_the_cascade_id_and_the_kernel_as_owner`, `modules_manager/test_eight_functions.py`
  (фикстура `old_arity` — три отказа «арность не по протоколу»).
- `tests/contract/kernel/kernel_config/test_config.py` — 10 тестов: классы и умолчания; `restart` записан, не
  применён, в `pending`, комментарий цел, INFO один раз; `live` применён сразу (настройки, `guards_measure`, флаги
  сторожей замка и актов), записан; `fixed` — отказ с причиной, файл не тронут, WARNING; чужое имя / невалидное
  значение / инвариант `world_lock_self_release` — `KernelConfigError` до записи; вето — ошибка с причиной вето,
  файл не тронут; нагрузка `config_changed_atomic`; встроенное ядро без файла — `persisted=False`, `pending` в
  памяти; файл после `shutdown` поднимает ядро с `language == 'en'`; через контекст модуля — инициатор `settings_demo`.
- `tests/lint/kernel_config_door/{bad,good}.py`; `tests/contract/kernel/modules_manager/test_context.py` — полнота
  дверей (новые двери и `kernel_replace_settings_atomic` в `KERNEL_ONLY_DOORS`).
- Полные прогоны — см. чеклист.

## Чеклист

- [x] Тесты до кода по каждой части; падали — проходят.
- [x] Линтер `python3 tools/lint/run.py` — 761 файл, 0 нарушений; `tests/lint/test_rules.py` — зелёный.
- [x] `python tools/update_registries.py` — реестры (глоссарий событий, правила линтера) перегенерированы.
- [x] `python tools/add_license_headers.py --check` — 0 файлов требуют изменения.
- [x] Сторож канона `python3 tools/canon_guard.py guard --base 27bbfac` — `kernel → modules → kernel`, чужих областей
      не тронуто.
- [x] Канон не правлен; правки — списком в чат.
- [x] Полный прогон `python -m tests`: 3.11 — 1875 тестов, два падения стендовых утверждений, устаревших от самого
      захода (первые пять подсистем в `block_manager/test_assembly.py` — теперь шесть с `config`; имена параметров
      протокола в `unit/test_dummy_module_layout.py` — с `capture`), оба поправлены, перепрогнаны — OK (skipped=4);
      3.13 — 1875 тестов, OK (skipped=4); 3.13t — 1875 тестов, OK (skipped=4).
