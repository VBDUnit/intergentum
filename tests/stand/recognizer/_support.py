# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля распознавания вызовов тулов (ТЗ 2.3 §7): настоящее ядро с менеджером тулов, настоящий модуль
`modules/recognizer`, загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов: пакет
`modules.recognizer` живёт в процессе один раз, правило менеджера модулей). Инференса и пересылки нет: сообщения
агента кладёт сам тест, слот заполняет — тоже он, когда это нужно сценарию.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import importlib.machinery
import importlib.util
import os
import shutil
import tempfile

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import A, ToolsAsyncContractCase, as_activity

__all__ = ('RecognizerStandCase', 'A', 'as_module', 'as_activity', 'MODULE', 'TESTER', 'SOURCE_DIR', 'package',
           'settings')

MODULE = 'recognizer'
TESTER = 'tester'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = {}


def module_set(*companions):
    """Одна папка на набор модулей в процессе."""
    if companions not in _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-recognizer-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (MODULE, *companions):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET[companions] = folder
    return _SET[companions]


def package():
    """Пакет `modules.recognizer` из той же копии, что грузит стенд, — для частей без ядра (детектор, оценка): имя
    занимается той же папкой, поэтому загрузчик ядра позже признаёт его своим (правило «одна папка на процесс»)."""
    import sys
    full = f'modules.{MODULE}'
    if full not in sys.modules:
        import modules as root
        spec = importlib.machinery.ModuleSpec(full, None, is_package=True)
        spec.submodule_search_locations = [os.path.join(module_set(), MODULE)]
        sys.modules[full] = importlib.util.module_from_spec(spec)
        setattr(root, MODULE, sys.modules[full])
    return sys.modules[full]


def settings():
    """Настройки модуля по умолчанию — из его `settings.toml` через валидатор ядра (как их читает `init`)."""
    import tomllib
    from kernel.lib.validation import validate
    package()
    schema = importlib.import_module(f'modules.{MODULE}.schema')
    with open(os.path.join(SOURCE_DIR, 'settings.toml'), 'rb') as handle:
        data = tomllib.load(handle)
    data.pop('module', None)
    return validate(data, schema.RecognizerSettings, where='settings.toml')


class RecognizerStandCase(ToolsAsyncContractCase):
    TABLE = {MODULE: {'critical': True}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        self.load_modules()
        self.room_id, self.root = self.room(self.kernel)

    def load_modules(self):
        folder = module_set(*(name for name in self.TABLE if name != MODULE))
        load_modules(self.kernel, folder, self.TABLE)

    @staticmethod
    def code(name):
        """Модуль кода распознавателя из той же копии, что загрузил стенд (`modules.recognizer.<name>`)."""
        return importlib.import_module(f'modules.{MODULE}.{name}')

    def say(self, activity_id, text, *, author=None, meta=()):
        """Сообщение агента в его ленту: автор по умолчанию — сама активность; `meta` — тройки (область, ключ, значение)."""
        message = Message((TextChunk(text),), author=activity_id if author is None else author)
        with as_module(TESTER):
            for area, key, value in meta:
                message.meta.set(area, key, value)
            return self.acts.kernel_add_message_atomic(activity_id, message)

    def agent(self, room_id=None, meta=()):
        from kernel.entities.activity import AgentActivityParams
        with as_module(TESTER):
            return self.acts.kernel_create_agent_activity_atomic(room_id or self.room_id, AgentActivityParams(meta))

    def register_tool(self, name, body=None, arguments=(A('path'),), module=TESTER, **extra):
        async def _instant(**kwargs):
            return 'done'
        with as_module(module):
            return self.tools.kernel_register_tool_atomic(
                name, body or _instant, {'ru': f'тул {name}', 'en': f'tool {name}'}, arguments, default_timeout=0,
                **extra)

    def right(self, activity_id, tool, *, deny=False, extended=False, extra=None):
        """Сообщение-право в ленту (формат ТЗ §3; пишет его модуль ролей — здесь тест). Без `extra` — каждому аргументу
        тула явное «всегда верно» (`const.true`): аргумент без ограничения невалиден (концепт «Этап 2»)."""
        if extra is None:
            extra = self.always_true(tool)
        text = f'tool: {tool}\n' + ('deny: true\n' if deny else '') + extra
        meta = [(GLOBAL, 'type', 'tool')]
        if extended:
            meta.append((GLOBAL, 'extended_tool', True))
        # Автор — не сама активность: иначе шапка права (`tool: …`) — вызов YAML самого агента.
        return self.say(activity_id, text, author=self.root, meta=meta)

    def always_true(self, tool):
        found = self.tools.kernel_find_tool_atomic(tool, True)
        names = [argument.name for argument in found[0].arguments] if found is not None else []
        if not names:
            return ''
        return 'arguments:\n' + ''.join(f'  {name}:\n    constraint: |\n      assert: const.true\n' for name in names)

    def child(self, emitter_id, tool='sub_agent'):
        """Инструментальная активность-ребёнок для проверок родословной (тул регистрируется заранее)."""
        from kernel.entities.activity import ToolLaunchParams
        with as_module(TESTER):
            return self.acts.kernel_create_tool_activity_atomic(emitter_id, ToolLaunchParams(tool, ()))

    def feed(self, activity_id):
        return self.acts.kernel_get_feed_snapshot_non_atomic(activity_id).messages

    @staticmethod
    def text_of(message):
        return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))

    @staticmethod
    def meta_of(message):
        """Мета снимка сообщения: «имя → значение» без областей."""
        return {key.name: value for key, value in message.meta}

    def mine(self, event):
        """Подписки распознавателя на событие: (форма, приоритет)."""
        return [(s.form, s.priority) for s in self.kernel.events.kernel_get_subscriptions_atomic(event)
                if s.owner == MODULE]


GLOBAL = AREA_GLOBAL
SEMILOCAL = AREA_SEMILOCAL


_PATH_SET = []


def paths_module_set():
    """Стенд автозамены: файлы и пересылка настоящие; рабочая папка временная."""
    if not _PATH_SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-recognizer-paths-')
        atexit.register(shutil.rmtree, folder, True)
        for name in ('recognizer', 'files', 'forwarding'):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings_path = os.path.join(folder, 'files', 'settings.toml')
        with open(settings_path, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings_path, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _PATH_SET.append((folder, workspace))
    return _PATH_SET[0]
