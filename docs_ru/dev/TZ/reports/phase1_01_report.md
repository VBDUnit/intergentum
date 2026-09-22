<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода: фаза 1, заход 01 — слой примитивов синхронизации `sync/`

Исполнитель: Claude (Claude Code). Основание: `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_01_sync_primitives.md`.
Формат — `general-coding` §11. Область захода — `kernel` (`docs_ru/dev/TZ/CURRENT.toml`). Порядок работы —
по ТЗ §0 (документы в указанном порядке) → contract-тесты §3 отдельным коммитом ДО кода → код → unit и
стресс → прогон `python -m tests` на 3.11 и 3.13 (GIL; свободно-поточной сборки в контейнере нет — она в
матрице CI).

## Сделано

**Пакет `sync/` — весь состав навыка §5 и арх `006` §3–§6а.**
- `sync/settings.py` — `SyncSettings` (неизменяемый): `spin` (по сборке через `getattr(sys, '_is_gil_enabled',
  …)`, 0 под GIL / 32 без), `quantum` 100 мс, `heavy_quantum` 1 с, `debug` `off|minimal|verbose`,
  `thread_pool_max` 64, `history` 16; `configure()`/`current()`. Файлов слой не читает.
- `sync/errors.py` — `SyncError`, `WaitExhaustedError` (поля `primitive_name`, `elapsed`, `quanta`, `holder`),
  `DeadHolderError`, `LockHierarchyError`, `DeadlockCycleError` (поле `cycle`), `FloorViolationError`,
  `LockUpgradeError`, `SemaphoreOverflowError`.
- `sync/context.py` — `current_operation: ContextVar` — имя операции ядра, которое ядро (заход 1.3) кладёт,
  а слой читает в подпись держателя.
- `sync/base.py` — `SpinWait` (лестница `sched_yield` → `sleep(0)` → `sleep(1 мс)`), `WaitablePrimitive` с
  ЕДИНСТВЕННЫМ циклом Правила 3 `_wait(sanity, quantum, try_once, …)`: `sanity` обязателен и вызываем
  (иначе `TypeError`), квант из настроек, Slim-фаза `spin`, debug-проверка этажей (`asyncio._get_running_loop()`
  в потоке — `FloorViolationError`), ребро графа ожидания в `verbose`, ошибка с именем/временем/квантами/
  держателем; `_on_acquired`/`_on_released` — сторож иерархии, «кто последний захватил», история в `verbose`
  (`sys._getframe` — откуда, `monotonic` — когда); `debug_snapshot()`; `AsyncWaitablePrimitive` с тем же
  циклом в `async def`; `_AsyncWaiters` (futures + `call_later`, без `wait_for`); уровни `LEVEL_KERNEL_LOCK=0`,
  `LEVEL_COLLECTION=10`, `LEVEL_META=20`, `LEVEL_DEFAULT=100`; `holders_alive_sanity()` — минимальный
  предикат «держатели живы» для внутренних ожиданий слоя.
- `sync/locks.py` — `Lock` (`threading.Lock` + держатель), `RLock` (+ глубина, `is_held_by_current_thread`),
  `Monitor` (реентерабельный + `wait/pulse/pulse_all`; ожидание пульса и ПЕРЕЗАХВАТ — по Правилу 3 на
  билетах, не `Condition.wait`), `ReadWriteLock` (своя на `Condition`: предпочтение писателя счётчиком
  ожидающих, без upgrade — `LockUpgradeError`, реентерабельна по потоку, писатель может читать),
  `Semaphore` (`BoundedSemaphore`; лишний `release` → `SemaphoreOverflowError`); у всех `try_*`,
  контекстные менеджеры `held()/read_held()/write_held()`.
- `sync/signals.py` — `ManualResetEvent` (`threading.Event` + Правило 3), `AutoResetEvent` (своя: билеты на
  всё время `wait()`, `set` отдаёт сигнал ровно одному логически ожидающему hand-off'ом; без ожидающих —
  запоминает один сигнал, как Win32).
- `sync/queues.py` — `BlockingQueue` (`deque` + `Condition`; `dequeue(sanity, quantum)`, `try_dequeue`,
  `snapshot`; `MutableObject`).
- `sync/atomic.py` — `Atomic` (`get/set/exchange/compare_exchange/add/increment/decrement`, возврат
  предыдущего; `coerce_to_int` — правило `011` §3: не-число → 0, дробное усекается к нулю, NaN/∞ → 0).
- `sync/mutable.py` — `MutableObject` — **временное место, переезжает в заходе 1.2** (`Atomic`-счётчик,
  `change_counter`, публичный `notify_change()`).
- `sync/collections_rw.py` — `ReadWriteDict` (`try_get`, `try_add`, `get_or_add`, `add_or_update`,
  `try_remove`, `try_update`, `keys_snapshot`, `values_snapshot`, `snapshot`, `clear`), `ReadWriteList`
  (`append`, `insert`, `try_get`, `try_remove_at`, `try_replace_at`, `try_pop`, `remove_first_where`,
  `replace_where`, `index_where`), `ReadWriteSet`, `ReadWriteQueue` (`try_peek`); `__iter__` — `TypeError`
  («итерации по живой коллекции не существует»); `notify_change()` только на СОСТОЯВШУЮСЯ мутацию.
- `sync/collections_concurrent.py` — `ConcurrentDict` (тот же набор под одним `Lock`), `ConcurrentQueue`
  (`deque` без замка; `snapshot` через `deque.copy()` — единая C-операция).
- `sync/pool.py` — `ObjectPool(factory, *, destructor, min_idle, max_idle, hysteresis)`: `acquire(sanity,
  quantum)`, `release(obj)` (чужой объект — `ValueError`), гистерезис в обе стороны, всё под замком пула,
  `idle_count/issued_count/debug_snapshot`.
- `sync/async_floor.py` — `AsyncLock`, `AsyncRLock`, `AsyncMonitor`, `AsyncReadWriteLock`,
  `AsyncManualResetEvent`, `AsyncAutoResetEvent`, `AsyncSemaphore`, `AsyncQueue` — на futures лупа,
  идентичность — `asyncio.current_task()`, те же сигнатуры и ошибки.
- `sync/threads.py` — `spawn_thread(fn, *, sanity, name, args)` → `ThreadHandle` (`join/result` по Правилу
  3, `result_async` из корутины, `wanted()`); `run_in_pool(fn, *args)` → `PoolTask`; `run_blocking(fn,
  *args, sanity, quantum)`; единственный пул потоков слоя (воркеры по спросу до `thread_pool_max`);
  `copy_context()` во всех трёх; регистрация в `sync.debug`; исключение тела хранится и поднимается
  ожидающему; `current_thread_wanted()`.
- `sync/interprocess.py` — `pid_alive()` (POSIX: `kill(0)` + `/proc` для зомби; Windows: `OpenProcess`/
  `GetExitCodeProcess`), `InterprocessMutex` (над `mp.Lock`; heartbeat pid+метка в `RawValue`; мёртвый
  держатель → восстановление под `_meta` + `DeadHolderError` ожидающему; следующий захват проходит),
  `InterprocessSemaphore` (слоты pid+метка на разрешение; мёртвые выметаются, разрешение возвращается),
  `InterprocessManualResetEvent` (над `mp.Event`; heartbeat — pid владельца, обязанного взвести; мёртвый
  владелец → `DeadHolderError`), `InterprocessReadWriteLock` (shared memory: слот писателя, слоты ожидающих
  писателей, слоты читателей — все pid+метка; предпочтение писателя; выметание мёртвых на каждом
  пробуждении; `mp.Condition` для межпроцессного пробуждения), `FileLock` (`fcntl.flock`/`msvcrt.locking`,
  опрос 1 мс внутри кванта). Всё передаётся при спавне (`RawValue/RawArray` + примитивы контекста).
- `sync/debug.py` — реестр потоков (`threads_snapshot`), сторож иерархии (`threading.local` стек), граф
  ожидания (`verbose`): ребро при каждом ожидании замка, DFS-проверка цикла, ошибка обеим сторонам (вторая
  — «ядом» на ближайшем кванте ИЛИ сразу после захвата с откатом захвата; яд привязан к примитиву, чтобы не
  достался новому потоку с тем же ident), `wait_graph_snapshot`, `held_by_current_thread_snapshot`.
- `sync/__init__.py` — таблица соответствий имён (наше ↔ threading/asyncio ↔ C# ↔ Java) и строка про
  `Event`/`Condition`/`Lock`; реэкспорт состава.
- `docs_ru/dev/TZ/CURRENT.toml` — `area = "kernel"`, `tz = "TZ_phase1_01_sync_primitives"`.
- Служебное: `docs_ru/dev/TZ/TZ_phase1/Комментарии к тз.md` (пустой файл из `main`, коммит «Картинку
  забыли») не имел SPDX-заголовка и валил нулевой слой на `main`; заголовок дописан штатным
  `tools/add_license_headers.py`. Содержимого у файла нет.

**Тесты.** `tests/contract/sync/` — 80 contract-тестов по ТЗ §3 (все 15 пунктов + async-этаж), написаны и
закоммичены ДО кода; `tests/unit/sync/` — 15 unit-тестов; `tests/soak/sync/` — стресс тысячей потоков на
каждой коллекции и замке, `AutoResetEvent`, `ObjectPool`, и soak (`FMAOS_SOAK_SECONDS`, по умолчанию 600 с
по ТЗ §4) с `tracemalloc` и счётом потоков.

## Доработки по ревизии (`phase1_01_review.md`, раздел A) — сделано в этой же ветке

- **A.1 Слот намерения** (`sync/interprocess.py`): классы `_Meta` (служебный замок состояния = `mp.Lock` +
  pid держателя; мёртвый держатель признаётся по двум квантам подряд и отпускается; ожидание конечное —
  200 × 50 мс, дальше `DeadHolderError`) и `_Intents` (слоты намерения pid + метка, 64 на замок).
  `InterprocessMutex` и `InterprocessSemaphore`: претендент пишет намерение ДО захвата семафора ОС и
  снимает его ПОСЛЕ записи слота держателя; «семафор занят, держателя нет, живых намерений нет» = смерть в
  окне → восстановление. `InterprocessReadWriteLock` — на `_Meta` (переходы состояния под ним атомарны
  вместе со слотами, окна не было). Тесты: смерть в окне у мьютекса и семафора, смерть под служебным
  замком.
- **A.2 `ObjectPool(max_total=None)`**: при потолке `acquire` ждёт `release` по Правилу 3 (замок пула —
  `Monitor`, `release` — `pulse`); `None` — как раньше. Тест: ожидание, пробуждение ждавшего, `max_total <
  min_idle` — ошибка.
- **A.3 Граф ожидания на async-этаже**: тот же граф `sync.debug`, ключ ожидающего — `('task', id(задачи))`,
  держатели `AsyncLock/AsyncRLock/AsyncMonitor/AsyncReadWriteLock` отдают ключи задач; яд — второй стороне;
  сторож иерархии уровней на async-этаже не делается (вердикт). Тест: цикл двух задач — обеим ошибка.
- **A.4 Плашка п.17** — в `discipline_plate.md`, `reglament_dev_00_general.md` §0, `general-coding` §0;
  схема (а)–(г) — в §11 обоих документов.
- **A.5 Навык `sync-primitives` §3** — «`_try_once` — одна на каждый вид ожидания; цикл — один».
- **A.6 Исключение `sync/`** — в генераторе реестра `tools/registries/lint_rules.py` (раздел «Узаконенные
  исключения областей» в `LINT_RULES.md`) и в навыке `linters` §5.2.
- **A.7 §13.6** обоих документов — оснастка наблюдения в тестах допустима; сон вместо примитива — нет.
- Вердикты раздела B учтены в коде и тестах как есть (1–4, 6, 7, 9, 11–14 — реализация уже им
  соответствовала; 5, 8, 10 — доработки выше). Раздел D — архитектору, не тронут.

## Разбор CI `3.13t` (свободно-поточная сборка) — три находки и правки

Локально свободно-поточной сборки нет (прокси не пускает к python.org и архивам CPython), лабораторией
был CI: пять кругов с диагностикой в тексте ошибки (снимки замков, граф ожидания, все исходы потоков).
Голый `threading.Lock` под тысячей потоков на `3.13t` прошёл — CPython исключён, дефекты в слое:
1. **Лестница `SpinWait` начиналась с `sched_yield`.** При тысяче готовых к запуску потоков один yield —
   десятки миллисекунд (измерено: spin-фаза 0,4 с). Теперь первые десять итераций — чистые повторы
   попытки, как `Thread.SpinWait` в C#; дефолт `spin` на free-threaded — 10 (до уступок не доходим);
   spin не выполняется, пока кто-то припаркован в kernel-ожидании (иначе новички перебивают ожидающих).
2. **`holders_alive_sanity` обходил `threading.enumerate()`** на каждом кванте каждого ожидающего — тысяча
   потоков × обход тысячи под глобальным замком `threading` = конвой, который душил и главный поток
   (6 квантов по 100 мс за 25 с; он в это время создавал потоки под тем же замком). Под GIL конвой
   сериализован и незаметен. Теперь живость держателя — O(1) по объекту потока (`Thread.is_alive`);
   замки хранят объект потока держателя рядом с ident.
3. **Счётчик припаркованных `_waiting`** правился без замка — на free-threaded уходил в минус (−11) и
   ломал решение «крутиться или нет». Теперь под крошечным замком (только путь ожидания).
Плюс политика тестов (вердикт архитектора в переписке): стадо в тысячу потоков — только слой `soak` под
`--slow` (CI и песочница его не гоняют); contract-тесты — 64 потока, этого хватает для настоящего
пересечения на четырёх ядрах. Тест «голый `threading.Lock` под тысячей потоков» оставлен в `soak` как
регрессия допущения слоя.

Выводы из исследования грабель (Qwen, `research_sync_primitives_pitfalls.md`), которые здесь не
закрыты и идут в «Не сделано»/вопросы: (а) переиспользование pid — одного pid в heartbeat мало, нужен
start-time token процесса (`/proc/<pid>/stat` starttime / `GetProcessTimes`); (б) `sys.flags.
thread_inherit_context` различается по сборкам — у слоя `copy_context()` явный во всех трёх обёртках,
поэтому поведение одинаково; (в) robust mutex (`EOWNERDEAD`) в Python недоступен без C — heartbeat это
компенсирует.

## Не сделано

- **Heartbeat без start-time token процесса**: pid переиспользуется ОС; мёртвый держатель с «воскресшим»
  pid будет считаться живым. Нужно хранить рядом с pid токен старта процесса (исследование Qwen §9.2).

- **Свободно-поточная сборка локально не проверена**: в контейнере только 3.11 и 3.13 с GIL; `spin > 0` и
  гонки памяти проверит колонка `3.13t` в CI. Код к ней готов (тесты `spin` ветвятся по сборке).
- **Soak 10 минут** прогнан локально только на 15–20 с (`FMAOS_SOAK_SECONDS`); полный — под `--slow`.
- **`InterprocessSemaphore` на shared memory «8 байт счётчика + мьютекс» для НЕ-иерархических процессов**
  (арх 006 §3, последний абзац) — не сделан; сделан только вариант над `multiprocessing` (передаётся при
  спавне). Не-иерархический случай покрыт `FileLock`.
- **Async-этаж без сторожа иерархии уровней** — по вердикту ревизии (A.3) не нужен; граф ожидания —
  сделан.
- **Windows-ветки** (`msvcrt`, `ctypes`) написаны, но не исполнялись — контейнер Linux.
- **История захватов и «откуда» для async-этажа** — только `last_acquired`; без кадра вызова.

## Вопросы архитектору

> Все 14 вопросов получили вердикты в `phase1_01_review.md` (раздел B); оставлены как история решений.
> Следующие отчёты пишут вопросы по схеме плашки п.17 (а)–(г).

1. **Коллекции и `sanity`.** Канон даёт методам коллекций сигнатуры без `sanity`/`quantum` (`try_get(key)`,
   `snapshot()`), но внутри — RW-замок, который может ждать писателя. Сделано: `sanity` — параметр
   конструктора коллекции (по умолчанию `holders_alive_sanity` — «потоки-держатели живы»), квант — слоя.
   Верно ли такое «минимум для проверки»? Ядру, видимо, стоит передавать «система жива» явно.
2. **Правило этажей против «коллекции зовутся из корутин напрямую».** Внутренний замок коллекции при
   писателе в другом потоке БЛОКИРУЕТ поток лупа на наносекунды — debug-проверка этажей на нём бросала бы
   ложную ошибку. Сделано: у внутренних замков коллекций (и только у них) `floor_check=False`. Узаконить?
3. **`spawn_thread(fn, *, sanity, name)` — что такое `sanity` при запуске?** Истолковано как предикат
   актуальности потока: доступен телу через `current_thread_wanted()` и ручке через `wanted()`; ожидания
   `join/result` берут СВОЙ `sanity` (у ожидания умолчания нет). Если имелось в виду «`sanity` для `join`»,
   правка одной строки.
4. **Мёртвый межпроцессный держатель — политика.** ТЗ: «`sanity` отвечает «нет», следующий захват проходит».
   Сделано буквально и разведено по видам: исключительный держатель (мьютекс, писатель RW) мёртв → замок
   восстановлен И текущему ожидающему брошен `DeadHolderError` с pid (защищённое состояние под подозрением;
   молча украсть — скрыть смерть); разделяемый (читатель RW, разрешение семафора) → выметается молча,
   ожидание продолжается. Верно ли разведение? Альтернатива — «молчаливый steal» для всех.
5. **Окно pid = 0.** Между `acquire` семафора ОС и записью heartbeat (микросекунды) смерть держателя
   неотличима от «только что взял»; такой замок — вечный. И сам `_meta` (mp.Lock, две записи в память)
   heartbeat'а не имеет. Принять как известное ограничение или требовать иной конструкции (например,
   heartbeat-слот «намерения» ДО захвата)?
6. **Heartbeat у события.** Канон требует heartbeat «у каждого межпроцессного замка»; у события держателя
   нет. Сделано: pid ВЛАДЕЛЬЦА (кто обязан взвести; по умолчанию создатель; `set_owner`/`adopt`), мёртвый
   владелец при невзведённом событии → `DeadHolderError`. Это интерпретация — подтвердить или снять.
7. **Семантика `AutoResetEvent.set` без ожидающих** — как Win32: один сигнал запоминается, второй подряд
   сливается с первым. Реализация hand-off'ом (билет на всё время `wait`, включая паузы между квантами —
   иначе `set` в паузе «терялся» бы, это и был первый найденный баг). Подтвердить семантику.
8. **Иерархия и граф для async-этажа.** Навык §6 говорит про «все замки слоя»; для задач нужен стек в
   `contextvars` (копируется в дочерние задачи — а удержание замка ребёнком не наследуется, значит копия
   врёт). Нужен ли сторож на async-этаже вообще (замки задач — один поток, дедлок задач возможен, но
   не через иерархию потоков)?
9. **`Monitor.wait` и перезахват.** Перезахват после пульса идёт тем же Правилом 3 с тем же `sanity`; если
   он исчерпан — ожидавший выходит с ошибкой, НЕ держа замок (в C# `Monitor.Wait` так не умеет). Иного
   честного варианта нет (вечный перезахват = `Condition.wait` = запрещён). Зафиксировать в каноне?
10. **`ObjectPool.acquire(sanity, quantum)` никогда не ждёт объекта** (нет свободного — фабрика); `sanity` и
    `quantum` защищают только замок пула. Так и задумано (потолка «всего объектов» нет)?
11. **Глобальные имена уровня модуля в слое**: `settings._current` (действующие настройки, подменяемая
    ссылка) и `threads._pool` (единственный пул). `general-coding` §6.7 глобальные запрещает; канон 006 §6
    говорит «глобальная настройка слоя, читается при старте» и «пул один». Считать узаконенными?
12. **Реентерабельность `InterprocessReadWriteLock` — по процессу**, не по потоку (слот на pid); два потока
    одного процесса — один держатель. Достаточно для кластеров глобальных переменных (`040` §5.1)?
13. **Тесты и время.** `general-coding` §13.6 запрещает спать; в стрессе/soak главный поток задаёт
    длительность `time.sleep`, а в contract-тестах есть `wait_until` (лестница `SpinWait` с дедлайном) для
    наблюдения «писатель встал в очередь». Оба — оснастка наблюдения, не ожидание «пока освободится».
    Допустимо?
14. **Тысяча потоков × квант 5 мс = 200 000 пробуждений/с** под GIL — главный поток не успевает даже
    запустить остальных (первый прогон: `gate.wait` исчерпывался по дедлайну 20 с). В тестах тысячи потоков
    квант ворот — 100 мс. Это физика ожидания с квантом: в проде у тысячи ожидающих квант должен быть
    десятки-сотни мс — стоит ли отразить в 006 §2 («50–200 мс» — верхнюю границу мотивировать этим)?

## Что нашёл в канонах

- Арх `006` §3, таблица: `Monitor` — «`threading.RLock` + `Condition` в одном классе». `Condition.wait`
  после таймаута ПЕРЕЗАХВАТЫВАЕТ замок без таймаута — это вечное ожидание внутри примитива, которого «не
  существует». Реализовано без `Condition` (билеты + Правило 3 на перезахват). Формулировку таблицы стоит
  уточнить: «поверх `RLock`, `Condition` не годится».
- Арх `006` §3: `AutoResetEvent` — «своя на `Condition`» — на `Condition` с квантами теряется `set` в паузе
  между квантами (см. вопрос 7); сделано на билетах.
- Навык §3: «примитив реализует только `_try_once`/`_holder_info`» — у `ReadWriteLock` две попытки (read/
  write), у `Monitor.wait` — третья; цикл один (`_wait(try_once)`), но контракт «только `_try_once`»
  буквально не выполним. Правка навыка: «`_try_once` — одна на каждый ВИД ожидания примитива».
- Арх `006` §3 требует «Slim: сначала spin» и одновременно `spin=0` под GIL — на GIL-сборке Slim-фаза не
  исполняется никогда; фактически проверить её можно только на `3.13t`.
- ТЗ §3 п.1: «`acquire()` без `sanity` → `TypeError`» — естественно; дополнительно `sanity=None` и
  не-вызываемое — тоже `TypeError` (в ТЗ не сказано).
- Линтер `outside_world_outside_acts` не действует на `sync/` (области `kernel/`, `modules/`), и это верно:
  слой обязан звать `time.monotonic`, `time.sleep`, `os.kill`, `/proc`, `fcntl` сам — он ниже актов.
  Стоит записать это исключение явно в `LINT_RULES`/навык `linters` (сейчас — по умолчанию).
- `docs_ru/dev/TZ/TZ_phase1/Комментарии к тз.md` — пустой файл без SPDX в `main` (CI `main` красный на
  нулевом слое). Заголовок дописан здесь.

## Новые имена

Классы ошибок: `SyncError`, `WaitExhaustedError`, `DeadHolderError`, `LockHierarchyError`,
`DeadlockCycleError`, `FloorViolationError`, `LockUpgradeError`, `SemaphoreOverflowError` — по
`general-coding` §4.6 (класс + причина + имя примитива + держатель).
Контекст: `sync.context.current_operation` — контекстная переменная для имени операции ядра (пишет ядро).
Настройки: `SyncSettings(spin, quantum, heavy_quantum, debug, thread_pool_max, history)`, `configure`,
`current`, `DEBUG_OFF/MINIMAL/VERBOSE`, `gil_enabled`, `default_spin`.
Уровни: `LEVEL_KERNEL_LOCK`, `LEVEL_COLLECTION`, `LEVEL_META`, `LEVEL_DEFAULT`.
Методы/функции: `try_acquire_read/write`, `read_held/write_held/held` (контекстные менеджеры),
`is_held_by_current_thread/_task`, `is_read_/is_write_held_by_current_thread/_task`, `try_wait`,
`try_add`, `values_snapshot`, `try_remove_at`, `try_replace_at`, `index_where`, `try_peek`, `size`,
`idle_count`, `issued_count`, `holders_alive_sanity`, `validate_sanity`, `resolve_quantum`,
`in_loop_thread`, `ThreadHandle` (`join`, `result`, `result_async`, `wanted`, `is_done`), `PoolTask`,
`current_thread_wanted`, `pool_snapshot`, `debug.threads_snapshot/wait_graph_snapshot/
held_by_current_thread_snapshot`, `pid_alive`, `holder_pid`, `holder_alive`, `holder_pids`,
`reader_pids`, `writer_pid`, `sweep_dead`, `owner_pid`, `set_owner`, `adopt`, `coerce_to_int`.
Модули: `sync.base`, `sync.locks`, `sync.signals`, `sync.queues`, `sync.collections_rw`,
`sync.collections_concurrent`, `sync.pool`, `sync.async_floor`, `sync.threads`, `sync.interprocess`,
`sync.debug`, `sync.mutable`, `sync.context`, `sync.settings`, `sync.errors`.

## Тесты

- **Contract** (`tests/contract/sync/`, 85; +5 по ревизии — окно намерения ×2, служебный замок,
  `max_total`, цикл задач): Правило 3 (`TypeError` без/с не-вызываемым `sanity`; ошибка
  не позже кванта с именем/временем/квантами/держателем; `sanity` раз на квант; свободный замок не зовёт
  `sanity`; `try_acquire`), Slim (`spin` по сборке, явный перекрывает), этажи (`FloorViolationError` из
  корутины; свободный замок из корутины — можно), `Semaphore` bounded, `AutoResetEvent` один/N и память
  одного `set`, `ManualResetEvent` все, `ReadWriteLock` (писатель ждёт читателей; новые читатели ждут
  писателя; upgrade; реентерабельность; N читателей вместе), `Monitor` (pulse/pulse_all; wait по Правилу 3;
  без замка — ошибка; реентерабельность), `Atomic` (compare_exchange; 1000 потоков; приведение), коллекции
  (snapshot; запрет итерации; `get_or_add` ровно раз при 200 гонщиках в обоих семействах; `try_update`;
  составные операции; счётчик изменений — тикает на мутацию, не на чтение, не на несостоявшуюся),
  `ObjectPool` (выдача/фабрика; деструктор сверх порога; дозавод; чужой объект; 1000 потоков — без
  двойной выдачи), обёртки потоков (`contextvars` — копия; результат по Правилу 3; исключение тела
  поднимается; регистрация в диагностике; `run_in_pool`; `run_blocking` не блокирует луп и несёт контекст),
  иерархия (`minimal`/`verbose` — ошибка с именами; правильный порядок, один уровень, повторный вход;
  `off` — не проверяется), граф (цикл двух потоков — обеим сторонам с распечаткой; самодедлок `Lock`;
  в `minimal` графа нет), межпроцессный (мёртвый держатель мьютекса → `holder_alive` = нет, ошибка с pid,
  следующий захват проходит; heartbeat pid+метка; семафор — слот выметен; RW — читатель-зомби выметен,
  мёртвый писатель; предпочтение писателя и upgrade; событие — `set` из потомка, мёртвый владелец;
  `FileLock` — ОС отпускает), изоляция слоя (AST: только stdlib и `sync`; ни одного `kernel_*`), async-этаж
  (те же гейты для восьми классов).
- **Unit** (`tests/unit/sync/`, 15): настройки, `SpinWait`, `coerce_to_int`, `BlockingQueue`, RW-очередь/
  сет/список, контекстные менеджеры, `release` не владельцем, `debug_snapshot` в `verbose`, пул потоков,
  `current_thread_wanted`, async `held`/очередь.
- **Стресс/soak** (`tests/soak/sync/`, 7, под `--slow`): 1000 потоков — `ReadWriteDict` (нет порванных
  чтений), `ConcurrentDict` (счётчики сходятся), список/сет/три очереди (нет потерь и дублей, счётчик
  изменений = N), каждый замок (счётчики сходятся, семафор не превышен), `AutoResetEvent` ровно N,
  `ObjectPool`; soak — память в пределах 1 МБ, потоки не текут.
- **Падало до правки и что чинилось** (диагноз → правка → тест зелёный):
  1. Граф ожидания: вторая сторона цикла успевала захватить замок, отпущенный первой, раньше проверки
     «яда» → не получала ошибку. Правка: проверка яда и после успешного захвата с откатом захвата (`undo`).
  2. `AutoResetEvent` на `Condition`: `set` в паузе между квантами ожидающего сливался со следующим `set`
     (потеря пробуждения: 2 из 5). Правка: билет на всё время `wait`, hand-off. То же на async-этаже.
  3. Яд графа по ident потока переживал поток (ident переиспользуется ОС) — найдено при перечитывании,
     правка: яд привязан к примитиву.
  4. Тесты: `join` из корутины (нарушение этажей самим тестом) → ожидание в пуле; async-RW тест держал read
     в той же задаче (реентерабельность — не «новый читатель») → отдельная задача-читатель; тысяча потоков
     с квантом 5 мс — шторм пробуждений (см. вопрос 14) → квант ворот 100 мс; тест мёртвого писателя
     приведён к политике вопроса 4; `join` заменён на `result` везде, где ошибка потока — провал теста.
- Прогоны (после ревизии): `python -m tests` — 146 тестов, OK (3.11); contract-тесты ×3 подряд и на 3.13 — OK; стресс и
  20-секундный soak — OK на 3.11 и 3.13; линтеры — 71 файл, 0 нарушений; заголовки — чисто; сторож
  областей — чисто.

## Чеклист

`general-coding` §10:
1. Линтеры постфиксов и размещения — ✓ (0 нарушений).
2. Contract — ✓ 80; unit — ✓ 15; для каждого бага — тест, падавший до правки — ✓ (см. «Тесты»).
3. Имена из доков — ✓; новые — в разделе выше.
4. `except: pass`/`print`/`logging`/динамический `re`/сторонний импорт — нет ✓. `time.*`, `os.kill`, `open`
   (`/proc`, файл замка) — есть в `sync/interprocess.py`, `sync/base.py`: слой ниже актов (см. «Что нашёл»).
   `except BaseException` в обёртках потоков — не глотание: исключение хранится и поднимается ожидающему.
5. Голые `threading`/`multiprocessing`/`asyncio`-futures — только внутри `sync/` как реализация ✓.
6. Разделяемые коллекции — RW-структуры ✓; в самом слое голые `dict`/`deque` — под своими замками.
7. `*_atomic` в слое нет ✓.
8. Константы — с физикой ✓ (`SpinWait`, кванты, потолок пула, история, слоты, опрос файла, бюджет soak).
9. Диф — `sync/`, `tests/`, `docs_ru/dev/TZ/` ✓; `concept/`, `architecture/` не тронуты ✓.
10. «Что запрещено знать» — слой не знает ядра ✓ (тест AST).
11. Отчёт — этот; вопросы — 14.

Навык `sync-primitives` §12:
1. Вечного ожидания нет; `sanity` без умолчания у каждого ожидания ✓.
2. Цикл Правила 3 — только в `base.py` ✓ (`_wait`/`_wait_async`).
3. Slim с `spin` из настройки; `SpinWait` — лестница ✓.
4. Состав §5 — ✓ (кроме shared-memory-семафора для не-иерархических — «Не сделано»).
5. Коллекции: `snapshot()`, составные методы, `MutableObject`, `notify_change()` под замком ✓.
6. Три уровня отладки, `debug_snapshot()` у каждого, сторож иерархии, граф ожидания ✓ (на async-этаже —
   граф по задачам; сторож уровней не нужен по вердикту).
7. Слой не импортирует ядро ✓.
8. Таблица соответствий — в `sync/__init__.py` ✓.
9. Contract, стресс — ✓; soak — 20 с локально, 600 с под `--slow`; обе сборки — `3.13t` только в CI.

ТЗ §5: `CURRENT.toml` — `kernel` ✓; SPDX у всех `.py` в `sync/` ✓; отчёт — ✓.
