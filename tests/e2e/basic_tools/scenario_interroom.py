# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарии межкомнатных близнецов базовых тулов на настоящих процессах (ТЗ 2.6 часть II §5 «межкомнатное»):
родитель — ядро теста с набором «bootstrap + фикстуры стендов + базовые тулы», ребёнок — процессная агентная комната,
вложенная в главную комнату родителя. Доставка в мир ребёнка запросом `basic_tools.deliver`, рассылка вглубь адресным
запросом по id комнаты, дальняя правка и удаление под мировым локом, честный ответ «ни в одном мире»; проверка —
вопросом миру ребёнка через его же обработчики.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_interroom_e2e.py` — копия пакета
`modules.basic_tools` в процессе тестов одна (правило «один модуль — одна папка на процесс»), и быстрый стенд базовых
тулов её уже занял своей копией.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import os
import unittest

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.identifiers import AgentActivityId
from kernel.events import FORM_SYNC
from kernel.launch_config import LaunchConfiguration
from kernel.tools import OUTCOME_RESULT
from tests._support.module_packages import load_modules
from tests._support import world
from tests.base import ROOT
from tests.stand.bootstrap._support import CLUSTER, PARENT_ROOT, BootstrapStandCase
from tests.stand.process_rooms._support import CHILD_DEADLINE, as_module, wait_until_async

BASIC_TOOLS_DIR = os.path.join(ROOT, 'modules', 'basic_tools')
TABLE = {'basic_tools': {'critical': True}}
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
_SET = []


class InterroomProcessCase(BootstrapStandCase):
    #: Модуль, который едет в набор родителя и ребёнка, и табель набора (сценарии других модулей задают свои).
    COMPANION_DIR = BASIC_TOOLS_DIR
    TABLE = TABLE

    def prepare_set(self, modules):
        """Дополнить набор после копии модуля (файлы для модуля-потребителя); по умолчанию — ничего."""

    async def parent_kernel(self, **overrides):
        """Родитель со своим набором: bootstrap с корнем-тулом, фикстуры стендов и копия модуля сценария; тот же набор
        получает ребёнок (`--modules`)."""
        if not _SET:                                   # набор — один на процесс (одна папка модуля на процесс)
            modules, settings = self.module_set(extra=('stand_rooms',), keep=True,
                                                settings_extra={'globals_cluster_bytes': CLUSTER}, root=PARENT_ROOT)
            world.copy_tree(self.COMPANION_DIR, os.path.join(modules, os.path.basename(self.COMPANION_DIR)),
                            ignore=world.ignore_patterns('__pycache__', 'tests'))
            self.prepare_set(modules)
            unittest.addModuleCleanup(world.remove_tree, os.path.dirname(modules), ignore_errors=True)
            _SET.append((modules, settings))
        modules, settings = _SET[0]
        launch = LaunchConfiguration.parse([f'--modules={modules}', f'--settings_dir={settings}'])
        overrides.setdefault('globals_cluster_bytes', CLUSTER)
        kernel, _ = self.make_channels_kernel(launch=launch, **overrides)
        load_modules(kernel, modules, self.TABLE)
        self.addAsyncCleanup(self._stop, kernel)
        self.assertTrue(await wait_until_async(
            lambda: kernel.modules.kernel_call_module_function_atomic('bootstrap', 'get_root_room') is not None,
            CHILD_DEADLINE), 'корень родителя поднят')
        self.main_room = kernel.modules.kernel_call_module_function_atomic('bootstrap', 'get_root_room')
        self.last = {}
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic(BEFORE_DELETE, self._keep_last, FORM_SYNC, 0)
        self.outcomes = self.finished(kernel)
        return kernel

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self.last[payload.activity_id] = ''.join(chunk.text for chunk in payload.last_message.chunks_non_atomic()
                                                     if hasattr(chunk, 'text'))
        return None

    def sender(self, kernel):
        """Агент главной комнаты родителя — от его имени идут тулы, его комнатой считается вложенность."""
        with as_module('tester'):
            return kernel.activities.kernel_create_agent_activity_atomic(self.main_room, AgentActivityParams())

    async def child_room(self, kernel, emitter):
        """Процессная агентная комната, вложенная в комнату эмиттера; ждём подключения тела и доклада о мире (без него
        адресный запрос по id комнаты — «маршрута нет»)."""
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(emitter, AgentActivityParams(), 'process')
        await self.wait_shell_attached(kernel, room_id)
        self.assertTrue(await wait_until_async(
            lambda: kernel.rooms.channel_of(room_id) is not None and kernel.rooms.channel_of(room_id).peer_identity is not None,
            CHILD_DEADLINE), 'ребёнок доложил о своём мире')
        await self.wait_modules_of(kernel, room_id)
        return room_id

    async def wait_modules_of(self, kernel, room_id):
        """Канал ребёнка живёт раньше его модулей (доклад о мире уходит при старте канала, модули грузятся после):
        запрос, пришедший в это окно, ребёнок честно отбивает «вид неизвестен». Ждём, пока обработчик базовых тулов
        там появится: пробный адресный запрос доставки несуществующей активности (id настоящей формы) отвечает словарём
        «не найдено»; плохо сформированный id ответил бы ошибкой разбора, а не словарём."""
        nobody = AgentActivityId.generate().value      # настоящий по форме id, которого нет ни в одном мире
        probe = {'target': nobody, 'author': nobody, 'text': 'probe', 'chunks': ()}

        async def ready():
            with as_module('tester'):
                outcome = await kernel.channels.kernel_request_module_async('basic_tools.deliver', probe, scope='world',
                                                                            target=room_id, deadline=2.0)
            return any(isinstance(reply, dict) for reply in outcome.replies.values())
        deadline = CHILD_DEADLINE
        while not await ready():
            deadline -= 0.25
            self.assertGreater(deadline, 0, 'модули ребёнка не поднялись')
            await asyncio.sleep(0.25)

    async def call(self, kernel, emitter, name, arguments):
        """Запустить тул от имени эмиттера, дождаться его смерти → текст ответа (исход — результат)."""
        activity_id = self.launch(kernel, emitter, name, arguments)
        await self.gone(kernel, activity_id)
        self.assertEqual(self.outcomes[activity_id], (OUTCOME_RESULT, None), self.last.get(activity_id))
        return self.last.get(activity_id, '')


class InterroomProcessTest(InterroomProcessCase):
    async def in_child(self, kernel, room_id, kind, payload):
        """Спросить мир ребёнка его же обработчиком базовых тулов (зеркало у родителя доставок не покажет: проекция
        ребёнка отдаёт вверх только то, что написала сама корневая, — чужой автор в её ленте наверх не едет)."""
        with as_module('tester'):
            outcome = await kernel.channels.kernel_request_module_async(kind, payload, scope='world', target=room_id,
                                                                        deadline=CHILD_DEADLINE)
        self.assertEqual(outcome.missing, ())
        self.assertEqual(outcome.pending, 0)
        (reply,) = outcome.replies.values()
        return reply

    async def test_send_message_interroom_reaches_the_root_of_a_process_room_and_names_the_world(self):
        kernel = await self.parent_kernel()
        sender = self.sender(kernel)
        room_id = await self.child_room(kernel, sender)
        root_id = kernel.activities.kernel_get_activity_atomic(room_id).root_id
        child_world = kernel.rooms.channel_of(room_id).peer_identity.text
        text = await self.call(kernel, sender, 'send_message_interroom',
                               (('target_activity_id', root_id.value), ('text', 'over the wall')))
        self.assertIn(f'delivered in world {child_world}: {root_id.value}:msg_', text)
        self.assertIn('characters: 13, lines: 1; text «over the wall»', text, 'квитанция — и у доставки в дальний мир')
        message_id = text.split(f'{root_id.value}:', 1)[1].split(';', 1)[0].strip()
        found = await self.in_child(kernel, room_id, 'basic_tools.edit',
                                    {'op': 'edit', 'activity': root_id.value, 'message': message_id,
                                     'text': 'over the wall', 'chunks': ()})
        self.assertEqual(found, {'found': True, 'ok': True, 'text': f'message {message_id} replaced'},
                         'сообщение лежит в ленте корневой ребёнка — его же мир правит его по id')
        gone = self.sender(kernel)
        with as_module('tester'):
            kernel.activities.kernel_delete_activity_atomic(gone)
        nowhere = await self.call(kernel, sender, 'send_message_interroom',
                                  (('target_activity_id', gone.value), ('text', 'x')))
        self.assertIn('exists in no world', nowhere, 'ребёнок ответил «не у нас», перепись сошлась')
        self.assertNotIn('did not answer', nowhere)

    async def test_send_to_all_interroom_descends_into_the_process_room_by_its_id(self):
        kernel = await self.parent_kernel()
        sender = self.sender(kernel)
        room_id = await self.child_room(kernel, sender)
        root_id = kernel.activities.kernel_get_activity_atomic(room_id).root_id
        child_world = kernel.rooms.channel_of(room_id).peer_identity.text
        text = await self.call(kernel, sender, 'send_to_all_interroom', (('text', 'all hands'),))
        self.assertIn('by worlds', text)
        self.assertIn(f'{child_world}: 1', text, 'в мире ребёнка один адресат — его корневая')
        self.assertNotIn('no other worlds', text)
        self.assertNotIn('did not answer', text)
        nobody = AgentActivityId.generate().value
        census = await self.in_child(kernel, room_id, 'basic_tools.deliver_all',
                                     {'author': nobody, 'text': 'census', 'chunks': (), 'nested': False})
        self.assertEqual(census['main_room'], room_id.value, 'главная комната ребёнка — та же комната')
        self.assertEqual(len(census['delivered']), 1)
        self.assertTrue(census['delivered'][0].startswith(root_id.value + ':'))

    async def test_outside_too_from_the_child_reaches_the_agents_of_the_parent_world(self):
        """`outside_too=true` из ребёнка: один запрос `tree` — родитель раздаёт агентам своей главной комнаты; у
        родителя в главной комнате два агента (эмиттер комнаты и сосед), у ребёнка рядом с корневой никого."""
        kernel = await self.parent_kernel()
        sender = self.sender(kernel)
        neighbour = self.sender(kernel)
        room_id = await self.child_room(kernel, sender)
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(
                room_id, Message((TextChunk('тул send_to_all_interroom text=from_below outside_too=true'),)))
        got = {sender, neighbour}
        feed = kernel.activities.kernel_get_feed_snapshot_non_atomic

        def arrived(activity_id):
            return any('from_below' in ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))
                       for message in feed(activity_id).messages)
        self.assertTrue(await wait_until_async(lambda: all(arrived(a) for a in got), CHILD_DEADLINE),
                        'рассылка снизу дошла до обоих агентов главной комнаты родителя')
        await asyncio.sleep(0.5)
        for activity_id in got:
            texts_ = [''.join(chunk.text for chunk in m.chunks if hasattr(chunk, 'text')) for m in feed(activity_id).messages]
            self.assertEqual(sum('from_below' in t for t in texts_), 1, f'ровно один раз: {texts_}')
        mirror = [''.join(chunk.text for chunk in m.chunks if hasattr(chunk, 'text')) for m in feed(room_id).messages]
        self.assertEqual(sum('from_below' in t for t in mirror), 1,
                         f'в зеркале процессной комнаты — только команда, самой рассылки нет (её мир спросили запросом): {mirror}')

    async def test_child_finds_the_creator_of_its_room_and_writes_to_it(self):
        """Решение архитектора 27.10: корень процессной комнаты узнаёт родителя — того, кто её создал, в мире-родителе
        — тулом `get_alive_parent_id_interroom` (у ребёнка комната заказана без эмиттера и внешней родословной:
        родителя находит мир-родитель по зеркалу комнаты, запрос `basic_tools.find_parent`) и пишет ему
        `send_message_interroom`."""
        kernel = await self.parent_kernel()
        sender = self.sender(kernel)
        neighbour = self.sender(kernel)
        room_id = await self.child_room(kernel, sender)
        feed = kernel.activities.kernel_get_feed_snapshot_non_atomic

        def texts_of(activity_id):
            return [''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))
                    for message in feed(activity_id).messages]
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(
                room_id, Message((TextChunk('тул+ get_alive_parent_id_interroom'),)))
        self.assertTrue(await wait_until_async(
            lambda: any('ответ get_alive_parent_id_interroom' in t and sender.value in t for t in texts_of(room_id)),
            CHILD_DEADLINE),
            f'ребёнок нашёл создателя своей комнаты: {texts_of(room_id)}')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(
                room_id, Message((TextChunk(f'тул send_message_interroom target_activity_id={sender.value} '
                                            f'text=to_my_creator'),)))

        def arrived(activity_id):
            return sum('to_my_creator' in t for t in texts_of(activity_id))
        self.assertTrue(await wait_until_async(lambda: arrived(sender) == 1, CHILD_DEADLINE),
                        'письмо снизу дошло до создателя комнаты в мире-родителе')
        await asyncio.sleep(0.5)
        self.assertEqual(arrived(sender), 1, 'ровно один раз')
        self.assertEqual(arrived(neighbour), 0, 'соседу — нет: это не рассылка')

    async def test_edit_message_interroom_edits_in_the_child_under_the_world_lock(self):
        kernel = await self.parent_kernel()
        sender = self.sender(kernel)
        room_id = await self.child_room(kernel, sender)
        root_id = kernel.activities.kernel_get_activity_atomic(room_id).root_id
        delivered = await self.call(kernel, sender, 'send_message_interroom',
                                    (('target_activity_id', root_id.value), ('text', 'draft')))
        message_id = delivered.split(f'{root_id.value}:', 1)[1].split(';', 1)[0].strip()      # дальше — квитанция
        self.assertTrue(message_id.startswith('msg_'), delivered)
        edited = await self.call(kernel, sender, 'edit_message_interroom',
                                 (('activity_id', root_id.value), ('message_id', message_id), ('text', 'final')))
        self.assertIn('replaced', edited)
        self.assertTrue(any(n.code == 'basic_tools.cross_edit_locked' for n in self.notifications(kernel)))
        removed = await self.call(kernel, sender, 'delete_message_interroom',
                                  (('activity_id', root_id.value), ('message_id', message_id)))
        self.assertIn('removed', removed)
        gone = await self.in_child(kernel, room_id, 'basic_tools.edit',
                                   {'op': 'delete', 'activity': root_id.value, 'message': message_id, 'text': '',
                                    'chunks': ()})
        self.assertEqual(gone['ok'], False, 'второй раз удалять нечего — сообщения в ребёнке больше нет')
