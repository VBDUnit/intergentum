# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Защищённые настройки в контейнере (ТЗ `TZ_kernel_protected_settings` §2.5; черновик архитектуры §8; решение
архитектора 26.10, вариант (а)): у мира в контейнере своего хранилища нет — двери «взять», «перечислить»,
«положить», «удалить», «сбросить» идут запросами миру-родителю. Ключ сеанса вырабатывается обменом X25519: у родителя
пара на процесс, у каждого запроса ребёнка — разовая; по каналу едут только открытые ключи и конверты набора 1.
Синхронные двери в контейнере — отказ с подсказкой «зовите `_async`». Родитель отвечает только прямому ребёнку не на
этой машине и только при `protected_settings_containers`; родитель-контейнер пересылает запрос выше.

Второго ядра в процессе нет (модули-фикстуры держат контекст в общем `sys.modules`): по ту сторону канала —
собеседник, который пользуется той же разметкой ядра (`kernel.modules.protected_remote`), что и настоящий мир."""
import asyncio
import os

from kernel.channels.kinds import SCOPE_WORLD
from kernel.launch_config import LaunchConfiguration
from kernel.lib.cipher import suite, x25519
from kernel.modules import protected_remote as remote
from kernel.modules.errors import ModuleSettingsError, ProtectedSettingsLimitError, ProtectedSettingsUnavailableError
from kernel.serialization import kernel_serialize_value_non_atomic
from tests._support import world
from tests.contract.kernel.modules_manager._support import set_dir, writable_set_folder
from tests.contract.kernel.process_rooms._support import memory_endpoint_pair
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, RequestsAsyncContractCase,
                                                                   identity, is_reply, is_request, reply_to, report,
                                                                   request)

OWNER = 'store_owner'
TOKEN = 'sk-1992-09-05-container'
CHILD = identity(1992)
PARENT = identity(905)
#: Закрытые ключи собеседников — постоянные байты: тесту случайность не нужна, нужен повтор.
PEER_PRIVATE = bytes.fromhex('19920905' * 8)
EPHEMERAL = bytes.fromhex('09051992' * 8)
FRESH = bytes(range(suite.FRESH_BYTES))
WAIT = 5.0


def ours(unit):
    """Запрос защищённых настроек (ядро ребёнка без сегмента глобальных спрашивает родителя и о своём)."""
    return is_request(unit) and unit.value.kind in remote.KINDS


def raw(value):
    """Байты значения так, как они ехали бы по каналу (сериализация 078)."""
    return kernel_serialize_value_non_atomic(value)


class _ContainerCase(RequestsAsyncContractCase):
    def store_kernel(self, **overrides):
        folder = writable_set_folder('protected_store')
        world.copy_tree(set_dir('protected_store'), folder, dirs_exist_ok=True)
        overrides.setdefault('protected_settings_key_path', os.path.join(self.tmp_dir(), 'local.bin'))
        kernel, peer = self.make_requests_kernel(**overrides)
        kernel.modules.kernel_load_modules_non_atomic(folder, {})
        path = kernel.modules.kernel_get_module_info_atomic(OWNER).path
        for entry in world.listdir(path):
            if entry.startswith('settings.bin') or entry == 'settings.lock':
                world.remove(os.path.join(path, entry))
        return kernel, peer, path

    @staticmethod
    def ctx(name=OWNER):
        import sys
        return sys.modules[f'modules.{name}.state'].CTX


class ParentServesContainerTest(_ContainerCase):
    """Родитель — настоящее ядро; ребёнок в контейнере — собеседник на канале вниз «не на этой машине»."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel, _up, self.module_dir = self.store_kernel()
        self.child = await self.open_child(same_machine=False)

    async def open_child(self, *, same_machine, name='container', who=CHILD):
        kernel_side, peer_side = memory_endpoint_pair(name)
        self.kernel.channels.kernel_open_world_channel_non_atomic(name, kernel_side, source=name,
                                                                  same_machine=same_machine)
        from tests.contract.kernel.process_rooms._support import Peer
        peer = Peer(self.kernel, peer_side)
        self.addCleanup(peer.close)
        peer.send_object(report(who))
        own = self.kernel.channels.world_identity
        self.assertTrue(await self.until(lambda: who in self.kernel.channels.subtree()))
        self.assertIsNotNone(own)
        return peer

    async def until(self, predicate):
        from tests.contract.kernel.process_rooms._support import wait_until_async
        return await wait_until_async(predicate, WAIT)

    async def ask(self, peer, kind, payload=None, who=CHILD):
        sent = request(kind, scope=SCOPE_WORLD, target=self.kernel.channels.world_identity, payload=payload,
                       initiator=who, deadline=WAIT)
        peer.send_object(sent)
        unit = await peer.next_unit_async(lambda u: is_reply(u, sent.request_id), seconds=WAIT)
        self.assertIsNotNone(unit, f'ответа на «{kind}» нет')
        return unit.value

    async def parent_public(self, peer=None):
        answer = await self.ask(peer or self.child, remote.KIND_KEY)
        self.assertIsNone(answer.error, answer.error)
        return answer.result

    async def call(self, kind, body, peer=None, who=CHILD):
        public = await self.parent_public(peer)
        payload, key = remote.seal_request(kind, body, public, EPHEMERAL, FRESH)
        answer = await self.ask(peer or self.child, kind, payload, who=who)
        return answer, key

    async def test_parent_key_is_one_per_process(self):
        first, second = await self.parent_public(), await self.parent_public()
        self.assertEqual(len(first), x25519.KEY_BYTES)
        self.assertEqual(first, second, 'пара родителя — одна на процесс')

    async def test_container_writes_and_reads_through_the_parent(self):
        answer, key = await self.call(remote.KIND_SET, remote.set_body(OWNER, ('providers', 'claude'), TOKEN))
        self.assertIsNone(answer.error, answer.error)
        self.assertIsNone(remote.open_reply(key, answer.result))
        self.assertEqual(self.ctx().kernel_get_protected_setting_non_atomic(('providers', 'claude')), (True, TOKEN),
                         'запись из контейнера легла в файл родителя')
        answer, key = await self.call(remote.KIND_GET, remote.get_body(OWNER, ('providers', 'claude')))
        self.assertEqual(remote.open_reply(key, answer.result), (True, TOKEN))
        answer, key = await self.call(remote.KIND_GET, remote.get_body(OWNER, ('providers',), listing=True))
        self.assertEqual(remote.open_reply(key, answer.result), ('claude',))
        answer, key = await self.call(remote.KIND_DELETE, remote.path_body(OWNER, ('providers', 'claude')))
        self.assertIs(remote.open_reply(key, answer.result), True)
        answer, key = await self.call(remote.KIND_RESET, remote.path_body(OWNER, ()))
        self.assertIs(remote.open_reply(key, answer.result), True)
        self.assertFalse(world.exists(os.path.join(self.module_dir, 'settings.bin')), 'сброс снёс файл родителя')

    async def test_owner_checks_the_destination_on_secret_reads_and_writes(self):
        settings_file = os.path.join(self.module_dir, 'settings.toml')
        self.addCleanup(world.remove, settings_file)
        world.write_text(settings_file,
            '[module]\nname = "store_owner"\n#@ type = "entities"\n'
            '#@ template.token = {type = "secret", default = "", bind_origin = "url"}\n'
            '#@ template.url = {default = ""}\n[peers]\n[peers.old]\nurl = "https://a.example/v1"\n')
        path = ('peers', 'old', 'token')
        body = {**remote.set_body(OWNER, path, TOKEN), 'settings_field': True, 'expected': 'initial',
                'origin_guard': ('https', 'a.example', 443)}
        answer, key = await self.call(remote.KIND_SET, body)
        self.assertIsNone(remote.open_reply(key, answer.result))
        answer, key = await self.call(remote.KIND_SET, {**body, 'value': '', 'origin_guard': ('https', 'b.example', 443)})
        with self.assertRaisesRegex(ModuleSettingsError, 'адрес'):
            remote.open_reply(key, answer.result)
        read = {'module': OWNER, 'path': path, 'settings_field': True, 'expected': 'initial'}
        answer, key = await self.call(remote.KIND_GET, {**read, 'destination': 'https://b.example/v1'})
        with self.assertRaisesRegex(ProtectedSettingsUnavailableError, 'адрес'):
            remote.open_reply(key, answer.result)
        answer, key = await self.call(remote.KIND_GET, {**read, 'destination': 'https://a.example/v2'})
        self.assertEqual(remote.open_reply(key, answer.result), (True, TOKEN))

    async def test_nothing_in_clear_text_on_the_wire(self):
        body = remote.set_body(OWNER, ('very_visible_key_name',), TOKEN)
        payload, _key = remote.seal_request(remote.KIND_SET, body, await self.parent_public(), EPHEMERAL, FRESH)
        await self.call(remote.KIND_SET, body)
        answer, key = await self.call(remote.KIND_GET, remote.get_body(OWNER, ('very_visible_key_name',)))
        for wire in (raw(payload), raw(answer.result)):
            for needle in (TOKEN.encode(), 'very_visible_key_name'.encode()):
                self.assertNotIn(needle, wire)
        self.assertEqual(remote.open_reply(key, answer.result), (True, TOKEN))

    async def test_parent_error_comes_back_with_its_class(self):
        answer, key = await self.call(remote.KIND_GET, remote.get_body(OWNER, ('x' * 206,)))
        self.assertIsNone(answer.error, 'отказ хранилища едёт внутри конверта, не ошибкой мира')
        with self.assertRaises(ProtectedSettingsLimitError):
            remote.open_reply(key, answer.result)

    async def test_tampered_request_is_refused(self):
        public = await self.parent_public()
        payload, _key = remote.seal_request(remote.KIND_GET, remote.get_body(OWNER, ('x',)), public, EPHEMERAL, FRESH)
        sealed = bytearray(payload['sealed'])
        sealed[-1] ^= 0x19
        answer = await self.ask(self.child, remote.KIND_GET, dict(payload, sealed=bytes(sealed)))
        self.assertIsNotNone(answer.error)
        self.assertIn('ProtectedSettingsUnavailableError', answer.error)

    async def test_child_on_this_machine_is_refused(self):
        neighbour = await self.open_child(same_machine=True, name='neighbour', who=identity(1993))
        answer = await self.ask(neighbour, remote.KIND_KEY, who=identity(1993))
        self.assertIsNotNone(answer.error)
        self.assertIn('этой машине', answer.error)

    async def test_initiator_must_be_the_child_on_that_channel(self):
        answer = await self.ask(self.child, remote.KIND_KEY, who=identity(1994))
        self.assertIsNotNone(answer.error)
        self.assertIn('прямой ребёнок', answer.error)


class ParentWithContainersOffTest(_ContainerCase):
    async def test_refused_when_switched_off(self):
        kernel, _up, _dir = self.store_kernel(protected_settings_containers=False)
        kernel_side, peer_side = memory_endpoint_pair('container')
        kernel.channels.kernel_open_world_channel_non_atomic('container', kernel_side, source='container',
                                                             same_machine=False)
        from tests.contract.kernel.process_rooms._support import Peer, wait_until_async
        peer = Peer(kernel, peer_side)
        self.addCleanup(peer.close)
        peer.send_object(report(CHILD))
        self.assertTrue(await wait_until_async(lambda: CHILD in kernel.channels.subtree(), WAIT))
        sent = request(remote.KIND_KEY, scope=SCOPE_WORLD, target=kernel.channels.world_identity, initiator=CHILD,
                       deadline=WAIT)
        peer.send_object(sent)
        unit = await peer.next_unit_async(lambda u: is_reply(u, sent.request_id), seconds=WAIT)
        self.assertIn('protected_settings_containers', unit.value.error)


class _ChildCase(_ContainerCase):
    """Ядро ребёнка в контейнере; родитель — собеседник на канале вверх, отвечает разметкой ядра."""

    def child_kernel(self, *, same_machine=False, announce=True, settings_dir=None):
        launch = LaunchConfiguration(root_room='channel', settings_dir=settings_dir)
        kernel, up, path = self.store_kernel(uplink=PROTOCOL_NATIVE, launch=launch)
        if announce:
            up.send_object(report(PARENT, same_machine=same_machine))
        return kernel, up, path

    async def serve(self, up, seen=None):
        """Один запрос ребёнка: ключ — открытым ответом, остальное — вскрыть, записать тело, ответить конвертом."""
        unit = await up.next_unit_async(ours, seconds=WAIT)
        self.assertIsNotNone(unit, 'ребёнок не спросил родителя')
        asked = unit.value
        if seen is not None:
            seen.append(asked)
        if asked.kind == remote.KIND_KEY:
            up.send_object(reply_to(asked, PARENT, result=x25519.public_key(PEER_PRIVATE)))
            return asked, None
        body, key = remote.open_request(asked.kind, asked.payload, PEER_PRIVATE)
        if asked.kind == remote.KIND_GET:
            result = ('names',) if body['listing'] else (True, 'from-parent')
        else:
            result = None if asked.kind == remote.KIND_SET else True
        up.send_object(reply_to(asked, PARENT, result=remote.seal_reply(key, remote.ok(result), FRESH)))
        return asked, body


class ChildInContainerTest(_ChildCase):
    async def test_parent_owns_the_binding_and_child_owns_ordinary_settings(self):
        folder = self.tmp_dir()
        kernel, up, path = self.child_kernel(settings_dir=folder)
        current = os.path.join(folder, 'modules', OWNER, 'settings.toml')
        # Разметка изменяется в копии фикстуры, дверь настроек перечитывает поставку.
        settings_file = os.path.join(path, 'settings.toml')
        self.addCleanup(world.remove, settings_file)
        world.write_text(settings_file, '[module]\nname = "store_owner"\n'
            '#@ type = "entities"\n#@ template.token = {type = "secret", default = ""}\n'
            '#@ template.limit = {default = 1}\n[peers]\n[peers.old]\nlimit = 1\ntoken = ""\n')
        async def status_reply():
            unit = await up.next_unit_async(ours, seconds=WAIT)
            asked = unit.value
            body, key = remote.open_request(asked.kind, asked.payload, PEER_PRIVATE)
            self.assertTrue(body['settings_status'])
            up.send_object(reply_to(asked, PARENT, result=remote.seal_reply(
                key, remote.ok(((('peers', 'old', 'token'), True, 'parent-version'),)), FRESH)))


        async def read():
            task = asyncio.create_task(kernel.modules.kernel_read_settings_async(OWNER))
            await status_reply()
            return await asyncio.wait_for(task, WAIT)

        first = asyncio.create_task(kernel.modules.kernel_read_settings_async(OWNER))
        await self.serve(up)
        await status_reply()
        settings = await asyncio.wait_for(first, WAIT)
        self.assertTrue(settings.node(('peers', 'old', 'token')).secret_set)
        before = settings.get('peers')
        for after, sources in (({'new': before['old']}, {'new': 'old'}), ({}, {})):
            settings = await read()
            settings.set_entities('peers', before, after, sources)
            task = asyncio.create_task(kernel.modules.kernel_write_settings_async(settings))
            await status_reply()
            with self.assertRaisesRegex(ModuleSettingsError, 'мир-владелец'):
                await asyncio.wait_for(task, WAIT)
            self.assertFalse(world.exists(current))
        settings = await read()
        settings.set(('peers', 'old', 'limit'), 2)
        task = asyncio.create_task(kernel.modules.kernel_write_settings_async(settings))
        await status_reply()                         # проверка изменений
        await status_reply()                         # снимок для события после записи
        await asyncio.wait_for(task, WAIT)
        self.assertEqual((await read()).get(('peers', 'old', 'limit')), 2)
        self.assertTrue(world.exists(current))
        self.assertFalse(world.exists(os.path.join(os.path.dirname(current), 'settings.bin')))

    async def test_async_get_goes_to_the_parent(self):
        kernel, up, path = self.child_kernel()
        task = asyncio.ensure_future(self.ctx().kernel_get_protected_setting_async(('providers', 'claude')))
        seen = []
        _key, _ = await self.serve(up, seen)
        asked, body = await self.serve(up, seen)
        self.assertEqual(await asyncio.wait_for(task, WAIT), (True, 'from-parent'))
        self.assertEqual([item.kind for item in seen], [remote.KIND_KEY, remote.KIND_GET])
        self.assertEqual(asked.target, PARENT)
        self.assertEqual(body, remote.get_body(OWNER, ('providers', 'claude')), 'имя модуля ставит ядро ребёнка')
        self.assertFalse(world.exists(os.path.join(path, 'settings.bin')), 'своего файла у контейнера нет')

    async def test_parent_key_is_asked_once(self):
        kernel, up, _path = self.child_kernel()
        first = asyncio.ensure_future(self.ctx().kernel_set_protected_setting_async(('a',), TOKEN))
        seen = []
        await self.serve(up, seen)
        _asked, body = await self.serve(up, seen)
        self.assertIsNone(await asyncio.wait_for(first, WAIT))
        self.assertEqual(body, remote.set_body(OWNER, ('a',), TOKEN))
        second = asyncio.ensure_future(self.ctx().kernel_delete_protected_setting_async(('a',)))
        await self.serve(up, seen)
        self.assertIs(await asyncio.wait_for(second, WAIT), True)
        third = asyncio.ensure_future(self.ctx().kernel_reset_protected_settings_async())
        await self.serve(up, seen)
        self.assertIs(await asyncio.wait_for(third, WAIT), True)
        fourth = asyncio.ensure_future(self.ctx().kernel_list_protected_settings_async())
        _asked, body = await self.serve(up, seen)
        self.assertEqual(await asyncio.wait_for(fourth, WAIT), ('names',))
        self.assertEqual(body, remote.get_body(OWNER, (), listing=True))
        self.assertEqual([item.kind for item in seen], [remote.KIND_KEY, remote.KIND_SET, remote.KIND_DELETE,
                                                        remote.KIND_RESET, remote.KIND_GET])

    async def test_sync_doors_refuse_with_a_hint(self):
        kernel, _up, _path = self.child_kernel()
        from tests.contract.kernel.process_rooms._support import wait_until_async
        self.assertTrue(await wait_until_async(lambda: kernel.channels.uplink.peer_identity == PARENT, WAIT))
        ctx = self.ctx()
        for door, args in ((ctx.kernel_get_protected_setting_non_atomic, (('a',),)),
                           (ctx.kernel_set_protected_setting_non_atomic, (('a',), 'x')),
                           (ctx.kernel_delete_protected_setting_non_atomic, (('a',),)),
                           (ctx.kernel_list_protected_settings_non_atomic, ())):
            with self.subTest(door=door.__name__):
                with self.assertRaises(ProtectedSettingsUnavailableError) as caught:
                    door(*args)
                self.assertIn('_async', str(caught.exception))

    async def test_parent_error_is_raised_in_the_child(self):
        kernel, up, _path = self.child_kernel()
        task = asyncio.ensure_future(self.ctx().kernel_get_protected_setting_async(('a',)))
        await self.serve(up)
        unit = await up.next_unit_async(ours, seconds=WAIT)
        _body, key = remote.open_request(unit.value.kind, unit.value.payload, PEER_PRIVATE)
        refusal = remote.refusal(ProtectedSettingsLimitError('предел'))
        up.send_object(reply_to(unit.value, PARENT, result=remote.seal_reply(key, refusal, FRESH)))
        with self.assertRaises(ProtectedSettingsLimitError):
            await asyncio.wait_for(task, WAIT)


class ChildOnThisMachineTest(_ChildCase):
    async def test_child_on_this_machine_uses_its_own_disk(self):
        kernel, up, path = self.child_kernel(same_machine=True)
        from tests.contract.kernel.process_rooms._support import wait_until_async
        self.assertTrue(await wait_until_async(lambda: kernel.channels.uplink.peer_identity == PARENT, WAIT))
        await self.ctx().kernel_set_protected_setting_async(('a',), TOKEN)
        self.assertTrue(world.exists(os.path.join(path, 'settings.bin')))
        self.assertFalse([u for u in await up.units_async(0.2) if ours(u)], 'родителя не спрашивали')


class MiddleContainerForwardsUpTest(_ChildCase):
    """Средний мир сам в контейнере: запрос его ребёнка уходит выше тем же способом, до мира с диском."""

    async def test_grandchild_request_reaches_the_top(self):
        kernel, up, _path = self.child_kernel()
        kernel_side, peer_side = memory_endpoint_pair('grandchild')
        kernel.channels.kernel_open_world_channel_non_atomic('grandchild', kernel_side, source='grandchild',
                                                             same_machine=False)
        from tests.contract.kernel.process_rooms._support import Peer, wait_until_async
        grandchild = Peer(kernel, peer_side)
        self.addCleanup(grandchild.close)
        grandchild_identity = identity(1995)
        grandchild.send_object(report(grandchild_identity))
        self.assertTrue(await wait_until_async(lambda: grandchild_identity in kernel.channels.subtree(), WAIT))
        middle = kernel.channels.world_identity

        async def ask(kind, payload=None):
            sent = request(kind, scope=SCOPE_WORLD, target=middle, payload=payload, initiator=grandchild_identity,
                           deadline=WAIT)
            grandchild.send_object(sent)
            unit = await grandchild.next_unit_async(lambda u: is_reply(u, sent.request_id), seconds=WAIT)
            self.assertIsNotNone(unit)
            return unit.value

        middle_public = (await ask(remote.KIND_KEY)).result
        payload, key = remote.seal_request(remote.KIND_GET, remote.get_body(OWNER, ('t',)), middle_public, EPHEMERAL,
                                           FRESH)
        answer = asyncio.ensure_future(ask(remote.KIND_GET, payload))
        await self.serve(up)                                 # средний спрашивает ключ своего родителя
        asked, body = await self.serve(up)                   # и пересылает запрос выше от своего имени
        self.assertEqual(asked.initiator, middle)
        self.assertEqual(body, remote.get_body(OWNER, ('t',)))
        reply = await asyncio.wait_for(answer, WAIT)
        self.assertIsNone(reply.error, reply.error)
        self.assertEqual(remote.open_reply(key, reply.result), (True, 'from-parent'))
