# Реестр готовых механизмов (генерируется `tools/registries/mechanisms.py`; руками не править)

Перед новой функцией-помощником, обёрткой, циклом ожидания, очередью, пулом, сравнением значений или выводом идентичности исполнитель ищет здесь и грепом по названным файлам (плашка п.18). Второй экземпляр механизма в кодовой базе — дефект.

## Ожидание и замки (слой `sync/`)

| Имя | Файл | Что это |
|---|---|---|
| `AsyncAutoResetEvent` | `sync/async_floor.py` | — |
| `AsyncLock` | `sync/async_floor.py` | — |
| `AsyncManualResetEvent` | `sync/async_floor.py` | — |
| `AsyncMonitor` | `sync/async_floor.py` | Реентерабельный замок + `wait`/`pulse`/`pulse_all` для задач. |
| `AsyncQueue` | `sync/async_floor.py` | Неограниченная очередь для задач: `enqueue` без ожидания, `dequeue(sanity, quantum)` по Правилу 3. |
| `AsyncRLock` | `sync/async_floor.py` | — |
| `AsyncReadWriteLock` | `sync/async_floor.py` | Много читателей / один писатель для задач; предпочтение писателя; без upgrade; реентерабелен. |
| `AsyncSemaphore` | `sync/async_floor.py` | — |
| `Atomic` | `sync/atomic.py` | — |
| `AutoResetEvent` | `sync/signals.py` | `set` будит ровно одного ЛОГИЧЕСКИ ожидающего и сбрасывается; без ожидающих — запоминает один сигнал. |
| `DeadHolderError` | `sync/errors.py` | Межпроцессный держатель мёртв: heartbeat указывает на несуществующий pid (арх 006 §3). |
| `DeadlockCycleError` | `sync/errors.py` | Граф ожидания замкнулся в цикл — дедлок (арх 006 §6 «граф „кто кого ждёт“»). |
| `FloorViolationError` | `sync/errors.py` | Железное правило этажей: блокирующее ожидание поточного примитива в потоке event loop (арх 006 §3). |
| `InterprocessManualResetEvent` | `sync/interprocess.py` | Событие дочерних процессов над `multiprocessing.Event`; heartbeat — pid владельца (кто обязан взвести). |
| `InterprocessMutex` | `sync/interprocess.py` | Мьютекс дочерних процессов над `multiprocessing.Lock` с heartbeat держателя и слотом намерения. |
| `InterprocessReadWriteLock` | `sync/interprocess.py` | RW-замок на разделяемой памяти: слот писателя + слоты ожидающих писателей + слоты читателей. |
| `InterprocessSemaphore` | `sync/interprocess.py` | Bounded-семафор дочерних процессов; разрешение — слот (pid + метка); намерение — до захвата ОС. |
| `Lock` | `sync/locks.py` | Нереентерабельный замок поверх `threading.Lock` с учётом держателя. |
| `LockHierarchyError` | `sync/errors.py` | Нарушение иерархии захвата: взят замок уровня ниже уже удерживаемого (навык §6; арх 040 §2). |
| `LockUpgradeError` | `sync/errors.py` | Попытка upgrade read→write у `ReadWriteLock` — дедлок-ловушка, запрещена (арх 006 §3). |
| `ManualResetEvent` | `sync/signals.py` | — |
| `Monitor` | `sync/locks.py` | Реентерабельный замок + `wait(sanity, quantum)` / `pulse()` / `pulse_all()` (C# `Monitor`). |
| `MutableObject` | `sync/mutable.py` | Мутабельная сущность: счётчик изменений по праву рождения. |
| `PoolClosedError` | `sync/errors.py` | Пул объектов закрыт: новые выдачи отвергаются, ожидавшие выдачи будятся этой ошибкой (`AsyncObjectPool`). |
| `RLock` | `sync/locks.py` | Реентерабельный замок: тот же поток входит повторно; отвечает «взят ли мною» (нужно `KernelLock`). |
| `ReadWriteLock` | `sync/locks.py` | Много читателей / один писатель; предпочтение писателя по фазам; без upgrade; реентерабелен по потоку. |
| `Semaphore` | `sync/locks.py` | Bounded-семафор: `release` сверх начального счётчика — `SemaphoreOverflowError`. |
| `SemaphoreOverflowError` | `sync/errors.py` | `Semaphore.release` сверх начального счётчика — баг парности (арх 006 §3: bounded). |
| `SpinWait` | `sync/base.py` | Лестница ожидания как `SpinWait` в C#: чистый повтор → уступить процессор → `sleep(0)` → `sleep(1 мс)`. |
| `SyncError` | `sync/errors.py` | Корень ошибок слоя. |
| `SyncSettings` | `sync/settings.py` | Неизменяемый набор настроек слоя. |
| `WaitExhaustedError` | `sync/errors.py` | Ожидание исчерпано: `sanity` ответил «ждать больше нечего» (Правило 3, арх 006 §2). |
| `configure` | `sync/settings.py` | Задать настройки слоя (ядро — при старте; тесты — в `setUp`). Возвращает прежние. |
| `current` | `sync/settings.py` | Действующие настройки слоя. |

## Коллекции, очереди и пул (слой `sync/`)

| Имя | Файл | Что это |
|---|---|---|
| `BlockingQueue` | `sync/queues.py` | — |
| `ConcurrentDict` | `sync/collections_concurrent.py` | — |
| `ConcurrentQueue` | `sync/collections_concurrent.py` | Неблокирующая очередь на `deque`: `enqueue` / `try_dequeue` / `snapshot`. |
| `ObjectPool` | `sync/pool.py` | — |
| `ReadWriteDict` | `sync/collections_rw.py` | — |
| `ReadWriteList` | `sync/collections_rw.py` | — |
| `ReadWriteQueue` | `sync/collections_rw.py` | FIFO под RW-замком — для очередей, которые часто просматривают. |
| `ReadWriteSet` | `sync/collections_rw.py` | — |

## Потоки, процессы и таймеры (слой `sync/`)

| Имя | Файл | Что это |
|---|---|---|
| `AsyncPeriodicTimer` | `sync/timers.py` | Периодический таймер асинхронного этажа: `start(loop)`, `poke()`, `stop()`. |
| `PoolTask` | `sync/threads.py` | Задача пула потоков: та же ручка, исполняется воркером пула. |
| `ThreadHandle` | `sync/threads.py` | Ручка потока, запущенного `spawn_thread`: `join`/`result` по Правилу 3, `wanted()`. |
| `current_thread_wanted` | `sync/threads.py` | Из тела потока: актуальна ли ещё его работа (по `sanity` запуска); вне наших потоков — `True`. |
| `run_blocking` | `sync/threads.py` | Из корутины: исполнить блокирующую функцию в пуле и дождаться результата, не блокируя луп. |
| `run_in_pool` | `sync/threads.py` | Отправить `fn(*args)` в пул с копией контекста; вернуть `PoolTask` (результат — по Правилу 3). |
| `spawn_thread` | `sync/threads.py` | Запустить поток с копией контекста; вернуть `ThreadHandle`. |

## Прочее слоя (слой `sync/`)

| Имя | Файл | Что это |
|---|---|---|
| `AsyncObjectPool` | `sync/async_pool.py` | — |
| `BusyCell` | `sync/busy_cell.py` | Входы и биты закрытия в одном слове; все операции — неблокирующие, из любого потока. |
| `Mailbox` | `sync/mailbox.py` | Почтовый ящик с двумя тропами побудки: кладут из любого потока, ждут из потока ОС или из корутины (арх 006). |
| `ProcessIdentity` | `sync/world.py` | Личность процесса: pid + жетон старта (0 — ОС жетона не отдаёт, личность держится на одном pid). |
| `World` | `sync/world.py` | Четыре вызываемых о внешнем мире и чистая логика личности процесса поверх них. |
| `os_world` | `sync/os_world.py` | Мир текущего процесса на вызовах ОС: `os.getpid`, `time.monotonic`, сведения о процессах платформы. |

## Идентичность и контекст

| Имя | Файл | Что это |
|---|---|---|
| `ActionFrame` | `kernel/action_context.py` | Кадр контекста действия: вид + идентичность (имена и id, никаких снимков лент). |
| `frame_scope` | `kernel/action_context.py` | — |
| `action_context_snapshot` | `kernel/action_context.py` | Снимок-кортеж кадров текущего контекста (внутреннее чтение; модулям — `kernel_get_action_context_atomic`). |
| `current_frame` | `kernel/action_context.py` | — |
| `current_module` | `kernel/action_context.py` | Имя модуля с вершины стека или `None` — структурный факт «чей код исполняется» (для кадров и гейтов); |
| `in_kernel_frame` | `kernel/action_context.py` | Исполняется ли сейчас код ядра от своего имени: стек пуст (само ядро, поток читателя канала), на вершине — |
| `identity_of` | `kernel/action_context.py` | Идентичность владения по имени модуля — единственное место вывода (арх 040 §2.1; арх 060 «Имя модуля»: |
| `module_of_identity` | `kernel/action_context.py` | Обратно: имя модуля для кадра контекста по идентичности владения; у ядра модуля нет — `None` |
| `current_identity` | `kernel/action_context.py` | Идентичность вызывающего для владения: `identity_of` имени модуля с вершины стека. |
| `acting_as_kernel_scope` | `kernel/action_context.py` | `site` — имя места из `KERNEL_SCOPE_SITES`; незнакомое — `ValueError`. |
| `AtomicPostfixError` | `kernel/atomic.py` | Имя функции и декоратор расходятся: обещание без исполнения или исполнение без обещания. |
| `KernelGateError` | `kernel/atomic.py` | Гейт белого списка З-10: запрещённое из-под замка / из синхронного обработчика. |
| `OperationDeadlineError` | `kernel/atomic.py` | Дедлайн `_long_atomic` истёк в точке проверки `check_deadline()`. |
| `in_atomic_operation` | `kernel/atomic.py` | — |
| `in_sync_handler` | `kernel/atomic.py` | — |
| `current_operation_name` | `kernel/atomic.py` | — |
| `current_handler_name` | `kernel/atomic.py` | — |
| `in_act_body` | `kernel/atomic.py` | Имя акта, чьё тело исполняется в текущем контексте, или `None` (ставит только конвейер актов). |
| `act_body_scope` | `kernel/atomic.py` | — |
| `in_silent_acts` | `kernel/atomic.py` | — |
| `silent_acts_scope` | `kernel/atomic.py` | — |
| `assert_allowed_here` | `kernel/atomic.py` | Гейт З-10: под `in_atomic_operation`/`in_sync_handler` категория `kind` запрещена — диагностируемая ошибка. |
| `sync_handler_scope` | `kernel/atomic.py` | — |
| `check_deadline` | `kernel/atomic.py` | Точка проверки дедлайна внутри тела `_long_atomic`: истёк — `OperationDeadlineError`. |
| `tighten_deadline` | `kernel/atomic.py` | Подтянуть дедлайн текущей долгой операции до `seconds` от этого момента, если он дальше (дедлайн параметром |
| `detached_context` | `kernel/atomic.py` | Копия текущего контекста без флагов замка и обработчика — для задач, которые ставятся из-под замка. |
| `atomic_operation` | `kernel/atomic.py` | `@atomic_operation("имя")` для `*_atomic`: захват замка, флаг, имя, кадр; тело — микросекунды. |
| `pure_operation` | `kernel/atomic.py` | `@pure_operation("имя")` для чистых утилит ядра с постфиксом `_atomic`: замок не берётся — функция только от |
| `long_atomic_operation` | `kernel/atomic.py` | `@long_atomic_operation("имя", deadline)` для `*_long_atomic`: то же плюс дедлайн и `check_deadline()`. |
| `allowed_acts_scope` | `kernel/acts/scope.py` | `with allowed_acts_scope(("fs.*", "sys.time"))`: внутри разрешены только такие акты; `()` — никаких. |
| `unrestricted_acts_scope` | `kernel/acts/scope.py` | `with unrestricted_acts_scope()`: ограничение снято на время блока. |
| `operation_acts_scope` | `kernel/acts/scope.py` | `with operation_acts_scope()`: скоуп операции ядра — ограничение вызвавшего плюс `KERNEL_VITAL_ACTS` |
| `current_restriction` | `kernel/acts/scope.py` | Действующий кортеж шаблонов или `None`. |
| `reset_restriction` | `kernel/acts/scope.py` | Сбросить ограничение в текущем контексте (для `detached_context()` ядра). |
| `is_allowed` | `kernel/acts/scope.py` | — |
| `caller_restriction` | `kernel/acts/scope.py` | Ограничение вызвавшего: внутри операции ядра — запомненное на входе в неё, иначе — действующее. |
| `caller_allows` | `kernel/acts/scope.py` | Разрешён ли акт ограничением вызвавшего (без актов жизнедеятельности операции) — проверка на двери. |
| `check_door_acts` | `kernel/acts/scope.py` | Дверь, ведущая в чужой поток с актами `act_names` (приложение 06b §2.2): каждый акт должен быть разрешён |

## Язык системы

| Имя | Файл | Что это |
|---|---|---|
| `language_code` | `kernel/language.py` | Код языка из текста локали (`ru_RU.UTF-8`, `Russian_Russia.1251`, `en-US`) или `None`. |
| `pick_text` | `kernel/language.py` | Значение словаря языков с одной цепочкой отката: язык → язык системы → английский → первое имеющееся; |
| `check_language_bank` | `kernel/language.py` | Гейт словаря «код языка → значение»: словарь не пуст, ключи — коды языков строками, каждое значение проходит |
| `resolve_language` | `kernel/language.py` | Язык системы по настройке и тексту локали ОС. |

## Реестры сущностей

| Имя | Файл | Что это |
|---|---|---|
| `EntityRegistry` | `kernel/registry.py` | Реестр ключ → сущность: мутации — под `KernelLock` у вызывающего, чтения — по опубликованному снимку. |
| `emit_registry_before` | `kernel/registry.py` | Событие «перед …» реестра (регистрация, удаление, изменение): нагрузка собирается лениво; вето синхронного |
| `emit_registry_after` | `kernel/registry.py` | Событие «после …» реестра: операция состоялась, вето отменить её не может — одно предупреждение `code` |
| `wait_idle_async` | `kernel/registry.py` | Ждать квантами на событии `changes`, пока `busy()` (ТЗ 1.15ж, пакет 2.1: MM-07 — один цикл «закрыть — ждать — |

## Каркас подсистем

| Имя | Файл | Что это |
|---|---|---|
| `KernelSubsystem` | `kernel/subsystem.py` | Базовый класс подсистем; конструктор наследника делает только своё — связи в `_start()`. |

## Время, случайность и процесс

| Имя | Файл | Что это |
|---|---|---|
| `KernelActsNotReadyError` | `kernel/system_acts.py` | Обращение ядра к системному акту до старта менеджера актов (или после его завершения). |
| `bind` | `kernel/system_acts.py` | Привязать акты (объекты `ExternalAct`) — зовёт менеджер актов в конце своего `_start()`. |
| `unbind` | `kernel/system_acts.py` | — |
| `is_bound` | `kernel/system_acts.py` | — |
| `monotonic` | `kernel/system_acts.py` | Монотонные секунды актом `sys.time.monotonic`. |
| `monotonic_or_none` | `kernel/system_acts.py` | То же, но до привязки — `None` (сторожа, которым до старта актов мерить нечего). |
| `work` | `kernel/system_acts.py` | Рабочие секунды процесса актом `sys.time.work`: монотонные без времени, проведённого на паузе мира (ТЗ 1.15з |
| `local_datetime` | `kernel/system_acts.py` | Местное время как `datetime` с поясом (актом `sys.time.local`) — единственное представление времени у |
| `local_datetime_or_none` | `kernel/system_acts.py` | То же, но до привязки актов — `None` (оповещения и записи фазы сборки). |
| `wall_clock_text` | `kernel/system_acts.py` | `ЧЧ:ММ:СС.ммм` местного времени — только для строк boot-лога (человеку в файл), не для хранения. |
| `wall_clock_text_or_dash` | `kernel/system_acts.py` | Метка времени или прочерк до старта менеджера актов (строки boot-лога фазы сборки). |
| `random_bytes` | `kernel/system_acts.py` | Случайные байты актом `sys.random.bytes` — зерно генератора ядра, одно обращение за жизнь процесса. |
| `pid` | `kernel/system_acts.py` | — |
| `process_alive` | `kernel/system_acts.py` | Жив ли процесс `pid` — актом `sys.process.alive`. |
| `process_start_token` | `kernel/system_acts.py` | Жетон старта процесса `pid` или `None` — актом `sys.process.start_token`. |
| `world` | `kernel/system_acts.py` | Мир для примитивов слоя `sync/`: четыре вопроса — четыре акта; до привязки актов — ошибка. |

## Потоки и задачи

| Имя | Файл | Что это |
|---|---|---|
| `schedule_kernel_task` | `kernel/tasks.py` | Поставить `fn(*args)` задачей ядра в `loop` с контекстом `context`; внутри задачи — кадр «задача». |
| `report_failed_task` | `kernel/tasks.py` | Доклад ядра о задаче, упавшей без своего разбора (080 §2 п.2): упало само ядро — `internal_kernel_error`, |
| `report_task_failure` | `kernel/tasks.py` | Поставить ручке доклад о падении по умолчанию (`report_failed_task`). Ручка, чей `on_done` докладывает сам |
| `awaited_task_handle` | `kernel/tasks.py` | Ручка задачи, исход которой разбирает ожидающий (ТЗ 1.15ж, пакет 3.2: WP-02): ошибка уже доставлена ждущему |
| `spawn_task_without_kernel` | `kernel/tasks.py` | Задача стороны без ядра (воркер, приёмопередатчик без ядра): докладывать некому, исход разбирает вызывающий. |
| `spawn_kernel_task` | `kernel/tasks.py` | Создать ручку и поставить задачу ядра; контекст — снимок текущего, если не передан; `kernel` — поставить доклад |
| `spawn_detached_kernel_task` | `kernel/tasks.py` | Задача ядра с отсоединённым контекстом (`detached_context`): для постановки из-под замка и из таймеров |
| `schedule_or_defer_detached_kernel_task` | `kernel/tasks.py` | `schedule_or_defer_kernel_task` с отсоединённым контекстом (`detached_context`): одна дверь для постановки из |
| `schedule_or_defer_kernel_task` | `kernel/tasks.py` | Поставить `fn(*args)` задачей ядра сейчас, если цикл известен; иначе — прицепиться к работающему циклу |
| `stop_kernel_timer_async` | `kernel/tasks.py` | Штатная остановка таймера подсистемы (`_shutdown_async`; ТЗ `TZ_kernel_settings_storage_and_timers` §5): такт |

## Помощники тел актов

| Имя | Файл | Что это |
|---|---|---|
| `check_path` | `kernel/acts/builtin/_shared.py` | — |
| `local_time` | `kernel/acts/builtin/_shared.py` | Время файла — `datetime` с местным поясом: одно представление времени на систему (второе ревью, S-02). |
| `check_bytes` | `kernel/acts/builtin/_shared.py` | — |
| `diag` | `kernel/acts/builtin/_shared.py` | Ошибка ОС → та же ошибка с человеческим текстом и путём; незнакомая — как есть. |
| `step_sanity` | `kernel/acts/builtin/_shared.py` | `sanity` блокирующего шага тела акта в пуле: «дедлайн ещё не истёк» по часам ОС (тело акта и есть внешний мир; |
| `close_handle` | `kernel/acts/builtin/_shared.py` | Закрыть файл, открытый телом акта для прерванного ожидания (`release` у `run_blocking_acquire`): ожидание |
| `open_at` | `kernel/acts/builtin/_shared.py` | Открыть файл и встать на смещение; ошибки ОС — диагностируемые. |
| `read_window` | `kernel/acts/builtin/_shared.py` | Прочитать `length` байт со смещения `offset` (`None` — до конца файла); ошибки ОС — диагностируемые. |

## Грубые часы ядра и секундомер

| Имя | Файл | Что это |
|---|---|---|
| `CoarseTime` | `kernel/clock/manager.py` | Снимок грубых часов: монотонные секунды, рабочие секунды (без паузы мира), номер такта, период в секундах и |
| `KernelStopwatch` | `kernel/clock/manager.py` | Секундомер по грубым рабочим часам: `elapsed` — нижняя оценка прошедшего (никогда не завышает), `remaining`, |
| `KernelClock` | `kernel/clock/manager.py` | Подсистема грубых часов: один снимок `CoarseTime`, такт — `AsyncPeriodicTimer` с периодом из настройки; |

## Наблюдатель файловой системы ядра

| Имя | Файл | Что это |
|---|---|---|
| `KernelFileWatch` | `kernel/file_watch/manager.py` | Реестр наблюдателей, такт, учёт записей «в полёте» и записок обёртки файловых актов. |

## Алгоритмы над данными

| Имя | Файл | Что это |
|---|---|---|
| `BaseDecodeError` | `kernel/lib/base_codecs.py` | Битая кодировка: что не так (`kind`: `alphabet` / `padding` / `length` / `range` / `framing` / `state`) и где |
| `BaseLimitError` | `kernel/lib/base_codecs.py` | Вход или ожидаемый результат больше потолка: отказ до работы, не усечение. |
| `encode` | `kernel/lib/base_codecs.py` | `data` (bytes) → текст схемы (str ASCII). |
| `decode` | `kernel/lib/base_codecs.py` | Текст схемы (str ASCII или bytes) → bytes; битый вход — `BaseDecodeError` с позицией и видом. |
| `BaseEncoder` | `kernel/lib/base_codecs.py` | Потоковое кодирование: `feed(bytes) → str` отдаёт закодированные полные группы, хвост держит; `finish() → str` |
| `BaseDecoder` | `kernel/lib/base_codecs.py` | Потоковый разбор: `feed(str \| bytes) → bytes` отдаёт байты полных групп, хвост держит; `finish() → bytes` |
| `create_encoder` | `kernel/lib/base_codecs.py` | Потоковый кодировщик схемы (`feed` / `finish`). |
| `create_decoder` | `kernel/lib/base_codecs.py` | Потоковый декодировщик схемы (`feed` / `finish`). |
| `free_variables` | `kernel/lib/callables.py` | Имена переменных, которые функция захватила из объемлющей области (замыкание); пусто — не захватывает. |
| `is_nested` | `kernel/lib/callables.py` | Функция объявлена внутри другой функции: путь к ней снаружи не ведёт. |
| `is_lambda` | `kernel/lib/callables.py` | Функция — лямбда: имени, по которому её найти, нет. |
| `DBusWireError` | `kernel/lib/dbus.py` | Сигнатура, значение или байты не по спецификации D-Bus. |
| `split_signature` | `kernel/lib/dbus.py` | Сигнатура → список полных типов. |
| `marshal` | `kernel/lib/dbus.py` | Значения по сигнатуре → байты; выравнивание — от начала сообщения (`offset` — позиция первого байта). |
| `unmarshal` | `kernel/lib/dbus.py` | Байты от `offset` → `(список значений, позиция после)`; выравнивание — от начала `data`. |
| `Message` | `kernel/lib/dbus.py` | — |
| `build_message` | `kernel/lib/dbus.py` | Сообщение целиком: заголовок, поля, выравнивание до 8, тело. |
| `method_call` | `kernel/lib/dbus.py` | — |
| `method_return` | `kernel/lib/dbus.py` | — |
| `error_message` | `kernel/lib/dbus.py` | — |
| `parse_message` | `kernel/lib/dbus.py` | Первое сообщение из `data` → `(Message, сколько байт занято)`; байтов на целое сообщение мало — `None`. |
| `auth_external` | `kernel/lib/dbus.py` | Строка авторизации `EXTERNAL`: uid процесса десятичным текстом в шестнадцатеричной записи байт. |
| `detect_text_encoding` | `kernel/lib/encoding.py` | `(имя кодека, уверенность)` по первым `SAMPLE_BYTES` байтам образца. |
| `diff_stamps` | `kernel/lib/file_stamps.py` | Словари «путь → отпечаток» до и после → кортеж `(путь, вид)` в порядке путей: был — нет — `deleted`, не было — |
| `fence_after` | `kernel/lib/markdown.py` | Состояние ограждения после строки без перевода строки — маркер открытия либо None. |
| `fenced` | `kernel/lib/markdown.py` | Сохранить префикс перед началом строки и заключить оставшийся текст в один блок. |
| `is_protected_store_file` | `kernel/lib/module_hash.py` | Имя файла защищённых настроек модуля (без папки)? Регистр — как есть: вызывающий приводит его сам. |
| `IntegrityReport` | `kernel/lib/module_hash.py` | Расхождения перечней: изменённые, пропавшие (в табеле, но нет в папке) и лишние (в папке под правилом, но нет |
| `normalize` | `kernel/lib/module_hash.py` | Нормализованный путь перечня: разделитель `/`, без учёта регистра (порядок и сравнение — по нему). |
| `select` | `kernel/lib/module_hash.py` | Выбрать из относительных путей `entries` те, что попадают под правило; вернуть кортеж в порядке |
| `rule_digest` | `kernel/lib/module_hash.py` | Хеш правила включения: канонизированная запись шаблонов модуля. |
| `compare` | `kernel/lib/module_hash.py` | Сверить перечень табеля `expected` с фактическим `actual` (оба — путь → хеш, включая `RULE_KEY`). |
| `kind_by_name` | `kernel/lib/module_hash.py` | Вид файла по расширению: `KIND_TEXT`, `KIND_BINARY` или `None` — решает содержимое. |
| `FileDigest` | `kernel/lib/module_hash.py` | md5 одного файла модуля по кускам (канон v26.125). Вид известен по имени — считается одна сумма; не известен — |
| `check_identifier` | `kernel/lib/names.py` | Проверить идентификатор и вернуть его casefold; нарушение — `error_class` с текстом про `what`. |
| `check_not_kernel_name` | `kernel/lib/names.py` | Гейт «имя не выдаёт себя за ядро» (ТЗ 1.13 §1 п.13): после приведения к нижнему регистру и срезания всех |
| `PathSanitizeError` | `kernel/lib/paths.py` | Путь опасен или невалиден: отказ с причиной, путь не исправляется. |
| `is_absolute_path` | `kernel/lib/paths.py` | Абсолютный ли путь — одно определение на всё ядро (ТЗ 1.15ж, пакет 4.14: R-03; было четыре, расходились на |
| `sanitize_path` | `kernel/lib/paths.py` | Очищенный путь (строка) или `PathSanitizeError`; с якорем — относительный путь отсчитывается от якоря, |
| `Repetition` | `kernel/lib/repetition.py` | Повтор в конце последовательности: блок, длина блока, число повторов подряд, длина покрытого хвоста. |
| `find_repetition` | `kernel/lib/repetition.py` | Самый длинный периодический суффикс с периодом ≥ `min_period` и ≥ `min_repeats` полных повторов, или `None`. |
| `settings_dir_for` | `kernel/lib/settings_dir.py` | Папка настроек для `platform` (значение `sys.platform`), окружения `environ`, домашней папки `home` (`None` — |
| `merge_settings` | `kernel/lib/settings_merge.py` | — |
| `dotted_key` | `kernel/lib/settings_path.py` | — |
| `split_key` | `kernel/lib/settings_path.py` | — |
| `split_text` | `kernel/lib/settings_text.py` | Байты файла → `(текст, bom, newline)`: текст без BOM и с переводами `\n`; стиль — по первому переводу строки |
| `join_text` | `kernel/lib/settings_text.py` | Текст с переводами `\n` → байты файла в прежнем виде: BOM и стиль переводов строк как были. |
| `toml_error_line` | `kernel/lib/settings_text.py` | Номер строки из ошибки `tomllib` («… (at line 2, column 12)»), либо `None`. |
| `parse_toml` | `kernel/lib/settings_text.py` | `tomllib.loads` с одним типом ошибки наружу: `(значения, None)` либо `(None, (сообщение, строка))`. |
| `edit_distance` | `kernel/lib/similarity.py` | Расстояние правки; `limit` — отсечение (больше — `limit + 1`); `transpositions` — перестановка соседних одной |
| `similarity` | `kernel/lib/similarity.py` | Сходство `1 − расстояние / длина длинной` (0…1); ниже `threshold` точное значение не нужно — расстояние |
| `cased` | `kernel/lib/text_normalize.py` | Регистр: `lower`, `upper` или `casefold` (вид для сравнения без учёта регистра: «ß» → «ss»). |
| `replaced_in_order` | `kernel/lib/text_normalize.py` | Замены подстрок по очереди: каждая пара применяется к результату предыдущей. |
| `translated_at_once` | `kernel/lib/text_normalize.py` | Одновременные замены (типографика): на каждой позиции — длиннейшее совпадение, цепочек нет (а→б, б→в |
| `trimmed` | `kernel/lib/text_normalize.py` | — |
| `deduped` | `kernel/lib/text_normalize.py` | Повтор одного и того же символа из набора подряд → один символ. |
| `layout_switched` | `kernel/lib/text_normalize.py` | Смена раскладки: `ru` — набранное в английской раскладке в русскую; `en` — наоборот; `opposite` — обе. |
| `brackets_unified` | `kernel/lib/text_normalize.py` | — |
| `homoglyphs_unified` | `kernel/lib/text_normalize.py` | Визуально одинаковые буквы → алфавит `target` (`cyrillic` / `latin`); опционально — простая пунктуация. |
| `normalize` | `kernel/lib/text_normalize.py` | Выполнить операции по порядку: `(имя, {параметры})`. |
| `TokenProfile` | `kernel/lib/tokens.py` | Профиль коэффициентов оценщика по классам символов (токенов на единицу). |
| `TextTokenEstimator` | `kernel/lib/tokens.py` | Базовый класс оценщика: `estimate(текст) → int`, `upper_bound(текст) → int` (не меньше оценки). |
| `CharClassTokenEstimator` | `kernel/lib/tokens.py` | Оценщик по классам символов с профилем коэффициентов (умолчание — `O200K`). |
| `TomlUpdateError` | `kernel/lib/toml_update.py` | Изменение не выразить по месту: таблица или пустое значение, повторная секция, несогласованный результат. |
| `update_values` | `kernel/lib/toml_update.py` | Применить `changes` — `{(секция, ключ): значение}` — к тексту TOML; вернуть новый текст. |
| `remove_values` | `kernel/lib/toml_update.py` | Убрать ключи `keys` — `[(секция, ключ)]` — из текста TOML (нет ключа — ничего); опустевшая секция уходит вместе |
| `replace_table` | `kernel/lib/toml_update.py` | Заменить таблицу по пути `path` (кортеж ключей) целиком на `table` (словарь сущностей; список словарей — |
| `remove_table` | `kernel/lib/toml_update.py` | Убрать таблицу по пути `path` целиком (нет её — ничего). Проверка обратным чтением — как у `update_values`. |
| `TomlWriteError` | `kernel/lib/toml_writer.py` | Значение не выражается в TOML (None, байты, чужой тип, нестроковый ключ). |
| `dumps` | `kernel/lib/toml_writer.py` | Таблица (dict) → текст TOML с завершающим переводом строки. |
| `format_key` | `kernel/lib/toml_writer.py` | Ключ в записи TOML: голый, если позволяет алфавит, иначе в кавычках (дверь для обновления по месту). |
| `format_inline` | `kernel/lib/toml_writer.py` | Значение в строчной записи TOML: скаляр, список, инлайн-таблица (дверь для обновления по месту). |
| `dumps_at` | `kernel/lib/toml_writer.py` | Таблица `value` (словарь) либо массив таблиц (список словарей) под путём `path` → текст TOML: заголовок пути и |
| `normalize_type_hint` | `kernel/lib/type_hints.py` | Подсказка типа → фрагмент имени: латиница, цифры и `_`, нижний регистр. |
| `ValidationError` | `kernel/lib/validation.py` | Значение не по схеме: `path` — путь до поля от корня (`where` вызывающего). |
| `validate` | `kernel/lib/validation.py` | Проверить `value` по dataclass-схеме `schema`; вернуть экземпляр схемы. `where` — корень пути в ошибках. |
| `values_equal` | `kernel/lib/values.py` | Равны ли два значения; `case_sensitive` касается только строк. |
| `matches` | `kernel/lib/wildcards.py` | Подходит ли `text` под `pattern` целиком; `classes` — понимать классы `[...]`. |
| `matches_any` | `kernel/lib/wildcards.py` | Подходит ли строка хотя бы под один шаблон кортежа (объединение по «или»). |
| `check_patterns` | `kernel/lib/wildcards.py` | Проверить кортеж шаблонов: непустые строки; вернуть кортеж. |
