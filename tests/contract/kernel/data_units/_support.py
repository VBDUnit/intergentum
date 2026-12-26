# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов единиц информации (ТЗ 1.7 §3; навык `data-units` §10).

Ядро «в одиночестве» со всеми подсистемами по умолчанию (менеджер активностей стартует после блоков);
своп-каталог временный, шапка и порог блоков маленькие, чтобы холодный блок помещался в тест. Активности
рождаются только внутри комнат (030 §1) — `room()` даёт пару «комната, корневая». Идентичность модуля в
тестах — кадр `module_function` в контексте действия (`as_module`), как это сделает `ModuleContext` (1.13).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio

from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.events import FORM_SYNC
from kernel.kernel import Kernel
from tests._support.frames import as_activity, as_module
from tests._support.messages import text as text_message
from tests.contract.kernel.kernel_lock_and_context._support import (KernelAsyncContractCase, KernelContractCase,
                                                                     settings)

#: Шапка блока в тестах — 64 байта: граница шапки видна на блоках в сотни байт.
HEADER = 64
#: Порог вечной холодности в тестах — 4 КиБ.
THRESHOLD = 4096
#: Период фонового такта — час: за тест таймер сам не сработает.
PERIOD = 3600.0


async def _never_returns(**kwargs):
    """Тело тула-пустышки для тестов лент: ждёт, пока активность не снесут (тесты 1.7 управляют жизнью сами)."""
    import asyncio
    while True:
        await asyncio.sleep(0.05)


def _ensure_tool(kernel, name, arguments, module):
    """Зарегистрировать тул-пустышку под данные аргументы, если его ещё нет (аргументы — по видам переданных)."""
    from kernel.tools import ToolArgument
    tools = kernel.tools
    with as_module(module):
        if tools.kernel_tool_exists_atomic(name):
            return
        specs = tuple(ToolArgument(arg_name, 'text' if isinstance(value, str) else 'chunks',
                                   {'ru': f'аргумент {arg_name}', 'en': f'argument {arg_name}'}, optional=True)
                      for arg_name, value in arguments)
        tools.kernel_register_tool_atomic(name, _never_returns, {'ru': 'тул-пустышка', 'en': 'dummy tool'}, specs,
                                          default_timeout=0)


class _UnitsMixin:
    def make_units_kernel(self, attach=True, launch=None, error_policies=None, **overrides):
        """Ядро на тест; `attach=False` — без сигнала «цикл запущен» даже под работающим циклом (тесты автоприцепа);
        `launch` — конфигурация запуска (процессные комнаты требуют её); `error_policies` — политики ошибок от хозяина
        (как после `tomllib`; `None` — умолчания 080)."""
        values = dict(block_header_size=HEADER, block_always_cold_threshold=THRESHOLD, block_chunk_size=1024,
                      block_swap_period=PERIOD, block_swap_start_percent=100, block_swap_start_bytes=1,
                      block_swap_target_percent=100, block_swap_target_bytes=1 << 40,
                      block_swap_hysteresis_percent=100, block_swap_hysteresis_bytes=1 << 30,
                      block_swap_dir=self.tmp_dir())
        values.update(overrides)
        kernel = Kernel(settings=settings(**values), launch=launch, error_policies=error_policies)
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        if attach and asyncio._get_running_loop() is not None:
            kernel.kernel_attach_event_loop_non_atomic()
        return kernel

    @staticmethod
    def room(kernel, params=None, emitter=None, module='tester'):
        """Комната с корневой программной дверью (приложение §4а): `ToolLaunchParams` — корень-тул (тул-пустышка
        регистрируется по факту), иначе агентная; вернуть `(room_id, root_id)`."""
        acts = kernel.activities
        with as_module(module):
            if isinstance(params, ToolLaunchParams):
                _ensure_tool(kernel, params.tool_name, params.arguments, module)
                room_id = acts.kernel_create_tool_room_atomic(emitter, params)
            else:
                room_id = acts.kernel_create_agent_room_atomic(emitter, params if params is not None
                                                               else AgentActivityParams())
            root_id = acts.kernel_get_activity_info_atomic(room_id).root_activity_id
        return room_id, root_id

    @staticmethod
    def agent(kernel, room_id, module='tester'):
        with as_module(module):
            return kernel.activities.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())

    @staticmethod
    def tool(kernel, emitter_id, name='dummy_tool', arguments=(), module='tester'):
        """Инструментальная активность тула-пустышки: тул регистрируется по факту (с 1.10 ядро требует регистрацию)."""
        _ensure_tool(kernel, name, arguments, module)
        with as_module(module):
            return kernel.activities.kernel_create_tool_activity_atomic(emitter_id, ToolLaunchParams(name, arguments))

    @staticmethod
    def add(kernel, activity_id, text, author=None, module='tester'):
        with as_module(module):
            return kernel.activities.kernel_add_message_atomic(activity_id, text_message(text, author=author))

    def subscribe(self, kernel, event, handler, module='watcher', priority=0):
        with as_module(module):
            return kernel.events.kernel_subscribe_atomic(event, handler, FORM_SYNC, priority)



class UnitsContractCase(_UnitsMixin, KernelContractCase):
    pass


class UnitsAsyncContractCase(_UnitsMixin, KernelAsyncContractCase):
    pass


def stored_pairs(meta):
    """Взгляд стенда из кадра ядра, пока модуль удерживает область действия."""
    from kernel.action_context import ActionFrame, FRAME_ATOMIC_OPERATION, frame_scope
    with frame_scope(ActionFrame(FRAME_ATOMIC_OPERATION, entity='test.scope')):
        return meta.all_pairs_raw()
