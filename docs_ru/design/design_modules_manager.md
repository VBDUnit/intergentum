<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Записка проекта: менеджер модулей, `ModuleContext` и остановка системы (заход 1.13)

> Записка исполнителя к заходу 1.13. Решения архитектора и архитектура — в ТЗ
> `docs_ru/dev/TZ/TZ_phase1_13_modules_manager.md` (§1–§2), до правки канона первоисточник по перечисленному там.
> Здесь — то, чего в ТЗ нет: как сущности собираются из готового, перебор состояний, новое и почему готовое не подошло.

## 1. Из чего собрано (готовое → где)

| Нужно | Берётся | Откуда |
|---|---|---|
| реестр модулей и публичных функций | `EntityRegistry` | `kernel/registry.py` |
| события жизненного цикла | `declare_event_kind` (скоуп под замком), `kernel_emit_lazy_atomic` | `kernel/events/` |
| критичность владельца подписки | `set_owner_criticality_resolver` | `kernel/events/manager.py` |
| идентичность и кадры | `ActionFrame(FRAME_MODULE_FUNCTION / FRAME_PUBLIC_FUNCTION)`, `frame_scope`, `identity_of` | `kernel/action_context.py` |
| гейт З-10 для атомарных публичных функций | `assert_allowed_here` через декоратор `@atomic_operation` | `kernel/atomic.py` |
| чтение папки и файлов при старте | синхронные акты `fs.dir.list`, `fs.file.read`, `fs.file.exists`, `fs.binary.hash(algorithm='md5')` | `kernel/acts/builtin/fs/` |
| запись настроек модуля | акты `fs.file.read` / `fs.file.write` от имени модуля | там же |
| TOML | `tomllib` (чтение), `kernel/lib/toml_writer` (структура целиком) | stdlib, ядро |
| форма имени | `check_identifier` | `kernel/lib/names.py` |
| шаблоны правила включения | `wildcards.matches_any`, `check_patterns` | `kernel/lib/wildcards.py` |
| мета модуля | `Meta(name)` | `kernel/entities/meta.py` |
| автоснятие по владельцу | `kernel_unsubscribe_all_of_atomic`, `kernel_delete_all_acts_of_atomic`, `kernel_unshadow_all_of_atomic`, `kernel_drop_quarantine_atomic`, `kernel_delete_all_assertions_of_atomic` | менеджеры |
| удаление с ожиданием | `kernel_delete_tool_async`, `kernel_delete_effector_async` | тулы, мультимодальность |
| остановка живых тел с причиной | `STOP_UNLOADED`, `texts.UNLOADED`, `cancel_execution` (новая атомарная дверь поверх) | `kernel/tools/manager.py` |
| ожидание квантами | `AsyncAutoResetEvent.try_wait_for`, `kernel.is_alive` как sanity | `sync/async_floor.py` |
| «первый побеждает» у завершения | `Atomic.compare_exchange`; ожидание остальных — `AsyncManualResetEvent` | `sync/` |
| журнал регистраций | `ReadWriteList` | `sync/collections_rw.py` |

Новое и почему готового не было: валидатор по dataclass (канон 000 его требует, частные схемы движка правил и
мультимодальности — про другое: виды узлов и структуры эффекторов); перечень файлов по правилу включения с
детерминированным обходом (`fs.binary.hash` даёт хеш одного файла, обход и правило — наше); обновление TOML по месту
(`toml_writer` не сохраняет комментарии — у него другая задача); гейт «не ядро» (у тулов и утверждений был только
префикс `kernel_`).

## 2. Раскладка — ТЗ §2.1. Уточнения

- `ModuleRecord` (внутренняя запись реестра, наружу не отдаётся): манифест, папка, табельная запись, `state`,
  `failure`, `context`, `package` (объект пакета), `functions` (словарь восьми), `meta`, `order` (номер загрузки),
  `unsafe`. `ModuleInfo` собирается из записи при каждом чтении (frozen-справка).
- Пакет модуля: `importlib.util.spec_from_file_location` не подходит для папки без `__init__.py`; используется
  `importlib.machinery.ModuleSpec('modules.<имя>', loader=None, is_package=True)` с
  `submodule_search_locations=[папка]`, модуль из описателя — в `sys.modules`; затем `importlib.import_module('modules.<имя>.main')`.
  Родительский пакет `modules` — настоящий, если импортируется (папка репозитория); иначе такой же синтетический
  описатель без пути (подмодули ищутся через `__path__` самого пакета модуля, не родителя). Имя занято другой папкой
  (`__path__` не совпадает) → `ModuleLoadError` кандидата.
- `importlib` и `sys.modules` в коде ядра — не внешний мир (линтер `dynamic_import` — проверить область правила;
  загрузчик модулей — единственное законное место, при необходимости исключение по файлу `kernel/modules/loader.py`
  с цитатой арх 060 «грузит через importlib.util»).
- Хеш файла — актом `fs.binary.hash(path, 'md5')`: потоково внутри акта, память не растёт; ядро не читает файлы
  целиком. Обход папки — `fs.dir.list` рекурсивно, каталоги-исключения отсекаются до спуска; порядок — сортировка
  относительного пути (`casefold`, разделитель `/`). Правило включения и его хеш: `module_hash.plan(entries, include,
  exclude) → кортеж путей`; строка правила (`include|exclude` канонизированной записью) — первая запись перечня под
  ключом `"[rule]"`, поэтому правило входит в сверку.

## 3. Перебор состояний

### 3.1 Загрузка
- Два кандидата с одним именем — разрешение до первого прохода; проигравший — `failed` с причиной «коллизия».
- Модуль упал в `init` после части регистраций: журнал ctx уже хранит их → снятие в обратном порядке под
  WARNING-ами, ctx гашен, состояние `failed`; событие `module_loaded_atomic` не эмитится, `module_loading_atomic`
  уже ушло — в нагрузке `module_unloaded`-события нет, зато ERROR `modules.init_failed` и `ModuleInfo.failure`.
- Обработчик `module_loading_atomic` другого модуля бросил вето: вето у смысловых событий не предусмотрено —
  результат эмита проверяется как у «после» (`warn_if_vetoed`), операция идёт.
- `all_modules_loaded_atomic` при нуле модулей — эмитится (bootstrap-сценарий «ядро с пустой папкой»).
- Дверь загрузки позвана дважды — `ModulesAlreadyLoadedError` до любых побочных действий.
- Загрузка идёт до запуска цикла: асинхронные подписчики копятся в отложенных; `init` ставит задачи — через дверь
  `kernel/tasks.py` они тоже копятся. `init` под кадром `module_function`, без замка; все регистрации внутри —
  атомарные операции (реентерабельно).

### 3.2 Публичные функции и выгрузка (гонки)
- Вызов `kernel_call_module_function_async` начат, модуль переходит в `unloading`: начатый вызов не прерывается
  (канон: горячей выгрузки нет; при завершении системы это штатно — модуль-адресат получает `unload` после того, как
  его тулы остановлены; долгий чужой вызов его публичной функции доживает сам, ядро его не ждёт — записано в
  записке горячей выгрузки как камень 3, здесь — осознанно принятая цена завершения).
- Два `kernel_shutdown_async` параллельно: CompareExchange 0→1 — победитель делает работу, второй ждёт
  `shutdown_completed` и возвращает тот же код. Победитель упал посреди — `shutdown_completed` взводится в `finally`
  с кодом ошибки (`exit_code` = переданный либо 1, если работа не дошла до `shutdown()`), чтобы ждущие не повисли;
  исключение пролетает победителю.
- `kernel_shutdown_async` позван из обработчика события (bootstrap) — это задача ядра; `Kernel.shutdown()` в конце
  отменяет исполнения тулов, но не задачи обработчиков — вызывающая задача доживает до возврата.
- Выгрузка модуля: `_mark_unloading_atomic` (состояние + событие) → по журналу: тулы → `kernel_delete_tool_async`
  каждого от имени модуля (кадр) после `kernel_stop_tool_executions_of_atomic(module, STOP_UNLOADED)`; ожидание —
  внутри `kernel_delete_tool_async` (квант `tools_wait_quantum`), общий дедлайн — `asyncio.wait_for` вокруг всей
  фазы тулов модуля с `modules_unload_timeout`; дедлайн → отмена ожидания (тул возвращается «в строй» внутри
  `kernel_delete_tool_async` при отмене — поэтому после дедлайна тулы снимаются принудительно: `kernel_delete_tool_atomic`
  отказал бы при живых, значит — страховочная зачистка по владельцу внизу снимает запись тула атомарной дверью
  `kernel_remove_tools_of_atomic(module)` (новая, без ожидания: завершение системы — единственный вызывающий)) →
  эффекторы `kernel_delete_effector_async` → `unload(ctx)` → остатки журнала → зачистка по владельцу → карантин →
  ctx мёртв → `_mark_unloaded_atomic`.
- Ядро умерло во время ожидания (`is_alive` ложь) — ожидания внутри `kernel_delete_tool_async` бросают
  `RuntimeError`; выгрузка модуля прерывается с ERROR, следующие модули не выгружаются — `shutdown_completed` в
  `finally`.
- Повторный `init` того же пакета в другом ядре того же процесса (тесты): пакет в `sys.modules` найден с тем же
  `__path__` → переиспользуется, `init` зовётся заново (канон: `init` переинициализирует состояние сам).

### 3.3 Контекст
- Вызов через погашенный ctx из обработчика, который ещё дорабатывает после выгрузки: `ModuleContextDeadError`
  бросается из `_invoke` до кадра; у `kernel_notify_atomic` — тоже (ТЗ §1 п.17): зомби не шумит под чужим именем.
- Регистрация из задачи, поставленной модулем: кадр `module_function` ставит `_invoke`, идентичность верна и без
  унаследованного стека.
- Журнал и снятие: `kernel_unregister_*`/`kernel_delete_*`/`kernel_unsubscribe_atomic` через ctx убирают запись из
  журнала по ключу (`remove_first_where`); чужую запись не трогают (ошибку отдаёт менеджер-владелец).

## 4. Настройки модуля через ctx
`kernel_get_module_settings_atomic(schema=None)`: словарь читается менеджером при обнаружении один раз (тот же
`tomllib`-разбор, что для `[module]`); копия глубокая, без `[module]` и `[tool_timeouts]`; со схемой —
`validation.validate(copy, schema, where='settings.toml')`. `kernel_update_module_settings_async(changes)`: `changes` —
`{(секция, ключ): значение}`, секции `module`/`tool_timeouts` → `ModuleSettingsError`; текст — `fs.file.read`,
`toml_update.update_values`, `fs.file.write` (overwrite) от имени модуля (кадр); кеш менеджера обновляется после записи
(`_settings_updated_atomic`), чтобы следующий `kernel_get_module_settings_atomic` видел новые значения без перечитывания.

## 5. Линтер
Область `modules`: папка `unsafe_*`/`*_unsafe` при флаге получает область `AREA_UNSAFE_MODULES` (`area_of` смотрит
флаг через `core.settings`), на ней молчат `RULE_WORLD`, `RULE_THREADS`? — нет: только внешний мир (`RULE_WORLD`) и
правила `rules_external` (граница внешней среды); потоки мимо слоя примитивов, сериализация, JSON, print — действуют
(они не про безопасность внешней среды). Флаг: `--allow-unsafe-modules` у `run.py` либо `modules_allow_unsafe = true`
в `global_settings.toml` корня репозитория.
