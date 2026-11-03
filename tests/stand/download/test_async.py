# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд `download_async` (ТЗ §2.2): тело печатает в свою ленту `run_in_background` с нагрузкой `download` и отдаёт
ответ обёртки («запущено …»); своей фоновой механики нет. Права на напечатанный вызов тул кладёт себе сам — агенту
хватает права на `download_async`. Настоящие роли, распознаватель, пересылка, базовые тулы и модуль файлов в одном ядре;
сеть — подставной `net`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import importlib
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.launch_config import LaunchConfiguration
from kernel.tools import TOOL_FINISHED
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase
from tests.stand.download._support import HERE, URL
from tests.stand.roles._support import _FAKE_INFERENCE

COPIES = ('download', 'files', 'roles', 'recognizer', 'forwarding', 'basic_tools')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
Outcome = collections.namedtuple('Outcome', 'outcome text')
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-download-async-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in COPIES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        shutil.copytree(os.path.join(HERE, 'fake_net'), os.path.join(folder, 'net'), ignore=ignore)
        os.makedirs(os.path.join(folder, 'inference'))
        with open(os.path.join(folder, 'inference', 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_FAKE_INFERENCE)
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append((folder, workspace))
    return _SET[0]


class AsyncStand(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('dl-async-')))
        table = {name: {'critical': True} for name in COPIES + ('net', 'inference')}
        table['download'] = {'critical': False}
        load_modules(self.kernel, folder, table)
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.room_id, self.root = self.room(self.kernel)
        self.net = importlib.import_module('modules.net.main')
        self._last, self._finished = {}, {}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload

    def agent(self):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    async def tool(self, emitter_id, name, arguments):
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments))
        await self.wait_gone(self.kernel, activity_id, seconds=120)
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        return Outcome(self._finished[activity_id].outcome, text)

    async def test_starts_download_in_the_background_with_its_own_rights(self):
        self.net.SERVER[URL] = {'data': b'payload' * 100, 'piece': 64}
        agent = self.agent()
        answer = await self.tool(agent, 'download_async', (('url', URL), ('path', 'bg.bin')))
        self.assertIn('started in the background', answer.text)
        path = os.path.join(self.workspace, 'bg.bin')
        self.assertTrue(await self.wait_for(lambda: os.path.exists(path), 60), answer.text)
        with open(path, 'rb') as handle:
            self.assertEqual(handle.read(), b'payload' * 100)

        def escalated():
            messages = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(agent).messages
            return any('downloaded: ' in ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))
                       for message in messages)
        self.assertTrue(await self.wait_for(escalated, 60), 'результат download доехал агенту эскалацией')
        self.assert_no_warnings(self.kernel)

    async def test_bad_link_is_refused_before_printing(self):
        agent = self.agent()
        answer = await self.tool(agent, 'download_async', (('url', 'not a link'),))
        self.assertIn('http://', answer.text)
        self.assertEqual(self.net.LOG, [])
