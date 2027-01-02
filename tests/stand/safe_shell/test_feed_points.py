# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лентовые точки по ID активности в командах — у каждого прогона свои (трасса flute 13.11).

Ленты показывают файлами затенённые акты модуля работы с файлами, а чья лента за точкой, акт узнаёт по контексту
действия вызывающего. SafeShell 0.7.0 обслуживает обращения команд к файлам из задачи чтения канала процесса оболочки,
а она рождена в контексте прогона, поднявшего процесс: следующие прогоны на том же процессе ходят к файлам от имени
первого (его тула уже нет — точек «нет»; жив — чужие ленты). Починено в либе: с SafeShell 0.7.1 обращение команды
обслуживается в контексте своего прогона, снятом в `Host.run()`; 0.7.2 сохранила это и вернула снятие процесса при
выгрузке модуля (письма автору 13.11 и его ответы).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile
import unittest

from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.safe_shell._support import BEFORE_DELETE, MODULE, ShellStandCase

FILES = 'files'
_SET = []


def module_set():
    """Папка набора: оболочка и модуль работы с файлами (он показывает ленты файлами)."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-shell-feed-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (MODULE, FILES):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, FILES, 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            defaults = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(defaults.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append(folder)
    return _SET[0]


class FeedPointsTest(ShellStandCase):
    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}, FILES: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    def attach(self, activity_id, name, extension, data):
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension=extension, id_tail=name)
            self.kernel.activities.kernel_add_message_atomic(activity_id, Message((chunk,), author=activity_id))

    async def call_as(self, agent, line, commands):
        """`run_shell_command` от имени агента `agent` → текст финального сообщения его ленты."""
        feeds, launched = {}, []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{len(launched)}-{agent}')
        launched.append(self.launch(self.kernel, agent, 'run_shell_command', (('line', line), ('commands', commands))))
        await self.wait_gone(self.kernel, launched[0])
        return self.text_of(feeds['feed'][-1])

    async def test_two_snapshots_of_one_workspace_file(self):
        path = os.path.join(self.work, 'temp', 'job')
        os.makedirs(path)
        path = path.replace(os.sep, '/')
        answer = await self.call(f'cd "{path}" && echo -n one > draft.dat && '
                                 'publish_result --file draft.dat && echo -n two > draft.dat && '
                                 'publish_result --file draft.dat', 'cd,echo,publish_result', f'{path} rw')
        self.assertIn('[exit code: 0]', self.text_of(answer))
        snapshots = [c for m in self.messages if self.meta_of(m, 'forward_group') for c in m.chunks]
        self.assertEqual([bytes(c.try_read(0, c.size)) for c in snapshots], [b'one', b'two'])
        self.assertNotEqual(snapshots[0].id, snapshots[1].id)

    async def test_every_run_sees_its_feed(self):
        self.attach(self.root, 'note', 'txt', b'hello\n')
        for attempt in range(3):
            text = await self.call_as(self.root, f'cat /mnt/attachments_in_feed_as_files/{self.root.value}/note.txt', 'cat')
            self.assertIn('hello', text, f'прогон {attempt + 1}: {text}')

    async def test_variable_selects_read_only_directory_despite_rw(self):
        old = await self.call('echo "$OUTPUT_DIR"', 'echo')
        self.assertIn('OUTPUT_DIR', self.text_of(old))
        self.assertNotIn('[exit code: 0]', self.text_of(old))
        line = 'echo "$FEED_ATTACHMENTS_DIR"; echo fail > "$FEED_ATTACHMENTS_DIR/x"'
        for separator in (' ', ':'):
            answer = await self.call(line, 'echo', paths='/mnt/attachments_in_feed_as_files' + separator + 'rw')
            text = self.text_of(answer)
            self.assertIn('/mnt/attachments_in_feed_as_files/', text)
            self.assertNotIn('[exit code: 0]', text)
            self.assertEqual(text.count('In paths, interpreted'), int(separator == ':'), text)
        self.assertFalse(any(self.meta_of(m, 'forward_group') for m in self.messages))

    async def test_redundant_feed_declaration_allows_execution(self):
        path = f'/mnt/attachments_in_feed_as_files/{self.root.value}'
        answer = await self.call('echo x', 'echo', paths=f'{path} rw')
        self.assertIn('[exit code: 0]', self.text_of(answer))

    async def test_pwd_names_the_feed_directory(self):
        root = f'/mnt/attachments_in_feed_as_files/{self.root.value}'
        self.attach(self.root, 'note', 'txt', b'hello')
        line = f'cd "{root}" && pwd && cat note.txt && cat "$(pwd)/note.txt"'
        text = await self.call_as(self.root, line, 'cat')
        self.assertIn(root + '\nhellohello', text)

    async def test_agents_do_not_see_each_others_feeds(self):
        other = self.agent(self.kernel, self.room_id)
        self.attach(self.root, 'mine', 'txt', b'root file\n')
        self.attach(other, 'theirs', 'txt', b'other file\n')
        first = await self.call_as(self.root, f'ls /mnt/attachments_in_feed_as_files/{self.root.value}', 'ls')
        second = await self.call_as(other, f'ls /mnt/attachments_in_feed_as_files/{other.value}', 'ls')
        self.assertIn('mine.txt', first, first)
        self.assertNotIn('theirs.txt', first, first)
        self.assertIn('theirs.txt', second, second)
        self.assertNotIn('mine.txt', second, second)

    @unittest.expectedFailure       # протокол доступа SafeShell синхронный: холодное тело — EAGAIN (письмо автору 13.11)
    async def test_cold_attachment_is_read(self):
        """Тело вложения ушло на диск — команды всё равно его читают (трасса flute 13.11: `unrar x` по rar на 29 МБ
        через полторы минуты получил «Resource temporarily unavailable»)."""
        self.attach(self.root, 'cold', 'txt', b'cold body\n' * 8000)       # больше шапки: шапка всегда в памяти
        chunk = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.root).messages[-1].chunks[0]
        cooled = await chunk.request_cool_async()
        self.assertTrue(cooled.changed, cooled)
        text = await self.call_as(self.root, f'cat /mnt/attachments_in_feed_as_files/{self.root.value}/cold.txt', 'cat')
        self.assertIn('cold body', text, text)
