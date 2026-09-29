# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов единиц информации (ТЗ 1.7 §3; навык `data-units` §10).

Ядро «в одиночестве» со всеми подсистемами по умолчанию (менеджер активностей стартует после блоков);
своп-каталог временный, шапка и порог блоков маленькие, чтобы холодный блок помещался в тест. Активности
рождаются только внутри комнат (030 §1) — `room()` даёт пару «комната, корневая». Идентичность модуля в
тестах — кадр `module_function` в контексте действия (`as_module`), как это сделает `ModuleContext` (1.13).
"""
import asyncio
import shutil
import tempfile

from kernel.action_context import ActionFrame, frame_scope
from kernel.entities.activity import AgentActivityParams, RoomLaunchParams, ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.events import FORM_SYNC
from kernel.kernel import Kernel
from tests.contract.kernel.kernel_lock_and_context._support import (KernelAsyncContractCase, KernelContractCase,
                                                                     settings)

#: Шапка блока в тестах — 64 байта: граница шапки видна на блоках в сотни байт.
HEADER = 64
#: Порог вечной холодности в тестах — 4 КиБ.
THRESHOLD = 4096
#: Период фонового такта — час: за тест таймер сам не сработает.
PERIOD = 3600.0


def as_module(name):
    return frame_scope(ActionFrame(kind='module_function', module=name))


async def _never_returns(**kwargs):
    """Тело тула-пустышки для тестов лент: ждёт, пока активность не снесут (тесты 1.7 управляют жизнью сами)."""
    import asyncio
    while True:
        await asyncio.sleep(0.05)


#: Имена комнатных тулов, которые тесты регистрируют по факту (приложение §4а): корень-агент и корень-тул.
AGENT_ROOM_TOOL = 'agent_room'
TOOL_ROOM_TOOL = 'tool_room'


def _ensure_room_tool(kernel, name, module):
    """Зарегистрировать комнатный тул под нужный вид корня, если его ещё нет (декларация без аргументов)."""
    from kernel.tools import RoomAgentRootCreateParameters, RoomToolRootCreateParameters
    tools = kernel.tools
    with as_module(module):
        if tools.kernel_tool_exists_atomic(name):
            return
        if name == TOOL_ROOM_TOOL:
            tools.kernel_register_room_tool_atomic(name, {'ru': 'комната с корнем-тулом', 'en': 'tool-rooted room'},
                                                   (), RoomToolRootCreateParameters(), wraps_next_call=True,
                                                   default_timeout=0)
        else:
            tools.kernel_register_room_tool_atomic(name, {'ru': 'комната с корнем-агентом', 'en': 'agent-rooted room'},
                                                   (), RoomAgentRootCreateParameters(), default_timeout=0)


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


def as_activity(module, activity_id, room_id=None):
    """Кадр тела тула: активность и комната в контексте (автор сообщения по умолчанию — отсюда)."""
    return frame_scope(ActionFrame(kind='tool_body', module=module, activity=str(activity_id),
                                   room=str(room_id) if room_id is not None else None))


def text_message(text, author=None):
    return Message((TextChunk(text),), author=author)


class _UnitsMixin:
    def _tmp_dir(self):
        path = tempfile.mkdtemp(prefix='fmaos-units-')
        self.addCleanup(lambda: shutil.rmtree(path, ignore_errors=True))
        return path

    def make_units_kernel(self, **overrides):
        values = dict(block_header_size=HEADER, block_always_cold_threshold=THRESHOLD, block_chunk_size=1024,
                      block_swap_period=PERIOD, block_swap_start_percent=100, block_swap_start_bytes=1,
                      block_swap_target_percent=100, block_swap_target_bytes=1 << 40,
                      block_swap_hysteresis_percent=100, block_swap_hysteresis_bytes=1 << 30,
                      block_swap_dir=self._tmp_dir())
        values.update(overrides)
        kernel = Kernel(settings=settings(**values))
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        if asyncio._get_running_loop() is not None:
            kernel.kernel_attach_event_loop_non_atomic()
        return kernel

    @staticmethod
    def room(kernel, params=None, emitter=None, module='tester'):
        """Комната с корневой (по умолчанию агентной); вернуть `(room_id, root_id)`."""
        acts = kernel.activities
        with as_module(module):
            root = params if params is not None else AgentActivityParams()
            if isinstance(root, ToolLaunchParams):
                _ensure_tool(kernel, root.tool_name, root.arguments, module)
                room_tool = TOOL_ROOM_TOOL
            else:
                room_tool = AGENT_ROOM_TOOL
            _ensure_room_tool(kernel, room_tool, module)
            room_id = acts.kernel_create_room_activity_atomic(emitter, room_tool, RoomLaunchParams(root))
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
            return kernel.activities.kernel_add_message_atomic(activity_id, text_message(text, author))

    def subscribe(self, kernel, event, handler, module='watcher', priority=0):
        with as_module(module):
            return kernel.events.kernel_subscribe_atomic(event, handler, FORM_SYNC, priority)

    def notifications(self, kernel, code=None, severity=None):
        ring = kernel.notifications.ring_snapshot()
        return tuple(n for n in ring if (code is None or n.code == code) and (severity is None or n.severity == severity))

    def assert_no_warnings(self, kernel, allowed=()):
        loud = [n for n in kernel.notifications.ring_snapshot()
                if n.severity in ('WARNING', 'ERROR', 'CRITICAL') and n.code not in allowed]
        self.assertEqual(loud, [], f'неожиданные оповещения: {[(n.code, n.payload) for n in loud]}')


class UnitsContractCase(_UnitsMixin, KernelContractCase):
    pass


class UnitsAsyncContractCase(_UnitsMixin, KernelAsyncContractCase):
    pass
