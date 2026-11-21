# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля графов (ТЗ graphs §10): настоящее ядро с менеджером тулов, копии настоящих модулей `graphs`,
`roles` (Grant-API), `recognizer` (права, пробная проверка вызова), `basic_tools` (`send_message`,
`send_message_interroom`), `forwarding` (заполнение слотов) и поддельный инференс стенда ролей. Копии — одна на процесс тестов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import importlib
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests._support.settings import current_settings_path
from tests._support.world import write_text
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase
from tests.stand.roles._support import _FAKE_INFERENCE

__all__ = ('GraphsStandCase', 'MODULE', 'TESTER', 'Outcome', 'as_module')

Outcome = collections.namedtuple('Outcome', 'activity_id outcome error_text text message')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
MODULE = 'graphs'
TESTER = 'tester'
COPIES = (MODULE, 'roles', 'recognizer', 'basic_tools', 'forwarding')
_SETS = []


def module_set():
    if not _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-graphs-')
        atexit.register(shutil.rmtree, folder, True)
        for name in COPIES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        os.makedirs(os.path.join(folder, 'inference'))
        with open(os.path.join(folder, 'inference', 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_FAKE_INFERENCE)
        _SETS.append(folder)
    return _SETS[0]


class GraphsStandCase(ToolsAsyncContractCase):
    TABLE = {MODULE: {'critical': True}}
    GRAPHS_SETTINGS = ''

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = module_set()
        self.settings_dir = self.tmp_dir('graphs-settings-')
        if self.GRAPHS_SETTINGS:
            path = current_settings_path(self.settings_dir, MODULE)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_text(path, self.GRAPHS_SETTINGS)
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir))
        self.acts = self.kernel.activities
        load_modules(self.kernel, folder, self.TABLE)
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.room_id, self.root = self.room(self.kernel)
        self._last, self._finished = {}, {}
        self._loud_allowed = {'roles.convention'}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')

    async def asyncTearDown(self):
        self.assert_no_warnings(self.kernel, tuple(self._loud_allowed))
        await super().asyncTearDown()

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message
        return None

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload
        return None

    @staticmethod
    def code(name):
        return importlib.import_module(f'modules.{MODULE}.{name}')

    def agent(self, room_id=None):
        with as_module(TESTER):
            return self.acts.kernel_create_agent_activity_atomic(room_id or self.room_id, AgentActivityParams())

    async def tool(self, emitter_id, name, arguments=()):
        """Запустить тул от имени «распознавателя» и дождаться смерти → `Outcome` (ответ — последнее сообщение)."""
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments))
        await self.wait_gone(self.kernel, activity_id)
        payload = self._finished[activity_id]
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        return Outcome(activity_id, payload.outcome, payload.error_text, text, message)

    def call_module(self, module, function, *args):
        with as_module(TESTER):
            functions = {item.name: item.function_class
                         for item in self.kernel.modules.kernel_get_module_public_functions_atomic(module)}
            from kernel.modules import FUNCTION_ATOMIC
            if functions[function] == FUNCTION_ATOMIC:
                return self.kernel.modules.kernel_call_module_function_atomic(module, function, *args)
            return self.kernel.modules.kernel_call_module_function_non_atomic(module, function, *args)

    def allowed(self, activity_id, tool, arguments):
        verdict = self.call_module('recognizer', 'recognizer_check_tool_call', activity_id, tool, arguments)
        return verdict['allowed']

    def can_write(self, sender, target):
        return self.allowed(sender, 'send_message', {'target_activity_id': target.value})

    def fake_calculate(self):
        """Поддельный тул исполнения `calculate`: программа — шаблон `str.format` с `message` и `sender` из `inputs`;
        значение — отдельным чанком с меткой `script_output = "value"`, рядом — заголовок (как у настоящих модулей)."""
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        from kernel.entities.meta import AREA_GLOBAL
        from tests.contract.kernel.tools_manager._support import A
        self.runs = []
        kernel = self.kernel

        async def calculate(expression, inputs=None, context=None):
            values = kernel.kernel_load_yaml_non_atomic(inputs) if inputs else {}
            self.runs.append(values)
            me = kernel.tools.kernel_get_current_activity_atomic()
            value = TextChunk(expression.format(**values))
            with as_module(TESTER):
                value.meta.set(AREA_GLOBAL, 'script_output', 'value')
                kernel.activities.kernel_add_message_atomic(me.id, Message((TextChunk('Результат:'), value),
                                                                           author=me.id))
            return None

        self.register(kernel, 'calculate', calculate, (A('expression'), A('inputs', optional=True),
                                                       A('context', optional=True)), external=True)

    async def call_module_async(self, module, function, *args):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(module, function, *args)

    def channels(self, activity_id):
        """Текст проекции «Каналы связи» в ленте или `None`."""
        for message in self.acts.kernel_get_feed_snapshot_non_atomic(activity_id).messages:
            text = ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))
            if text.startswith(('Каналы связи:', 'Communication channels:')):
                return text
        return None
