<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ-пакет: фаза 1, заход 13 — менеджер модулей (060), `ModuleContext` и остановка системы (070 §6)

> Тринадцатый заход. Последняя подсистема ядра: обнаружение и загрузка модулей — с неё начинается жизнь системы;
> `ModuleContext` — единственная дверь модуля; `kernel_shutdown_async` — штатное завершение. Испытуемый —
> дамми-модуль `tests/_dummies/dummy_module/` и набор модулей-фикстур `tests/_dummies/modules_manager/`. Первым
> действием захода — выставить `docs_ru/dev/TZ/CURRENT.toml`: `area = "kernel"`, `tz = "TZ_phase1_13_modules_manager"`.

> **Первоисточник.** Устройство согласовано с архитектором в обсуждении до ТЗ (§1). Канон 060/070/050 и навыки местами
> расходятся с решениями §1 (перечень — §6). **До правки канона архитектором это ТЗ — первоисточник по всему, что
> перечислено в §1**; по остальному — канон. Расхождение ТЗ с каноном вне §1 — вопрос архитектору, не решение
> исполнителя. Список правок канона исполнитель отдаёт архитектору в чат при сдаче, не файлом. Навыки `kernel` §7,
> `modules`, `events-manager`, `event-handlers` исполнитель правит сам в этом заходе (вердикт архитектора).

> **Не повторяй себя — плашка для исполнителя (утверждено архитектором по итогам обсуждения захода 1.10).** Прежде чем
> заводить новый класс, метод, функцию ядра или иную сущность, проверь по коду репозитория, нет ли уже готового:
> методов живых объектов, функций менеджеров, либ ядра, примитивов слоя `sync/`. Новая сущность допустима только тогда,
> когда существующая не покрывает задачу, и это должно быть сказано в записке захода явно. Для этого захода уже есть:
> резолвер критичности владельца — `events.set_owner_criticality_resolver`; автоснятие по владельцу —
> `kernel_unsubscribe_all_of_atomic`, `kernel_delete_all_acts_of_atomic`, `kernel_unshadow_all_of_atomic`,
> `kernel_drop_quarantine_atomic`, `kernel_delete_all_assertions_of_atomic`; удаление с ожиданием работающих —
> `kernel_delete_tool_async`, `kernel_delete_effector_async`; причина остановки `STOP_UNLOADED` и текст
> `texts.UNLOADED` в менеджере тулов; переопределения таймаутов — шов `_set_module_timeout_overrides` (переименовать,
> §2.7); гашение пула — `multimodal.shutdown_pool_async`; кадры `FRAME_MODULE_FUNCTION`, `FRAME_PUBLIC_FUNCTION`,
> `identity_of`, `frame_scope` — `kernel/action_context.py`; реестр — `EntityRegistry`, события реестра —
> `emit_registry_before/after`, смысловые типы — `declare_event_kind`; форма имени — `kernel/lib/names.check_identifier`;
> шаблоны `*`/`?` — `kernel/lib/wildcards`; запись TOML целиком — `kernel/lib/toml_writer`; мета — `kernel/entities/meta.Meta`;
> файловые акты — `fs.file.read`, `fs.dir.list`, `fs.file.info`, `fs.binary.stream_read.*` (синхронные);
> дверь задач — `kernel/tasks.py`; `AsyncManualResetEvent`, `Atomic`, `ReadWriteDict` — слой `sync/`.

## 0. Что прочитать — строго в этом порядке, каждый документ целиком

**Уровень 1 — система и правила кода (обязательно в каждом заходе):**
1. `CLAUDE.md` с плашкой дисциплины (особо п.1, п.3, п.6, п.11, п.13, п.16, п.18).
2. `docs_ru/canon/concept/kernel/concept_000_overview.md`.
3. `.claude/skills/general-coding/SKILL.md` — §2, §4, §6, §7, §8, §10, §11, §13.
4. `.claude/skills/kernel/SKILL.md` — §3, §4, §5, §7, §8, §9, §10, §11, §13, §14, §17.

**Уровень 2 — канон компонента:**
5. `docs_ru/canon/concept/kernel/concept_060_modules.md` целиком.
6. `docs_ru/canon/architecture/kernel/architecture_060_modules.md` целиком.
7. `docs_ru/canon/architecture/kernel/architecture_040_kernel.md` §1.1–§1.3, §2–§2.1.
8. `docs_ru/canon/concept/kernel/concept_040_kernel.md` — «Модули и регистрация сущностей», «Менеджеры»,
   «Атомарные операции с meta сущностей».
9. `docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md` целиком (старт, остановка, файлы настроек);
   `docs_ru/canon/concept/kernel/concept_070_lifecycle.md` целиком.
10. `docs_ru/canon/architecture/kernel/architecture_080_errors.md` §2–§4 (слои перехвата, классы, политика — здесь
    заглушка, §1 п.14).
11. `docs_ru/canon/architecture/kernel/architecture_050_events.md` — правило имён смысловых событий;
    `docs_ru/dev/events_catalog_scopes.md` строки 21–25.
12. `docs_ru/canon/architecture/kernel/architecture_011_meta.md` §2 (области, префиксы клеит ядро).
13. `docs_ru/canon/architecture/kernel/architecture_090_snapshots.md` §3 (восемь функций — как их зовёт снимок; здесь
    только интерфейс).
14. `docs_ru/design/design_hot_module_unload.md` (горячая выгрузка заморожена; камни — чтобы не наступить).
15. `.claude/skills/modules/SKILL.md` целиком; `.claude/skills/content-modules/SKILL.md` §7; `.claude/skills/kernel-lock/SKILL.md` §4–§5;
    `.claude/skills/events-manager/SKILL.md`; `.claude/skills/tools/SKILL.md` §16 (сигнатуры регистрации).
16. `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_10_appendix_verdicts.md` §4а (выгрузка и комнатные тулы), §12 (`[tool_timeouts]`).
17. `tests/_dummies/dummy_module/` — испытуемый (протокол не менять; значение `priority` и комментарий — поправить по §1 п.2).

**Уровень 3 — код по швам (грепом, целиком каждую функцию):** `kernel/kernel.py`, `kernel/subsystem.py`,
`kernel/action_context.py`, `kernel/atomic.py`, `kernel/tasks.py`, `kernel/registry.py`, `kernel/events/manager.py`
(`set_owner_criticality_resolver`, `kernel_register_event_kind_atomic`, `kernel_unsubscribe_all_of_atomic`),
`kernel/tools/manager.py` (`_set_module_timeout_overrides`, `kernel_delete_tool_async`, `_run_async`, `_stop_note`,
`STOP_UNLOADED`), `kernel/acts/manager.py` (`kernel_delete_all_acts_of_atomic`, `kernel_unshadow_all_of_atomic`,
`kernel_drop_quarantine_atomic`), `kernel/rules/engine.py` (`kernel_delete_all_assertions_of_atomic`),
`kernel/multimodal/manager.py` (`kernel_delete_effector_async`, `shutdown_pool_async`), `kernel/entities/meta.py`,
`kernel/lib/names.py`, `kernel/lib/toml_writer.py`, `kernel/settings.py`, `kernel/acts/builtin/fs/__init__.py`
(синхронные `fs.*`), `tests/contract/kernel/data_units/_support.py` (`as_module`), `tools/lint/core.py`
(`area_of`, внешняя среда), `tools/lint/rules_imports.py`, `tools/lint/rules_external.py`, `tools/canon_guard.py`
(область `kernel` вправе менять `tests/_dummies/`).

**Уровень 4 — оснастка:** `tests/base.py`, `tests/__main__.py`, README слоёв `tests/`; `tools/lint/run.py`,
`docs_ru/dev/registries/LINT_RULES.md`, `docs_ru/dev/registries/GLOSSARY.md`, `docs_ru/dev/registries/MECHANISMS.md`;
`docs_ru/design/design_kernel_implementation_methodology.md` §1–§2.

**Что НЕ читать:** арх-доки и концепты модулей (bootstrap, роли, файлы) — потребители, не задание.

## 1. Решения архитектора (обсуждение до ТЗ)

1. **События жизненного цикла — смысловые, под замком** (эмитятся атомарными тактами менеджера, как
   `tool_activity_finished_atomic`): `module_loading_atomic` (перед `init`), `module_loaded_atomic` (после `init`),
   `module_unloading_atomic` (перед выгрузкой — двери модуля уже закрыты), `module_unloaded_atomic` (после снятия
   остатков), `all_modules_loaded_atomic` (один раз после последнего `init` прохода), `system_shutting_down_atomic`
   (первым тактом `kernel_shutdown_async`; без вето). Производных пар «перед/после `kernel_load_module_*`» нет:
   публичной операции загрузки одного модуля в этом заходе не существует (горячая загрузка заморожена). Нагрузка —
   `ModuleEventPayload(module, state, reason)`; у `all_modules_loaded_atomic` / `system_shutting_down_atomic` —
   `ModulesPayload(modules=кортеж имён, exit_code=…)`.
2. **Приоритет: больше — раньше.** `[module].priority` — число (целое, дробное, `inf`); по умолчанию `0`; при равном —
   по каноническому имени. Модулей с `inf` — не более одного (гейт до первого прохода, вместе с коллизиями). У
   дамми-модуля значение `priority = 1000` с комментарием «грузится последним» противоречит правилу: поставить `-1000`
   и поправить комментарий (`tests/_dummies/` — в области захода ядра по `canon_guard`).
3. **Внутреннее имя пакета модуля — `modules.<каноническое_имя>`**, всегда, откуда бы папка ни взялась (папка
   `modules/` репозитория или сторонний путь из конфигурации запуска). Папка модуля грузится как пакет: описатель с
   `submodule_search_locations=[папка]` (без требования `__init__.py`), затем `modules.<имя>.main`. Так абсолютные
   импорты модуля к себе (`from modules.files.state import …`) и относительные (`from .state import …`) дают один
   объект — одно состояние. Если `sys.modules` уже держит `modules.<имя>` из другой папки — диагностируемая ошибка
   загрузки (не подмена). Повторная загрузка той же папки (тесты: много ядер в одном процессе) — повторный `init` уже
   импортированного; `importlib.reload` не существует. Никаких имён с кодовым именем проекта в коде.
4. **Целостность — перечень файлов, не хеш папки.** Табель хранит для модуля список `(относительный путь, md5)`
   по **правилу включения**, а не «всё кроме». По умолчанию включены: `*.py`, `*.pyi`, `*.toml` (кроме
   `settings.toml`), `*.yaml`, `*.yml`, `*.txt`, `*.md`, `*.json`, `*.so`, `*.pyd`, `*.dll`, `*.dylib`, и всё это
   рекурсивно, включая служебные субкаталоги для других модулей (`.roles/`, `.skills/`, …). Исключены всегда:
   каталоги `__pycache__`, `tests`; файлы `*.pyc`, `*.tmp`, `*.log`, `.DS_Store`, `Thumbs.db`. Модуль расширяет или
   сужает правило у себя: `[module].hash_include = [шаблоны]`, `[module].hash_exclude = [шаблоны]` (сопоставитель
   `kernel/lib/wildcards`, относительный путь с `/`); оба списка входят в хеш (подменил правило — изменил хеш).
   Сверка при старте — пофайловая: отчёт называет изменённые, пропавшие и лишние (попавшие под правило включения,
   но отсутствующие в перечне) файлы. md5 — детектор случайных повреждений (модель угроз 060), не менять. Перечень
   считается dev-инструментом `tools/module_hash.py` и ядром при старте одной и той же чистой либой
   `kernel/lib/module_hash.py` (вход — пути и байты, внешнего мира не знает; ядро кормит её актами, инструмент — `open`).
5. **Табель `modules_table.toml`** — таблица на модуль по каноническому имени, два независимых поля:
   ```toml
   [bootstrap]
   critical = true
   [bootstrap.files]                      # перечень (путь → md5); отсутствует — хеш не проверяется
   "main.py" = "…"
   "lib/channel.py" = "…"
   ```
   Любая комбинация законна: критический без хеша, некритический с хешем. Модуль вне табеля — некритический, без
   хеша. Табель читает до-ядерный `main` (`tomllib`, до ядра — 070 §2) и передаёт в дверь загрузки (п.8) уже
   проверенным валидатором ядра (п.6); сам менеджер файл табеля не открывает.
6. **Валидатор ядра — `kernel/lib/validation.py`** (канон 000 «Дисциплина типизации»; в коде до сих пор не было):
   `validate(value, dataclass_type, *, where) → экземпляр` рекурсивно по аннотациям: скаляры Value-набора (`int`,
   `float` включая `inf`, `bool` — не число, `str`, `None`), `list[T]`, `tuple[T, ...]`, `dict[str, T]`, `T | None`,
   вложенные dataclass; неизвестный ключ — ошибка (опечатка не пропадает молча); ошибка — `ValidationError` с путём до
   поля (`[module].requires_modules[2]`). Потребители в заходе: `[module]`, табель, `[tool_timeouts]`, схемы настроек
   модулей. Чистая либа без постфикса.
7. **Мини-писатель TOML «по месту» — `kernel/lib/toml_update.py`**: `update_values(text, changes) → text`, где
   `changes` — `{(секция, ключ): значение}`; меняет значение существующей строки `key = …`, сохраняя комментарии и
   всё остальное; недостающий ключ добавляет в конец секции, недостающую секцию — в конец файла; значения — скаляры и
   списки скаляров (таблицы не переписываются — `TomlUpdateError`); результат обязан читаться `tomllib` в ту же
   структуру с применёнными изменениями (круговая проверка внутри). Запись на диск — не здесь (дверь ctx, §2.6).
8. **Загрузка — явной дверью, не в `_start()`.** `_start()` менеджера только ставит резолвер критичности и сеет
   события. Загрузку зовёт до-ядерный `main` шагом 6 по 070 §2 (до запуска цикла; асинхронные обработчики «все
   модули загружены» копятся в отложенных до сигнала «цикл запущен» — уже работает): `kernel_load_modules_non_atomic(directory, table) → LoadReport`.
   Через `ModuleContext` дверь не отдаётся (как `kernel_attach_event_loop_non_atomic`). «Ядро в одиночестве» модулей
   не грузит по построению. Повторный вызов двери — ошибка (`ModulesAlreadyLoadedError`).
9. **Выгрузка модуля при завершении** (единственный путь выгрузки; горячая заморожена): состояние `unloading`
   (с этого момента `kernel_module_exists_atomic` → `False`, публичные функции — отказ `ModuleUnloadingError`,
   событие `module_unloading_atomic`) → тулы модуля: запрет новых вызовов, штатная отмена живых исполнений с причиной
   `STOP_UNLOADED` (замечание в ленту — банк `texts.UNLOADED`), комнаты его комнатных тулов — снос
   `kernel_delete_room_long_atomic`, ожидание нуля живых по Правилу 3 (квант `tools_wait_quantum`) с общим дедлайном
   настройкой `modules_unload_timeout` (30 с); дедлайн вышел — WARNING `modules.unload_timeout` и дальше →
   эффекторы: `kernel_delete_effector_async` по каждому из журнала → `unload(ctx)` под кадром и перехватом (п.14) →
   остатки журнала ctx в обратном порядке с WARNING `modules.registration_auto_removed` по каждому → страховочная
   зачистка по владельцу во всех менеджерах (подписки, акты, затенения, утверждения, типы событий, тулы, эффекторы,
   публичные функции; что нашлось — отдельный WARNING `modules.journal_gap`: дырка журнала) → карантин актов
   (`kernel_drop_quarantine_atomic`) → контекст погашен → `unloaded`, событие `module_unloaded_atomic`.
10. **Небезопасные модули.** Зачем: доктрина «взаимодействие с внешней средой — всегда через акты внешнего
    взаимодействия» даёт безопасность (надзор, вето, трасса, карантин), и если пользователю эта безопасность
    *не нужна*, он должен иметь возможность спокойно написать модуль, работающий с внешней средой напрямую, — и
    система не должна ему мешать. Папка `unsafe_*` / `*_unsafe` (без учёта регистра) — небезопасный модуль. Настройка ядра
    `modules_allow_unsafe` (по умолчанию `False`): выключена — такой модуль не грузится (ERROR `modules.unsafe_refused`;
    критический — старт невозможен); включена — грузится, `ModuleInfo.unsafe = True`. Линтер: правила внешней среды
    (`rules_imports` «внешний мир только актами», `rules_external`) пропускают такие папки только при флаге
    `python tools/lint/run.py --allow-unsafe-modules` либо при `modules_allow_unsafe = true` в `global_settings.toml`
    в корне репозитория (файла нет — флаг выключен); иначе проверяют всё. Модули-образцы — отдельным заходом модулей.
11. **Табель и `[module]` — критичность и отключение.** Критический отключённый (`disabled = true`) — считается
    отсутствующим → старт невозможен (концепт 060). Критический с несовпавшим перечнем — старт невозможен; некритический
    — не грузится, ERROR `modules.integrity_failed` с перечнем расхождений.
12. **Мета модуля есть** (концепт 040 «мета … модулей»): у записи модуля живой `Meta` (один класс на систему,
    области и владельца клеит ядро), дверь `kernel_get_module_meta_atomic(name) → Meta`; в `ModuleInfo` (frozen) мета не
    входит. В снимок — заходом 1.15 вместе с остальными метами.
13. **Гейт имени «не ядро».** Одна функция `kernel/lib/names.check_not_kernel_name(name, error_class, what)`:
    имя приводится к нижнему регистру, срезаются все `_` в начале и в конце; остаток равен `kernel` или начинается с
    `kernel_` — отказ; то же для опечаточных форм `kenrel`, `kernle`, `kerenl`, `krenel`, `kernal`, `kermel`. Применяется
    к каноническому имени модуля, именам публичных функций, именам тулов и утверждений (гейты тулов и утверждений
    переводятся на неё: сейчас они проверяют только префикс `kernel_`).
14. **Политика ошибок — заглушка до захода 16** (`ErrorKind` и `error_processing.toml` там): `init` критического →
    `ModuleLoadError` из двери загрузки (система не стартует); `init` некритического → ERROR `modules.init_failed` с
    трассой, модуль `failed`, его частичные регистрации сняты по журналу, зависящие от него не грузятся с корневой
    причиной; `unload` любого → ERROR `modules.unload_failed`, завершение продолжается. Функции состояния — интерфейс
    и замер времени в 1.15. Каждая точка перехвата — кадр `module_function` (модуль, имя функции) и `try/except Exception`
    ровно вокруг чужого кода.
15. **Код оповещения модуля** — гейт в `ctx.kernel_notify_atomic`: первый сегмент кода (до точки) равен каноническому
    имени модуля, иначе `ValueError`. Источник оповещения — идентичность модуля (подставляет ядро).
16. **`ModuleContext` — явные делегаты, не магия.** Все `kernel_*`-двери всех подсистем — методы контекста, написанные
    руками (одна строка через `_invoke`), сгруппированные по подсистемам; интерфейс — `ModuleContextProtocol`
    (`typing.Protocol`). Contract-тест полноты: каждая `kernel_*`-функция каждой подсистемы и `Kernel` либо есть на
    контексте с той же сигнатурой, либо названа в явном кортеже `KERNEL_ONLY_DOORS` в `kernel/modules/context.py` (швы
    автоснятия, `kernel_attach_event_loop_non_atomic`, `kernel_load_modules_non_atomic`, `kernel_configure_room_root_atomic`,
    `kernel_finish_activity_atomic`, `kernel_place_message_atomic`, `kernel_delete_room_contents_long_atomic`,
    `kernel_advance_world_epoch_atomic` и т. п.) — иначе поверхность разъедется с подсистемами молча.
    *Вердикт ко второму кругу:* у делегатов **своё семейство дверей** (`kernel/modules/doors.py`: `@atomic_door`,
    `@long_atomic_door`, `@non_atomic_door`, `@async_door`), не декоратор замка: дверь сверяет постфикс и `async def`
    при объявлении, при вызове проверяет «жив», открывает кадр и держит класс двери; цель `_invoke` обязана быть того
    же класса (`ContextDoorError`), класс целиком — `check_context_doors`; статически — линтер `context_door_match`.
17. **Счётчик живых вызовов публичных функций** *(вердикт ко второму кругу)*: `ModuleInfo.active_public_calls`;
    инкремент перед вызовом с перепроверкой состояния (гонка с пометкой `unloading` закрыта по построению); выгрузка
    после пометки ждёт нуля в пределах `modules_unload_timeout` (`modules_unload_wait_public_calls`, по умолчанию
    включено), на дедлайне — WARNING `modules.unload_busy` и продолжение; прерывание вызова — возможная настройка позже.
17. **Подстановка идентичности** — кадр `ActionFrame(kind=FRAME_MODULE_FUNCTION, module=имя)` на каждом вызове через
    контекст (так тул модуля B, позванный из обработчика A, действует как B). Перед кадром — проверка «жив»:
    погашенный контекст бросает `ModuleContextDeadError` с именем модуля-зомби на любой метод, включая
    `kernel_notify_atomic`.

## 2. Архитектура

### 2.1 Раскладка `kernel/modules/`
- `model.py` — `ModuleManifest` (секция `[module]`: `name: str | None`, `priority: float = 0`,
  `requires_modules: list[str]`, `disabled: bool`, `hash_include: list[str]`, `hash_exclude: list[str]`),
  `ModulesTable` / `ModuleTableEntry` (`critical: bool`, `files: dict[str, str] | None`), `ModuleInfo` (frozen:
  `name`, `path`, `critical`, `hashed`, `unsafe`, `priority`, `requires_modules`, `disabled`, `state`, `failure`),
  `PublicFunctionInfo` (`module`, `name`, `description`, `function_class`, `signature` — текст из `inspect.signature`),
  `LoadReport` (загружены, не загружены с причинами, порядок), классы функций `FUNCTION_ATOMIC = 'atomic'`,
  `FUNCTION_NON_ATOMIC = 'non_atomic'`, `FUNCTION_ASYNC = 'async'`, состояния `STATE_DISCOVERED / DISABLED / FAILED /
  LOADED / UNLOADING / UNLOADED`, нагрузки событий, имена событий (`declare_event_kind`, скоуп под замком).
- `errors.py` — `ModuleError` (корень), `ModuleLoadError` (критический сбой: старт невозможен; несёт перечень всех
  найденных проблем, не первую), `ModulesAlreadyLoadedError`, `ModuleNotLoadedError`, `ModuleUnloadingError`,
  `PublicFunctionNotFoundError`, `PublicFunctionClassError`, `PublicFunctionRegistrationError`,
  `ModuleContextDeadError`, `ModuleContextTransferError`, `ModuleSettingsError`.
- `discovery.py` — обход папки модулей актом `fs.dir.list`: каждая папка верхнего уровня с `main.py` — кандидат
  (без `main.py` — INFO `modules.folder_skipped`); чтение `settings.toml` актом `fs.file.read` (нет файла — пустая
  секция `[module]`; есть — `tomllib`, валидатор п.6; невалидно — ошибка загрузки кандидата); каноническое имя: из
  `[module].name` либо имя папки, через `check_identifier` + первый символ буква + гейт п.13; коллизии имён и их
  разрешение (критический > некритический → приоритет → перечень хешей есть → алфавит; тяжесть — критическая ⟺ среди
  конфликтующих ≥2 критических); гейт единственности `inf`; небезопасные (п.10).
- `integrity.py` — перечень файлов по правилу включения (обход актами `fs.dir.list`, потоковое чтение
  `fs.binary.stream_read.*` кусками `modules_hash_chunk_bytes`), сверка с табелем, отчёт расхождений
  (`IntegrityReport`: changed, missing, extra); алгоритм — `kernel/lib/module_hash.py`.
- `loader.py` — проходы: на проходе грузятся все, у кого зависимости уже `loaded`, в порядке (приоритет по убыванию,
  имя); повтор, пока есть что грузить; ни один не загрузился при остатке → цикл: ошибка по критичности замешанных
  (критический в остатке → `ModuleLoadError`; иначе ERROR `modules.dependency_cycle` и все в остатке — `failed`);
  зависимость `failed`/`disabled`/отсутствует → зависящий `failed` с корневой причиной (ERROR `modules.dependency_unmet`).
  Загрузка одного: такт «объявить» (атомарно: запись, `module_loading_atomic`) → вне замка: импорт пакета (п.3),
  восемь функций по имени (нет любой или не функция/корутина — ошибка до `init`; все восемь — синхронные `def`),
  `ModuleContext`, `[tool_timeouts]` → менеджеру тулов, `init(ctx)` под кадром с перехватом (п.14) → такт «зачесть»
  (атомарно: `loaded`, `module_loaded_atomic`). После последнего прохода — `all_modules_loaded_atomic` один раз, даже
  если модулей ноль.
- `context.py` — `ModuleContext`: `module_name` (свойство), `_kernel` (непубличная), `_alive`, журнал регистраций
  (`ReadWriteList` записей `(вид, ключ)`; виды: `event_kind`, `act`, `shadow`, `assertion`, `effector`,
  `public_function`, `tool`, `subscription`), `_invoke(fn, *args, **kwargs)` (жив? → кадр → вызов), все делегаты
  (§1 п.16), `kernel_notify_atomic` с гейтом п.15, `kernel_get_module_settings_atomic(schema=None)` → словарь-копия
  без секций `[module]` и `[tool_timeouts]` либо экземпляр `schema` через валидатор, `kernel_update_module_settings_async(changes)`
  → мини-писатель п.7 + `fs.file.read`/`fs.file.write` актами от имени модуля (`[module]`/`[tool_timeouts]` менять
  нельзя — `ModuleSettingsError`), `kernel_register_public_function_atomic(name, function, description, function_class)`,
  `kernel_unregister_public_function_atomic(name)`, `KERNEL_ONLY_DOORS`. `protocol.py` — `ModuleContextProtocol`.
- `manager.py` — `KernelModuleManager(KernelSubsystem)`: `_registry` (`EntityRegistry` имя → `ModuleRecord`:
  манифест, папка, табельная запись, состояние, причина, контекст, объект пакета, восемь функций, мета, порядок
  загрузки), реестр публичных функций (`EntityRegistry` `(модуль, имя)` → запись), `_start()` (резолвер критичности:
  владелец критичен ⟺ запись в табеле с `critical = true`; события), `kernel_load_modules_non_atomic`,
  `unload_all_async` (для `Kernel.kernel_shutdown_async`; обратный порядок загрузки), чтения
  `kernel_get_module_names_atomic` (только `loaded`), `kernel_module_exists_atomic` (`loaded`, не `unloading`),
  `kernel_get_module_info_atomic`, `kernel_get_modules_atomic(state=None)` (все обнаруженные), `kernel_get_module_meta_atomic`,
  `kernel_get_module_public_functions_atomic`, три `kernel_call_module_function_*`, `debug_snapshot`.

### 2.2 Публичные функции
Регистрация (только через ctx, владелец из контекста): имя — `check_identifier` + гейт п.13 без префикса `kernel_`;
класс — один из трёх; форма ↔ класс (`async def` только у `FUNCTION_ASYNC`, иначе отказ); описание — непустая строка;
коллизия в модуле — отказ; регистрация не из состояния `loaded`/загрузки — отказ. Вызов
`kernel_call_module_function_atomic(module, function, *args, **kwargs)` (атомарная операция; класс функции обязан быть
`FUNCTION_ATOMIC`), `..._non_atomic` (класс `FUNCTION_NON_ATOMIC`), `..._async` (класс `FUNCTION_ASYNC`): модуль не
`loaded` → `ModuleNotLoadedError`; `unloading` → `ModuleUnloadingError`; функции нет → `PublicFunctionNotFoundError`;
класс не совпал → `PublicFunctionClassError`; среди аргументов (включая вложенные в list/tuple/dict/set) экземпляр
`ModuleContext` → `ModuleContextTransferError`; вызов — под кадром `ActionFrame(kind=FRAME_PUBLIC_FUNCTION,
module=адресат, entity=имя)`; исключения тела пролетают как есть (080 слой 4). Процедура вызова (exists → functions →
call) — обязанность вызывающего модуля, хелпера в ядре нет.

### 2.3 Остановка — `Kernel.kernel_shutdown_async(exit_code=0) → int`
Первый вызывающий побеждает (`Atomic` CompareExchange), остальные ждут того же завершения (`AsyncManualResetEvent`
`Kernel.shutdown_completed`) и получают тот же код. Порядок: `system_shutting_down_atomic` (атомарный такт, без вето)
→ `modules.unload_all_async()` (п.9, обратный порядок) → `_shutdown_async()` подсистем в обратном порядке старта
(новый хук `KernelSubsystem._shutdown_async`, по умолчанию пусто; `KernelMultimodalManager` гасит в нём пул через
`shutdown_pool_async`) → существующий синхронный `Kernel.shutdown()` → `Kernel.exit_code` выставлен, событие
завершения взведено. `main` ждёт `shutdown_completed` и выходит из цикла с кодом. Вызов на уже мёртвом ядре —
`KernelNotAliveError`. Синхронный `Kernel.shutdown()` остаётся для тестов и аварий (модули при нём не выгружаются —
WARNING `modules.shutdown_without_unload`, если есть загруженные).

### 2.4 Настройки ядра (`kernel/settings.py`, `MODULES_SETTING_SPECS`)
`modules_allow_unsafe` (`False`), `modules_unload_timeout` (30 с), `modules_hash_chunk_bytes` (4 МиБ),
`modules_init_warning` (0 — выключено; `init` дольше порога → WARNING `modules.slow_init` — диагностика «тяжёлое в init»).
`modules_unload_wait_public_calls` (`True` — выгрузка ждёт живых вызовов публичных функций модуля в пределах того же дедлайна).

### 2.5 Интеграция с подсистемами (правки вне пакета)
- `Kernel.SUBSYSTEMS` + `('modules', KernelModuleManager)` последним; свойство `Kernel.modules`;
  `kernel_shutdown_async`, `exit_code`, `shutdown_completed`.
- `KernelSubsystem._shutdown_async()`; `KernelMultimodalManager._shutdown_async`.
- Менеджер тулов: `_set_module_timeout_overrides` → публичный служебный `set_module_timeout_overrides(module, overrides)`
  (как `set_owner_criticality_resolver`); новая дверь `kernel_stop_tool_executions_of_atomic(module, reason) → кортеж
  id` (отмена живых исполнений владельца с причиной); пометка «удаляется» всех тулов владельца —
  `kernel_delete_tool_async` по журналу.
- Менеджер событий: `kernel_delete_event_kinds_of_atomic(module) → число` (типы живут, пока жив владелец; подписки на
  них снимаются с предупреждением); `kernel_register_event_kind_atomic` — владельцу-модулю запрещён скоуп, не
  согласованный с постфиксом (уже есть).
- `kernel/lib/names.py`: `check_not_kernel_name`; гейты тулов (`kernel/tools/gates.check_name`) и утверждений — на неё.
- Линтер: флаг `--allow-unsafe-modules` и чтение `global_settings.toml`; область `modules` — папки `unsafe_*`/`*_unsafe`
  при разрешении получают область `AREA_UNSAFE_MODULES`, где правила внешнего мира молчат, остальные действуют;
  пара `tests/lint/unsafe_module_exemption/{bad,good}.py` + тест флага.
- `tools/module_hash.py`: `python tools/module_hash.py <папка модуля> [--toml]` — печать перечня по правилу включения в
  формате табеля; читает `[module].hash_include/exclude`.

### 2.6 Фикстуры тестов — `tests/_dummies/modules_manager/<набор>/`
Каждый набор — папка модулей для одного сценария (папка набора без `main.py` — не модуль, видна дамми-тестам как
пропущенная): `no_main` (папка без `main.py`), `bad_manifest` (невалидная `[module]`), `bad_name` (имя не по канону;
имя `kernel`), `collision` (два модуля с одним каноническим именем, разная критичность), `two_inf` (два `inf`),
`deps_order` (a ← b ← c, приоритеты против зависимостей), `deps_cycle`, `deps_missing`, `missing_function` (семь
функций), `init_raises`, `leaky` (регистрирует тул, акт, утверждение, эффектор, подписку, тип события, публичную
функцию — и ничего не снимает), `public_api` (три класса функций, попытка передать ctx), `settings` (схема, чтение,
запись), `tool_timeouts`, `unsafe_demo` (`unsafe_echo`), `disabled`, `critical` (для табеля с перечнем — перечень
считается инструментом в тесте через ту же либу). Имена модулей-фикстур уникальны по всему набору (одно внутреннее
имя `modules.<имя>` на процесс). Регистрации в фикстурах — именованными функциями по раскладке навыка `modules`.

## 3. Что сделать — состав (порядок)
1. Маркер `CURRENT.toml`; записка `docs_ru/design/design_modules_manager.md` (устройство, перебор состояний
   выгрузки и завершения — параллельные вызовы, отмена посреди ожидания, смерть ядра).
2. Contract-тесты §4 (коммит до кода), фикстуры §2.6, стенд `tests/stand/modules_manager/` на дамми.
3. Либы: `validation.py`, `module_hash.py`, `toml_update.py`, `names.check_not_kernel_name`.
4. `kernel/modules/`: модель, ошибки, обнаружение, целостность, контекст и протокол, загрузчик, менеджер, публичные функции.
5. `kernel_shutdown_async`, хук `_shutdown_async`, швы тулов и событий, настройки, линтер, `tools/module_hash.py`.
6. Навыки (`kernel` §7, `modules`, `events-manager`, `event-handlers`), отчёт `phase1_13_report.md`, правки канона
   списком в чат; прогон 3.11/3.13, линтер, реестры, SPDX, сторож; пуш; main — по слову.

## 4. Contract-тесты — пишутся ДО кода (`tests/contract/kernel/modules_manager/`)
1. **Обнаружение**: папка без `main.py` → не модуль (INFO, не ошибка); `settings.toml` без `[module]` → имя папки;
   невалидная `[module]` → кандидат не грузится, ERROR; невалидное имя (`My Module`, `1abc`, `kernel`, `__Kernel__`,
   `kenrel_x`) → ошибка; коллизия двух некритических → остаётся один по порядку разрешения, второй — ERROR;
   коллизия двух критических → `ModuleLoadError`; два `inf` → ошибка до первого прохода; небезопасная папка при
   выключенной настройке → не грузится, при включённой → `unsafe = True`.
2. **Табель**: критический отсутствует → `ModuleLoadError`; критический `disabled` → `ModuleLoadError`; критический с
   изменённым файлом → `ModuleLoadError` с именем файла; некритический с изменённым/пропавшим/лишним файлом →
   не грузится, ERROR с перечнем; `settings.toml` и `__pycache__` в перечень не входят (меняются — хеш сходится);
   `hash_exclude` исключает, `hash_include` включает; правило входит в хеш; `tools/module_hash.py` даёт тот же
   перечень, что ядро.
3. **Проходы**: зависимости грузятся раньше при любых приоритетах; при равных зависимостях — по приоритету по убыванию,
   затем по имени; цикл → все в остатке `failed`, ERROR с перечнем; отсутствующая/упавшая зависимость → зависящий
   `failed` с корневой причиной, по цепочке.
4. **Восемь функций**: нет любой → ошибка до `init` (регистраций нет); корутина вместо функции → ошибка; исключение в
   `init` критического → `ModuleLoadError`; некритического → ERROR `modules.init_failed`, `failed`, частичные
   регистрации сняты, контекст мёртв; `ctx` — один и тот же объект во всех вызовах (`unload` получает тот же);
   `modules_init_warning` → WARNING при медленном `init`.
5. **`ModuleContext`**: атрибута с ядром в `dir()` публичного нет; `module_name` — каноническое; операция от чужого
   имени невозможна (подписка/тул/мета регистрируются владельцем — именем модуля); передача `ctx` в публичную функцию
   (прямо и внутри списка) → `ModuleContextTransferError`; после выгрузки любой метод → `ModuleContextDeadError`;
   префикс меты клеится из идентичности; код оповещения с чужим префиксом → `ValueError`; полнота делегатов
   (§1 п.16); `isinstance(ctx, ModuleContextProtocol)` для контекста и для стороннего объекта с теми же методами.
6. **Настройки**: чтение без схемы — копия без `[module]`/`[tool_timeouts]`; со схемой — экземпляр; невалидно →
   `ModuleSettingsError` с путём; запись меняет значение, сохраняет комментарии и прочие строки, читается обратно;
   запись `[module]` → отказ; `[tool_timeouts]` доезжает до `effective_timeout` тула.
7. **Публичные функции**: класс совпал → вызов проходит с кадром `public_function`; не совпал → `PublicFunctionClassError`;
   атомарно-быстрая с актом внутри → `KernelGateError` (З-10); `_async` из-под замка → гейт; имя с `kernel_` → отказ;
   `async def` под классом `atomic` → отказ; модуль не загружен → `ModuleNotLoadedError`; снятие владельцем, чужое →
   отказ; исключение тела пролетает; процедура exists → functions → call — стенд.
8. **Автоснятие**: модуль `leaky` → после выгрузки во всех реестрах пусто, WARNING `modules.registration_auto_removed`
   по каждому, порядок снятия — обратный журналу; `journal_gap` — ноль на штатном сценарии.
9. **События**: `module_loading/loaded` по каждому, `all_modules_loaded_atomic` ровно один раз (и при нуле модулей);
   `system_shutting_down_atomic` первым; порядок `unload` — обратный; `module_unloading/unloaded` по каждому.
10. **Остановка**: `kernel_shutdown_async` выгружает модули, гасит пул, зовёт `_shutdown_async` в обратном порядке,
    выставляет `exit_code`, взводит `shutdown_completed`; второй вызов параллельно — тот же код; живой тул модуля при
    выгрузке получает замечание «выгрузка» и завершается; дедлайн `modules_unload_timeout` → WARNING и продолжение;
    комната комнатного тула снесена; синхронный `shutdown()` при загруженных модулях — WARNING.
11. **Мета модуля**: `kernel_get_module_meta_atomic` — живой `Meta`, области по идентичности.
12. **Дамми**: грузится и выгружается чисто (ноль WARNING); тест раскладки захода 0.1 — зелёный; `priority = -1000`.
13. **Линтер**: пара `unsafe_module_exemption`; без флага — нарушения ловятся.

## 5. Чеклист «перед сдачей»
1. `CURRENT.toml`: `area = "kernel"`, `tz = "TZ_phase1_13_modules_manager"`.
2. Contract-тесты §4 закоммичены ДО кода; все зелёные; падавшие чинились в коде.
3. Чеклисты навыков `kernel` §16, `kernel-lock`, `events-manager`; `general-coding` §10.
4. Ни одного стороннего импорта; голых примитивов вне `sync/`; голого `open` вне тел актов и `tools/`; линтеры
   зелёные; SPDX везде; `python -m tests` зелёный на 3.11 и 3.13; кодового имени проекта в коде нет.
5. Расхождения канона/навыка/кода — в отчёт, «Вопросы архитектору».
6. Отчёт `docs_ru/dev/TZ/reports/phase1_13_report.md` по `general-coding` §11 + список правок канона в чат.

## 6. Где ТЗ отступает от канона (первоисточник — ТЗ до правки канона)
- Арх 050, каталог событий, навыки `events-manager`/`event-handlers`, ТЗ прежней редакции: имена событий жизненного
  цикла → §1 п.1 (`module_*_atomic`, `all_modules_loaded_atomic`, `system_shutting_down_atomic`).
- Арх 060 «Целостность»: «всё содержимое папки кроме `settings.toml`», один md5 → §1 п.4 (перечень по правилу
  включения); «TODO табель» → §1 п.5.
- Арх 060 «Форма модуля»: «уникальные внутренние имена» → §1 п.3 (`modules.<имя>`).
- Арх 060 «Порядок загрузки»: направление приоритета не названо → §1 п.2.
- Арх 060 «Жизненный цикл»: «ждёт завершения инструментальных активностей» → §1 п.9 (отмена с причиной `unloaded`
  и ожидание с дедлайном при завершении системы).
- Арх 070 §2 п.6 и навык `kernel` §3 п.7: загрузка в составе сборки `Kernel` → §1 п.8 (явная дверь после сборки).
- Арх 070 §7: «упомянут в табеле = критический» → оси разведены (060 av), §1 п.5.
- Концепт 041 «код внешней среды», ТЗ 1.11г §1 п.14: «исключение для небезопасных модулей — заход 1.13» → §1 п.10.
- Арх 060 TODO: `Protocol` контекста, дескриптор регистрации тула (закрыт 1.10), табель — закрываются этим заходом.
- Концепт 070 «Пуск» п.1: «логгер» — снесён v26.52.

## 7. Аттракторы этого захода (сверх аттракторов навыка `kernel`)
- **Ядро зовёт `module.init()` напрямую** → только через менеджер с перехватом, кадром и тактами событий.
- **`ModuleContext` с публичной ссылкой на `Kernel`** → непубличная; `Protocol`; делегаты руками, не `__getattr__`.
- **Горячая перезагрузка «раз уж есть unload»** → заморожена; единственная выгрузка — при завершении.
- **Хелпер вызова публичных функций в ядре** → три функции по классам, без обёртки.
- **Грузить модули в `_start()` или в конструкторе `Kernel`** → явная дверь.
- **Один md5 на папку «всё кроме»** → перечень по правилу включения.
- **Вечное ожидание живых тулов при выгрузке** → отмена, квант, дедлайн.
- **Своя проверка «это ядро?» по подстроке `kernel`** → гейт имени одной функцией либы.
- **Имя пакета с кодовым именем проекта** → `modules.<имя>`.
