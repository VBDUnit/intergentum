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
выход с кодом 0. Конец потока stdin (родитель закрыл канал или умер) — выход. Импорт по строке живёт в одной
функции — `resolve_callable` (узаконенное исключение правила `dynamic_import`): модуль импортируется один раз и
держится до смерти воркера.
"""
import importlib
import inspect
import os
import traceback

from kernel.serialization.structural import (DetachedUnpackContext, PackModes, RECIPIENT_PROCESS_WITH_KERNEL,
                                             StructureError)
from kernel.transport.channel import DescriptorChannel
from kernel.transport.errors import TransportClosedError
from kernel.transport.native_protocol import NativeTransportProtocol
from kernel.transport.transceiver import Transceiver
from kernel.workers.tasks import TaskFailure, TaskResult, WorkerTask

def resolve_callable(module, qualname):
    """Функция по пути: импорт модуля по имени (один раз — дальше из `sys.modules`) и спуск по полному имени."""
    target = importlib.import_module(module)
    for part in qualname.split('.'):
        target = getattr(target, part)
    return target


async def invoke_here(module, qualname, args, kwargs):
    """Исполнить функцию в текущем потоке: синхронное тело — прямо (задача у воркера одна), корутина — `await`."""
    result = resolve_callable(module, qualname)(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


def failure_of(error):
    """Ответ-ошибка из исключения задачи: тип, текст, трасса текстом."""
    return TaskFailure(type(error).__name__, str(error), ''.join(traceback.format_exception(error)))


def result_pack_modes():
    """Режимы укладки ответа: адресат — родитель с ядром, тела байтами."""
    return PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL)


class WorkerExecutor:
    def __init__(self, read_fd, write_fd, *, name='worker-executor'):
        self._parent = os.getppid()
        self._read_fd = read_fd
        self._write_fd = write_fd
        self._name = name
        self._link = None

    def _parent_alive(self):
        """Родитель жив, пока процесс не переподчинён другому (сирота получает нового родителя)."""
        return os.getppid() == self._parent

    async def _execute(self, task):
        if not isinstance(task, WorkerTask):
            return TaskFailure('RemoteProtocolError', f'воркер ждёт задачу, получено {type(task).__name__}', ''), False
        try:
            value = await task.do_work(invoke_here)
        except Exception as error:             # граница задачи: исключение уезжает ответом, воркер жив
            return failure_of(error), False
        return TaskResult(value), task.ends_executor

    async def _reply(self, reply):
        try:
            await self._link.send_object_async(reply)
        except (StructureError, TypeError) as error:   # результат не укладывается — ответом-ошибкой, не молча
            await self._link.send_object_async(failure_of(error))

    async def main_async(self):
        """Цикл исполнителя; приёмопередатчик строится здесь — его задаче чтения нужен работающий цикл событий."""
        channel = DescriptorChannel(read_fd=self._read_fd, write_fd=self._write_fd)
        protocol = NativeTransportProtocol(pack_modes=result_pack_modes(), unpack_context=DetachedUnpackContext())
        self._link = Transceiver(channel, protocol, alive=self._parent_alive, name=self._name)
        try:
            while True:
                task = await self._link.pop_object_async()
                reply, stop = await self._execute(task)
                await self._reply(reply)
                if stop:
                    break
        except TransportClosedError:
            pass                               # родитель закрыл канал или умер — выходим
        finally:
            await self._link.close_async()
        return 0
