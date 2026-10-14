# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнитель — сторона воркера (ТЗ 1.11в §2.4). Процесс запускает точка входа `python -m launch.worker`: она
владеет циклом событий (до-ядерный код; в `kernel/` цикл не крутит никто — инвариант встраивания, канон 070).

Процесс без ядра: ни `Kernel`, ни менеджеров, ни актов — он сам есть внешняя среда, поэтому stdio и импорт трогает
напрямую (исключение белого списка 041 для стороны без ядра, как у канала 11б). Точка входа первым действием
перенаправляет stdout в stderr и отдаёт исполнителю сохранённый дескриптор; исполнитель строит `DescriptorChannel` над
stdin и этим дескриптором, нативный протокол (ответ едет родителю с ядром, тела байтами; восстановление — контекстом
стороны без ядра), `Transceiver` и крутит цикл «задача → `do_work` → ответ».

Исключение задачи ловится на границе задачи и уезжает ответом-ошибкой; воркер жив. Задача завершения — ответ `0` и
выход с кодом 0. Таблица удалённых объектов и разрешение ссылок — `WorkerSide` (общая с внутрипроцессным бэкендом). Конец потока stdin (родитель закрыл канал или умер) — выход. Импорт по строке живёт в одной
функции — `resolve_callable` (узаконенное исключение правила `dynamic_import`): модуль импортируется один раз и
держится до смерти воркера.
"""
import contextvars
import gc
import importlib
import inspect
import os
import sys
import traceback
import weakref

from kernel.serialization.structural import (DetachedUnpackContext, PackModes, RECIPIENT_PROCESS_WITH_KERNEL,
                                             StructureError)
from kernel.transport.channel import DescriptorChannel
from kernel.transport.errors import TransportClosedError
from kernel.transport.native_protocol import NativeTransportProtocol
from kernel.transport.transceiver import Transceiver
from kernel.workers.errors import RemoteObjectError
from kernel.workers.tasks import CallablePath, RemoteObjectRef, TaskFailure, TaskResult, WorkerTask
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread

#: Этот процесс — процесс-воркер пула (ставит исполнитель первым действием). Процесс системы и внутрипроцессный
#: режим пула воркером не являются: там правила ядра.
_WORKER_PROCESS = False


def is_worker_process():
    """Исполняемся ли в процессе-воркере пула (вердикт 1.11г): здесь нет ядра, замка и цикла, который можно
    задушить, — сторона без ядра читает файл по ссылке синхронно, и синхронная попытка у чанка всегда удаётся."""
    return _WORKER_PROCESS


#: Метки хода (вердикт 1.11г). Код задачи отмечается `mark_progress(text)` — «я здесь». В процессе-воркере метка —
#: строка в stderr с опознавательным префиксом и порядковым номером задачи: пул читает stderr, помнит последнюю метку
#: и кладёт её в ошибку смерти или таймаута (знание, которое иначе умирает вместе с воркером). stderr — не канал
#: протокола (тот — stdin/stdout), а чистый вывод: обычные `print` остаются там же и метками не считаются. Номер
#: задачи обе стороны считают одинаково (каждая задача пройдена ровно раз), и метка, дочитанная с опозданием уже
#: после начала следующей задачи, к следующей не пристаёт — по построению, а не по удачным таймингам. Во
#: внутрипроцессном режиме stderr не слушается: метка кладётся в приёмник, который бэкенд ставит на время задачи
#: (`contextvars` — едет в корутину и в поток пула слоя); вне пула метка никуда не идёт.
PROGRESS_MARK_PREFIX = b'@@progress '
_task_serial = 0
progress_sink = contextvars.ContextVar('kernel_workers_progress_sink', default=None)


class ProgressSink:
    """Приёмник меток текущей задачи во внутрипроцессном режиме: последняя метка или `None`."""
    __slots__ = ('mark',)

    def __init__(self):
        self.mark = None


def mark_progress(text):
    """Отметиться: «я здесь» — одна строка (переводы строк внутри заменяются пробелами). Доехала ли метка до пула,
    если воркер умер сразу после неё, — не гарантируется: лучшего знания у пула нет."""
    line = ' '.join(str(text).splitlines())
    if _WORKER_PROCESS:
        sys.stderr.write(format_progress_line(_task_serial, line))
        sys.stderr.flush()
        return
    sink = progress_sink.get()
    if sink is not None:
        sink.mark = line


def format_progress_line(serial, text):
    return f'{PROGRESS_MARK_PREFIX.decode("ascii")}{serial} {text}\n'


def parse_progress_line(line):
    """Строка stderr (байты, без перевода строки) → `(номер задачи, метка)` или `None`, если это не метка."""
    if not line.startswith(PROGRESS_MARK_PREFIX):
        return None
    serial, _, text = line[len(PROGRESS_MARK_PREFIX):].decode('utf-8', 'replace').partition(' ')
    return (int(serial), text) if serial.isdigit() else None

def resolve_callable(module, qualname):
    """Функция по пути: импорт модуля по имени (один раз — дальше из `sys.modules`) и спуск по полному имени."""
    target = importlib.import_module(module)
    for part in qualname.split('.'):
        target = getattr(target, part)
    return target


async def call_here(fn, args, kwargs):
    """Позвать тело в текущем потоке: синхронное — прямо (задача у воркера одна), корутина — `await`."""
    result = fn(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


def _step(iterator):
    """Шаг обычного итератора без выпуска `StopIteration` наружу (в корутине он стал бы `RuntimeError`, PEP 479)."""
    try:
        return True, next(iterator)
    except StopIteration:
        return False, None


class WorkerSide:
    """Сторона исполнения задач воркера (ТЗ 1.11г §2.2): разрешение пути, вызов тела, таблица удалённых объектов.

    Исполнитель и внутрипроцессный бэкенд различаются только способом звать тело — `call(fn, args, kwargs)`:
    прямо или в пуле потоков слоя. Таблица и семантика задач — одни. Таблица живёт в одном потоке цикла и меняется
    только между точками ожидания — гонок нет по построению (задача у воркера одна за раз)."""

    def __init__(self, call=call_here):
        self._call = call
        self._objects = {}
        self._next_id = 0

    def object_count(self):
        return len(self._objects)

    def _object(self, object_id):
        try:
            return self._objects[object_id]
        except KeyError:
            raise RemoteObjectError(f'объекта #{object_id} в воркере нет: освобождён или не создавался') from None

    def _argument(self, value):
        if isinstance(value, RemoteObjectRef):
            return self._object(value.object_id)
        if isinstance(value, CallablePath):
            return resolve_callable(value.module, value.qualname)
        return value

    def _resolve(self, args, kwargs):
        """Аргументы верхнего уровня: ссылка → живой объект таблицы, путь к вызываемому → сам вызываемый."""
        return tuple(self._argument(a) for a in args), {k: self._argument(v) for k, v in kwargs.items()}

    async def invoke(self, module, qualname, args, kwargs):
        args, kwargs = self._resolve(args, kwargs)
        return await self._call(resolve_callable(module, qualname), args, kwargs)

    async def create(self, module, qualname, args, kwargs):
        args, kwargs = self._resolve(args, kwargs)
        made = await self._call(resolve_callable(module, qualname), args, kwargs)
        object_id = self._next_id
        self._next_id += 1
        self._objects[object_id] = made
        return object_id

    async def call_method(self, object_id, name, args, kwargs):
        target = self._object(object_id)
        args, kwargs = self._resolve(args, kwargs)
        return await self._call(getattr(target, name), args, kwargs)

    async def get_attribute(self, object_id, name):
        return getattr(self._object(object_id), name)

    async def set_attribute(self, object_id, name, value):
        setattr(self._object(object_id), name, value)

    async def release(self, object_id):
        self._object(object_id)
        del self._objects[object_id]

    async def next(self, object_id):
        target = self._object(object_id)
        if hasattr(target, '__anext__'):
            try:
                return True, await target.__anext__()
            except StopAsyncIteration:
                return False, None
        return await self._call(_step, (target,), {})

    async def clear(self):
        """Очистить таблицу: `(удалено, не_удалось)`. Объект со слабой ссылкой удалён, только если после удаления
        записи и сборки мусора он мёртв; живой — на него держится ссылка где-то ещё (утечка)."""
        watchers = []
        plain = 0
        for target in self._objects.values():
            try:
                watchers.append(weakref.ref(target))
            except TypeError:
                plain += 1
        self._objects.clear()
        target = None
        gc.collect()
        failed = sum(1 for watcher in watchers if watcher() is not None)
        return plain + len(watchers) - failed, failed


def failure_of(error):
    """Ответ-ошибка из исключения задачи: тип, текст, трасса текстом."""
    return TaskFailure(type(error).__name__, str(error), ''.join(traceback.format_exception(error)))


def result_pack_modes():
    """Режимы укладки ответа: адресат — родитель с ядром, тела байтами."""
    return PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL)


#: Код выхода воркера-сироты: родитель умер, ответ отдать некому (ТЗ 1.15ж, пакет 6.22).
EXIT_ORPHAN = 92
#: Период сторожа родителя: смена родителя видна за полсекунды и во время долгой задачи; чаще — пустая работа.
PARENT_WATCH_PERIOD = 0.5
#: `prctl`: сигнал процессу при смерти родителя (Linux, `<sys/prctl.h>`).
_PR_SET_PDEATHSIG = 1
#: Номер SIGKILL на Linux (`<asm/signal.h>`; POSIX закрепляет 9). Модуль `signal` ядру не импортируется: ядро не
#: владеет сигналами процесса (070 §8) — здесь нужно только число для ОС, не обработчик.
_SIGKILL = 9


def bind_to_parent_death():
    """Попросить ОС убить воркер вместе с родителем (Linux: `PR_SET_PDEATHSIG` = SIGKILL). Где механизма нет (macOS;
    Windows — это объект задания у родителя при запуске), привязка — без эффекта: остаётся сторож `ParentWatch`."""
    if not sys.platform.startswith('linux'):
        return
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_PDEATHSIG, _SIGKILL, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), 'prctl(PR_SET_PDEATHSIG) не удался: воркер не привязан к родителю')


class ParentWatch:
    """Сторож родителя (поток слоя примитивов): `parent_alive` перестал быть истиной — `on_orphan`. Канал замечает
    смерть родителя, только пока его ждут; долгая задача канал не ждёт — сторож замечает и её."""

    def __init__(self, parent_alive, *, on_orphan, period=PARENT_WATCH_PERIOD):
        self._parent_alive = parent_alive
        self._on_orphan = on_orphan
        self._period = period
        self._stop = ManualResetEvent('workers.parent_watch.stop')
        self._thread = None

    def start(self):
        self._thread = spawn_thread(self._run, sanity=lambda: not self._stop.is_set(), name='worker-parent-watch')

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.try_wait_for(self._period):
            if not self._parent_alive():
                self._on_orphan()
                return


def _orphan_exit():
    """Родителя нет — ответ отдать некому, ресурсы держать незачем: выход сразу, без финализации задачи."""
    os._exit(EXIT_ORPHAN)


class WorkerExecutor:
    def __init__(self, read_fd, write_fd, *, name='worker-executor'):
        self._parent = os.getppid()
        self._read_fd = read_fd
        self._write_fd = write_fd
        self._name = name
        self._link = None
        self._side = WorkerSide()

    def _parent_alive(self):
        """Родитель жив, пока процесс не переподчинён другому (сирота получает нового родителя)."""
        return os.getppid() == self._parent

    async def _execute(self, task):
        if not isinstance(task, WorkerTask):
            return TaskFailure('RemoteProtocolError', f'воркер ждёт задачу, получено {type(task).__name__}', ''), False
        try:
            value = await task.do_work(self._side)
        except Exception as error:             # граница задачи: исключение уезжает ответом, воркер жив
            return failure_of(error), False
        return TaskResult(value), task.ends_executor

    async def _reply(self, reply):
        try:
            await self._link.send_object_async(reply)
        except (StructureError, TypeError) as error:   # результат не укладывается — ответом-ошибкой, не молча
            await self._link.send_object_async(failure_of(error))

    async def main_async(self):
        """Цикл исполнителя; приёмопередатчик строится здесь — его задаче чтения нужен работающий цикл событий.
        Первым действием процесс отмечает себя воркером: тела по ссылке на файл здесь читаются и синхронно."""
        global _WORKER_PROCESS, _task_serial
        _WORKER_PROCESS = True
        bind_to_parent_death()
        if not self._parent_alive():           # родитель умер до привязки — сигнала уже не будет
            _orphan_exit()
        watch = ParentWatch(self._parent_alive, on_orphan=_orphan_exit)
        watch.start()
        channel = DescriptorChannel(read_fd=self._read_fd, write_fd=self._write_fd)
        protocol = NativeTransportProtocol(pack_modes=result_pack_modes(),
                                           unpack_context=DetachedUnpackContext(sync_file_reads=True))
        self._link = Transceiver(channel, protocol, alive=self._parent_alive, name=self._name)
        try:
            while True:
                task = await self._link.pop_object_async()
                _task_serial += 1              # номер задачи — тот же, что считает пул: каждая задача ровно раз
                reply, stop = await self._execute(task)
                await self._reply(reply)
                if stop:
                    break
        except TransportClosedError:
            pass                               # родитель закрыл канал или умер — выходим
        finally:
            watch.stop()
            await self._link.close_async()
        return 0
