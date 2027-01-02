# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля навыков (ТЗ 2.7 §2): настоящее ядро с менеджером тулов, копии настоящих модулей `skills`,
`roles` (Grant-API, описания тулов), `recognizer` (разбор прав, пробная проверка вызова) и `files` (`read_file`,
утверждение `path.inside`), модуль-полка `skill_shelf` с папкой `.skills` и поддельный инференс стенда ролей. Копии —
одна на процесс тестов (пакет `modules.<имя>` живёт в процессе один раз). Навыки тест пишет в полку сам: скан в `init`
видит их только до загрузки, после — наблюдатель (стенд ждёт пересканирования).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import importlib
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests._support.settings import current_settings_path
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase
from tests.stand.roles._support import _FAKE_INFERENCE, _SHELF_MAIN

__all__ = ('SkillsStandCase', 'MODULE', 'SHELF', 'TESTER', 'COPIES', 'skill_text', 'Outcome', 'as_module', 'module_set')

Outcome = collections.namedtuple('Outcome', 'activity_id outcome error_text text message')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
MODULE = 'skills'
SHELF = 'skill_shelf'
TESTER = 'tester'
COPIES = (MODULE, 'roles', 'recognizer', 'files')
_SETS = {}

_SKILL_PROVIDER = '''

from kernel.modules import FUNCTION_ASYNC

SKILL_CALLS = []
SKILL_VALUES = {}
SKILL_WAIT = None
_init_shelf = init
_unload_shelf = unload


async def get_skill_body(name, keys, target):
    SKILL_CALLS.append((name, keys, target))
    if SKILL_WAIT is not None:
        await SKILL_WAIT()
    return {key: SKILL_VALUES[key] for key in keys if key in SKILL_VALUES}


def init(ctx):
    global SKILL_WAIT
    _init_shelf(ctx)
    SKILL_CALLS.clear()
    SKILL_VALUES.clear()
    SKILL_WAIT = None
    ctx.kernel_register_public_function_atomic('get_skill_body', get_skill_body, 'Данные навыка', FUNCTION_ASYNC)


def unload(ctx):
    ctx.kernel_unregister_public_function_atomic('get_skill_body')
    return _unload_shelf(ctx)
'''


def module_set(copies=COPIES):
    """Папка набора — копии модулей, полка и поддельный инференс; рабочая папка модуля файлов — своя. Набор — один на
    процесс тестов на каждый состав (`copies`): «без модуля ролей» — свой набор."""
    if copies not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-skills-')
        atexit.register(shutil.rmtree, folder, True)
        for name in copies:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        shelf = os.path.join(folder, SHELF)
        os.makedirs(os.path.join(shelf, '.skills'))
        with open(os.path.join(shelf, 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_SHELF_MAIN + _SKILL_PROVIDER)
        os.makedirs(os.path.join(folder, 'inference'))
        with open(os.path.join(folder, 'inference', 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_FAKE_INFERENCE)
        _SETS[copies] = (folder, workspace)
    return _SETS[copies]


def skill_text(name, description=None, *, body='Do the work step by step.\n', grants=None, head=''):
    """Текст `SKILL.md`: шапка, тело, необязательный блок `tool-grants`."""
    lines = ['---', f'name: {name}', f'description: {description or f"The skill {name}. Use it for {name} tasks."}']
    if head:
        lines.append(head.rstrip('\n'))
    lines.append('---')
    text = '\n'.join(lines) + '\n' + body
    if grants is not None:
        text += '\n```tool-grants\n' + grants.rstrip('\n') + '\n```\n'
    return text


class SkillsStandCase(ToolsAsyncContractCase):
    TABLE = {MODULE: {'critical': True}}
    COPIES = COPIES
    SETTINGS = ''

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set(self.COPIES)
        self.shelf = os.path.join(folder, SHELF, '.skills')
        if os.path.isdir(self.shelf):
            shutil.rmtree(self.shelf)
        os.makedirs(self.shelf)
        self.prepare_shelf()
        self.settings_dir = self.tmp_dir('skills-settings-')
        if self.SETTINGS:
            path = current_settings_path(self.settings_dir, MODULE)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(self.SETTINGS)
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir))
        self.acts = self.kernel.activities
        load_modules(self.kernel, folder, self.TABLE)
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.room_id, self.root = self.room(self.kernel)
        self._last, self._finished = {}, {}
        self._loud_allowed = set()
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')
        await self.settle()

    def prepare_shelf(self):
        """Навыки, которые должны быть на полке до загрузки модулей (первичный скан в `init`)."""

    async def asyncTearDown(self):
        self.assert_no_warnings(self.kernel, tuple(self._loud_allowed))
        await super().asyncTearDown()

    def allow_loud(self, *codes):
        self._loud_allowed.update(codes)

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message
        return None

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload
        return None

    # --- код модуля ---

    @staticmethod
    def code(name):
        return importlib.import_module(f'modules.{MODULE}.{name}')

    def catalog(self):
        return self.code('state').CATALOG

    async def settle(self):
        """Дождаться, пока наблюдатели полок включатся (первый такт ядра: изменение раньше него наблюдатель не видит,
        в жизни его закрывает первичный скан) и пересканирование закончится."""
        state = self.code('state')
        ok = await self.wait_for(lambda: all(watcher.mode != 'starting' for watcher in state.WATCHERS), 10)
        self.assertTrue(ok, 'наблюдатели полок не включились')
        ok = await self.wait_for(lambda: state.RESCAN.get() == 0, 10)
        self.assertTrue(ok, 'пересканирование полок не закончилось')

    async def wait_skill(self, name, present=True):
        ok = await self.wait_for(lambda: (self.catalog().find(name) is not None) == present, 10)
        self.assertTrue(ok, f'навык {name} {"не появился" if present else "не пропал"} в каталоге')
        await self.settle()

    def put_skill(self, name, text=None, *, folder=None, files=()):
        """Положить навык в полку (папка = имя) → путь папки; `files` — пары (относительный путь, текст)."""
        base = os.path.join(folder or self.shelf, name)
        os.makedirs(base, exist_ok=True)
        for relative, content in files:
            path = os.path.join(base, relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(content)
        with open(os.path.join(base, 'SKILL.md'), 'w', encoding='utf-8') as handle:
            handle.write(text if text is not None else skill_text(name))
        return base

    # --- агенты, тулы, вызовы ---

    def agent(self):
        with as_module(TESTER):
            return self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    async def tool(self, emitter_id, name, arguments=()):
        """Запустить тул от имени «распознавателя» и дождаться смерти → `Outcome` (ответ — последнее сообщение)."""
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments))
        await self.wait_gone(self.kernel, activity_id)
        payload = self._finished[activity_id]
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        return Outcome(activity_id, payload.outcome, payload.error_text, text, message)

    async def recognize(self, agent, text):
        before = set(self._finished)
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(agent, Message((TextChunk(text),), author=agent))
        self.assertTrue(await self.wait_for(lambda: self._finished.keys() - before), text)
        [activity] = self._finished.keys() - before
        await self.wait_gone(self.kernel, activity)
        return ''.join(chunk.text for chunk in self._last[activity].chunks_non_atomic()
                       if isinstance(chunk, TextChunk))

    def call_module(self, module, function, *args):
        with as_module(TESTER):
            functions = {item.name: item.function_class
                         for item in self.kernel.modules.kernel_get_module_public_functions_atomic(module)}
            from kernel.modules import FUNCTION_ATOMIC
            if functions[function] == FUNCTION_ATOMIC:
                return self.kernel.modules.kernel_call_module_function_atomic(module, function, *args)
            return self.kernel.modules.kernel_call_module_function_non_atomic(module, function, *args)

    async def call_module_async(self, module, function, *args):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(module, function, *args)

    async def grant(self, activity_id, right):
        """Сильное право в ленту активности (формат секции tools: роли) — модулем ролей, как вставил бы автор роли."""
        return await self.call_module_async('roles', 'roles_set_tool_grant', activity_id, right['tool'], right, 'add')

    def grants_of(self, activity_id):
        return self.call_module('roles', 'roles_get_tool_grants_list', activity_id)

    def allowed(self, activity_id, tool, arguments):
        verdict = self.call_module('recognizer', 'recognizer_check_tool_call', activity_id, tool, arguments)
        self.assertIs(verdict['checked'], True, (tool, verdict))
        return verdict['allowed']

    async def allowed_async(self, activity_id, tool, arguments):
        """Проверка вызова с асинхронными узлами (`path.inside`): проверка запуска распознавателя."""
        verdict = await self.call_module_async('recognizer', 'recognizer_check_tool_call_async',
                                                activity_id, tool, arguments)
        self.assertIs(verdict['checked'], True, (tool, verdict))
        return verdict
