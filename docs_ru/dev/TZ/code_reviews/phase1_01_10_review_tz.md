<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ-пакет: фаза 1, ревизия заходов 1.1–1.10 — устранение дублирования готовых механизмов

> Заход-ревизия (такт Б фазы 1 по `master_plan.md` §1 п.1): код ядра и слоя `sync/` приводится к правилу «готовый механизм берётся, а не пишется заново». Основание — ревью `docs_ru/dev/TZ/code_reviews/phase1_01_10_review.md` (находки F-01…F-20 по заходам 1.1–1.9 и F-21…F-27 по заходу 1.10, раздел 7 ревью). Первым действием захода — выставить `docs_ru/dev/TZ/CURRENT.toml`: `area = "kernel"`, `tz = "phase1_01_10_review_tz"`. Работа строго по канону: где канон и навык недоговаривают — вопрос в отчёт, не решение по памяти. Каноны (`docs_ru/canon/`) не правятся ни в одном этапе; навыки (`.claude/skills/`) правятся только на этапе 12 и только руками, по одному месту.

## 0. Что прочитать, чтобы понять, что ты делаешь — строго в этом порядке

**Уровень 1 — что это за система и как здесь пишут код (обязателен, даже если читал раньше — контекст новой сессии пуст):**
1. `CLAUDE.md` — точка входа; плашка дисциплины импортируется в него автоматически (`docs_ru/dev/discipline_plate.md`, 17 пунктов). Пункты 1, 5, 7, 9, 11, 13, 15 — стержень этого захода.
2. `docs_ru/canon/concept/kernel/concept_000_overview.md` — что такое система целиком.
3. `.claude/skills/general-coding/SKILL.md` — целиком; особенно §5 (дисциплина изменений: 5.1 диагноз перед лечением, 5.4 область правки минимальная, 5.5 код — проекция канона), §6 (идентичность и многопоток), §9 (аттракторы), §10 (чеклист), §11 (отчёт), §13 (тестирование: contract-тесты до кода).
4. `.claude/skills/kernel/SKILL.md` — целиком; особенно §3 (`KernelSubsystem`: никакого поведения в базе), §6 (три слоя многопоточности), §9 (менеджеры — реестры), §12 (задачи ядра), §16–§17.
5. `.claude/skills/sync-primitives/SKILL.md` — §3 (Правило 3, `sanity`), §5.4–§5.5 (коллекции и очереди: составные операции методами), §9 (что слой не делает), §13 (аттракторы).
6. `.claude/skills/data-units/SKILL.md` — §5 (мета над `ConcurrentDict`), §7 (лента приватна; поиск предикатами), §12–§13.

**Уровень 2 — ревью и его основания:**
7. `docs_ru/dev/TZ/code_reviews/phase1_01_10_review.md` — целиком: адреса, канон, серьёзность каждой находки. Правишь ТОЛЬКО то, что там названо; «улучшить заодно» — запрещено (`general-coding` §5.4).
8. `docs_ru/canon/architecture/kernel/architecture_006_sync_primitives.md` — §2 (вердикт v26.53-gd о `sanity`), §4 (`Atomic` и единая семантика с `Meta`), §5 (коллекции, `ObjectPool`, очереди), §6а.
9. `docs_ru/canon/architecture/kernel/architecture_040_kernel.md` — §1.1 (`KernelSubsystem`, порядок старта), §2.1 (`ActionContext` — идентичность), §3.0–§3.2 (`Feed`, предикаты, поиск по родословной).
10. `docs_ru/canon/architecture/kernel/architecture_005_primitives.md` — §«Базовые классы всех сущностей» (`MutableObjectWithSubscribers`, пул наборов посещённых).
11. `docs_ru/canon/architecture/kernel/architecture_011_meta.md` — §2–§4 (области, владение, скоупы).
12. `docs_ru/canon/architecture/kernel/architecture_060_modules.md` — §«Имя модуля» (casefold при сравнении).
12а. `docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md` — §2 (регистрация: имя, описание на языках), §7а (сопоставление шаблонов без регулярок), §7б (таймауты); арх 030 §1 (комнаты: корневая, ждун, снос); `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_10_tools_manager.md` и `TZ_phase1_10_appendix_verdicts.md` — вердикты по комнатам (§4а) и языку (§7): ревизия не вправе их менять.
13. `docs_ru/canon/architecture/kernel/architecture_041_external_acts.md` §2 (тело акта без замыканий) и `architecture_041_builtin_acts.md` (домены `fs.*`, `block.*`).

**Уровень 3 — код, который ты будешь менять (читать ЦЕЛИКОМ перед правкой этапа, не только затронутые строки):**
14. `sync/__init__.py`, `sync/base.py`, `sync/collections_concurrent.py`, `sync/collections_rw.py`, `sync/queues.py`, `sync/pool.py`, `sync/settings.py`, `sync/tasks.py`.
15. `kernel/action_context.py`, `kernel/atomic.py`, `kernel/tasks.py`, `kernel/subsystem.py`, `kernel/kernel.py`.
16. `kernel/entities/base.py`, `meta.py`, `feed.py`, `predicates.py`, `random.py`, `chunks.py`.
17. `kernel/activities/manager.py`, `kernel/events/manager.py`, `kernel/acts/manager.py`, `kernel/acts/act.py`, `kernel/rules/engine.py`, `kernel/rules/model.py`, `kernel/rules/gates.py`, `kernel/blocks/manager.py`, `kernel/globals/manager.py`, `kernel/globals/hooks.py`.
17а. `kernel/tools/manager.py`, `kernel/tools/model.py`, `kernel/tools/gates.py`, `kernel/tools/texts.py`, `kernel/acts/scope.py`, `kernel/language.py`, `kernel/lib/wildcards.py`.
18. `kernel/acts/builtin/fs/__init__.py`, `kernel/acts/builtin/block/__init__.py`, `kernel/acts/builtin/global/__init__.py`, `kernel/rules/builtin/_base.py`, `kernel/rules/builtin/str_.py`.

**Уровень 4 — оснастка (всегда):** `tests/base.py`, `tests/__main__.py`, `tests/contract/kernel/*/` (contract-тесты заходов 1.1–1.10 — их зелёность есть гейт каждого этапа), `tools/lint/run.py`, `docs_ru/dev/registries/LINT_RULES.md`, `docs_ru/dev/registries/GLOSSARY.md`, `tools/update_registries.py`, `docs_ru/design/design_kernel_implementation_methodology.md` §1–§2. **Что НЕ читать**: доки и навыки модулей; ТЗ 1.11 и выше.

## 1. Цель и гейт выхода

После захода: ни одного механизма из ревью не существует в двух экземплярах; всё, что канон велит брать из слоя `sync/` или из общих дверей ядра (`kernel/action_context.py`, `kernel/tasks.py`, `kernel/lib/`), берётся оттуда; приватные поля коллекций слоя (`_items`, `_lock`, `_held`) снаружи слоя не трогаются; предикаты «всегда True» как `sanity` отсутствуют. Гейт: все contract- и unit-тесты заходов 1.1–1.10 зелёные без правок ожиданий; новые contract-тесты этапов зелёные; линтеры (включая четыре новых правила этапа 11) зелёные на обеих сборках CI; `python tools/add_license_headers.py --check` чист; `python tools/update_registries.py` без изменений в git после прогона; отчёт по `general-coding` §11.

## 2. Правила захода (сверх плашки)

1. **Один этап — один коммит** с сообщением `ревизия 1.1–1.10, этап N: <что>`; порядок этапов менять нельзя: каждый следующий стоит на предыдущем (идентичность → слой → сущности → задачи → менеджеры → язык → линтеры).
2. **Contract-тесты этапа пишутся и коммитятся ДО правки кода** (`general-coding` §13.2); падают до правки, проходят после. Тест, который прошёл до правки, — не тест этапа (проверь, что он действительно ловит старое поведение).
3. **Поведение не меняется** нигде, кроме мест, где ревью зафиксировало расхождение семантики (F-07 casefold, F-05 `sanity`, F-13 ленивый id). Всё остальное — замена реализации при неизменном наблюдаемом поведении; существующие тесты — детектор регрессии, их ожидания не правятся. Если существующий тест падает после правки — сначала диагноз (§5.1): либо тест проверял приватный контракт (тогда он переписывается на публичный и это доложено в отчёте), либо правка неверна.
4. **Этапы с пометкой «по вердикту»** (3-Б, 6-Б, 7, 8-Б и части 2) исполняются только после вердикта архитектора в этом файле или в отчёте предыдущего этапа. Нет вердикта — этап пропускается, в отчёте: «не сделано — ждёт вердикта», код помечается `# CANON-QUESTION: ревью 1.1–1.10, F-NN`.
5. **Новые имена** (функции, модули, правила линтера) — по конвенции `general-coding` §8.3, в отчёте — раздел «Новые имена» с мотивом. Имена, предложенные ниже, — предложения; лучшее по конвенции — допустимо, но не молча.
6. **Область правки минимальная.** Правка одного файла ради одной находки не тянет за собой переименований, форматирования и «попутных улучшений» в том же файле. Нашёл другой дубль или баг — в отчёт, раздел «Что нашёл», не в диф.

## 3. Этапы

### Этап 0 — открытие захода
- Выставить `CURRENT.toml` (§ преамбула). Прогнать `python -m tests` и `python tools/lint/run.py` на нетронутом коде; сохранить вывод как базовую линию (в отчёте — числа: тестов, правил линтера).
- Составить в отчёте таблицу «находка → этап → статус» по F-01…F-27 и вопросам §5/§7.4 ревью; статус на старте — «открыто».

### Этап 1 — идентичность вызывающего: одна функция, одна константа (F-07)
**Читать**: арх 040 §2.1; арх 060 §«Имя модуля»; `kernel/action_context.py`; все девять адресов F-07 из ревью плюс `kernel/tools/manager.py:41`, `:194`–`196` (§7.1, F-27); `kernel/notifications.py:80`–`95`.

**Тесты до кода** (`tests/contract/kernel/kernel_lock_and_context/test_identity.py`):
1. Внутри кадра `ActionFrame(kind='module_function', module='Files')` идентичность, которую видят менеджер событий (владелец подписки), менеджер актов (владелец акта), мета (владелец ключа), движок правил (владелец утверждения) и менеджер тулов (владелец тула), — одна и та же строка `files` (casefold). Тест регистрирует по одной сущности каждого вида из одного кадра и сравнивает владельцев между собой.
2. Вне кадров идентичность — `kernel` у всех пяти; константа одна (тест импортирует её из `kernel.action_context` и сверяет с владельцем каждого вида).
3. Подписка, сделанная из кадра `'Files'`, снимается из кадра `'files'` (`kernel_unsubscribe_atomic` не бросает «чужая подписка»).

**Правка**:
- В `kernel/action_context.py` добавить `KERNEL_IDENTITY = 'kernel'` и `current_identity()` — «каноническое имя модуля с вершины стека в casefold либо `KERNEL_IDENTITY`» (одна строка docstring со ссылкой на арх 040 §2.1 и 060). `current_module()` остаётся (его семантика — «имя как в кадре», без casefold; его потребители — оповещения и нагрузки событий, где нужно имя как есть).
- Заменить десять копий (девять из F-07 и `kernel/tools/manager.py:194`) на `current_identity()`; импорт `KERNEL_OWNER` в `kernel/tools/manager.py:41` — из `kernel.action_context`; константы `KERNEL_OWNER` в `kernel/events/manager.py:46`, `kernel/entities/meta.py:44` и `KERNEL_IDENTITY` в `kernel/acts/builtin/global/__init__.py:37` — реэкспорт из `kernel.action_context` (имя `KERNEL_OWNER` в `kernel.events` сохранить как алиас: его импортируют менеджеры и тесты). Тела актов `global.var.*` импортируют `current_identity` из `kernel.action_context` — как сейчас импортируют `current_module`.
- `kernel/notifications.py:87`: источник по умолчанию — `current_module() or KERNEL_IDENTITY` (источник оповещения — имя как есть, не casefold; это не идентичность владения).

**Гейт**: тесты этапа зелёные; `grep -rn "current_module() or" kernel` даёт только `notifications.py`; `grep -rn "= 'kernel'$" kernel` — только `action_context.py`.

### Этап 2 — слой `sync/`: `drain()`, `debug_mode()`, судьба `FileLock`, расширение `ConcurrentDict` (F-10, F-11, F-02)
**Читать**: арх 006 §3–§5; навык `sync-primitives` §5.4–§5.5, §9, §12; `sync/collections_concurrent.py`, `sync/collections_rw.py`, `sync/queues.py`, `sync/settings.py`, `sync/interprocess.py:733`–`812`, `sync/shared_memory.py:211`–`395`, `:850`–`860`; `sync/__init__.py` (таблица имён).

**Тесты до кода** (`tests/contract/sync/test_collections_drain.py`, `test_debug_mode.py`):
1. `ConcurrentQueue.drain()` и `ReadWriteQueue.drain()` возвращают кортеж элементов в порядке постановки и оставляют очередь пустой; параллельный `enqueue` из N потоков во время `drain` не теряет элементов (сумма `drain` по циклу равна числу постановок); `notify_change()` тикает один раз на непустой `drain`.
2. `BlockingQueue.drain()` — то же под условием.
3. `sync.settings.debug_mode()` возвращает `current().debug`; `FileRangeMutex` и `InterprocessMutex` берут режим оттуда (тест: смена `configure(...)` меняет поведение `_on_acquired` у обоих — история захватов появляется в `verbose`).

**Правка**:
- `drain()` у `ConcurrentQueue`, `ReadWriteQueue`, `BlockingQueue`: снимок и очистка одним захватом (у `ConcurrentQueue` — цикл `popleft` до `IndexError`, без замка, как `snapshot()` через `copy()`; докстринг — почему так, по арх 006 §3 «вне этажей»).
- `debug_mode()` — в `sync/settings.py`; `_debug_mode` из `interprocess.py:812` и `shared_memory.py:856` убрать, вызовы перевести.
- **По вердикту (F-11)**: `FileLock` — снять из `sync/interprocess.py` и из таблицы `sync/__init__.py`, если вердикт «мёртвый дубль»; если «оставить» — в докстринге назначение, отличное от `FileRangeMutex`, и contract-тест. Без вердикта — не трогать, в отчёт.
- **По вердикту (F-02, вариант Б, см. этап 3)**: расширить `ConcurrentDict` по арх 006 §4 (единая Interlocked-семантика с `Meta`) и §5 (составные операции методами): `add(key, delta) → (found, previous)` с приведением `coerce_to_int`; `exchange(key, value) → (found, previous)`; `compare_exchange(key, comparand, value) → (found, previous)` (замена только при равенстве; отсутствующий ключ равен только `None`-компаранду — как `items.get(full) == comparand` сегодня); `set_many(pairs)`; `update_or_remove(key, fn)` — `fn(found, old) → (keep, new)` под замком (callable той же категории, что в `add_or_update`: быстрый, без чужих замков); `replace_where(predicate, pairs)` — снять ключи по предикату и положить пары одним захватом. Каждый метод — contract-тест на атомарность при гонке N потоков (сходимость счётчика; ровно один победитель `compare_exchange`).

**Гейт**: тесты слоя (contract, стресс) зелёные на обеих сборках; `grep -rn "def _debug_mode" sync` пуст.

### Этап 3 — базовые сущности: пул, `sanity`, `Meta` (F-01, F-05, F-02, F-14)
**Читать**: арх 005 §«Базовые классы всех сущностей»; арх 006 §2 (вердикт о `sanity`), §5 (`ObjectPool`); арх 011 §2–§4; навык `data-units` §5, §8, §13; `kernel/entities/base.py`, `meta.py`, `random.py`, `kernel/blocks/block.py:20`–`115`, `kernel/acts/builtin/block/watchers/__init__.py`, `windows.py`.

**Тесты до кода**:
1. `tests/contract/kernel/data_units/test_subscribers_pool.py`: после 10 000 уведомлений с вложенностью 4 число созданных наборов посещённых не больше `VISITED_POOL_SIZE + глубина` (пул отдаёт объекты повторно); пул — экземпляр `sync.ObjectPool` (тест проверяет тип поля модуля — это контракт «готовый примитив», навык `sync-primitives` §5.4).
2. `tests/contract/kernel/data_units/test_sanity_minimum.py`: `sanity`, переданный замкам подписчиков, генератора случайности, блока и наблюдателей, — не константа: искусственно «убитый» держатель (поток, завершившийся с захваченным `Lock` в тестовой обвязке) → ожидающий получает `WaitExhaustedError` не позже одного кванта, а не висит квант за квантом. Реализация теста — по образцу contract-тестов ожидания слоя (`tests/contract/sync/`).
3. `tests/contract/kernel/data_units/test_meta_public_api.py`: `Meta` не обращается к `_items`/`_held` хранилища — тест подменяет хранилище экземпляром `ConcurrentDict`, у которого приватные имена переопределены на бросающие `AssertionError`, и прогоняет все операции меты (`set`, `set_many`, `delete`, `try_delete`, `add`, `exchange`, `compare_exchange`, скоуп вход/выход/чистка, `replace_own` через `kernel_replace_message_content_atomic` в режиме `replace_all`). Все существующие тесты меты (области, владение, гонки инкрементов, скоупы и эпохи) — без правок ожиданий.
4. `test_meta_resolve.py`: `_resolve` для полулокального ключа без держателя при чтении и при записи даёт одинаковое хранимое имя (фиксирует поведение до снятия мёртвой ветки F-14).

**Правка**:
- F-01: `_pool`, `_pool_lock`, `_take_visited`, `_give_visited` → один `ObjectPool(set, min_idle=0, max_idle=VISITED_POOL_SIZE, name='mutable-visited-pool', level=LEVEL_META)`; `acquire(sanity=…)` с `sanity` из п. ниже; `release` в `finally`; перед `release` — `visited.clear()` (деструктора у пула нет, чистит владелец).
- F-05: пять функций «всегда True» снять. Для замков, где держатель — поток (`base.py`, `random.py`, `block.py`, наблюдатели) — `sync.base.holders_alive_sanity(lock)`; для ожиданий пула — тот же предикат по замку пула (`ObjectPool` держит его сам — `_own_sanity`; наружу для `acquire` передать `holders_alive_sanity` того же замка через публичное свойство пула, если его нет — добавить `ObjectPool.holders_alive` как свойство слоя с contract-тестом; имя — в «Новые имена»).
- F-14: убрать мёртвую ветку `meta.py:238`–`240`.
- F-02 — **по вердикту**, два варианта, исполняется выбранный:
  - **Вариант А (рекомендуется)**: `Meta` — структура данных с собственным замком `sync.Lock(LEVEL_META, floor_check=False)` и двумя обычными словарями (`_items`, `_semi_index`) под ним; публичные чтения — под тем же замком (сегодня они идут через `ConcurrentDict.try_get` — тот же замок, та же цена). Основание: арх 000 §«Модель атомарности» (вердикт 1.7) называет `Meta` «структурой данных, как коллекции слоя 006», то есть ровней коллекциям, а не надстройкой над ними; арх 011 — «per-instance innermost lock». Так исчезает ложь «построено на `ConcurrentDict`» и приватный доступ. Цена: строка навыка `data-units` §13 («свой dict + Lock внутри Meta → ConcurrentDict слоя») переписывается на этапе 12 по этому вердикту.
  - **Вариант Б**: `Meta` остаётся над `ConcurrentDict`, но только через публичные методы из этапа 2 (`add`, `exchange`, `compare_exchange`, `set_many`, `update_or_remove`, `replace_where`); индекс полулокальных ключей хранится в том же словаре под служебными ключами вида `*/<имя>` → владелец (форма с пустым владельцем недостижима для пользовательских ключей по алфавиту арх 011 §2), захват имени — `try_add('*/имя', owner)` (атомарен по построению), освобождение — `try_remove`; все выдачи (`keys`, `pairs`, `all_pairs_raw`, снимки) фильтруют служебные ключи. Основание: арх 006 §5 «каждый самописный словарь под локом — своя порция багов». Цена: служебные ключи в хранилище и два захвата на запись полулокального ключа.
- Оба варианта обязаны пройти тесты 3 и все существующие тесты меты без правок.

**Гейт**: `grep -rn "\._items\|\._held()" kernel/entities` пуст (вариант Б) или относится только к собственным полям `Meta` (вариант А); `grep -rn "return True$" kernel --include=*.py -B2 | grep "def _alive\|def _always"` пуст.

### Этап 4 — одна дверь для задач ядра: отложенная постановка и автоприцеп цикла (F-06)
**Читать**: навык `kernel` §3 (сигнал «цикл запущен»), §12; арх 070 §2 шаг 7 (по ссылке из `kernel/kernel.py:211`–`237`); `kernel/tasks.py`, `sync/tasks.py`; `kernel/events/manager.py:85`–`124`, `:429`–`460`; `kernel/blocks/manager.py:140`–`192`, `:482`–`503`; `kernel/globals/manager.py:108`–`118`; `kernel/tools/manager.py:150`–`200`, `:780`–`805` (третья копия, §7.1).

**Тесты до кода** (`tests/contract/kernel/kernel_lock_and_context/test_task_door.py`):
1. До сигнала о цикле задача, поставленная через дверь, не создаётся; после `kernel_attach_event_loop_non_atomic()` все отложенные ставятся в порядке постановки (счётчик стравленных совпадает); ручка `TaskHandle` одна и та же до и после.
2. Эмит с асинхронным подписчиком из корутины работающего цикла без сигнала — ровно одно оповещение `kernel.loop_auto_attached`, и оно же (тот же код, тот же текст-шаблон) при запуске операции блока и при регистрации исполнения тула в тех же условиях; второе обращение оповещения не рождает.
3. Задача, поставленная из-под `KernelLock`, стартует с `in_atomic_operation() == False` (контекст отсоединён), но со стеком кадров постановщика (уже проверяется в 1.6 — тест переносится к двери, не дублируется).

**Правка**:
- В `kernel/tasks.py`: функция постановки «сейчас или по сигналу» (предложение имени: `schedule_or_defer_kernel_task(kernel, handle, fn, args, *, context)`), которая: при известном цикле ставит через `schedule_kernel_task`; при неизвестном, но работающем — зовёт `kernel._attach_event_loop(running)` и рождает оповещение `kernel.loop_auto_attached` через `kernel.notifications` (текст: «ядро прицепилось к работающему циклу само при <причина>»); иначе кладёт в очередь ядра отложенных (`ReadWriteQueue` в `Kernel` или в модуле `tasks` — решить по арх 040 §1.1: очередь принадлежит `Kernel`, потому что сигнал приходит ему; предложение — поле `Kernel._deferred_tasks`), а `Kernel._attach_event_loop` стравливает её ДО обхода `_on_event_loop_attached` подсистем. Обёртка «задача с отсоединённым контекстом» (`spawn_kernel_task(..., context=detached_context())`) — одна функция там же (предложение: `spawn_detached_kernel_task`).
- Менеджер событий: `_pending` и ветка автоприцепа снимаются, `_async_phase` зовёт дверь; `_on_event_loop_attached` возвращает 0 (ставить нечего) либо снимается вовсе, если `KernelSubsystem` даёт умолчание.
- Менеджер блоков: `_pending`, ветка автоприцепа в `_launch`, `_spawn` — снимаются; `_launch` зовёт дверь; `_spawn` для таймера → общая обёртка. Менеджер глобальных: `_spawn` → общая обёртка. Менеджер тулов: `_pending` (`:155`, `:176`–`186`), ветка автоприцепа в `_register_execution` (`:788`–`800`) и `_spawn` (`:188`) — снимаются, постановка тела тула и ждуна — через дверь; счётчик `pending` в оповещении статуса (`:1070`) — из очереди ядра.
- Счётчик «стравлено задач» в оповещении `kernel.boot` (`kernel.py:235`) — из очереди ядра плюс подсистемы.

**Гейт**: `grep -rn "loop_auto_attached\|_get_running_loop" kernel` даёт только `kernel/tasks.py` и `kernel/kernel.py`; `grep -rn "def _spawn\|_pending" kernel` пуст; тесты 1.4, 1.6 и 1.10 (очередь до цикла, автоприцеп, исполнение тула до цикла) зелёные без правок ожиданий.

### Этап 5 — менеджер активностей: предикаты, лента, следы (F-03, F-13, F-15, F-16)
**Читать**: арх 040 §3.0–§3.2 целиком; навык `data-units` §4 (ленивый id), §7; `kernel/entities/predicates.py`, `feed.py`; `kernel/activities/manager.py` целиком; `kernel/rules/builtin/_base.py:170`–`200` (`same`).

**Тесты до кода** (`tests/contract/kernel/data_units/test_find_by_predicate.py`, `test_lazy_chunk_id.py`, `test_feed_api.py`):
1. `kernel_find_messages_atomic(id, key, value)` и `kernel_collect_messages_ascending_atomic(id, MessagePredicate(meta_key=key, meta_condition=COND_EQUALS, meta_value=value), SearchOptions(stop_at_emitter=…, snapshot=False))` дают одинаковые кортежи сообщений на одной ленте при всех сочетаниях `backwards` и регистра значения (строки сравниваются без регистра — концепт 040); `kernel_find_in_lineage_atomic` — то же против восходящего сбора; `value=None` эквивалентно `COND_EXISTS`.
2. Текстовый чанк, положенный в ленту без кастомного хвоста, после укладки имеет `identifier_generated == False`; чанк с кастомным хвостом — `True` (F-13).
3. `Feed` даёт доступ по индексу публичным методом (предложение имени: `try_get_at(index) → (found, message)`); менеджер активностей не обращается к `_order`/`_by_id` (тест-сторож: `grep` по исходнику менеджера в тесте — допустимая форма для правила «приватный контракт», пока нет линтера этапа 11).
4. Существующие тесты поиска, родословной, замены содержимого, `merge_strict` — без правок.

**Правка**:
- F-03: `_meta_matches` снять; `kernel_find_messages_atomic` и `kernel_find_in_lineage_atomic` строят `MessagePredicate` (`COND_EXISTS` при `value is None`, иначе `COND_EQUALS`) и идут через `_ascend`/`_trajectory` с `SearchOptions` (для «своей ленты» — траектория из одной активности: добавить `SearchOptions.stop_at_start=True` либо отдельную внутреннюю ветку `_trajectory`; имя — в «Новые имена»; каноническая семантика сохраняется). `kernel_replace_messages_by_meta_atomic` — через тот же предикат.
- Сравнение значений: одна функция в `kernel/lib/` (предложение: `kernel/lib/values.py::values_equal(left, right, *, case_sensitive=False)`), семантика — объединение нынешних: `bool` не равен числам, числа по значению, строки по `casefold` при `case_sensitive=False`, коллекции по `==`; `predicates._values_equal` и `rules/builtin/_base.same` становятся её вызовами (у `same` параметр `case_sensitive` прокидывается); ручные `.casefold()` при сравнениях в `kernel/tools/manager.py:217`, `:536`, `:576`, `:682`, `:707`, `:711` (§7.1) — через неё же либо через одну функцию нормализации ключа реестра (`gates.check_name` уже отдаёт casefold — сравнивать надо уже нормализованные ключи, а не нормализовать при каждом сравнении). Contract-тест на таблицу пар (`True`/`1`, `'A'`/`'a'`, `Decimal('1')`/`1`, `(1,)`/`[1]`).
- F-13: `manager.py:216` — `tail = custom_tail(chunk.id) if chunk.identifier_generated else None`. Перед правкой — диагноз §5.1: найти тест захода 1.7, ради которого появилось `or True` (приписки хвостов при `attach_chunk_by_id` — там id уже есть по построению); доложить в отчёте, что именно проверял тот тест.
- F-15: `_merge_meta_dry_run` → вызов общего отбора `writable`/`collisions`, вынесенного из `_merge_meta` в одну внутреннюю функцию (без записи).
- F-16: `Feed.try_get_at(index)`; `manager.py:548` — через него. Прочие 21 обращение к `_feed` — законны (менеджер владеет лентой; арх 040 §3.0), но обращения к `_feed._order` и `_feed._by_id` заменить методами `Feed` (`messages()`, `try_get`, `contains`, `index_of`, `length`, `_insert`, `_remove` — уже есть).

**Гейт**: `grep -n "_meta_matches\|_feed._order\|_feed._by_id\|or True" kernel/activities/manager.py` пуст; тесты этапа и все тесты 1.7 зелёные.

### Этап 6 — публичный контракт менеджера активностей для комнат и финала исполнения (F-21)
**Читать**: арх 040 §1 (имя функции — обещание; постфиксы), §1.1 (подсистемы — через публичные операции), §3.0–§3.1; арх 030 §1 (комнаты); арх 044 §4–§5 (исполнение тула, комнатные тулы); `TZ_phase1_10_appendix_verdicts.md` §4а (вердикты по комнатам — поведение не менять); `kernel/activities/manager.py:240`–`250`, `:455`–`700`; `kernel/tools/manager.py:270`–`280`, `:760`–`810`, `:890`–`910`, `:980`–`1035`; contract-тесты `tests/contract/kernel/tools_manager/test_rooms.py`, `test_execution.py`, `test_deletion.py`.

**Тесты до кода** (`tests/contract/kernel/data_units/test_activities_public_contract.py`):
1. Тест-сторож: исходник `kernel/tools/manager.py` не содержит обращений `self._activities._` / `activities._` (греп по тексту файла — допустимая форма до линтера этапа 11, правило 4).
2. Каждая функция менеджера активностей, которую зовёт менеджер тулов, — с постфиксом класса атомарности и в реестре `GLOSSARY.md` (тест перебирает имена, вызываемые из `tools/manager.py`, и проверяет их по `kernel/activities/manager.py` и второму рубежу постфиксов `KernelSubsystem.__init_subclass__`).
3. Все существующие тесты комнат, исполнения и удаления тулов (1.10) и активностей (1.7) — без правок ожиданий.

**Правка**:
- **6-А, без вердикта**: доступ к реестру активностей из менеджера тулов (`:275`, `:768`, `:988`) — через существующие `kernel_activity_exists_atomic`, `kernel_get_activity_atomic`, `kernel_get_child_activities_atomic` (имена — по файлу `kernel/activities/manager.py:276`–`300`; функции «все активности» у менеджера нет — если отбор «живые активности этого тула» (`:275`) нельзя выразить обходом от комнат вниз, добавляется публичная функция менеджера активностей с предикатом и постфиксом, не снимок чужого реестра). Не зависит от вердикта: публичные функции уже есть.
- **6-Б, по вердикту §7.4 п.7**: `_create_room`, `_configure_room_root_atomic`, `_delete_by_harness`, `_delete_room_tree`, `_delete_room_contents_long_atomic`, `_place` — становятся публичными функциями менеджера активностей с классом атомарности в имени (предложения: `kernel_create_room_atomic`, `kernel_configure_room_root_atomic`, `kernel_finish_activity_atomic` для финала обвязкой, `kernel_delete_room_contents_long_atomic`); вызовы из менеджера тулов — на них. Внутренние помощники, которых никто снаружи не зовёт, остаются приватными. Никакой третьей категории «функции для ядра, не для модулей» без вердикта не вводится; если вердикт её вводит — как в вердикте. Без вердикта — `# CANON-QUESTION: ревью F-21` у каждого вызова.
- Поведение комнат (вердикты §4а приложения к ТЗ 1.10) не меняется ни на шаг: та же атомарная операция создаёт комнату, корневую и ленту; тот же порядок событий; тот же финал.

**Гейт**: `grep -n "_activities\._\|activities\._[a-z]" kernel/tools/manager.py` пуст (6-Б) или содержит только помеченные `CANON-QUESTION` (6-А); тесты 1.7 и 1.10 зелёные без правок ожиданий; `GLOSSARY.md` перегенерирован.

### Этап 7 — каркас реестра менеджеров (F-08) — по вердикту
**Читать**: арх 040 §1.1 («никакого поведения в базе»); навык `kernel` §9, §17 («класс-комбайн — аттрактор»); `kernel/acts/manager.py:140`–`160`, `:248`–`:330`; `kernel/rules/engine.py:118`–`:260`; `kernel/events/manager.py:105`–`:125`, `:270`–`:300`; `kernel/tools/manager.py:200`–`230`, `:460`–`520` (четвёртая копия, §7.1).

**Вердикт нужен на вопрос**: допустим ли в ядре сервисный класс реестра, используемый композицией (поле менеджера), — не наследование и не `KernelSubsystem`. Предложение: `kernel/registry.py::PublishedRegistry` — `ReadWriteDict` + опубликованный словарь-снимок (`view`), `try_add`/`try_remove`/`publish`, ничего о событиях и владельцах. И одна функция эмита пары производных событий реестра с контрактом «вето → ошибка регистрации класса, переданного вызывающим» (предложение: `kernel/events/registry_events.py::emit_registry_operation(events, event, payload_factory, error_class, what)`).

**Без вердикта** делается минимум: унифицируются контракты четырёх копий (акты, правила, события, тулы) — `_emit_registry` у актов и движка возвращает одно и то же (ничего) и оба проверяют `has_subscribers` перед сборкой нагрузки; `*_all_of_atomic` у актов, событий и движка — одно оповещение на модуль с перечнем снятого (первые 10 имён и число), код оповещения — по каталогу событий (`events_catalog_scopes` / реестр оповещений, не выдумывать). Contract-тест: при выгрузке модуля с 3 актами, 2 подписками, 2 утверждениями и 2 тулами — ровно четыре оповещения `WARNING` (по одному на реестр).

**С вердиктом** — четыре менеджера переводятся на `PublishedRegistry` композицией; наблюдаемое поведение и тесты 1.4/1.5/1.9/1.10 — без правок.

### Этап 8 — тела встроенных актов и сопоставитель шаблонов (F-09, F-04, F-22)
**Читать**: арх 041 §2 (тело без замыканий), `041_builtin` (`fs.*`, `block.*`); навык `acts` §4–§6; `kernel/acts/builtin/fs/__init__.py`, `block/__init__.py` целиком; `kernel/rules/builtin/str_.py:1`–`110`; `kernel/acts/manager.py:332`–`350`; `kernel/lib/wildcards.py` целиком (заведён 1.10 — готовое место, §7.2 F-22); `kernel/acts/scope.py`; плашка п.5.

**Тесты до кода**:
1. `tests/contract/kernel/acts_manager/test_builtin_shared_helpers.py`: `fs.file.write` с `overwrite=False` на существующий файл и `block.write.begin` на занятый путь дают ошибку одного класса с одинаково построенным текстом (общий `diag`); окно чтения `block.read.next` и `fs.binary.stream_read.next` на одном файле дают одинаковые байты при одинаковом окне.
2. `tests/unit/kernel/test_wildcards.py` (если у либы уже есть тест 1.10 — дополнить его): таблица «текст, шаблон, регистр → результат» — объединение существующих unit-тестов `wildcard_match` из `test_rules_units.py` и тестов `wildcards.matches`; расхождения семантики двух сопоставителей (регистр, пустой шаблон, экранирование) — в отчёт до правки, не сглаживать молча; `kernel_find_acts_atomic('sys.time.*')` даёт тот же набор, что до правки (снимок имён до правки — в тесте как константа).
3. Гейт «регексов в теле утверждения нет» по-прежнему зелёный на `str.matches_wildcard` (либа без `re`).

**Правка**:
- F-09: общий модуль помощников тел под `kernel/acts/builtin/` (предложение: `_shared.py`): `check_path`, `check_bytes`, `diag(error, path)` (объединение — с веткой `FileExistsError`), `deadline_sanity(seconds)`, `open_at(path, offset)`, `read_window(path, offset, length)`. `fs` и `block` импортируют; тела остаются функциями без замыканий (импорт модуля — не замыкание; гейт `_check_body` проверяет `__closure__` и `co_freevars` — они пусты). Реестр правил линтера: `kernel/acts/builtin/` уже узаконенная область для `time`/`os`.
- F-04/F-22: сопоставитель один — `kernel/lib/wildcards.py` (уже есть; новую либу не заводить). `kernel/rules/builtin/str_.py:50` `wildcard_match` снимается, `str.matches_wildcard` зовёт `wildcards.matches` (параметр `case_sensitive` — через нормализацию обеих строк перед вызовом либо через расширение `matches` с contract-тестом; имя — в «Новые имена»). **8-Б, по вердикту (F-04)**: `kernel_find_acts_atomic` переводится на `wildcards.matches` (`import fnmatch` снимается). Без вердикта — `fnmatch` остаётся с `# CANON-QUESTION: ревью F-04`, а `str_.py` всё равно переводится на либу (это внутри ядра и без вопроса).

**Гейт**: `diff` между помощниками `fs` и `block` невозможен — их нет; `grep -rn "def wildcard_match" kernel` пуст; `grep -rn "fnmatch" kernel` пуст (с вердиктом); тесты 1.5, 1.6, 1.9, 1.10 зелёные.

### Этап 9 — утверждения: `fold` и прозы (F-12)
**Читать**: концепт 040 §6 (нормализация текста); `kernel/lib/text_normalize.py`; `kernel/rules/builtin/_base.py:60`–`80`, `:170`–`180`; `kernel/rules/engine.py:45`–`:70`.

**Тесты до кода**: существующие golden-деревья и unit-тесты `str.*` (регистр, «е=ё») — детектор; добавить тест `fold('Ёж', case_sensitive=False, yo_equals_ye=True) == tn.normalize('Ёж', (('cased', {'mode': 'lower'}), ('replaced_in_order', {'pairs': tn.DEFAULT_YO_PAIRS})))` — фиксирует эквивалентность.

**Правка**: `fold` → композиция `tn.cased` (при `case_sensitive=False` — `casefold`, не `lower`: сохранить нынешнюю семантику, доложить в отчёте расхождение `cased('lower')` ↔ `casefold` как вопрос архитектору) и `tn.replaced_in_order(text, tn.DEFAULT_YO_PAIRS)`; `engine._prose` → `builtin._base.proses` (импорт из `_base` в `engine` не создаёт цикла: `_base` не импортирует `engine`; проверить).

**Гейт**: golden 042 без перегенерации; `grep -n "def _prose\b" kernel/rules/engine.py` пуст.

### Этап 10 — язык системы: одни константы, один откат, общие гейты имени и языков (F-23, F-24, F-25)
**Читать**: арх 044 §2 (описание тула на языках), §7б (банки текстов); арх 042 §3 (проза утверждения на языках), концепт 042 «Обязательный метод прозы»; приложение к ТЗ 1.10 §7 (вердикт о языке системы); `kernel/language.py`, `kernel/rules/model.py:30`–`40`, `:140`–`155`, `:430`–`440`, `:485`–`490`, `kernel/rules/gates.py:98`–`135`, `kernel/tools/gates.py:17`–`58`, `kernel/tools/texts.py`, `kernel/tools/model.py:170`–`190`; `kernel/rules/engine.py:20`–`30`, `:170`–`180`.

**Тесты до кода** (`tests/contract/kernel/tools_manager/test_language_single_source.py`, рядом с `test_language.py`):
1. `kernel.rules.model` не определяет `REQUIRED_LANGUAGES`/`DEFAULT_LANGUAGE` — импортирует из `kernel.language` (тест: `rules.model.DEFAULT_LANGUAGE is language.DEFAULT_LANGUAGE`).
2. Выбор текста из словаря языков — одна функция `kernel.language` с одной цепочкой отката (язык → язык системы → `en` → первый доступный); три потребителя (`texts.pick`, `model.describe`, `Assertion.prose`) дают на одинаковых словарях одинаковый результат при: языке, которого нет; словаре без `en`; пустом словаре. Сегодня `pick` бросает `KeyError` на банке без `en`, остальные откатываются — это расхождение семантики: в отчёт, тест фиксирует выбранное поведение (предложение — откат, как у двоих из трёх; банки ядра всегда несут `en`, так что для них разницы нет).
3. Гейт «идентификатор латиницей, не с цифры, casefold» и гейт «словарь с обязательными языками» — по одной функции в `kernel/lib/` (или `kernel/language.py` для языков); `tools.gates.check_name`/`check_description` и `rules.gates.check_name`/`check_prose` зовут их и добавляют только свою специфику (префикс `kernel_`; сегменты и позитивная форма; тип значения). Ошибки остаются классами своих компонентов (`ToolRegistrationError`, `AssertionRegistrationError`) с прежними текстами — существующие тесты гейтов 1.9 и 1.10 без правок.

**Правка**:
- F-23: `rules/model.py:36`–`38` — снять, импортировать из `kernel.language`; `engine.py:23` — импорт оттуда же.
- F-24: одна функция выбора (предложение: `kernel/language.py::pick_text(bank, language, system_language=None)`); `texts.pick`, `model.describe`, `Assertion.prose` (`rules/model.py:146`–`151`) — её вызовы; для прозы значение — вызываемое, функция отдаёт значение как есть.
- F-25: общие проверки (предложения: `kernel/lib/identifiers_text.py::check_identifier(name, error_class, what) → casefold`, `kernel/language.py::check_language_bank(name, bank, error_class, what, value_check)`); гейты компонентов — тонкие обёртки. Расхождение символьных правил между тулами и утверждениями (посегментность, позитивная форма) — специфика поверх, не в общей функции.

**Гейт**: `grep -rn "DEFAULT_LANGUAGE = \|REQUIRED_LANGUAGES = " kernel` даёт только `kernel/language.py`; `grep -rn "bank\[DEFAULT_LANGUAGE\]\|get(DEFAULT_LANGUAGE)" kernel` пуст; тесты 1.9 и 1.10 (языки, гейты, прозы) зелёные без правок ожиданий.

### Этап 11 — линтеры: четыре правила против повторения находок
**Читать**: навык `linters` целиком; `tools/lint/core.py`, `rules_imports.py`, `rules_placement.py`; `tests/lint/<id>/bad.py|good.py` любого правила как образец; `tools/registries/lint_rules.py`.

**Правила** (каждое — таблица «правило → источник канона → детектор → диагностика», по одному контракт-тесту с `bad.py`/`good.py`):
1. `sync_private_access` — области `kernel/`, `modules/`: обращение к атрибуту с именем из `_items`, `_lock`, `_held`, `_read`, `_write`, `_condition` у значения, не являющегося `self` в классе, объявленном в `sync/` (упрощённый AST-детектор: любой `Attribute` с такими именами, где `value` — не `self`/`cls`; в `sync/` не действует). Источник: арх 006 §5 «составные операции — методами коллекции, никогда замком снаружи».
2. `constant_sanity` — области `sync/`, `kernel/`, `modules/`: аргумент с именем `sanity` (позиционный в известных сигнатурах слоя или ключевой) — лямбда/функция, тело которой — `return True`, либо `lambda: True`. Источник: арх 006 §2 вердикт v26.53-gd.
3. `identity_outside_action_context` — области `kernel/`, `modules/`: выражение `current_module() or <строка>` вне `kernel/action_context.py` и `kernel/notifications.py`; литерал `'kernel'` как правый операнд `or` вне `action_context.py`. Источник: арх 040 §2.1.
4. `foreign_private_access` — область `kernel/`: цепочка из двух приватных имён от `self` — `Attribute(attr=_x, value=Attribute(value=Name(self), attr=_y))`, где `_x` не `__dunder__` (упрощённый AST-детектор; исключения — слой `sync/` и файл, в котором объявлен класс поля `_y`, — для них правило молчит). Ловит `self._activities._registry`, `self._activities._place(...)`, `self._feed._order` (F-16, F-21). Источник: арх 040 §1.1, §3.0; навык `kernel` §9.

**Гейт**: реестр `LINT_RULES.md` перегенерирован; все четыре правила молчат на коде после этапов 1–10 и срабатывают на `bad.py`.

### Этап 12 — навыки: закрепить правило «сначала найди готовое» (по вердикту, руками, по одному месту)
Навыки — регламенты исполнителя (`docs_ru/dev/rules_for_writing_reglaments.md` §1 п.8, п.9в): правки только руками, по одному месту, в форме «как есть» без истории и отрицаний; каждый тезис — с пометкой источника. Ниже — тезисы на вердикт (слой 1 по методологии §7); архитектор режет, исполнитель вписывает утверждённое. Полный план — §4 этого ТЗ.

**Гейт**: после правок перечитать каждый изменённый навык целиком (п.9в: правка в одном месте не должна оставлять противоречие в другом); реестр `GLOSSARY.md` перегенерирован (новые имена этапов 1–8 попали).

### Этап 13 — сдача
- `python tools/update_registries.py`; `python tools/add_license_headers.py --check`; `python tools/lint/run.py`; `python -m tests` на обеих сборках CI.
- Отчёт `docs_ru/dev/TZ/reports/phase1_01_10_review_report.md` по `general-coding` §11 плюс таблица этапа 0 с итоговыми статусами; раздел «Вопросы архитектору» — все «по вердикту», не получившие вердикта, по схеме плашки п.17; раздел «Что нашёл» — новые дубли, замеченные по ходу (не правились).
- Сверить с ревью (разделы 1–3 и 7): ни одна находка А/Б, включая F-21…F-25, не осталась в статусе «открыто» без вопроса архитектору.

## 4. План правок навыков (`.claude/skills/`) — тезисы на вердикт

Цель: сделать так, чтобы исполнитель следующего захода (1.11 и далее) физически не мог не заметить готовый механизм — процедурой, инвентарём, чеклистом, аттракторами и линтером. Формат каждого тезиса: **где** → **что** (одной строкой, как войдёт в текст) → источник.

### 4.1 `general-coding/SKILL.md`
- **§5, новый пункт 5.8 «Сначала найди, потом пиши»** → «Перед любой новой функцией-помощником, классом-обёрткой, циклом ожидания, очередью, пулом, кешем, счётчиком, сравнением значений или выводом идентичности исполнитель делает три поиска и записывает их результат в отчёт: (1) `docs_ru/dev/registries/MECHANISMS.md` — инвентарь готовых механизмов слоя `sync/` и дверей ядра (см. 4.6); (2) греп по `sync/` и `kernel/lib/`, `kernel/tasks.py`, `kernel/action_context.py` по ключевым словам задачи (`drain`, `pool`, `deadline`, `identity`, `defer`, `equal`, `fold`); (3) греп по остальному `kernel/` по тем же словам — если помощник уже есть в соседнем компоненте, он не твой и не его: он переезжает в слой, которому принадлежит (§5.3), с contract-тестом, и оба компонента его импортируют. Второй экземпляр помощника в кодовой базе — дефект, а не удобство.» Источник: арх 006 §5 («каждый самописный словарь под локом — своя порция багов»), навык `kernel` §9 («дублирующих списков „для удобства" не бывает»).
- **§5.8, второй абзац** → «Механизм принадлежит слою, который о нём знает меньше всего: ожидание, пул, очередь, вычерпывание — слой `sync/`; идентичность и кадры — `kernel/action_context.py`; постановка задач и сигнал о цикле — `kernel/tasks.py`; чистые алгоритмы над данными (повторения, нормализация, сравнение значений, сопоставление шаблонов) — `kernel/lib/`; тела встроенных актов делят помощники в `kernel/acts/builtin/`. Помощник в теле менеджера — только если ни одному другому компоненту он не нужен по канону.» Источник: `CLAUDE.md` «Где что лежит»; арх 040 §1.1.
- **§9 Аттракторы, пять пунктов** → «**Своя копия „мелкого" помощника** (`_alive`, `_identity`, `_deadline_sanity`, `_drain`, `_publish_view`) „чтобы не тянуть импорт" → импорт из слоя-владельца; мелкость не отменяет второго экземпляра.»; «**Коллекция слоя как голый словарь** — `store._items`, `store._held()` „я же знаю, как она устроена" → только публичные методы; нет метода — вопрос архитектору о расширении слоя, не приватный доступ.»; «**`lambda: True` как `sanity`** „замок держится наносекунды" → `holders_alive_sanity(lock)` или предикат владельца; константный предикат — тот самый `always_wait`, которого не существует.»; «**Второй экземпляр константы/представления** (`'kernel'` в трёх файлах; время строкой в одном месте и `datetime` в другом) → одно определение, один тип.»; «**Нужное есть у соседнего менеджера, но приватное — „позову напрямую, это же ядро“** → публичная функция владельца с постфиксом; приватное чужого менеджера — не API.» Источник: ревью 1.1–1.10 F-05, F-07, F-02, F-17, F-21.
- **§10 Чеклист, пункт 12** → «Для каждого нового помощника, класса и цикла в дифе — строка в отчёте „искал готовое: где, что нашёл"; помощников с существующим аналогом в `sync/`, `kernel/lib/`, `kernel/tasks.py`, `kernel/action_context.py` — ноль.»
- **§11 Отчёт, новый раздел «Готовые механизмы»** → «Что взято готовым (механизм → откуда) и что заведено новым с обоснованием, почему готового не было (греп и реестр — приложить).»
- **§12 Порядок чтения, пункт 6** → «Реестр механизмов `MECHANISMS.md` и код слоя `sync/__init__.py` (таблица имён) — перед кодом любого компонента, даже если компонент „только про данные".»

### 4.2 `kernel/SKILL.md`
- **§3, абзац после «Правила композиции»** → «Чего `KernelSubsystem` не даёт и где это лежит: идентичность вызывающего — `current_identity()` из `kernel/action_context.py`; постановка задач сейчас-или-по-сигналу и автоприцеп цикла — `kernel/tasks.py`; отсоединённый контекст для задач из-под замка — `detached_context()`; чистые алгоритмы — `kernel/lib/`. Менеджер, у которого появился собственный `_identity`, `_pending`, `_spawn` или `_drain`, — уже дублирует ядро.» Источник: арх 040 §1.1, §2.1; этапы 1, 4.
- **§6, дополнение** → «`sanity` замков ядра: для замков сущностей и коллекций — `holders_alive_sanity(lock)` слоя; для операций ядра — `kernel.is_alive`; константа — запрещена (арх 006 §2).»
- **§9, дополнение** → «Реестровый каркас (RW-коллекция, опубликованный снимок, пара производных событий с вето, снятие всего владельца при выгрузке) — один на ядро: <класс/функции по вердикту этапа 6>. Менеджер описывает только гейты и что хранит.» Источник: этап 7 (по вердикту; без вердикта — тезис не вносится).
- **§14 Как тестировать, дополнение** → «Contract-тест „готового механизма": тест проверяет тип поля (`isinstance(x, ObjectPool)`) или отсутствие приватного доступа — это тест канона слоя, а не деталь реализации.»
- **§16 Чеклист, два пункта** → «11. Ни одной копии функций из `MECHANISMS.md` в коде подсистемы.»; «12. Каждый предикат `sanity` — не константа.»
- **§17 Аттракторы, три пункта** → «**Своя очередь „до сигнала о цикле"** → дверь `kernel/tasks.py`.»; «**Свой `_identity()` в менеджере** → `current_identity()`.»; «**Помощник, скопированный из соседнего менеджера** → переезд в слой-владелец, импорт у обоих.»

### 4.3 `sync-primitives/SKILL.md`
- **§5.5, дополнение** → «У очередей слоя есть `drain()` — снимок и очистка одним захватом; цикл `while True: try_dequeue` снаружи — дубль.»
- **§5.4, дополнение (по вердикту этапа 2)** → перечень Interlocked-методов `ConcurrentDict` по ключу и многоключевых операций.
- **§9, дополнение** → «Приватные поля коллекций (`_items`, `_lock`, `_held`) — контракт слоя с самим собой; ядро и модули их не видят. Нет нужного метода — расширение слоя с contract-тестом, не обход.»
- **§13 Аттракторы, два пункта** → «**`store._held()` из ядра „под тем же замком атомарно"** → метод коллекции.»; «**Второй файловый замок „с другим профилем"** → один примитив на назначение; новый — только с вердиктом и записью в таблицу имён.»

### 4.4 `data-units/SKILL.md`
- **§5** → строка о хранилище `Meta` — по вердикту этапа 3 (вариант А: «`Meta` — структура данных со своим замком уровня `LEVEL_META` и словарём; коллекции слоя не оборачивает»; вариант Б: «`Meta` — над `ConcurrentDict` только публичными методами; индекс полулокальных — служебными ключами»).
- **§7, дополнение** → «`Feed` полон для менеджера: индекс, поиск по id, длина, живая выборка — методы; менеджер не берёт `_order`/`_by_id`. Нужен новый доступ — метод `Feed` с тестом, не обращение к полю.»
- **§7, дополнение** → «Поиск по ключу меты — всегда `MessagePredicate` (`COND_EXISTS`/`COND_EQUALS`) и общая траектория; отдельного сравнения значений в менеджере нет — `kernel/lib/values.py`.»
- **§13 Аттракторы, три пункта** → «**Свой цикл по ленте с проверкой меты** → предикат + `_ascend`.»; «**`chunk.id` „на всякий случай" в операции укладки** → id ленивый; обращение к нему — только когда хвост нужен.»; «**Второй сравниватель значений** → `values_equal`.»

### 4.5 `acts-manager/SKILL.md` и `acts/SKILL.md`
- `acts-manager` §«встроенные домены», дополнение → «Помощники тел встроенных доменов (проверка пути, диагностика ошибок ОС, дедлайн-предикат, открытие со смещением, окно чтения) — один модуль под `kernel/acts/builtin/`; домены его импортируют; тело остаётся функцией без замыканий.»
- `acts-manager` §«поиск актов» → «Сопоставление шаблона имени акта — `kernel/lib/wildcards.py` (без `re`).» (по вердикту F-04).
- `acts` аттракторы, пункт → «**Скопировать `_diag`/`_path` из соседнего домена** → импорт общего помощника.»

### 4.5а `kernel/SKILL.md` §9 и `tools/SKILL.md` — по находкам 1.10
- `kernel` §9, дополнение → «Менеджер не читает и не зовёт приватное (`_`) другого менеджера: реестр активностей, укладка сообщения, снос дерева — публичные `kernel_*` функции менеджера-владельца с классом атомарности в имени. Нет нужной функции — она добавляется владельцу с contract-тестом, не вызывается приватная.» Источник: ревью §7 F-21; арх 040 §1.1.
- `kernel` §9, дополнение → «Язык системы, обязательные языки, выбор текста из словаря языков и гейт словаря языков — `kernel/language.py`; второго `DEFAULT_LANGUAGE` в компоненте не бывает.» Источник: ревью §7 F-23–F-25.
- `tools` §«описания», дополнение → «Откат описания на язык системы и на `en` делает `kernel/language.py`, не тело тула и не менеджер.» Источник: F-24.

### 4.6 Новый реестр `docs_ru/dev/registries/MECHANISMS.md` (генерируется, руками не правится)
- Скрипт `tools/registries/mechanisms.py` по контракту `update(root)` оркестратора: собирает из `sync/__init__.py` (`__all__`), `kernel/lib/*.py`, `kernel/tasks.py`, `kernel/action_context.py`, `kernel/atomic.py` (публичные имена без `_`) таблицу «имя → файл → первая строка докстринга»; секции «Ожидание и замки», «Коллекции и очереди», «Потоки и задачи», «Идентичность и контекст», «Алгоритмы над данными», «Помощники тел актов». Обновляется автоматически перед тестами, как остальные реестры (`tools/update_registries.py`). Источник: `CLAUDE.md` «Перед тестами»; рецепт реестров — `tools/registries/libs.py`.
- В `rules_for_writing_reglaments.md` §1 п.1 (правит архитектор) — предложение: в состав ТЗ-пакета захода (методология §1) добавить пункт «(7) инвентарь готовых механизмов, которые заход обязан использовать, — выписка из `MECHANISMS.md` по ключевым словам компонента».

### 4.7 `linters/SKILL.md`
- §«стоковые линтеры», дополнение → четыре правила этапа 11 с источниками канона.

## 5. Что в этом заходе не делается (границы)
- Вопросы F-17 (представление времени), F-18 (место генератора случайности), F-11 (`FileLock`), F-04 (`fnmatch`), F-08 (каркас реестра), F-02 (вариант) — только по вердикту; до него — `# CANON-QUESTION` и отчёт.
- F-19 (ленивое создание с безобидной гонкой) и F-20 (обвязка «акты по именам») — не трогать: два-три места, помощника слоя пока не заслуживают; доложить в отчёте как «наблюдение».
- Никаких правок `docs_ru/canon/`; никаких правок тестов заходов 1.1–1.10 кроме переноса тестов, проверявших приватный контракт (с докладом).
- Заход 1.11 (мультимодальный менеджер) не начинается в этой ветке; после ревизии ТЗ 1.11 дополняется ссылкой на `MECHANISMS.md`, на дверь задач (этап 4), на публичный контракт комнат (этап 6) и на `kernel/language.py` (этап 10).
- Поведение менеджера тулов (протокол исполнения, комнаты, таймауты, области актов) не меняется: ревизия 1.10 — только перевод на готовые механизмы и публичные функции; contract-тесты `tests/contract/kernel/tools_manager/` — детектор регрессии без правок ожиданий.

## 6. Чеклист «перед сдачей»
1. `CURRENT.toml`: `area = "kernel"`, `tz = "phase1_01_10_review_tz"`.
2. Contract-тесты каждого этапа закоммичены ДО кода этапа; падали до правки; проходят после; ожидания тестов 1.1–1.10 не правились (исключения — с докладом).
3. Таблица «находка → этап → статус» заполнена; ни одной А/Б без статуса «сделано» или «вопрос архитектору».
4. Линтеры зелёные, включая четыре новых правила; `LINT_RULES.md`, `GLOSSARY.md`, `MECHANISMS.md` перегенерированы; SPDX везде; `python -m tests` зелёный на обеих сборках.
5. Ни одного `current_module() or` вне `action_context.py`/`notifications.py`; ни одного `_items`/`_held()` вне `sync/` (и вне `Meta` при варианте А); ни одного `def _alive(): return True`; ни одного `loop_auto_attached` вне `kernel/tasks.py`; ни одного `_activities._` в `kernel/tools/`; ни одного `def wildcard_match`; `DEFAULT_LANGUAGE` определён один раз.
6. Навыки: правки только утверждённых тезисов §4, руками, по одному месту; каждый изменённый навык перечитан целиком.
7. Отчёт по `general-coding` §11 + раздел «Готовые механизмы»; вопросы — по схеме плашки п.17.

## 7. Аттракторы этого захода (сверх аттракторов навыков)
- **«Раз я в этом файле — причешу заодно»** → §5.4: диф этапа — только находка этапа.
- **Заменить дубль третьей копией «общего» помощника в удобном месте** (например, `values_equal` в `activities/`) → слой-владелец по §4.1 второму абзацу.
- **Починить упавший старый тест правкой ожидания** → диагноз §5.1; тест — детектор регрессии.
- **Исполнить этап «по вердикту» по собственному выбору варианта** → вердикта нет — этап пропущен, вопрос в отчёте.
- **Написать `MECHANISMS.md` руками** → только генератором; руками правится скрипт.
- **Сделать чужой приватный метод публичным простым снятием подчёркивания** → публичная функция ядра несёт постфикс класса атомарности и проходит второй рубеж `KernelSubsystem.__init_subclass__`; переименование без объявления класса — не публикация.
- **Довести до половины** (завести либу `wildcards`, оставить старые копии; завести `kernel/language.py`, оставить константы в `rules`) → механизм переехал только когда старых экземпляров ноль; гейт этапа — греп.
