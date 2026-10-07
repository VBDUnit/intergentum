<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода 1.13 — менеджер модулей, `ModuleContext`, остановка системы

> ТЗ — `docs_ru/dev/TZ/TZ_phase1_13_modules_manager.md` (переписано целиком под 17 решений обсуждения с архитектором);
> записка — `docs_ru/design/design_modules_manager.md`. Маркер `CURRENT.toml`: `area = "kernel"`,
> `tz = "TZ_phase1_13_modules_manager"`.

## Сделано

- **Открытие захода** — ТЗ под решения §1 (события под замком, приоритет «больше — раньше», пакет
  `modules.<имя>`, перечень файлов по правилу включения, табель, валидатор, мини-писатель TOML, явная дверь
  загрузки, выгрузка с дедлайном, небезопасные модули, политика-заглушка, мета модуля, гейт «не ядро», гейт кода
  оповещения, явные делегаты, подстановка идентичности кадром); строка 1.13 генплана; маркер; записка.
- **Либы ядра** (`kernel/lib/`): `validation.py` (`validate`, `ValidationError` с путём до поля — dataclass +
  аннотации: скаляры Value, `list[T]`, `tuple[T, ...]`, `dict[str, T]`, `T | None`, вложенные dataclass, неизвестный
  ключ — ошибка); `module_hash.py` (`select` по правилу включения, `rule_digest`, `compare` → `IntegrityReport`,
  умолчания правила); `toml_update.py` (`update_values` — замена значений по месту, комментарии сохраняются,
  круговая проверка `tomllib`); `names.check_not_kernel_name` (слово `kernel` и шесть опечаточных форм, с
  подчёркиваниями по краям и как префикс) — применён к именам модулей, публичных функций, тулов и сегментам
  утверждений; `toml_writer.format_key`/`format_inline` — публичные двери для обновления по месту.
- **Пакет `kernel/modules/`**: `model.py` (манифест, табель с валидатором, `ModuleInfo`, `PublicFunctionInfo`,
  `LoadReport`, состояния, классы функций, шесть смысловых событий под замком и нагрузки); `errors.py` (11
  различимых ошибок); `discovery.py` (обход актами `fs.dir.list`/`fs.file.exists`/`fs.file.read`, `[module]` и
  `[tool_timeouts]` валидатором, каноническое имя с гейтами, небезопасные папки, коллизии с разрешением по порядку
  «критический > приоритет > перечень > имя папки», гейт `inf`); `integrity.py` (перечень актами, md5 файла актом
  `fs.binary.hash` — потоково внутри акта, сверка пофайловая); `loader.py` (проходы — чистая функция; импорт папки
  пакетом `modules.<имя>` с проверкой «имя занято другой папкой»; восемь функций по имени); `context.py`
  (`ModuleContext`: идентичность кадром на каждом вызове, журнал `ReadWriteList`, 160 явных делегатов, своя форма у
  оповещения с гейтом кода, настроек и публичных функций; `KERNEL_ONLY_DOORS`, `CONTEXT_SHAPED_DOORS`); `protocol.py`
  (`ModuleContextProtocol`, `runtime_checkable`); `manager.py` (`KernelModuleManager`: реестры записей и публичных
  функций, резолвер критичности, `kernel_load_modules_non_atomic` с тремя тактами на модуль и откатом частичного
  `init` по журналу, `unload_all_async` по ТЗ §1 п.9, чтения, мета модуля, настройки, три двери вызова публичных
  функций с кадром `public_function` и гейтом непередаваемости контекста, гейт «атомарная вернула корутину»).
- **Остановка** — `Kernel.kernel_shutdown_async(exit_code)`, `exit_code`, `shutdown_completed`, `is_shutting_down`;
  хук `KernelSubsystem._shutdown_async()`; `KernelMultimodalManager._shutdown_async` гасит пул; синхронный
  `shutdown()` при загруженных модулях — WARNING `modules.shutdown_without_unload`.
- **Швы подсистем**: тулы — `set_module_timeout_overrides` (переименован из приватного: линтер `foreign_private_access`
  чужое приватное не пропускает), `kernel_stop_tool_executions_of_atomic`, `kernel_retire_tools_of_async` (двери
  закрыты, остановка с причиной `unloaded`, снос комнат комнатных тулов, ожидание по Правилу 3),
  `kernel_discard_tool_atomic`, `kernel_delete_all_tools_of_atomic`; эффекторы — `kernel_retire_effectors_of_async`,
  `kernel_discard_effector_atomic`, `kernel_delete_all_effectors_of_atomic`, атомарное удаление при одном лишь
  флаге «удаляется» (без работающих) разрешено владельцу; события — `kernel_delete_event_kinds_of_atomic`; пул —
  `RemoteWorkerPool.is_closed`.
- **Настройки** — `modules_allow_unsafe`, `modules_unload_timeout`, `modules_init_warning`.
- **Линтер** — небезопасные модули: `core.allow_unsafe_modules`, `read_unsafe_setting`, `is_unsafe_module_rel`,
  признак `world` у правила (`RULE_WORLD`, четыре правила внешней среды), флаг `--allow-unsafe-modules` и ключ
  `modules_allow_unsafe` в `global_settings.toml` корня; `kernel/modules/loader.py` — в исключениях правила
  динамического импорта (единственное место ядра с `importlib`, арх 060 «грузит через importlib.util»).
- **Dev-инструмент** `tools/module_hash.py` — перечень для табеля той же либой.
- **Испытуемые** — дамми (`priority = -1000`, комментарий по решению §1 п.2) и 17 наборов фикстур
  `tests/_dummies/modules_manager/`.
- **Навыки** — `kernel` §3 п.7 и §7 (как сделан контекст, завершение), `modules` §2, §5, §7, §8, §12,
  `events-manager`, `event-handlers` (имена событий, дверь снятия типов).

## Не сделано

- Модули-образцы небезопасного модуля — отдельным заходом модулей (решение архитектора).
- `ErrorKind` и `error_processing.toml` — заход 16; здесь заглушка политики по ТЗ §1 п.14.
- Функции состояния модулей зовёт менеджер снимков (1.15); здесь только протокол восьми функций и замер `init`.
- Повторная загрузка одного имени из другой папки в одном процессе — честная ошибка, не поддержка (по решению).

## Вопросы архитектору

1. **Делегаты контекста и декоратор замка.** Делегат `ctx.kernel_x_atomic` носит постфикс `_atomic`, но декоратора
   `@atomic_operation` не несёт: замок берёт операция менеджера, в которую он ведёт (иначе замок брался бы дважды и
   в контексте действия появлялся бы второй кадр «атомарная операция» на каждый вызов). Линтер `postfix_decorator_match`
   проверяет только функции уровня модуля, поэтому молчит; `__init_subclass__` подсистем на контекст не действует.
   Варианты: (а) закрепить в арх 040 §1.2: «делегат контекста — дверь, не операция; декоратор — у операции
   менеджера» (рекомендую: честно отражает устройство); (б) декорировать делегаты — двойной захват и двойной кадр.
2. **Политика выгрузки при зависших телах.** После дедлайна `modules_unload_timeout` тулы и эффекторы снимаются
   принудительно (`kernel_discard_*`), а дорабатывающие тела финишируют «после удаления». Это цена завершения
   системы; в канон 060 «ждёт завершения» стоит дописать дедлайн и принудительное снятие (ТЗ §1 п.9).
3. **Чужой долгий вызов публичной функции выгружаемого модуля** не ждётся и не прерывается (записка §3.2): при
   завершении системы это осознанная цена. Подтвердить или завести счётчик идущих вызовов (камень 3 записки о
   горячей выгрузке) уже сейчас.

## Что нашёл в канонах

- Арх 050 §2 и каталог событий: имена `all_modules_loaded_atomic`, `system_shutting_down_atomic` — совпадают с
  реализацией; навыки `events-manager`/`event-handlers` несли `_non_atomic` — исправлено; арх-доки модулей
  typhon_heavy и python_scripts §16 несут `all_modules_loaded_non_atomic` — чужая область, на заходы модулей.
- Каталог событий строки 21–22: «перед/после загрузки модуля» — теперь `module_loading_atomic` / `module_loaded_atomic`;
  строка 24 — `module_unloading_atomic` / `module_unloaded_atomic` (эмитент — выгрузка при завершении, не
  `kernel_unload_module_async`).
- Арх 060 «Целостность»: «всё содержимое папки кроме `settings.toml`», один md5 → перечень по правилу включения
  (`__pycache__` невозможно не исключить: Python пишет туда при первом импорте); «TODO табель» → формат ТЗ §1 п.5;
  «Форма модуля» — «уникальные внутренние имена» → `modules.<имя>`; «Порядок загрузки» — направление приоритета;
  «Жизненный цикл» — ожидание с дедлайном; TODO о `Protocol` и дескрипторе регистрации тула — закрыты.
- Арх 070 §2 п.6 и навык `kernel` §3 п.7 — загрузка явной дверью после сборки (навык поправлен).
- Арх 070 §7 — «упомянут в табеле = критический» против осей 060 av.
- Концепт 041 «код внешней среды», ТЗ 1.11г §1 п.14 — исключение для небезопасных модулей реализовано.
- Концепт 070 «Пуск» п.1 — «логгер».
- Арх 060 «Имя модуля» не запрещает имя `kernel` — реализован гейт п.13 для модулей, публичных функций, тулов и
  утверждений; строка в канон — за архитектором.
- Концепт 040 «Атомарные операции с meta … модулей» — мета модуля реализована (`kernel_get_module_meta_atomic`),
  в арх 060 строки нет.

## Новые имена (и почему существующее не подошло)

- `kernel/lib/validation.py` — валидатор по dataclass: канон 000 требует, в коде не было; схемы движка правил и
  мультимодальности — про виды узлов и структуры эффекторов, не про конфиги.
- `kernel/lib/module_hash.py`, `tools/module_hash.py` — выбор по правилу и сверка перечней; `fs.binary.hash` даёт хеш
  одного файла, обход и правило — наши.
- `kernel/lib/toml_update.py` — обновление по месту: `toml_writer` пишет структуру целиком и комментарии теряет.
- `names.check_not_kernel_name` — у тулов и утверждений была только проверка префикса `kernel_`.
- Пакет `kernel/modules/` целиком; события `module_loading_atomic`, `module_loaded_atomic`, `module_unloading_atomic`,
  `module_unloaded_atomic`, `all_modules_loaded_atomic`, `system_shutting_down_atomic`; ошибки `Module*Error`,
  `PublicFunction*Error`; константы `FUNCTION_*`, `STATE_*`, `JOURNAL_*`, `KERNEL_ONLY_DOORS`, `CONTEXT_SHAPED_DOORS`.
- Двери подсистем: `kernel_stop_tool_executions_of_atomic`, `kernel_retire_tools_of_async`, `kernel_discard_tool_atomic`,
  `kernel_delete_all_tools_of_atomic`, `kernel_retire_effectors_of_async`, `kernel_discard_effector_atomic`,
  `kernel_delete_all_effectors_of_atomic`, `kernel_delete_event_kinds_of_atomic`,
  `kernel_unregister_all_public_functions_of_atomic`; `Kernel.kernel_shutdown_async`, `KernelSubsystem._shutdown_async`;
  `set_module_timeout_overrides` (переименование шва 1.10).
- Настройки `modules_*`; коды оповещений `modules.*` (folder_skipped, candidate_rejected, name_collision,
  unsafe_refused, disabled, integrity_failed, dependency_cycle, dependency_unmet, init_failed, slow_init,
  unload_failed, unload_timeout, registration_auto_removed, journal_gap, auto_remove_failed, veto_ignored,
  shutdown_without_unload), `tools.tool_auto_removed`, `multimodal.effector_auto_removed`.

## Готовые механизмы

`EntityRegistry`, `declare_event_kind`, `kernel_emit_lazy_atomic` + `warn_if_vetoed`, `set_owner_criticality_resolver`,
`ActionFrame`/`frame_scope`/`identity_of`/`current_identity`, `assert_allowed_here` через `@atomic_operation`,
`check_identifier`, `wildcards`, `tomllib`, `toml_writer`, `Meta`, автоснятие по владельцу пяти менеджеров,
`kernel_delete_tool_async`-механика ожидания (`_changes`, квант), `STOP_UNLOADED` и `texts.UNLOADED`,
`AsyncAutoResetEvent`/`AsyncManualResetEvent`/`Atomic`/`ReadWriteList`, акты `fs.*` синхронные и их `_async`-близнецы,
`system_acts.monotonic`, `traceback` (как у воркеров). Реестр — `MECHANISMS.md` регенерирован.

## Тесты

- `tests/contract/kernel/modules_manager/` — 80 тестов: обнаружение (16), целостность (9), проходы (5), восемь функций
  и контекст (7), контекст и мета (10), настройки (7), публичные функции (11), события/выгрузка/остановка (9),
  либы (9); стенд `tests/stand/modules_manager/` (2); `tests/lint/test_unsafe_modules.py` (4).
- Падали до правки и чинились в коде: порядок проходов (первая версия цикла проходов не доходила до второго
  прохода; цепная реакция через застрявших — волнами), пропущенный `is_closed` у пула. Чинились в тестах (ошибка
  теста, не кода): порядок перечня — по casefold (канон 060); второе ядро в одном тесте; фикстура записи настроек —
  свой модуль и копия на класс (одно имя пакета на процесс); `CONTEXT_SHAPED_DOORS` в тесте полноты.
- Тест `test_timeouts` менеджера тулов — на новое имя шва.

## Прогон

- Первый полный прогон быстрых слоёв: 3.11 — 1511 тестов, 875 с; 3.13 — 1511 тестов, 898 с; по два красных на
  каждой сборке, оба — устаревшие ожидания прежних заходов, не код: `test_kernel_prefix_has_one_owner` ждал у гейта
  тулов константу префикса (теперь гейт зовёт общий `check_not_kernel_name`); `test_manager_starts_right_before_multimodal…`
  ждал, что мультимодальность стартует последней (теперь последний — менеджер модулей). Оба поправлены на новое
  устройство; линтер 594/0, реестры чисты, SPDX 0, канон против печати — 151 файл совпадает, сторож области чист.
- Повторный полный прогон после правки двух ожиданий: 3.11 — 1511 зелёных (833 с), 3.13 — 1511 зелёных (847 с);
  строки `[ERROR]`/`[WARNING]` в логах — штатные оповещения ядра, вызываемые тестами, не падения.

## Чеклист

1. ✓ Маркер `CURRENT.toml`.
2. ✓ Contract-тесты до кода (коммит `87bcb6e`), зелёные; падавшие чинились в коде (кроме ошибок самих тестов — выше).
3. ✓ Чеклисты `kernel` §16, `general-coding` §10: подсистема — `KernelSubsystem`, связи в `_start`, реестры —
   `EntityRegistry`, идентичность — `current_identity`/кадры, задачи — без своих очередей, оповещения вместо print,
   перехват на границах чужого кода с кадром.
4. ✓ Ни одного стороннего импорта; `importlib` — только в `loader.py` (исключение линтера с цитатой); `os.path` —
   чистые функции путей; линтер 594/0; SPDX — 0 файлов требуют изменения; кодового имени проекта в коде нет.
5. ✓ Расхождения — в «Вопросы архитектору» и «Что нашёл в канонах».
6. ✓ Отчёт; правки канона — списком в чат при сдаче.
