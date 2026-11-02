# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раздатчик задач машины сжатия (решение владельца 02.11).

LLM-шаги сжатия идут в служебных комнатах эффектора `converter_any_llm`, а служебная комната — ничья, верхнего уровня
(окно gui её не видит: оно снимает только свою комнату). Ничью комнату ядро разрешает заводить только коду модуля, не
телу тула (`_door_emitter`): ядро смотрит всю цепочку действия, а задача модуля наследует цепочку того, кто её
поставил. Сжатие, начатое из тела тула (`compress_context`, обёртка сжатия ответа тула), поэтому падало на первом
LLM-шаге.

Машину ставит не вызывающий, а долгоживущая задача-раздатчик модуля, поднятая по «все модули загружены»: в её цепочке
— только код модуля. Вызывающий отдаёт ей «поставь задачу» и получает ручку; ждёт и отменяет — ручкой, как раньше
(отменили тул — отменилась машина). Отменили вызывающего, пока раздатчик не успел поставить задачу, — раздатчик
отменит её сам."""
from sync.async_floor import AsyncManualResetEvent

from modules.compress import state

DISPATCHER = 'compress.jobs'


class _Request:
    __slots__ = ('fn', 'args', 'name', 'ready', 'handle', 'error', 'abandoned')

    def __init__(self, fn, args, name):
        self.fn, self.args, self.name = fn, args, name
        self.ready = AsyncManualResetEvent(name='compress.jobs.ready')
        self.handle = None
        self.error = None
        self.abandoned = False


def _alive():
    return state.CTX is not None and state.CTX.is_alive


async def spawn_async(fn, *args, name):
    """Поставить `fn(*args)` задачей модуля руками раздатчика → ручка задачи (`awaited`: исход разбирает ожидающий)."""
    if state.JOBS is None or state.DISPATCHER is None:
        raise RuntimeError('модуль сжатия ещё не готов: раздатчик задач поднимается по «все модули загружены»')
    request = _Request(fn, args, name)
    state.JOBS.enqueue(request)
    try:
        await request.ready.wait(_alive)
    except BaseException:
        request.abandoned = True                     # раздатчик, поставив задачу позже, отменит её сам
        if request.handle is not None:
            request.handle.cancel()
        raise
    if request.error is not None:
        raise request.error
    return request.handle


async def dispatch_async():
    """Тело раздатчика: заявки — по одной, задачи — от своего имени (цепочка действия раздатчика)."""
    ctx = state.CTX
    while _alive():
        request = await state.JOBS.dequeue(_alive)
        try:
            request.handle = ctx.kernel_spawn_task_non_atomic(request.fn, *request.args, name=request.name,
                                                              awaited=True)
        except Exception as error:                   # не глотается: уходит заявителю и поднимается у него
            request.error = error
        if request.abandoned and request.handle is not None:
            request.handle.cancel()
        request.ready.set()


def on_all_modules_loaded(payload):
    """«Все модули загружены» (синхронно): поднять раздатчик — отсюда его цепочка действия без тела тула."""
    if not _alive() or state.DISPATCHER is not None:
        return None
    state.DISPATCHER = state.CTX.kernel_spawn_task_non_atomic(dispatch_async, name=DISPATCHER)
    return None
