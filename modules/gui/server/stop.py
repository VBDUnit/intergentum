# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кнопка «Стоп» поля ввода ленты агента (решение владельца 12.11): остановить генерацию агента.

`stop_generation {activity}` → `{stopped}`: публичная функция инференса `inference_abort_generation(activity_id)` по
обязательной процедуре (модуль загружен? функция есть? класс — асинхронная?). Остановка — в любой фазе генерации
(подготовка, очередь, подключение, поток, пауза перед повтором); написанное остаётся с пометкой «прервано», повтора
нет, новое сообщение ленты — новая генерация (инференс, письмо GUI 12.11). `stopped = false` — генерации уже нет
(гонка с её концом): не ошибка. Нет инференса или функции — отказ `no_function`.

Не вызов тула лентой GUI-активности: остановка генерации — управление чужой механикой, как пункт меню агента
«Остановить генерацию» (договор меню модуля инференса), а не действие агента в мире."""
from kernel.modules import FUNCTION_ASYNC

from modules.gui.server.commands import FUNCTION, Refused

INFERENCE = 'inference'
ABORT = 'inference_abort_generation'


class StopIntent:
    def __init__(self, ctx, contracts, windows):
        self._ctx = ctx
        self._contracts = contracts
        self._windows = windows

    def register(self, commands):
        commands.add('stop_generation', FUNCTION, self.stop_generation)

    async def stop_generation(self, args, command):
        if self._windows.view_of(command.session.id).get('module'):
            raise Refused('world_view')
        activity_id = self._contracts.activity(args.get('activity'))
        ctx = self._ctx
        if not ctx.kernel_module_exists_atomic(INFERENCE) or not any(
                info.name == ABORT and info.function_class == FUNCTION_ASYNC
                for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)):
            raise Refused('no_function')
        return {'stopped': await ctx.kernel_call_module_function_async(INFERENCE, ABORT, activity_id) is True}
