# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста библиотеки TyphonHeavy над актами и дверями ядра (арх §4 п.1, §10, II.5.4).

Хостовая часть библиотеки (пул процессов-песочниц, `api`, канал ядра ФС) касается внешнего мира, времени и фоновой
работы только через подставленную дверь (`typhon_heavy.set_host`, контракт `HostMethods`). Модуль подставляет её в
`init` первым шагом — до любого запуска, иначе воркеры поднялись бы мимо актов. Методы двери ложатся так:

- процессы — акты ядра (арх §10): запуск `proc.spawn` в своей группе, запись `stdio.write`, чтение
  `stdio.read.begin/next/finish`, «жив ли» — синхронный `proc.alive`, снятие — `proc.kill` с деревом и `proc.wait`;
- запуск воркера — команда и окружение наши: интерпретатор актом `sys.executable`, номер хозяина актом `sys.pid`,
  в окружении только нужное воркеру (путь к пакету либы и следом каталог пакетов системы — ядру ФС песочницы нужен
  базовый слой сериализации 078; белые списки каталогов фасадов и ядер — библиотека отдаёт их списками, склеивает
  дверь разделителем путей системы; системные переменные запуска). Окружение хозяина (ключи, токены) в песочницу
  не едет. Аргументы интерпретатора — `python_args` либы (`-c` с загрузкой,
  ставящей пакет первым в путь: `-m` поставил бы первым текущий каталог);
- часы — грубые рабочие часы ядра, сон и срок ожидания с пределом — секундомер ядра (ожидание — в задаче
  вызывающего, срок стережёт один сторож на хост; пауза мира их замораживает);
  квант и проверка актуальности — у секундомера и примитивов слоя `sync/`;
- фон — задачи модуля (`kernel_spawn_task_non_atomic`), условие пула — `AsyncMonitor` слоя `sync/`;
- `at_exit` — пусто: закрытие пула делает подготовка к выгрузке модуля (`aclose`);
- `run_blocking` и `call_blocking` не реализуются: модуль ходит в библиотеку только асинхронно (синхронный путь
  библиотеки внятно отказывает), обработчик канала ядра ФС — корутина.

Выход каждого потока воркера (stdout — протокол, stderr — печать скрипта и диагностика) читает одна задача-насос на
поток: она держит единственного читателя `stdio.read.*` и складывает байты в очередь, из которой берут методы чтения
двери. Так отмена читающего не оставляет на одном читателе двух одновременных `stdio.read.next`.

Модуль выгружен (контекст погашен) — воркер считается снятым, акты не зовутся: библиотека спрашивает «жив ли» и на
пути отмены, когда выгрузка прервала задачу посреди работы.

Адаптер не общий с модулем TyphonLight — ни строки общего кода (арх §3: независимые модули)."""
import asyncio
import itertools
import os

import kernel
from kernel.acts import names as act_names
from kernel.clock import ClockWaitAbandonedError
from sync.async_floor import AsyncManualResetEvent, AsyncMonitor, AsyncQueue
from sync.collections_rw import ReadWriteDict

#: Байт за одно чтение насоса: размер трубы ОС по умолчанию (Linux — 64 КиБ); больше за раз всё равно не придёт.
PUMP_CHUNK = 65536
#: Предел одного ожидания данных насосом, секунды. Данные отдаются сразу по приходу (акт ждёт `select`), предел лишь
#: определяет, как часто простаивающий воркер стоит одного вызова акта; конец трубы приходит сразу, не по пределу.
PUMP_WAIT = 10.0
#: Срок дождаться уборки процесса после жёсткого снятия, секунды: убитый сигналом процесс ОС прибирает за миллисекунды;
#: не прибрался — талон остаётся карантину ядра (сирота прибирается).
KILL_REAP_WAIT = 5.0
PATH_VARIABLE = 'PYTHONPATH'
#: Каталог пакетов системы: ядро ФС песочницы берёт оттуда базовый слой сериализации (078) — он не поднимает ядро и
#: годится стороне без ядра (вердикт архитектора 20.10: пока так; общая папка либ — позже). В путь — после пакета.
SYSTEM_ROOT = os.path.dirname(os.path.dirname(kernel.__file__))
#: Переменные хозяина, без которых интерпретатор воркера не стартует: на Windows без `SYSTEMROOT` не
#: инициализируется источник случайности Python.
INHERITED_ENV = ('SYSTEMROOT',)
#: Разделитель списка путей `PYTHONPATH` по системе (акт `sys.platform`): `;` на Windows, `:` иначе.
WINDOWS = 'Windows'
PATH_SEPARATORS = {True: ';', False: ':'}

#: «Без предела» для библиотеки, секунды: сто лет. Сроки работы — механика ядра (таймаут тула; вердикт архитектора
#: 20.10), а выключить свой предел библиотека не даёт (ноль отвергает) — модуль отдаёт ей эту метку как предел задачи и
#: ответа канала ядра ФС, и `wait_for` двери считает её отсутствием предела.
NO_LIMIT = 100 * 365 * 24 * 3600.0

#: Метка конца потока в очереди насоса.
_END = object()


class _Stream:
    """Поток байт воркера: насос кладёт порции в очередь, чтение отдаёт не больше `size` байт; конец — `b''`."""

    __slots__ = ('_queue', '_rest', '_ended', '_alive')

    def __init__(self, name, alive):
        self._queue = AsyncQueue(name)
        self._rest = b''
        self._ended = False
        self._alive = alive

    def feed(self, data):
        self._queue.enqueue(data)

    def end(self):
        self._queue.enqueue(_END)

    async def read(self, size):
        if not self._rest:
            if self._ended:
                return b''
            item = await self._queue.dequeue(self._alive)
            if item is _END:
                self._ended = True
                self._queue.enqueue(_END)          # метку увидит и следующий читатель того же потока
                return b''
            self._rest = item
        out, self._rest = self._rest[:size], self._rest[size:]
        return out


class _Process:
    """Ручка процесса-воркера для библиотеки: талоны `proc.spawn`, два потока выхода и признаки конца их насосов."""

    __slots__ = ('talons', 'stdout', 'stderr', 'pumped', 'reaped')

    def __init__(self, talons, stdout, stderr):
        self.talons = talons
        self.stdout = stdout
        self.stderr = stderr
        self.pumped = (AsyncManualResetEvent('typhon_heavy.stdout_pumped'),
                       AsyncManualResetEvent('typhon_heavy.stderr_pumped'))
        self.reaped = False


class _Condition:
    """Условие пула библиотеки (`async with`, `wait`, `notify`, `notify_all`) над `AsyncMonitor` слоя `sync/`."""

    __slots__ = ('_monitor', '_alive')

    def __init__(self, alive):
        self._monitor = AsyncMonitor('typhon_heavy.pool')
        self._alive = alive

    async def __aenter__(self):
        await self._monitor.acquire(self._alive)
        return self

    async def __aexit__(self, *exc):
        self._monitor.release()
        return False

    async def wait(self):
        await self._monitor.wait(self._alive)

    def notify(self):
        self._monitor.pulse()

    def notify_all(self):
        self._monitor.pulse_all()


class _Background:
    """Хендл фоновой работы для библиотеки: `cancel()` и `await` поверх ручки задачи модуля."""

    __slots__ = ('_handle', '_alive')

    def __init__(self, handle, alive):
        self._handle = handle
        self._alive = alive

    def cancel(self):
        self._handle.cancel()

    def __await__(self):
        return self._handle.result_async(self._alive).__await__()


async def _await(awaitable):
    return await awaitable


class _Deadline:
    """Срок одного ожидания `wait_for`: задача вызывающего, секундомер, состояние. Состояние меняют только сторож и
    сама задача, оба — в цикле событий ядра."""

    WAITING = 'waiting'
    FIRED = 'fired'
    SETTLED = 'settled'

    __slots__ = ('task', 'stopwatch', 'state')

    def __init__(self, task, stopwatch):
        self.task = task
        self.stopwatch = stopwatch
        self.state = self.WAITING

    def settle(self):
        """Ожидание кончилось → отменил ли его сторож по сроку."""
        if self.state == self.WAITING:
            self.state = self.SETTLED
        return self.state == self.FIRED


class ActsHost:
    """Дверь хоста библиотеки (контракт `typhon_heavy.HostMethods`; методы зовутся библиотекой по именам)."""

    def __init__(self, ctx):
        self._ctx = ctx
        self._deadlines = ReadWriteDict('typhon_heavy.deadlines')
        self._deadline_ids = itertools.count(1)
        self._wake = AsyncManualResetEvent('typhon_heavy.deadlines.wake')
        self._watchdog = None

    def _alive(self):
        return self._ctx.is_alive

    def _act(self, name):
        return self._ctx.kernel_get_act_atomic(name)

    # --- процессы (контракт ProcessIOMethods) ---

    async def spawn(self, command, env):
        # Синхронный акт, а не двойник `_async`: отмена ожидания двойника прерывает лишь ожидание, а процесс в
        # потоке пула рождается всё равно — талоны пропали бы, и процесс некому было бы снять (найдено стендом
        # python_scripts 21.10). Запуск — миллисекунды; точки `await` между рождением процесса и талонами нет.
        talons = self._act(act_names.PROC_SPAWN_ACT_NAME).run(list(command), None, dict(env), True).value
        process = _Process(talons, _Stream('typhon_heavy.stdout', self._alive),
                           _Stream('typhon_heavy.stderr', self._alive))
        self._ctx.kernel_spawn_task_non_atomic(self._pump, talons.stdout, process.stdout, process.pumped[0],
                                               name='песочница: stdout')
        self._ctx.kernel_spawn_task_non_atomic(self._pump, talons.stderr, process.stderr, process.pumped[1],
                                               name='песочница: stderr')
        return process

    async def _pump(self, stream_talon, stream, pumped):
        """Единственный читатель потока воркера: порции — в очередь, конец — меткой и закрытием потока, конец работы
        насоса — событием (уборка процесса гасит талоны потоков, поэтому снятие ждёт насосы до уборки). Модуль
        выгружен — насос уходит, не трогая актов погашенным контекстом."""
        try:
            reader = (await self._act(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(stream_talon, PUMP_CHUNK)).value
            try:
                while self._alive():
                    data = (await self._act(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, PUMP_WAIT)).value
                    if data is None:
                        break
                    if data:
                        stream.feed(data)
            finally:
                stream.end()
                if self._alive():
                    await self._act(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader)
                    await self._act(act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)).run_async(stream_talon)
        finally:
            pumped.set()

    async def write(self, handle, data):
        await self._act(act_names.STDIO_WRITE_ACT_NAME).run_async(handle.talons.stdin, bytes(data))

    async def read_stdout(self, handle, size):
        return await handle.stdout.read(size)

    async def read_stderr(self, handle, size):
        return await handle.stderr.read(size)

    def is_alive(self, handle):
        if handle.reaped or not self._alive():
            return False
        return self._act(act_names.PROC_ALIVE_ACT_NAME).run(handle.talons.process).value

    async def kill(self, handle):
        """Снять воркер вместе с группой (`tree=True`, группа назначена при запуске), закрыть его вход и прибрать;
        выходы насосы закрывают сами по концу труб — их конец дожидается до уборки, которая гасит талоны потоков.
        Модуль выгружен — снимать нечем: акты погашенным контекстом не зовутся; воркер, потерявший хозяина, завершается
        сам (следит за номером родителя)."""
        if handle.reaped or not self._alive():
            return
        process = handle.talons.process
        await self._act(act_names.async_twin(act_names.PROC_KILL_ACT_NAME)).run_async(process, True)
        for pumped in handle.pumped:       # трубы убитого закрыты — насосы дочитывают конец сразу
            await self._ctx.kernel_create_stopwatch_atomic(KILL_REAP_WAIT).wait_async(pumped, sanity=self._alive)
        await self._act(act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)).run_async(handle.talons.stdin)
        code = (await self._act(act_names.PROC_WAIT_ACT_NAME).run_async(process, KILL_REAP_WAIT)).value
        if code is not None:
            handle.reaped = True

    def kill_now(self, handle):
        """Необязательный метод двери: снять осиротевший воркер синхронно (цикл, в котором он жил, уже закрыт)."""
        if not handle.reaped and self._alive():
            self._act(act_names.PROC_KILL_ACT_NAME).run(handle.talons.process, True)

    # --- запуск воркера ---

    def worker_launch(self, launch):
        """Команда и окружение воркера по описанию библиотеки (`describe_worker()`)."""
        executable = self._act(act_names.EXECUTABLE_ACT_NAME).run().value
        system = self._act(act_names.PLATFORM_ACT_NAME).run().value.system
        separator = PATH_SEPARATORS[system == WINDOWS]
        env = {PATH_VARIABLE: separator.join((launch['package_root'], SYSTEM_ROOT)),
               launch['parent_pid_variable']: str(self._act(act_names.PID_ACT_NAME).run().value)}
        for name in INHERITED_ENV:
            value = self._act(act_names.ENV_GET_ACT_NAME).run(name).value
            if value is not None:
                env[name] = value
        env.update(launch.get('env') or {})
        for name, paths in (launch.get('env_lists') or {}).items():     # белые списки каталогов — склеивает дверь
            if paths:
                env[name] = separator.join(paths)
        return [executable] + list(launch['python_args']), env

    # --- время, ожидание, фон ---

    def monotonic(self):
        return self._ctx.kernel_get_coarse_time_atomic().work

    async def sleep(self, seconds):
        await self._ctx.kernel_create_stopwatch_atomic(seconds).wait_async(sanity=self._alive)

    async def wait_for(self, awaitable, seconds):
        """Дождаться `awaitable` не дольше `seconds` рабочих секунд; не дождались — отменить и поднять `TimeoutError`
        (контракт двери).

        **Без предела** (`None` или метка модуля `NO_LIMIT`) — ожидаемое исполняется прямо здесь, в контексте
        вызывающего: так библиотека ждёт результат прогона и ответ обработчика канала ядра ФС, а обработчик зовёт
        файловые акты — затенённый акт модуля файлов узнаёт ленту по контексту тела тула. Срок им ставит ядро
        (таймаут тула снимает тело целиком). **С пределом** (запуск воркера, сборщик вывода) — тоже в задаче
        вызывающего, без новой задачи (выгружающемуся модулю ядро новых задач не даёт, а двери зовут и из подготовки к
        выгрузке); срок стережёт один сторож на хост (`_watch`): вышел срок — отменяет задачу вызывающего с пометкой,
        здесь отмена снимается и превращается в `TimeoutError`."""
        if seconds is None or seconds >= NO_LIMIT:
            return await awaitable
        self._ensure_watchdog()
        task = asyncio.current_task()
        deadline = _Deadline(task, self._ctx.kernel_create_stopwatch_atomic(seconds))
        key = next(self._deadline_ids)
        self._deadlines.set(key, deadline)
        self._wake.set()
        try:
            value = await awaitable
        except BaseException:
            if not deadline.settle():
                raise
            task.uncancel()
            raise TimeoutError() from None
        finally:
            self._deadlines.try_remove(key)
        if deadline.settle():          # отмену по сроку ожидаемое проглотило — срок вышел всё равно
            task.uncancel()
            raise TimeoutError()
        return value

    def _ensure_watchdog(self):
        """Сторож сроков — задача модуля, одна на хост, ставится первым ожиданием (модуль жив). Проверка и постановка —
        без `await` между ними: двери зовут в цикле событий ядра, двух сторожей не будет."""
        if self._watchdog is None:
            self._watchdog = self._ctx.kernel_spawn_task_non_atomic(self._watch, name='typhon_heavy: сторож сроков')

    async def _watch(self):
        """Сторож сроков `wait_for`: вышел срок ожидания — отменить задачу вызывающего, пока она стоит внутри ожидаемого
        (сторож и вызывающий — в одном цикле событий: пока запись «ждёт», вызывающий не дошёл до её закрытия).
        Спит до ближайшего срока либо до новой записи."""
        try:
            while self._alive():
                self._wake.clear()
                nearest = None
                for deadline in self._deadlines.values_snapshot():
                    if deadline.state != _Deadline.WAITING:
                        continue
                    if deadline.stopwatch.expired:
                        deadline.state = _Deadline.FIRED
                        deadline.task.cancel()
                        continue
                    left = deadline.stopwatch.remaining
                    nearest = left if nearest is None or left < nearest else nearest
                await self._ctx.kernel_create_stopwatch_atomic(nearest).wait_async(self._wake, sanity=self._alive)
        except ClockWaitAbandonedError:
            return None             # модуль выгружен или ядро завершено — стеречь больше нечего
        return None

    def start_background(self, coroutine, name):
        return _Background(self._ctx.kernel_spawn_task_non_atomic(_await, coroutine, name=name), self._alive)

    def make_condition(self):
        return _Condition(self._alive)

    def at_exit(self, function):
        """Ничего: процесс системы не завершается мимо модуля — пул закрывает подготовка к выгрузке (`aclose`)."""
        return None
