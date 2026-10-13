# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.9: `ChildProcess` и приёмопередатчик с настоящими дочерними процессами — нативное эхо (наш пакет без
ядра) и текстовое эхо (голый stdlib)."""
import asyncio

from kernel.entities.chunks import DetachedBinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.transport import ChildProcess, TransportClosedError
from tests.contract.kernel.transport_075._support import (QUANTUM, TransportAsyncContractCase, as_module, payload,
                                                          text_only)
from tests.stand.transport._support import (CHILD_DEADLINE, NATIVE_CHILD, ROOT, TEXT_CHILD, close_as_owner, env,
                                            within)


class NativeChildTest(TransportAsyncContractCase):
    async def _spawn(self, kernel):
        with as_module('owner'):
            child = await ChildProcess.spawn_async(kernel, NATIVE_CHILD, cwd=ROOT, env=env(), name='native-echo')
            # Задача чтения наследует контекст создателя: талоны выданы владельцу, значит и читать ими — владельцу.
            link = self.transceiver(child.channel(), self.native_protocol(kernel), kernel=kernel,
                                    alive=child.alive_non_atomic, name='to-native')
        self.addAsyncCleanup(close_as_owner, child, link)
        return child, link

    async def test_message_object_and_message_inside_object_round_trip(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            chunk = self.hot_chunk(kernel, payload(5000, 1), type_hint='image/png', extension='png')
            await link.send_message_async(Message((TextChunk('привет'), chunk)))
            back = await within(link.pop_message_async())
            chunks = back.chunks_non_atomic()
            self.assertEqual(chunks[0].text, 'привет')
            self.assertEqual(chunks[1].id, chunk.id)
            self.assertEqual(bytes(chunks[1].try_read_all_atomic()), payload(5000, 1))
            await link.send_object_async({'k': (1, 2), 'inner': text_only('внутри')})
            value = await within(link.pop_object_async())
            self.assertEqual(value['k'], (1, 2))
            self.assertEqual(value['inner'].chunks_non_atomic()[0].text, 'внутри')

    async def test_stray_print_goes_to_stderr_not_into_the_channel(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.send_object_async({'cmd': 'print'})
            self.assertEqual(await within(link.pop_object_async()), {'printed': True})
            await link.send_object_async({'after': 1})
            self.assertEqual(await within(link.pop_object_async()), {'after': 1}, 'единицы целы после print')
            deadline = asyncio.get_running_loop().time() + CHILD_DEADLINE
            while 'посторонний' not in child.stderr_tail.decode('utf-8', 'replace'):
                self.assertLess(asyncio.get_running_loop().time(), deadline, 'print не дошёл до stderr_tail')
                await asyncio.sleep(QUANTUM)

    async def test_exit_code_and_stderr_tail_after_child_exit(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.send_object_async({'cmd': 'exit', 'code': 3})
            with self.assertRaises(TransportClosedError):
                await within(link.pop_object_async())
            self.assertEqual(await within(child.wait_async(CHILD_DEADLINE)), 3)
            self.assertEqual(child.exit_code, 3)
            self.assertFalse(child.alive_non_atomic())
            self.assertIn('выхожу по команде', child.stderr_tail.decode('utf-8'))

    async def test_stderr_lines_reach_the_listener_and_are_drained_before_exit_is_reported(self):
        """Слушатель строк stderr (заход 1.11г, метки хода): каждая законченная строка — отдельным вызовом, без
        перевода строки; последняя строка без перевода — тоже, когда поток кончился; `wait_stderr_async` —
        дождаться, пока stderr дочитан до конца (после выхода процесса), чтобы последние строки не потерялись."""
        kernel = self.make_transport_kernel()
        lines = []
        with as_module('owner'):
            child = await ChildProcess.spawn_async(kernel, NATIVE_CHILD, cwd=ROOT, env=env(), name='native-echo',
                                                   on_stderr_line=lines.append)
            link = self.transceiver(child.channel(), self.native_protocol(kernel), kernel=kernel,
                                    alive=child.alive_non_atomic, name='to-native')
        self.addAsyncCleanup(close_as_owner, child, link)
        with as_module('owner'):
            await link.send_object_async({'cmd': 'print'})
            self.assertEqual(await within(link.pop_object_async()), {'printed': True})
            await link.send_object_async({'cmd': 'exit', 'code': 3, 'last_words': 'без перевода строки'})
            with self.assertRaises(TransportClosedError):
                await within(link.pop_object_async())
            self.assertEqual(await within(child.wait_async(CHILD_DEADLINE)), 3)
            self.assertTrue(await within(child.wait_stderr_async(CHILD_DEADLINE)), 'stderr дочитан до конца')
            self.assertEqual(lines, ['посторонний текст из воркера'.encode('utf-8'), 'выхожу по команде'.encode('utf-8'),
                                     'без перевода строки'.encode('utf-8')])
            self.assertTrue(await child.wait_stderr_async(CHILD_DEADLINE), 'повторный вызов — сразу True')

    async def test_hung_child_is_killed_and_waiters_do_not_hang(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.send_object_async({'cmd': 'hang'})
            waiter = asyncio.ensure_future(link.pop_object_async())
            await asyncio.sleep(QUANTUM * 2)
            self.assertFalse(waiter.done())
            self.assertTrue(await child.kill_async())
            with self.assertRaises(TransportClosedError):
                await within(waiter)
            self.assertIsNotNone(await within(child.wait_async(CHILD_DEADLINE)))

    async def test_close_is_idempotent_and_talons_are_gone(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.close_async()
            await child.close_async(kill_timeout=CHILD_DEADLINE)
            await child.close_async()
            self.assertIsNotNone(child.exit_code)
        from kernel.action_context import identity_of
        store = kernel.acts._quarantine_for(identity_of('owner'))
        self.assertEqual(store.talon_count(), 0, 'талоны процесса и потоков погашены')


class OwnCloseTest(TransportAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.4 (TRN-11): штатное закрытие владельцем отзывает талоны потоков посреди чтения — это
    своё закрытие, конец потока без единого WARNING (ни у читателя канала, ни у чтения stderr)."""

    async def test_own_close_revokes_the_talons_quietly(self):
        kernel = self.make_transport_kernel()
        with as_module('owner'):
            child = await ChildProcess.spawn_async(kernel, NATIVE_CHILD, cwd=ROOT, env=env(), name='quiet')
            link = self.transceiver(child.channel(), self.native_protocol(kernel), kernel=kernel,
                                    alive=child.alive_non_atomic, name='to-quiet')
            await link.send_object_async({'value': 9})
            self.assertEqual((await within(link.pop_object_async()))['value'], 9)
            await link.close_async()
            await child.close_async(kill_timeout=CHILD_DEADLINE)
        self.assertTrue(await child.wait_stderr_async(CHILD_DEADLINE))
        self.assert_no_warnings(kernel)


class TextChildTest(TransportAsyncContractCase):
    async def _spawn(self, kernel):
        with as_module('owner'):
            child = await ChildProcess.spawn_async(kernel, TEXT_CHILD, name='text-echo')
            link = self.transceiver(child.channel(), self.text_protocol(kernel), kernel=kernel,
                                    alive=child.alive_non_atomic, name='to-text')
        self.addAsyncCleanup(close_as_owner, child, link)
        return child, link

    async def test_dumb_program_echoes_our_lines(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.send_message_async(text_only('строка один'))
            back = await within(link.pop_message_async())
            self.assertEqual(back.chunks_non_atomic()[0].text, 'строка один')
            self.assertIsNone(back.author)
            await link.send_message_async(text_only('a\nb\v', 'c'))
            self.assertEqual((await within(link.pop_message_async())).chunks_non_atomic()[0].text, 'a\nb\vc')
            chunk = self.hot_chunk(kernel, payload(10, 1), extension='png')
            await link.send_message_async(Message((TextChunk('файл:'), chunk)))
            text = (await within(link.pop_message_async())).chunks_non_atomic()[0].text
            self.assertEqual(text, f'файл: {chunk.visible_name}')
            await link.send_message_async(text_only('print:в stderr'))
            await within(link.pop_message_async())
            deadline = asyncio.get_running_loop().time() + CHILD_DEADLINE
            while b'stderr:' not in child.stderr_tail:
                self.assertLess(asyncio.get_running_loop().time(), deadline)
                await asyncio.sleep(QUANTUM)

    async def test_closing_stdin_ends_the_dumb_program_with_zero(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.send_message_async(text_only('x'))
            await within(link.pop_message_async())
            await link.close_async()
            self.assertEqual(await within(child.wait_async(CHILD_DEADLINE)), 0)
