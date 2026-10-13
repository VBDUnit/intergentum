# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""База слоя: `SpinWait` и `WaitablePrimitive` с циклом Правила 3 (арх 006 §2–§3, §6; навык §3–§4, §7).

Цикл Правила 3 реализован здесь ОДИН раз (навык §3: «двадцать копий цикла — двадцать мест для ошибки
в диагностике»). Конкретный примитив реализует `_try_once(timeout) → bool` и `_holder_info()`;
асинхронный этаж — `_try_once_async`. Вечного ожидания в этом файле не существует: любой цикл выходит
либо успехом, либо диагностируемой ошибкой.

Многопоточность (шапка по концепту 006): язык — Python, дисциплина — как в C#. Здесь нельзя:
`acquire()` без `sanity`; «ждать пока дадут»; `sleep(0.1)` как ожидание; учёт держателя «потом».
Здесь нужно: держатель пишется в тот же миг, что и захват (внутри `_try_once`); всё диагностическое
пишется под уже взятым замком или считается «без гарантий» и так и называется.
"""
import asyncio
import collections
import os
import threading
import time

from sync import context, debug, settings
from sync.errors import FloorViolationError, WaitExhaustedError

#: Уровни иерархии захвата (навык §6): `KernelLock` — 0, замки коллекций менеджеров — 10, замок `Meta`
#: — 20, внутренние замки модулей и всё безымянное — выше. Захват уровня НИЖЕ удерживаемого — ошибка.
LEVEL_KERNEL_LOCK = 0
LEVEL_COLLECTION = 10
LEVEL_META = 20
LEVEL_DEFAULT = 100

_DEBUG_OFF = settings.DEBUG_OFF
_DEBUG_VERBOSE = settings.DEBUG_VERBOSE

_sched_yield = getattr(os, 'sched_yield', None)


class SpinWait:
    """Лестница ожидания как `SpinWait` в C#: чистый повтор → уступить процессор → `sleep(0)` → `sleep(1 мс)`."""

    __slots__ = ('_count',)

    #: Первые десять итераций — чистые повторы попытки без уступки процессора (в C# — `Thread.SpinWait`):
    #: микросекунды; потом десять `sched_yield` (уступить ядро тому, кого ждём); потом `sleep(0)` ещё
    #: десять; потом 1 мс — минимальный сон, который планировщики ОС честно выдерживают (меньше —
    #: округляется вверх до тика). Уступка процессора при тысяче готовых к запуску потоков стоит
    #: десятки миллисекунд — потому она не первая ступень.
    SPIN_STEPS = 10
    YIELD_STEPS = 20
    SLEEP0_STEPS = 30
    SLEEP_SECONDS = 0.001

    def __init__(self):
        self._count = 0

    @property
    def count(self):
        return self._count

    def spin_once(self):
        step = self._count
        self._count = step + 1
        if step < self.SPIN_STEPS:
            return
        if step < self.YIELD_STEPS and _sched_yield is not None:
            _sched_yield()
        elif step < self.SLEEP0_STEPS:
            time.sleep(0)
        else:
            time.sleep(self.SLEEP_SECONDS)

    def reset(self):
        self._count = 0


def validate_sanity(sanity):
    if not callable(sanity):
        raise TypeError(f'sanity — вызываемый предикат «ждать ещё осмысленно?», получено {type(sanity).__name__}; '
                        f'умолчания у него нет (Правило 3, арх 006 §2)')


def resolve_quantum(quantum, heavy=False):
    if quantum is None:
        current = settings.current()
        return current.heavy_quantum if heavy else current.quantum
    if not isinstance(quantum, (int, float)) or quantum <= 0:
        raise ValueError(f'quantum — положительное число секунд, получено {quantum!r}')
    return float(quantum)


def deadline_sanity(seconds, clock, *, alive=None):
    """Предикат актуальности «не позже момента» (арх 006 §2): истинен, пока часы `clock()` не дошли до момента
    «`clock()` при создании + `seconds`», и — если дан `alive` — пока `alive()` истинно. Часы — у вызывающего: у ядра
    акт монотонного времени, у тел актов и стороны без ядра — часы поставщика мира; слой сам часов не берёт.
    `seconds` ≤ 0 — момент уже прошёл. Единственная фабрика дедлайна: свои `monotonic() < deadline` — дубль."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise TypeError(f'deadline_sanity: seconds — число секунд, получено {seconds!r}')
    if not callable(clock):
        raise TypeError(f'deadline_sanity: clock — вызываемые часы, получено {clock!r}')
    if alive is not None and not callable(alive):
        raise TypeError(f'deadline_sanity: alive — вызываемый предикат, получено {alive!r}')
    stop_at = clock() + seconds
    if alive is None:
        return lambda: clock() < stop_at
    return lambda: bool(alive()) and clock() < stop_at


def holders_alive_sanity(primitive):
    """Минимальный `sanity` для внутренних ожиданий слоя: потоки-держатели ещё живы.

    Кому «нечего проверять» — проверяет минимум (арх 006 §2); для замка коллекции минимум — что тот,
    кто его держит, не умер. Проверка — O(1) по объекту потока держателя (`Thread.is_alive`), а не
    обход `threading.enumerate()`: обход тысячи потоков под глобальным замком `threading` на каждом
    кванте каждого ожидающего — конвой, который на свободно-поточной сборке душит даже главный поток
    (CI `3.13t`, тест пула: 6 квантов по 100 мс за 25 секунд).
    """
    return primitive._holders_alive


def running_loop_or_none():
    """Цикл событий, крутящийся в ЭТОМ потоке, или `None` (ТЗ 1.15ж, пакет 3.3: X-06) — одно место приватного
    `asyncio._get_running_loop`: публичный `get_running_loop` вне цикла бросает, а слою нужен вопрос без исключения."""
    return asyncio._get_running_loop()


def in_loop_thread():
    """Крутится ли в ЭТОМ потоке event loop (железное правило этажей, арх 006 §3)."""
    return running_loop_or_none() is not None


def call_in_loop(loop, fn):
    """Исполнить `fn()` в потоке цикла `loop` — единственный переход «поток → цикл» слоя (арх 006 §3): из самого
    потока цикла — сразу; из чужого — `call_soon_threadsafe`. `False` — цикл уже закрыт, исполнять некому (это не
    ошибка вызывающего: будить мёртвый цикл нечем, а решать, что делать дальше, — ему)."""
    if running_loop_or_none() is loop:
        fn()
        return True
    try:
        loop.call_soon_threadsafe(fn)
    except RuntimeError:
        return False
    return True


class WaitablePrimitive:
    """Общее для всех ожидающих примитивов: имя, уровень, Slim, отладка, цикл Правила 3."""

    kind = 'primitive'
    #: Участвует ли в иерархии захвата и графе ожидания (замки — да; сигналы и очереди — нет).
    is_lock = False
    #: Тяжёлое ожидание (межпроцессное) — квант по умолчанию 1 с вместо межпоточного.
    heavy = False

    def __init__(self, name=None, *, level=LEVEL_DEFAULT, spin=None, quantum=None, floor_check=True):
        if name is not None and not isinstance(name, str):
            raise TypeError(f'имя примитива — строка, получено {type(name).__name__}')
        if not isinstance(level, int):
            raise TypeError(f'уровень иерархии — целое число, получено {type(level).__name__}')
        if spin is not None and (not isinstance(spin, int) or spin < 0):
            raise ValueError(f'spin — неотрицательное целое, получено {spin!r}')
        if quantum is not None:
            resolve_quantum(quantum)
        self._name = name if name is not None else f'{type(self).__name__}@{id(self):x}'
        self._level = level
        self._spin = spin
        self._quantum = quantum
        #: Проверка этажей при блокировке. Выключают только внутренние замки коллекций слоя: их
        #: критические секции — наносекунды по построению, и канон зовёт коллекции из корутин напрямую.
        self._floor_check = floor_check
        #: Число припаркованных ожидающих; правится под `_waiting_guard` — на свободно-поточной сборке
        #: `+= 1` из тысячи потоков теряет обновления, а от счётчика зависит решение «крутиться или нет».
        self._waiting = 0
        self._waiting_guard = threading.Lock()
        self._last_acquired = None
        self._history = None

    # --- свойства ---

    @property
    def name(self):
        return self._name

    @property
    def level(self):
        return self._level

    @property
    def spin(self):
        return self._spin if self._spin is not None else settings.current().spin

    @property
    def quantum(self):
        return resolve_quantum(self._quantum, self.heavy)

    def __repr__(self):
        return f'{type(self).__name__}({self._name!r})'

    # --- контракт конкретного примитива ---

    def _try_once(self, timeout):
        """Одна попытка на `timeout` секунд (0 — мгновенная); успех — `True`. Держатель пишется здесь же."""
        raise NotImplementedError

    def _holder_info(self):
        """Описание держателя для ошибок и снимков или `None`."""
        return None

    def _holder_threads(self):
        """Ident'ы потоков-держателей — для графа ожидания."""
        return ()

    def _holders_alive(self):
        """Живы ли потоки-держатели (O(1), по объектам потоков); без держателей — `True`."""
        return True

    # --- цикл Правила 3 ---

    def _wait(self, sanity, quantum, try_once, *, what='захват', graph=True, undo=None):
        """Цикл Правила 3: spin → квант → `sanity()` → квант… Возвращается только успехом.

        `graph` — регистрировать ребро в графе ожидания (только захваты замков; ожидание пульса — нет);
        `undo` — как отменить только что состоявшийся захват, если в этот же миг пришла ошибка цикла
        (вторая сторона дедлока обязана получить ошибку, даже если первая уже отпустила замок).
        """
        quantum = resolve_quantum(quantum, self.heavy)
        mode = settings.current().debug
        if self._floor_check and mode != _DEBUG_OFF and in_loop_thread():
            raise FloorViolationError(
                f'{what} «{self._name}» из потока event loop: блокирующее ожидание поточного примитива '
                f'в потоке лупа — фриз всей системы; из корутины — только асинхронный этаж (арх 006 §3)')
        # Spin — только пока никто не припаркован в kernel-ожидании: иначе крутящиеся новички перебивают
        # тех, кто уже ждёт (barging), и припаркованный поток голодает — CI `3.13t`, тест пула.
        spin = self.spin if not self._waiting else 0
        if spin:
            ladder = SpinWait()
            for _ in range(spin):
                if try_once(0):
                    return
                ladder.spin_once()
        verbose = graph and mode == _DEBUG_VERBOSE and self.is_lock
        if verbose:
            debug.graph_register_wait(self)
        with self._waiting_guard:
            self._waiting += 1
        started = time.monotonic()
        quanta = 0
        try:
            while True:
                if try_once(quantum):
                    if verbose:
                        error = debug.graph_take_poison(self)
                        if error is not None:
                            (undo or self.release)()
                            raise error
                    return
                quanta += 1
                if verbose:
                    debug.graph_poison_check(self)
                if not sanity():
                    raise WaitExhaustedError(
                        self._name, elapsed=time.monotonic() - started, quanta=quanta,
                        holder=self._holder_info(), what=what)
        finally:
            with self._waiting_guard:
                self._waiting -= 1
            if verbose:
                debug.graph_unregister_wait()

    # --- учёт захвата в отладочном режиме ---

    def _before_acquire(self, mode):
        if self.is_lock and mode != _DEBUG_OFF:
            debug.hierarchy_check(self)

    def _on_acquired(self, mode):
        if mode == _DEBUG_OFF:
            return
        if self.is_lock:
            debug.hierarchy_push(self)
        if mode == _DEBUG_VERBOSE:
            record = (debug.thread_label(), time.monotonic(), debug.caller_location(3))
            history = self._history
            if history is None:
                history = self._history = collections.deque(maxlen=settings.current().history)
            history.append(record)
            self._last_acquired = record
        else:
            self._last_acquired = (debug.thread_label(), None, None)

    def _on_released(self):
        if self.is_lock and settings.current().debug != _DEBUG_OFF:
            debug.hierarchy_pop(self)

    def debug_snapshot(self):
        """Состояние для отладочной панели: неблокирующе, без гарантий согласованности."""
        snapshot = {
            'name': self._name, 'kind': self.kind, 'level': self._level, 'waiting': self._waiting,
            'holder': self._holder_info(), 'last_acquired': self._last_acquired,
        }
        if self._history is not None:
            snapshot['history'] = tuple(self._history)
        return snapshot


class AsyncWaitablePrimitive:
    """База асинхронного этажа: те же сигнатуры, тот же цикл — в `async def` (арх 006 §2)."""

    kind = 'async-primitive'

    def __init__(self, name=None, *, quantum=None):
        if name is not None and not isinstance(name, str):
            raise TypeError(f'имя примитива — строка, получено {type(name).__name__}')
        if quantum is not None:
            resolve_quantum(quantum)
        self._name = name if name is not None else f'{type(self).__name__}@{id(self):x}'
        self._quantum = quantum
        self._waiting = 0
        self._last_acquired = None

    @property
    def name(self):
        return self._name

    @property
    def quantum(self):
        return resolve_quantum(self._quantum)

    def __repr__(self):
        return f'{type(self).__name__}({self._name!r})'

    #: Участвует ли в графе ожидания (замки задач — да; сигналы и очереди — нет).
    is_lock = False

    def _holder_info(self):
        return None

    def _holder_threads(self):
        """Ключи задач-держателей — для графа ожидания (`('task', id)`)."""
        return ()

    async def _wait_async(self, sanity, quantum, try_once_async, *, what='захват', graph=True, undo=None):
        quantum = resolve_quantum(quantum)
        verbose = graph and self.is_lock and settings.current().debug == _DEBUG_VERBOSE
        me = task_key() if verbose else None
        if verbose:
            debug.graph_register_wait(self, me, task_label())
        self._waiting += 1
        started = time.monotonic()
        quanta = 0
        try:
            while True:
                if await try_once_async(quantum):
                    if verbose:
                        error = debug.graph_take_poison(self, me)
                        if error is not None:
                            (undo or self.release)()
                            raise error
                    return
                quanta += 1
                if verbose:
                    debug.graph_poison_check(self, me)
                if not sanity():
                    raise WaitExhaustedError(
                        self._name, elapsed=time.monotonic() - started, quanta=quanta,
                        holder=self._holder_info(), what=what)
        finally:
            self._waiting -= 1
            if verbose:
                debug.graph_unregister_wait(me)

    def _on_acquired(self):
        if settings.current().debug != _DEBUG_OFF:
            self._last_acquired = task_label()

    def debug_snapshot(self):
        return {'name': self._name, 'kind': self.kind, 'waiting': self._waiting,
                'holder': self._holder_info(), 'last_acquired': self._last_acquired}


def task_key():
    """Ключ текущей задачи в графе ожидания: `('task', id(задачи))`; вне задачи — по потоку."""
    task = asyncio.current_task()
    return ('task', id(task)) if task is not None else ('task', threading.get_ident())


def task_label():
    """Подпись текущей asyncio-задачи для держателя (асинхронный этаж)."""
    task = asyncio.current_task()
    operation = context.current_operation.get()
    label = task.get_name() if task is not None else f'no-task#{threading.get_ident()}'
    return label + (f' [{operation}]' if operation else '')


class _AsyncWaiters:
    """Очередь ожидающих задач одного примитива: `wait(timeout) → bool` (True — разбудили), `notify`.

    Сигнал — по фронту, ожидание — квантами, и между квантами есть зазор: таймер кванта истёк (обещание исполнено
    «нет»), а задача ещё не возобновилась и не положила новое обещание. Сигнал в этот зазор не теряется: `notify`
    видит истёкшее обещание, ещё стоящее в очереди, ставит на него пометку «сигнал был» и считает ждуна разбуженным;
    проснувшись, ждун возвращает «да» по пометке (ТЗ 1.15 §3 п.14, отчёт 1.15а вопрос 5). Порядок — FIFO.
    """

    __slots__ = ('_futures', '_late')

    def __init__(self):
        self._futures = collections.deque()
        self._late = set()                      # истёкшие обещания, получившие сигнал в зазор

    def __len__(self):
        return len(self._futures)

    async def wait(self, timeout):
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._futures.append(future)
        handle = loop.call_later(timeout, _timeout_future, future)
        try:
            woken = await future
        finally:
            handle.cancel()
            try:
                self._futures.remove(future)
            except ValueError:
                pass
            if future in self._late:
                self._late.discard(future)
                woken = True
        return woken

    def notify(self, count=1):
        woken = 0
        for future in self._futures:
            if woken >= count:
                break
            if not future.done():
                future.set_result(True)
                woken += 1
            elif future.cancelled():
                continue                        # ждун отменён (задача гаснет), ещё не вычеркнулся: сигнал не ему
            elif future.result() is False and future not in self._late:
                self._late.add(future)          # ждун в зазоре между квантами: сигнал — ему, по пометке
                woken += 1
        return woken

    def notify_all(self):
        return self.notify(len(self._futures))


def _timeout_future(future):
    if not future.done():
        future.set_result(False)
