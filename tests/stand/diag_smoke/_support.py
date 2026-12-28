# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля смоук-прогонов (ТЗ `TZ_module_smoke` §12): настоящее ядро-родитель с копиями модулей `diag_smoke`,
`typhon_light` (скрипт «человека») и `inference` (умолчания провайдеров для файла копии); конфигурация запуска родителя
указывает на настоящую папку модулей — её грузит копия системы, настоящий `python -m launch.main`. Рабочая папка и
папка настроек пользователя родителя — временные.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from kernel.serialization.structural.kinds import LABEL_BINARY_CHUNK_BODY_REF, LABEL_BODY
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase

__all__ = ('SmokeStandCase', 'TESTER', 'RUN_DEADLINE', 'as_module')

MODULE = 'diag_smoke'
TESTER = 'tester'
COPIES = (MODULE, 'typhon_light', 'inference')
#: Срок одного прогона в стенде: копия системы поднимается за 5–10 с, разговор по сценарию — секунды.
RUN_DEADLINE = 240
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
_SETS = []


def _release_repository_import():
    """Отпустить `modules.diag_smoke`, импортированный прямо из репозитория (тест чистых частей): ядро держит правило «один
    модуль — одна папка на процесс», и пакет из чужой папки не дал бы загрузить копию стенда."""
    import sys
    source = os.path.realpath(os.path.join(ROOT, 'modules', MODULE))
    package = sys.modules.get(f'modules.{MODULE}')
    spec = getattr(package, '__spec__', None)
    places = list(getattr(spec, 'submodule_search_locations', None) or ())
    if not places or os.path.realpath(places[0]) != source:
        return
    for name in [name for name in sys.modules if name == f'modules.{MODULE}' or name.startswith(f'modules.{MODULE}.')]:
        sys.modules.pop(name, None)
    root = sys.modules.get('modules')
    if root is not None and hasattr(root, MODULE):
        delattr(root, MODULE)


def module_set():
    if not _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-smoke-')
        atexit.register(shutil.rmtree, folder, True)
        for name in COPIES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SETS.append(folder)
    return _SETS[0]


class SmokeStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.user_dir = self.tmp_dir('smoke-user-')
        self.workdir = self.tmp_dir('smoke-work-')
        self.scenarios = self.tmp_dir('smoke-scenarios-')
        launch = LaunchConfiguration(modules_dir=os.path.join(ROOT, 'modules'), settings_dir=self.user_dir)
        self.kernel = self.make_tools_kernel(launch=launch)
        _release_repository_import()
        load_modules(self.kernel, module_set(), {name: {'critical': False} for name in COPIES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('working_dir', self.workdir)
        self.room_id, self.root = self.room(self.kernel)
        self._last = {}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')

    async def asyncTearDown(self):
        await self._close_typhon_pool()
        await super().asyncTearDown()

    async def _close_typhon_pool(self):
        module = importlib.import_module('modules.typhon_light.main')
        state = importlib.import_module('modules.typhon_light.state')
        ctx = state.CTX
        if ctx is None or not ctx.is_alive:
            return
        handle = ctx.kernel_spawn_task_non_atomic(module.prepare_unload_async, ctx, name='закрытие пула', awaited=True)
        await handle.result_async(lambda: ctx.is_alive)

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message
        return None

    def scenario(self, name, toml, script, files=None):
        """Папка сценария: `scenario.toml`, `script.ty` и прочие файлы (`{относительный путь: текст}`)."""
        folder = os.path.join(self.scenarios, name)
        os.makedirs(folder)
        for relative, text in {'scenario.toml': toml, 'script.ty': script, **(files or {})}.items():
            path = os.path.join(folder, relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as stream:
                stream.write(text)
        return folder

    def start(self, folder, settings=None):
        arguments = (('scenario', folder),) + ((('settings', settings),) if settings else ())
        return self.launch(self.kernel, self.root, 'run_smoke_scenario', arguments)

    async def run_scenario(self, folder, settings=None):
        """Прогнать сценарий и дождаться конца тула → текст ответа (сводка или отказ)."""
        activity_id = self.start(folder, settings)
        await self.wait_gone(self.kernel, activity_id, RUN_DEADLINE)
        return self.answer_of(activity_id)

    def answer_of(self, activity_id):
        """Текст последнего сообщения ленты завершившегося тула."""
        message = self._last.get(activity_id)
        return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''

    def run_folders(self, name):
        base = os.path.join(self.workdir, 'smoke_runs')
        if not os.path.isdir(base):
            return []
        return sorted(os.path.join(base, item) for item in os.listdir(base) if item.startswith(f'{name}_'))


def trace_kit():
    """Read the recorded child system with the recorder's own kit."""
    import importlib
    import sys
    kit = os.path.join(ROOT, 'modules', 'recorder', 'external_environment', 'trace_kit')
    import kernel.serialization as serialization
    sys.modules.setdefault('serialization078', serialization)
    for part in ('format', 'record', 'reader', 'errors'):
        sys.modules.setdefault(f'serialization078.{part}', importlib.import_module(f'kernel.serialization.{part}'))
    if kit not in sys.path:
        sys.path.insert(0, kit)
    return importlib.import_module('world')


def body_tokens(folder):
    """Body numbers are local to each frame. The recording uses stable tokens for files."""
    kit = trace_kit()
    found = {}
    for frame in kit.frames(folder):
        _, records = kit.records(frame)
        table = {r.fields[1]: r.fields[2] for r in records if r.label == LABEL_BODY}
        if not table:
            continue
        pending = list(records)
        while pending:
            item = pending.pop()
            if isinstance(item, kit.Record):
                if item.label == LABEL_BINARY_CHUNK_BODY_REF:
                    found[item.fields[1]] = table[item.fields[5]]
                elif item.label != LABEL_BODY:
                    pending.extend(item.fields)
            elif isinstance(item, (list, tuple)):
                pending.extend(item)
            elif isinstance(item, dict):
                pending.extend(item.values())
    return found
