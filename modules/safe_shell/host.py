# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста библиотеки SafeShell над актами и дверями ядра (контракт `safeshell.host_door.HostMethods`).

Хостовая часть библиотеки (пул рабочих процессов, ответчик канала, вторые половины команд) касается внешнего мира,
времени и фоновой работы только через дверь; модуль передаёт её каждому хосту (`Host(..., door=)`). Методы ложатся так:

- процессы — акты ядра `proc.*` / `stdio.*` (талоны — в карантине ядра, от имени модуля);
- данные запуска воркера — `sys.executable`, `sys.env.get`; запуск через `runpy` с путём либы первым — не `-m`
  (пакет с именем либы в текущем каталоге системы исполнился бы вместо неё); следом в путь — папки `lib/` модулей,
  давших команды (`set_import_paths`): файл команд зовёт библиотеку своего модуля по короткому имени;
- файлы команд — загрузка по пути `importlib.util` (решение архитектора 20.10: код служебных подпапок модулей
  грузится по пути, загружаемый файл сам под линтером); чужой файл объявляет команды через библиотеку по её
  короткому имени (`from safeshell.declaration import command`), как в воркере, где она лежит первой в пути, — здесь
  то же имя ведёт в копию модуля (`_library_alias`), тот же объект модуля, а не вторая загрузка;
- часы — грубые рабочие часы ядра, сон — секундомер ядра; ожидание с пределом — в задаче вызывающего, срок стережёт
  один сторож на хост (выгружающемуся модулю ядро новых задач не даёт, а двери зовут и из подготовки к выгрузке);
- фон — задачи модуля (`kernel_spawn_task_non_atomic`), условие и замок — `AsyncMonitor` слоя `sync/`.

Выход каждого потока воркера читает одна задача-насос: единственный читатель `stdio.read.*` складывает байты в
очередь, из которой берут методы чтения двери.

Устройство повторяет дверь модуля TyphonLight: код между модулями не общий (модули самодостаточны, импорт чужого модуля
запрещён), контракт у двух библиотек один."""
import asyncio
import importlib.util
import itertools
import os
import sys

from kernel.acts import names as act_names
from kernel.clock import ClockWaitAbandonedError
from kernel.serialization import kernel_serialize_value_non_atomic
from sync.async_floor import AsyncManualResetEvent, AsyncMonitor, AsyncQueue
from sync.collections_rw import ReadWriteDict
from modules.safe_shell.lib import safeshell
from modules.safe_shell.lib.safeshell import declaration, executor

#: Байт за одно чтение насоса: размер трубы ОС по умолчанию (Linux — 64 КиБ); больше за раз всё равно не придёт.
PUMP_CHUNK = 65536
#: Предел одного ожидания данных насосом, секунды: данные отдаются сразу по приходу, предел лишь задаёт, как часто
#: простаивающий воркер стоит одного вызова акта; выход по закрытию трубы приходит сразу.
PUMP_WAIT = 10.0
#: Срок дождаться уборки процесса после жёсткого снятия, секунды: убитый сигналом процесс ОС прибирает за миллисекунды.
KILL_REAP_WAIT = 5.0
#: Переменные окружения хозяина, без которых интерпретатор воркера не стартует: на Windows без `SYSTEMROOT` не
#: инициализируется источник случайности Python. Остальное окружение воркеру не передаётся.
INHERITED_ENV = ('SYSTEMROOT',)
#: Имя Windows в ответе акта `sys.platform` (`platform.system()`).
WINDOWS_SYSTEM = 'Windows'
#: Кодировки текста ОС на Windows для потока ошибок упавшего процесса: ANSI и консоль (письмо автора SafeShell 0.6.0).
WINDOWS_TEXT_ENCODINGS = ('mbcs', 'oem')
#: Префикс имён модулей, под которыми грузятся файлы команд: имя обязано быть своим у каждого файла (реестр отличает
#: классы файла от импортированных по `__module__`).
COMMAND_MODULE_PREFIX = 'safe_shell_command_'
#: Короткое имя библиотеки, под которым чужие файлы команд её импортируют (в воркере оно настоящее).
LIBRARY_NAME = 'safeshell'
#: Начало строки запуска воркера после пути импорта: настройки модулей-поставщиков (блок 078 литералом байтов в
#: строке запуска — не текстовая форма данных, а сами байты блока) разворачиваются копией 078 библиотеки и становятся
#: модулем `provider_settings` раньше, чем запустится воркер библиотеки (арх §0.5, v26.113). Форма — как в исполнителе
#: TyphonHeavy 0.8.0: `SETTINGS` заморожен вглубь (таблицы — только для чтения, списки — кортежи), `get(модуль)` отдаёт
#: свежую изменяемую копию — код команд, правящий своё, не портит общее.
PROVIDER_PRELUDE = ('import copy as _copy, types\n'
                    'from safeshell import serial as _serial\n'
                    '_provider = types.ModuleType("provider_settings")\n'
                    '_raw = _serial.load({blob!r})\n'
                    'def _freeze(value):\n'
                    '    if isinstance(value, dict):\n'
                    '        return types.MappingProxyType({{key: _freeze(item) for key, item in value.items()}})\n'
                    '    if isinstance(value, (list, tuple)):\n'
                    '        return tuple(_freeze(item) for item in value)\n'
                    '    return value\n'
                    '_provider.SETTINGS = _freeze(_raw)\n'
                    'def _provider_get(module, _settings=_raw, _copy=_copy):\n'
                    '    return _copy.deepcopy(_settings.get(module, {{}}))\n'
                    '_provider.get = _provider_get\n'
                    'sys.modules["provider_settings"] = _provider\n'
                    'del _copy, types, _serial, _provider, _raw, _freeze, _provider_get\n')

_END = object()


class _Stream:
    """Поток байт воркера: насос кладёт порции в очередь, чтение дверью отдаёт не больше `size` байт — всё, что уже
    пришло (как `StreamReader.read` двери либы по умолчанию), а не одну порцию насоса: иначе «последние слова» упавшего
    процесса (`failure_text` либы) обрывались на первой строке трассировки (трасса `marrow` 09.11)."""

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
                self._queue.enqueue(_END)          # метку видит и второй читатель
                return b''
            self._rest = item
        while len(self._rest) < size and not self._ended:
            found, item = self._queue.try_dequeue()
            if not found:
                break
            if item is _END:
                self._ended = True
                self._queue.enqueue(_END)
                break
            self._rest += item
        out, self._rest = self._rest[:size], self._rest[size:]
        return out


class _Process:
    """Ручка воркера для библиотеки: талоны `proc.spawn`, два потока выхода и признаки конца их насосов."""

    __slots__ = ('talons', 'stdout', 'stderr', 'pumped', 'reaped')

    def __init__(self, talons, stdout, stderr):
        self.talons = talons
        self.stdout = stdout
        self.stderr = stderr
        self.pumped = (AsyncManualResetEvent('safe_shell.stdout_pumped'),
                       AsyncManualResetEvent('safe_shell.stderr_pumped'))
        self.reaped = False


class _Condition:
    """Условие пула библиотеки (`async with`, `wait`, `notify`, `notify_all`) над `AsyncMonitor` слоя `sync/`."""

    __slots__ = ('_monitor', '_alive')

    def __init__(self, alive, name):
        self._monitor = AsyncMonitor(name)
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
    """Дверь хоста библиотеки SafeShell (методы зовутся библиотекой по именам)."""

    def __init__(self, ctx):
        self._ctx = ctx
        self._loaded = itertools.count(1)
        self._deadlines = ReadWriteDict('safe_shell.deadlines')
        self._deadline_ids = itertools.count(1)
        self._wake = AsyncManualResetEvent('safe_shell.deadlines.wake')
        self._watchdog = None
        self._import_paths = ()
        self._provider_settings = kernel_serialize_value_non_atomic({})

    def _alive(self):
        return self._ctx.is_alive

    def _act(self, name):
        return self._ctx.kernel_get_act_atomic(name)

    # --- процессы ---

    async def spawn(self, command, env):
        # Синхронный акт, а не двойник `_async`: отмена ожидания двойника прерывает лишь ожидание, а процесс в
        # потоке пула рождается всё равно — талоны пропали бы, и процесс некому было бы снять (найдено стендом
        # python_scripts 21.10). Запуск — миллисекунды; точки `await` между рождением процесса и талонами нет.
        talons = self._act(act_names.PROC_SPAWN_ACT_NAME).run(list(command), None, dict(env), True).value
        process = _Process(talons, _Stream('safe_shell.stdout', self._alive), _Stream('safe_shell.stderr', self._alive))
        self._ctx.kernel_spawn_task_non_atomic(self._pump, talons.stdout, process.stdout, process.pumped[0],
                                               name='оболочка: stdout')
        self._ctx.kernel_spawn_task_non_atomic(self._pump, talons.stderr, process.stderr, process.pumped[1],
                                               name='оболочка: stderr')
        return process

    async def _pump(self, stream_talon, stream, pumped):
        """Единственный читатель потока воркера: порции — в очередь, конец потока — меткой и закрытием потока, конец
        работы насоса — событием (`kill` ждёт его до уборки, которая гасит талоны потоков)."""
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
        """Снять воркер вместе с группой, дождаться насосов, закрыть вход и прибрать; уже снятый — не ошибка."""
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

    def set_provider_settings(self, blob):
        """Настройки модулей-поставщиков одним блоком 078 (`providers.refresh`): воркеры, запущенные после этого,
        получают их модулем `provider_settings` (арх §0.5, v26.113). Новое поколение для уже запущенных поднимает
        `providers.on_settings_changed` (`Host.renew`)."""
        self._provider_settings = bytes(blob)

    def set_import_paths(self, paths):
        """Папки, которые воркеры, запущенные после этого, кладут в путь импорта следом за библиотекой (папки `lib/`
        модулей, давших команды). Уже запущенные воркеры доживают со своим путём: состав сменился — библиотека гасит
        простаивающие процессы прежнего состава сама."""
        self._import_paths = tuple(paths)

    def worker_launch(self, launch):
        executable = self._act(act_names.EXECUTABLE_ACT_NAME).run().value
        env = {'PYTHONPATH': launch['package_root']}
        for name in INHERITED_ENV:
            value = self._act(act_names.ENV_GET_ACT_NAME).run(name).value
            if value is not None:
                env[name] = value
        env.update(launch.get('env') or {})
        bootstrap = (f'import sys, runpy; sys.path[0] = {launch["package_root"]!r}; '
                     f'sys.path[1:1] = {list(self._import_paths)!r}\n'
                     + PROVIDER_PRELUDE.format(blob=self._provider_settings) +
                     f'runpy.run_module({launch["module"]!r}, run_name="__main__", alter_sys=True)')
        return [executable, '-c', bootstrap], env

    # --- файлы команд ---

    def load_command_file(self, path):
        """Файл команды по пути — модулем под своим именем у каждого файла; нет файла — `FileNotFoundError`, упал при
        загрузке — его исключение как есть (реестр библиотеки превратит его в отказ регистрации с причиной)."""
        _library_alias()
        name = f'{COMMAND_MODULE_PREFIX}{next(self._loaded)}_{os.path.splitext(os.path.basename(path))[0]}'
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise FileNotFoundError(path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    # --- время, ожидание, фон, синхронизация ---

    def monotonic(self):
        return self._ctx.kernel_get_coarse_time_atomic().work

    async def sleep(self, seconds):
        await self._ctx.kernel_create_stopwatch_atomic(seconds).wait_async(sanity=self._alive)

    async def wait_for(self, awaitable, seconds):
        """Дождаться `awaitable` не дольше `seconds` рабочих секунд; не дождались — отменить и поднять `TimeoutError`.

        Ожидание идёт в задаче вызывающего, без новой задачи: дверь зовут и из подготовки к выгрузке (снятие воркеров
        при закрытии хоста), а выгружающемуся модулю ядро новых задач не даёт. Срок стережёт один сторож на хост
        (`_watch`, задача модуля с первого ожидания): вышел срок — отменяет задачу вызывающего с пометкой, здесь
        отмена снимается и превращается в `TimeoutError`."""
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
            self._watchdog = self._ctx.kernel_spawn_task_non_atomic(self._watch, name='оболочка: сторож сроков')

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
        return _Condition(self._alive, 'safe_shell.pool')

    def make_lock(self):
        """Замок (`async with`) — то же условие слоя `sync/` без ожидания сигналов."""
        return _Condition(self._alive, 'safe_shell.lock')

    # --- машина (SafeShell 0.6.0: всё, что узнаётся о машине, либа спрашивает у двери) ---

    def _windows(self):
        return self._act(act_names.PLATFORM_ACT_NAME).run().value.system == WINDOWS_SYSTEM

    def path_style(self):
        """Стиль путей хоста: True — Windows (`C:/…`), False — POSIX; по ОС машины (акт `sys.platform`)."""
        return self._windows()

    def os_text_encodings(self):
        """Кодировки текста ОС для потока ошибок упавшего процесса (после строгого UTF-8): на Windows — ANSI и
        консоль; иначе — кодировка локали ОС (акт `sys.locale`, часть после точки: `ru_RU.KOI8-R` → `KOI8-R`), если
        она названа."""
        if self._windows():
            return WINDOWS_TEXT_ENCODINGS
        locale = self._act(act_names.LOCALE_ACT_NAME).run().value
        if not isinstance(locale, str) or '.' not in locale:
            return ()
        encoding = locale.split('.', 1)[1].split('@', 1)[0]
        return (encoding,) if encoding else ()


def _library_alias():
    """Короткое имя библиотеки и её подмодулей в `sys.modules` — псевдонимы модулей копии, которой пользуется реестр
    (объявление команды, найденное по короткому имени, обязано быть тем же классом, что видит реестр, — вторая
    загрузка дала бы другой). Ставится перед каждой загрузкой файла: имя ведёт в текущую копию."""
    prefix = safeshell.__name__
    for module in (safeshell, declaration, executor):
        sys.modules[LIBRARY_NAME + module.__name__[len(prefix):]] = module
