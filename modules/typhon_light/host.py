# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста библиотеки TyphonLight над актами и дверями ядра (арх §4 п.1, §10; II.5.2).

Хостовая часть библиотеки (пул процессов-песочниц) касается внешнего мира, времени и фоновой работы только через
подставленную дверь (`typhon_light.set_host`). Модуль подставляет её в `init` первым шагом — до любого запуска, иначе
воркеры поднялись бы мимо актов. Методы двери ложатся так:

- процессы — акты ядра `proc.*` / `stdio.*` (талоны — в карантине ядра, от имени модуля);
- данные запуска воркера — `sys.executable`, `sys.pid`, `sys.env.get`;
- часы — грубые рабочие часы ядра, сон и срок ожидания с пределом — секундомер ядра (ожидание — в задаче
  вызывающего, срок стережёт один сторож на хост; пауза мира их замораживает, вердикт
  19.10 «часы пула — рабочие»); квант и проверка актуальности — у секундомера и примитивов слоя `sync/`;
- фон — задачи модуля (`kernel_spawn_task_non_atomic`), условие пула — `AsyncMonitor` слоя `sync/`;
- `at_exit` — пусто: закрытие пула делает подготовка к выгрузке модуля (`aclose`);
- `run_blocking` не реализуется: модуль ходит в библиотеку только асинхронно, синхронный путь библиотеки внятно
  отказывает — так и нужно.

Выход каждого потока воркера (stdout — протокол, stderr — печать скрипта и диагностика) читает одна задача-насос на
поток: она держит единственного читателя `stdio.read.*` и складывает байты в очередь, из которой берут методы чтения
двери. Так отмена читающего (библиотека снимает слушателя вывода по концу задачи) не оставляет на одном читателе двух
одновременных `stdio.read.next`.

Адаптер не общий с модулем TyphonHeavy — ни строки общего кода (арх II.1.2)."""
import asyncio
import itertools

from kernel.acts import names as act_names
from kernel.clock import ClockWaitAbandonedError
from sync.async_floor import AsyncManualResetEvent, AsyncMonitor, AsyncQueue
from sync.collections_rw import ReadWriteDict

#: Байт за одно чтение насоса: размер трубы ОС по умолчанию (Linux — 64 КиБ); больше за раз всё равно не придёт.
PUMP_CHUNK = 65536
#: Предел одного ожидания данных насосом, секунды. Данные отдаются сразу по приходу (акт ждёт `select`), предел лишь
#: определяет, как часто простаивающий воркер пула стоит одного вызова акта: десять секунд — простой почти бесплатен,
#: а выход по закрытию трубы приходит сразу, не по пределу.
PUMP_WAIT = 10.0
#: Срок дождаться уборки процесса после жёсткого снятия, секунды: убитый сигналом процесс ОС прибирает за миллисекунды;
#: не прибрался за этот срок — талон остаётся карантину ядра (сирота прибирается).
KILL_REAP_WAIT = 5.0
#: Переменные окружения хозяина, без которых интерпретатор воркера не стартует: на Windows без `SYSTEMROOT` не
#: инициализируется источник случайности Python. Остальное окружение хозяина воркеру не передаётся.
INHERITED_ENV = ('SYSTEMROOT',)

#: Метка конца потока в очереди насоса.
_END = object()


class _Stream:
    """Поток байт воркера: насос кладёт порции в очередь, чтение дверью отдаёт не больше `size` байт."""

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
                self._queue.enqueue(_END)          # метку видит и второй читатель (stderr читают слушатель и диагностика)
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
        self.pumped = (AsyncManualResetEvent('typhon_light.stdout_pumped'),
                       AsyncManualResetEvent('typhon_light.stderr_pumped'))
        self.reaped = False


class _Condition:
    """Условие пула библиотеки (`async with`, `wait`, `notify`, `notify_all`) над `AsyncMonitor` слоя `sync/`."""

    __slots__ = ('_monitor', '_alive')

    def __init__(self, alive):
        self._monitor = AsyncMonitor('typhon_light.pool')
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
    """Дверь хоста библиотеки (контракт `typhon_light.HostMethods`; методы зовутся библиотекой по именам)."""

    def __init__(self, ctx):
        self._ctx = ctx
        self._deadlines = ReadWriteDict('typhon_light.deadlines')
        self._deadline_ids = itertools.count(1)
        self._wake = AsyncManualResetEvent('typhon_light.deadlines.wake')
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
        process = _Process(talons, _Stream('typhon_light.stdout', self._alive), _Stream('typhon_light.stderr', self._alive))
        self._ctx.kernel_spawn_task_non_atomic(self._pump, talons.stdout, process.stdout, process.pumped[0],
                                               name='воркер: stdout')
        self._ctx.kernel_spawn_task_non_atomic(self._pump, talons.stderr, process.stderr, process.pumped[1],
                                               name='воркер: stderr')
        return process

    async def _pump(self, stream_talon, stream, pumped):
        """Единственный читатель потока воркера: порции — в очередь, конец потока — меткой и закрытием потока, конец работы насоса —
        событием (уборка процесса гасит талоны потоков, поэтому `kill` ждёт его до уборки). Модуль выгружен — насос
        уходит, не трогая актов погашенным контекстом."""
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
        if handle.reaped:
            return False
        return self._act(act_names.PROC_ALIVE_ACT_NAME).run(handle.talons.process).value

    async def kill(self, handle):
        """Снять воркер вместе с группой (`tree=True`, группа назначена при запуске), закрыть его вход и прибрать;
        выходы насосы закрывают сами по концу труб — их конец дожидается до уборки, которая гасит талоны потоков."""
        if handle.reaped:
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
        if not handle.reaped:
            self._act(act_names.PROC_KILL_ACT_NAME).run(handle.talons.process, True)

    # --- запуск воркера ---

    def worker_launch(self, launch):
        executable = self._act(act_names.EXECUTABLE_ACT_NAME).run().value
        env = {'PYTHONPATH': launch['package_root'],
               launch['parent_pid_variable']: str(self._act(act_names.PID_ACT_NAME).run().value)}
        for name in INHERITED_ENV:
            value = self._act(act_names.ENV_GET_ACT_NAME).run(name).value
            if value is not None:
                env[name] = value
        env.update(launch.get('env') or {})
        # Аргументы интерпретатора — либы (`python_args`, 0.6.5: `-P -m <модуль>`): `-P` не ставит текущий каталог
        # процесса первым в путь, и пакет с именем библиотеки, подложенный туда (агент пишет файлы в рабочий каталог),
        # не исполнится вместо неё вне песочницы (письмо сессии TyphonHeavy 20.10). Пакет — через `PYTHONPATH`.
        return [executable] + list(launch['python_args']), env

    # --- время, ожидание, фон ---

    def monotonic(self):
        return self._ctx.kernel_get_coarse_time_atomic().work

    async def sleep(self, seconds):
        await self._ctx.kernel_create_stopwatch_atomic(seconds).wait_async(sanity=self._alive)

    async def wait_for(self, awaitable, seconds):
        """Дождаться `awaitable` не дольше `seconds` рабочих секунд; не дождались — отменить и поднять `TimeoutError`
        (контракт двери). Ожидание идёт в задаче вызывающего, без новой задачи (выгружающемуся модулю ядро новых задач
        не даёт, а двери зовут и из подготовки к выгрузке); срок стережёт один сторож на хост (`_watch`): вышел срок —
        отменяет задачу вызывающего с пометкой, здесь отмена снимается и превращается в `TimeoutError`."""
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
            self._watchdog = self._ctx.kernel_spawn_task_non_atomic(self._watch, name='typhon_light: сторож сроков')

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
