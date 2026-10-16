<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода: фаза 1, заход 6 — менеджер блоков (010 §4–§5, 040 §6.2, 041_builtin «block»)

ТЗ: `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md`. Маркер: `area = "kernel"`, `tz = "TZ_phase1_06_block_manager"`.
Порядок работы — по ТЗ: §0 прочитан в указанном порядке (плюс исследование `design/research_block_manager_memory_management.md`
и материалы «чистой комнаты» — пересказы лицензированных источников, ни строки чужого кода); перед кодом написана и
согласована с архитектором проектная записка `docs_ru/design/design_block_manager.md` (двенадцать вопросов → вердикты в
её §7; уточнения реализации — §7а); в слой примитивов добавлен таймер (`AsyncPeriodicTimer`, отдельный коммит);
contract-тесты §3 (одиннадцать групп плюс сборка) закоммичены ДО кода (коммит «1.6: contract-тесты менеджера блоков
(до кода)»); затем код, unit-тесты, наблюдатели файлов (в конце захода — по вердикту 6), soak, навыки, отчёт.

## Сделано
- `sync/timers.py` — `AsyncPeriodicTimer(period, callback, name=, sanity=, quantum=, on_error=)`: `start(loop, spawn=)`,
  `poke()` (побудка из любого потока), `stop()`; ожидание периода квантами с `sanity` между ними; вызовы не
  накладываются; исключение обратного вызова — в `on_error`; `sanity` = «нет» останавливает сам. `AsyncAutoResetEvent.try_wait_for(timeout)`
  — одна ступень Правила 3 наружу, на ней стоит таймер. Экспорт в `sync/__init__.py`, строка в таблице имён.
- `kernel/settings.py` — 21 настройка менеджера блоков таблицей `BLOCK_SETTING_SPECS` (дефолты концепта, физика
  комментарием, проверки: пороги, проценты, взаимные условия «шапка ≤ порог», «гистерезис < цель»).
- `kernel/blocks/model.py` — `Header` / `FullBody` (без `__eq__`: CompareExchange по тождеству), `FixedStorage`
  (хранилище, которое не меняется никогда, с тем же API чтения), `NOT_IN_RAM` (ложный, не `None`, не пустые байты),
  `FileBacking(kind, path, fingerprint, hashes, talon)`, `TemperatureOutcome(accepted, changed, reason)`,
  `FileUse(used, kind, keys)`, `SwapState`, `CycleReport`; константы категорий, температур, видов файла.
- `kernel/blocks/block.py` — `ByteBlock` (один класс на три категории; `_storage` — `Atomic` у меняющих температуру и у
  вечно холодного из байт до записи в своп, иначе `FixedStorage`; `_reads` только у меняющих; флаг «ошибочный» —
  взвести можно, снять нельзя (метода нет); мутации полей — под ленивым `ReadWriteLock` уровня `LEVEL_BLOCK` = 15;
  свойства наружу `key/size/header_size/category/is_hot/is_corrupted/corruption_reason`; `debug_snapshot()`), `Slot`
  (учётная запись: слабая ссылка с обратным вызовом, статистика присутствия, отсрочки, лимит предупреждений).
- `kernel/blocks/policy.py` — чистая политика такта: старение (`age`: чтения такта → один бит присутствия, маска 64
  тактов, `popcount` по последним 8), `is_proven` (≥ 2 тактов), пороги `min(% ОЗУ, абсолют)`, порядок охлаждения
  (испытуемые → давние → редкие → крупные) и нагрева (частые → свежие → мелкие), планы до цели и до «цель − гистерезис»,
  куски хеша (`chunk_span`, `crc_table` на `zlib.crc32`), отсрочка после сбоя.
- `kernel/blocks/manager.py` — `KernelBlockManager`: реестры `_slots/_links/_swaps/_reading` (`ReadWriteDict`),
  надгробия голым `deque` (обратный вызов сборщика не берёт ни одного замка), `_load` и счётчики `Atomic`;
  создание из байт (`kernel_create_block_from_bytes_atomic`; категория по размеру; вечно холодный — своп фоновой
  операцией при рождении; своп выключен → `refuse`/`keep_hot`), из файла (`kernel_create_block_from_file_async`: больше
  порога → ссылка через `block.link` без копирования, шапка и при включённом хеше таблица кусков читаются окнами,
  отпечаток до/после; меньше — копия через `block.read.*` с регистрацией пути в «читается», по просьбе — сразу холодная;
  своп-файл — `BlockSourceError`); просьба сменить температуру (`kernel_request_temperature_async` → решение под замком
  `kernel_decide_temperature_atomic`: отказы честные, операция одна на блок, второй просящий присоединяется, встречная
  просьба — отказ; операция — задача ядра; охлаждение пишет своп временным файлом с атомарной заменой, двойник цел —
  без записи, изменён — перезапись с WARNING; нагрев — окна `block.warm` в `bytearray`, хеши кусков, отпечаток до/после,
  рваное тело не ставится никогда; переключение — `kernel_commit_block_temperature_atomic` CompareExchange под
  `KernelLock`); чтение (`kernel_try_read_block_atomic` под `KernelLock`: границы, флаг до/после с реакцией, readonly
  `memoryview` на тело или шапку либо `NOT_IN_RAM`, инкремент статистики; `kernel_read_block_async`: начинается с
  синхронного, затем файл окнами `block.read.*`, отпечаток до/после, хеш задетых кусков, недобор → `BlockReadError`,
  отмена штатная, `finish` в `finally`); флаг (`kernel_mark_block_corrupted_atomic`, WARNING `blocks.corrupted`;
  `warn` — предупреждение о чтении не чаще N на блок за такт; `raise` — исключение у обоих чтений; переклассификация
  ошибочного в вечно холодный при `warn` и размере файла > порога — `kernel_reclassify_block_atomic`, INFO);
  ответ файловым актам (`kernel_is_file_used_by_block_atomic`, `kernel_check_file_access_atomic`); удержание записей
  свопа для снимков (`kernel_hold_swap_files_atomic` / `kernel_release_swap_files_atomic`); фоновый такт
  (`AsyncPeriodicTimer`, побудки при рождении выше цели и при чтении холодного проверенного ниже полосы; явный
  `kernel_run_swap_cycle_async`): надгробия → ОЗУ актом `sys.memory.info` и пороги → план в пуле (старение только при
  нагрузке выше порога включения или при наличии холодных меняющих) → принудительный своп вечно холодных из байт →
  охлаждения до цели → нагревы проверенных до «цель − гистерезис» → события наблюдателя (`block.watch.next`, сверка
  отпечатков, WARNING `blocks.file_changed`, по настройке — пометка) → своп ошибочных при `raise` выбрасывается →
  бюджет двойников; `kernel_get_swap_state_atomic`, `debug_snapshot`; завершение — надгробия синхронными актами, локи
  ссылок сняты, своп-файлы живых блоков остаются.
- `kernel/acts/builtin/block/__init__.py` — 16 приватных голых актов домена `block`: `block.stat` (атомарный),
  `block.read.begin/next/finish` (finish — синхронный ради `finally`), `block.write.begin/next/finish` (временный файл,
  `fsync`, `os.replace`; `final_path=None` — отмена), `block.warm`, `block.link` (Windows — `CreateFileW` с
  разделением «только чтение»; POSIX — разделяемый `flock` по настройке), `block.unlink`, `block.delete`,
  `block.watch.begin/add/remove/next/finish`. Живые дескрипторы и наблюдатели — в карантине ядра под талонами.
- `kernel/acts/builtin/block/watchers/` — `FileSystemWatcherBase` (`add/remove/drain/close`, схлопывание повторов,
  «пересканировать всё»), `PollingWatcher` (опрос отпечатков), `linux.py` `InotifyWatcher` (inotify через ctypes,
  поток чтения квантами, переполнение очереди → пересканировать), `bsd.py` `KqueueWatcher` (`select.kqueue`, VNODE),
  `windows.py` `DirectoryChangesWatcher` (`ReadDirectoryChangesW` через ctypes, поток на каталог, отмена `CancelIoEx`);
  `create()` выбирает по ОС и откатывается на опрос; потоки закрывают дескрипторы сами (закрытие зовётся и из потока
  цикла — ждать поток там нельзя).
- `kernel/acts/builtin/sys/__init__.py` — `sys.memory.info` (атомарный публичный): Linux — `/proc/meminfo`
  (всего, доступно), Windows — `GlobalMemoryStatusEx`, прочие POSIX — `sysconf`; неизвестное — `None`.
- `kernel/acts/builtin/fs/__init__.py` — акты, трогающие содержимое файлов (16 имён + их `_async`-двойники),
  регистрируются обёрнутыми: обёртка `_guard` (замыкание над ядром через `functools.partial` — внутренняя среда)
  спрашивает `kernel_check_file_access_atomic`, затем `call_body`; метаданные и папки — голые. `ACTS(kernel)` у всех
  поставщиков; `providers.PROVIDERS = (sys, fs, block)`; менеджер актов передаёт ядро.
- `kernel/kernel.py` — `SUBSYSTEMS += ('blocks', KernelBlockManager)` после событий; свойство `Kernel.blocks`.
- `kernel/atomic.py` — `detached_context()`: копия контекста без флагов замка/обработчика для задач, поставленных
  из-под `KernelLock`. `kernel/events/manager.py` — асинхронная фаза эмита использует его (см. «Что нашёл»).
- `sync/threads.py` — внутренний замок пула потоков без проверки этажей (см. «Что нашёл»).
- Навыки приведены к коду: `block-manager` (§7 имена функций, §8 реализация политики, §9 состав актов, §10 замки,
  §11 настройки и оповещения), `kernel` §3 (порядок старта, менеджер блоков четвёртым), `acts-manager` §11
  (`ACTS(kernel)`, обёрнутые `fs.*`), `sync-primitives` §5.3 (таймер, `try_wait_for`). Канон не тронут.
- Записка `design_block_manager.md` дополнена §7а «Что уточнилось при реализации».

## Не сделано
- `mmap` для холодных блоков (концепт 010 «можно задействовать»; записка §1.3 — сознательно не в 1.6).
- Адаптация порогов по доле повторных загрузок (записка §1.2 п.8: только диагностика `cold_reads`).
- Чтение настроек менеджера из `global_settings.toml` — вместе с `main` (заход 070); пока — конструктор `KernelSettings`.
- Интеграция со снимками (заход 15): интерфейс удержания есть; восстановление блока из blob — по вердикту через
  `kernel_create_block_from_file_async` с рекомендацией температуры (вопрос 3), функция уже умеет рождать холодный
  блок потоком без подъёма тела в ОЗУ; сама загрузка снимка — заход 15.
- Чанк как обёртка блока (заход 7): блок наружу не отдаётся, свойства для чанка готовы.
- Наблюдатели macOS/BSD и Windows написаны по пересказам документации, но исполнены не были (нет таких машин);
  на Linux проверены inotify и опрос; при любом отказе нативного — опрос.
- Лок файла-ссылки на Windows (`CreateFileW`) — та же оговорка: код есть, прогона на Windows нет.
- Профиль чтения под замком снят вручную (ниже), contract-теста профиля нет (замер времени в CI ненадёжен).

## Вопросы архитектору
Все четыре вопроса первой сдачи обсуждены с архитектором и закрыты вердиктами (записка `design_block_manager.md`
§7а, абзац «Вердикты архитектора по вопросам отчёта»); код приведён к ним. Открытых вопросов нет.

1. **Относительные пути в файловых актах** — вердикт: акты `fs.*` относительные пути не разрешают (лента
   виртуализируется через `/mnt/`, относительный путь остаётся относительным); приведение к рабочему каталогу — этажом
   выше (тулы модуля файлов, safe_shell, Typhon). Менеджер проверяет только абсолютные пути; правок кода нет,
   зафиксировано в навыке `block-manager` §7.
2. **Двойное копирование тела при создании блока из файла** — вердикт: минимум копирований. Сделано: горячая копия и
   нагрев — одно чтение на всё тело, `bytes` из акта становится хранилищем без промежуточного массива (одна копия в
   ОЗУ — клон границы акта, это канон); холодная копия по просьбе рождается холодной, тело течёт файл → своп окнами,
   в ОЗУ не поднимается. Новый акт не понадобился (`block.warm` читает произвольный диапазон одним вызовом); добавлена
   валидация `block_max_read_bytes ≥ block_always_cold_threshold`.
3. **Загрузка холодного блока при восстановлении снимка** — вердикт: blob-файл хранилища снимков (090) — обычный
   источник для `kernel_create_block_from_file_async` с рекомендацией температуры на момент снимка; менеджер решает
   заново, тело копируется в ОЗУ или в новый своп, blob остаётся хранилищу снимков. Отдельная функция «из свопа» не
   нужна. Внесено архитектором в канон (арх 010 §9, 040 §6.2, концепт 010, арх 090 §6): случай «blob больше текущего
   порога вечной холодности» — глобальная настройка ядра у загрузчика снимков (`refuse` / `flag` по умолчанию /
   `link`), менеджер блоков для неё готов как есть (ссылка + `kernel_mark_block_corrupted_atomic`); хранилище перед
   смертью спрашивает `kernel_is_file_used_by_block_atomic` по каждому своему файлу (заход 15).
4. **Потолок наблюдений** — вердикт и реализация: `block_watch_limit` (512, свопы и ссылки вместе), ссылка вытесняет
   своп-наблюдение, вытеснять нечего — `block_watch_exhausted_reaction` (`ignore`/`warn`/`raise`, по умолчанию `warn`),
   своп сверх потолка — молча.

## Что нашёл в канонах
- Концепт 010 «Блок байт»: «если у блока стоит флаг ошибки, **любое** обращение к его содержимому должно выбрасывать
  исключение» — расходится с арх 010 §4 и концептом ниже («реакция настраивается: `warn` по умолчанию — чтение с
  предупреждением»). Реализовано по арх 010 §4 (`warn`/`raise`). Предлагаю поправить фразу концепта.
- Концепт 010, арх 010 §4, арх 040 §6.2: куски хеша «16 МБ» — вердикт 4: **4 МиБ**. Три места для правки.
- Арх 010 §4–§5: «проверка температуры и выбор пути чтения атомарны под RW-локом блока» — вердикты 2 и 5: путь чтения
  замок блока не берёт, атомарность даёт `KernelLock` (чтение — атомарная операция), замок блока — только мутации
  полей. Предлагаю текст: «чтение — атомарная операция ядра; переключение хранилища — CompareExchange под тем же
  замком ядра, поэтому гонки „охладили между проверкой и чтением“ нет; RW-замок блока охраняет мутации его полей».
- Арх 010 §5: результат чтения «ссылка на неизменяемые байты / копия» — вердикт 2: всегда readonly `memoryview`
  (ссылка без копирования у горячего и шапки; над свежими байтами у холодного). Уточнить формулировку.
- Арх 040 §1.1 и арх 050 §1 («менеджер событий стартует четвёртым») — менеджер блоков теперь пятый:
  `lock → acts → notifications → events → blocks` (вердикт 11). Дописать в порядок старта.
- Арх 041_builtin «sys»: в составе, который ядро регистрирует с порога, нет `sys.memory.info` (вердикт 3) — дописать.
  «block»: `block.watch` реализован пятёркой `block.watch.begin/add/remove/next/finish`; `block.read.finish` —
  синхронный (ради `finally` при отмене); `block.write.finish(talon, final_path|None)`. Дописать состав.
- Арх 041_builtin «fs» и арх 041 §11: файловые акты ядра, трогающие содержимое, — обёрнутые (вердикт 7); каталог
  об этом не говорит. Дописать одной фразой: «акты содержимого — обёрнутые: обёртка спрашивает менеджер блоков».
- Навык `kernel` §3 перечислял менеджер блоков дважды (до и после событий) — исправлен (навык, не канон).
- Дефект захода 1.4 (менеджер событий): задача асинхронного обработчика получала копию контекста С флагом
  `in_atomic_operation`, если эмит был из-под замка, — любой акт из такого обработчика упал бы на гейте З-10.
  Подтверждено прогоном, исправлено (`detached_context()`), contract-тест
  `test_async_handler_spawned_from_under_the_lock_is_not_under_the_lock` падал до правки.
- Дефект захода 1.1 (слой примитивов): внутренний замок пула потоков проверял этажи — `run_blocking` из корутины,
  столкнувшись с воркером на этом замке (микросекунды), бросал `FloorViolationError` в `verbose`; поймано
  soak-тестом менеджера. Исправлено (`floor_check=False`, как у замков коллекций), contract-тест
  `test_run_blocking_under_contention_never_trips_the_floor_check`.

## Новые имена
- Функции ядра (API менеджера): `kernel_create_block_from_bytes_atomic`, `kernel_create_block_from_file_async`,
  `kernel_request_temperature_async`, `kernel_is_file_used_by_block_atomic`, `kernel_check_file_access_atomic`,
  `kernel_try_read_block_atomic`, `kernel_read_block_async`, `kernel_mark_block_corrupted_atomic`,
  `kernel_hold_swap_files_atomic`, `kernel_release_swap_files_atomic`, `kernel_run_swap_cycle_async`,
  `kernel_get_swap_state_atomic`; внутренние шаги: `kernel_decide_temperature_atomic`,
  `kernel_commit_block_temperature_atomic`, `kernel_account_cold_read_atomic`, `kernel_register_link_block_atomic`,
  `kernel_register_cold_block_atomic`, `kernel_adopt_block_atomic`, `kernel_index_block_file_atomic`,
  `kernel_reclassify_block_atomic`; `Kernel.blocks`; `detached_context`.
- Классы: `KernelBlockManager`, `ByteBlock`, `Slot`, `Header`, `FullBody`, `FixedStorage`, `FileBacking`,
  `TemperatureOutcome`, `FileUse`, `SwapState`, `CycleReport`, `NOT_IN_RAM`; ошибки `BlockError`, `BlockRangeError`,
  `BlockCorruptedError`, `BlockCategoryError`, `BlockSourceError`, `BlockStateError`, `BlockReadError`,
  `BlockSwapFileError`, `BlockLinkedFileError`, `BlockWatchLimitError`; `AsyncPeriodicTimer`; `FileSystemWatcherBase`, `PollingWatcher`,
  `InotifyWatcher`, `KqueueWatcher`, `DirectoryChangesWatcher`; `LEVEL_BLOCK`.
- Акты: `block.stat`, `block.read.begin/next/finish`, `block.write.begin/next/finish`, `block.warm`, `block.link`,
  `block.unlink`, `block.delete`, `block.watch.begin/add/remove/next/finish`; `sys.memory.info`.
- Настройки: `block_header_size`, `block_always_cold_threshold`, `block_swap_start_percent`, `block_swap_start_bytes`,
  `block_swap_target_percent`, `block_swap_target_bytes`, `block_swap_hysteresis_percent`, `block_swap_hysteresis_bytes`,
  `block_swap_period`, `block_corrupted_reaction`, `block_corrupted_warnings_per_tick`, `block_hash_check`,
  `block_hash_max_size`, `block_chunk_size`, `block_max_read_bytes`, `block_swap_dir`, `block_no_swap_policy`,
  `block_swap_twin_budget`, `block_linked_file_write`, `block_watch_marks_corrupted`, `block_link_shared_lock`,
  `block_watch_limit`, `block_watch_exhausted_reaction`.
- Оповещения `blocks.*`: `corrupted` (WARNING), `read_of_corrupted` (WARNING), `reclassified` (INFO),
  `corrupted_swap_dropped` (INFO), `swap_twin_changed` (WARNING), `swap_failed` (ERROR), `warm_failed` (ERROR),
  `swap_disabled` (WARNING), `no_swap_kept_hot` (WARNING), `ram_unknown` (WARNING), `file_changed` (WARNING),
  `linked_file_write` (WARNING), `watch_failed` (WARNING), `watch_limit` (WARNING), `invariant` (ERROR),
  `cleanup_failed` (WARNING), `cycle_failed` (ERROR).
- Прочее: `AsyncAutoResetEvent.try_wait_for`; `ACTS(kernel)` у поставщиков; `GUARDED` (таблица обёрнутых `fs.*`).

## Тесты
- Contract (`tests/contract/kernel/block_manager/`, 70 тестов, 12 файлов; после вердиктов добавлены: одно чтение
  на горячую копию и поток файл → своп без ОЗУ для холодной, недописанный своп при изменившемся источнике удаляется,
  потолок наблюдений с вытеснением, три реакции на исчерпание): сборка и приватность (`test_assembly`),
  категории (`test_categories`), температура и Ошибка 2 (`test_temperature`: чтения под задержанным охлаждением —
  латентность < 50 мс при задержке окна 200 мс, представление живёт после переключения, single-flight, встречная
  просьба), флаг/отпечаток/переклассификация (`test_corrupted_flag`), чтение и отмена (`test_reading`), кусочный хеш
  (`test_chunk_hash`, включая подмену байт с сохранением размера и времени — ловит только хеш), политика свопа
  (`test_swap_policy`: включение статистики, охлаждение до цели, мёртвая зона, нагрев самого читаемого, скан — один
  бит, испытуемые первыми, двойник, бюджет двойников), `fs.*` (`test_fs_integration`), финализатор и удержание
  (`test_finalizer`), наблюдение и потолок наблюдений (`test_watch`), стресс 32 потока (`test_stress`).
  Слой примитивов: `tests/contract/sync/test_timers.py` (9), `test_threads.py` +1. События: `test_async_phase.py` +1.
- Unit (`tests/unit/kernel/test_blocks_units.py`, 15): старение, история, пороги, порядки, планы, куски и crc,
  модель, настройки и их проверки, наблюдатели (опрос; нативный или запасной).
- Soak (`tests/soak/kernel/test_blocks_stress.py`, под `--slow`, 2): 64 читателя × 16 блоков × 12 раундов смен
  температуры и тактов у цели — ни одного порванного чтения, нагрузка у цели; 200 холостых тактов — ни одного
  переключения (дребезга нет), смерть всех блоков → надгробия убраны, каталог свопа пуст.
- Падали до правки и чинились в коде: `block.watch.add` из-под замка (гейт З-10) → подписка вынесена из атомарной
  регистрации; пустой диапазон отдавал `NOT_IN_RAM`; ошибочный своп-файл мешал нагреву двойника (перезапись);
  наблюдатель ждал свой поток из потока цикла (`FloorViolationError`) → поток закрывает дескриптор сам; такт,
  разбуженный перед завершением ядра, шумел `cycle_failed` → проверка живости; менеджер событий и пул слоя —
  выше.
- После вердиктов CI (3.11, двухъядерный раннер) поймал латентность чтения 51 мс при пороге 50 мс в тесте «чтения не
  ждут охлаждение»: это не ожидание (Ошибка 2 дала бы целое окно, 200 мс), а шум планировщика ОС при четырёх
  читателях без пауз; порог теперь — половина задержки окна (100 мс), читатели уступают GIL, как в soak. Там же в
  логе — вторичная ошибка уборки при завершении ядра: задача охлаждения, отменённая на середине записи свопа, из
  `finally` звала акт отмены записи, а актов у менеджера уже нет; уборка после завершения теперь пропускается
  (`_cleanup_act`), исходная причина (отмена) не подменяется.
- Падали из-за ошибок самих тестов и правились в тестах: присутствие при рождении (решено: такт рождения — не
  присутствие, блок, рождённый холодным, не доказывает нужность одним чтением); ожидание, что такты в стрессе не
  греют проверенные блоки (греют — так и задумано); диапазон за пределом блока; `join` потоков из корутины (нужен
  `result_async`); имена вида `_corrupted_count` под слишком широкий поиск «метода снятия»; размер блока в soak
  выше порога вечной холодности.
- Профиль (песочница CI, 3.11, режим `minimal`): `kernel_try_read_block_atomic` горячего меняющего блока —
  9,7 мкс на чтение (шапка холодного — столько же, вечно горячий — 8,7 мкс), в режиме `off`; 23 мкс в `minimal` (сторож удержания замка меряет двумя актами часов на каждую атомарную операцию). Это цена атомарной операции ядра как таковой (декоратор: захват `KernelLock`, флаги, кадр контекста), не менеджера: само тело чтения — доли микросекунды. Чтение 4 КиБ из свопа асинхронно (два `block.stat`, тройка `block.read.*`, пул потоков) — 0,66 мс.
- `python -m tests` — 408 зелёных (3.11); soak под `--slow` — 2 зелёных; `python tools/lint/run.py` — 0 нарушений; заголовки и печать канона — чисто.

## Чеклист
1. `CURRENT.toml` — `area = "kernel"`, `tz = "TZ_phase1_06_block_manager"` — да.
2. Contract-тесты §3 до кода отдельным коммитом; зелёные; падавшие чинились в коде (ошибки самих тестов перечислены
   выше) — да.
3. Чеклист `block-manager` §15: блок наружу не отдаётся (ядро говорит с менеджером функциями §7; чанк — заход 7) —
   да; три категории — один класс, отказы честные — да; температура — тип хранилища, CompareExchange, шапка — копия —
   да; флаг взвести можно, снять нельзя, реакция — настройка — да; отпечаток до и после каждого чтения из файла и при
   нагреве, хеш файла целиком не считается, кусочный — по настройке с потолком — да; весь диск через `block.*`, своп
   закрыт для `fs.*`, ссылка на своп запрещена — да; четыре исхода у обоих чтений, async начинается с sync, отмена —
   да; пороги, частота, цель, гистерезис, реакция, хеш — настройки с дефолтами концепта — да; финализатор — только
   надгробие, лок и файл убирает такт — да; тесты §13 включая стресс и soak — да. Чеклисты `kernel` §16 и
   `general-coding` §10 — пройдены (каждая `*_atomic` через декоратор; коллекции — RW-структуры или голый `deque`
   там, где замок запрещён физикой; иерархия `KernelLock → реестр → замок блока`; callable в `*_atomic` не
   исполняются — фабрики коллекций слоя под их замками; итераторов наружу нет).
4. Сторонних импортов нет; голых `threading`/`asyncio`-примитивов вне `sync/` нет; `open`/`os`/`ctypes`/`select`/
   `fcntl` — только в `kernel/acts/builtin/`; линтеры зелёные; SPDX везде; `python -m tests` зелёный на 3.11
   локально, 3.13t — CI.
5. Расхождения — в «Вопросах архитектору» и «Что нашёл в канонах».
6. Отчёт — этот файл.
