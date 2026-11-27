# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.8 (030 §4.2; записка §4): процессная комната на настоящих процессах — корень-тул и корень-агент,
идентификаторы от родителя, перекачка в обе стороны без эха, три пути завершения и сирота."""
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.tools.model import OUTCOME_VOID
from tests.stand.process_rooms._support import (CHILD_DEADLINE, OUTCOME_ERROR, ProcessRoomStandCase, as_module, text,
                                                wait_until_async)


class ProcessRoomStandTest(ProcessRoomStandCase):
    async def test_tool_root_answers_and_the_room_ends_like_any_tool(self):
        kernel = await self.parent_kernel()
        outcomes = self.finished(kernel)
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_answer', (('text', 'вопрос'),)), 'process')
        log = logs[room_id]
        room = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(room.isolation, 'process')
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(room.root_id),
                         'корневая живёт в ребёнке, у родителя её нет')
        await self.gone(kernel, room_id)
        self.assertIn('ответ: вопрос', log, 'ответ корневой ребёнка — в ленте-зеркале')
        self.assertEqual(outcomes[room_id][0], OUTCOME_VOID, 'комната вернула void — штатная смерть')
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)
        self.assert_no_warnings(kernel)

    async def test_fat_answer_from_the_child_swap_reaches_the_mirror_right_before_eof(self):
        """ТЗ 1.15ж, пакет 1.2 (CH-01 на настоящих процессах): ответ корневой ребёнка больше порога ссылки (2 МиБ) лежит
        в свопе ребёнка и едет ссылкой на файл; это последнее сообщение перед концом потока — родитель достраивает его
        копией в свой своп и кладёт в зеркало, не теряя за «закрыт»."""
        from kernel.blocks import PLACEMENT_OWN_FILE
        from kernel.entities.chunks import BinaryChunk
        from kernel.events import FORM_SYNC
        # Окно копии тела — 1 МиБ, не 1 КиБ опоры контрактных тестов: три окна сохраняют нарезку, а три тысячи окон
        # (по акту чтения и акту записи на каждое, в отладочном режиме цикла) не укладывались под нагрузкой в
        # дедлайн удержания отправителя — родитель выбрасывал ответ (ТЗ 1.15ж, найдено прогоном пакета 4.3).
        kernel = await self.parent_kernel(block_chunk_size=1 << 20)
        from modules.stand_rooms.flow import fat_pattern      # набор загружен родителем: пакет модуля уже в процессе
        size = 3 * 1024 * 1024
        mirrored = []
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic('after_kernel_add_message_if_absent_atomic',
                                                  lambda payload: mirrored.append(payload.message) and None, FORM_SYNC)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_answer_fat', (('size', str(size)),)), 'process')
        await self.gone(kernel, room_id)
        fat = [message for message in mirrored if message is not None
               and any(isinstance(chunk, BinaryChunk) for chunk in message.chunks_non_atomic())]
        self.assertEqual(len(fat), 1, 'толстый ответ дошёл до зеркала ровно один раз')
        chunk = fat[0].chunks_non_atomic()[0]
        self.assertFalse(chunk.is_corrupted, chunk.corruption_reason)
        self.assertEqual(chunk.size, size)
        self.assertEqual(bytes(await chunk.read_async(0, size)), fat_pattern(size))
        location = chunk.body_location()
        self.assertEqual(location.placement, PLACEMENT_OWN_FILE, 'копия в своп родителя, не ссылка на своп ребёнка')
        self.assertTrue(location.path.startswith(kernel.settings.block_swap_dir))
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)
        self.assert_no_warnings(kernel)

    async def test_agent_room_tool_configures_in_the_child_and_mirrors_both_ways_without_echo(self):
        kernel = await self.parent_kernel()
        host_room, host_root = self.room(kernel)
        logs = self.mirror_log(kernel)
        with as_module('caller'):
            room_id = kernel.activities.kernel_create_tool_activity_atomic(
                host_root, ToolLaunchParams('stand_agent_room', (('isolation', 'process'), ('task', 'сложить'))))
        log = logs[room_id]
        self.assertTrue(await wait_until_async(lambda: 'задача: сложить' in log, CHILD_DEADLINE),
                        'функция настройки исполнилась у ребёнка, её сообщение пришло зеркалом')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('привет, ребёнок'))
        self.assertTrue(await wait_until_async(lambda: 'эхо: привет, ребёнок' in log, CHILD_DEADLINE),
                        'сообщение соседа дошло до ребёнка, ответ — обратно')
        feed = [message.chunks_non_atomic()[0].text
                for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)]
        self.assertEqual(feed.count('привет, ребёнок'), 1, 'своё сообщение не вернулось эхом')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)

    async def test_delete_from_outside_removes_the_record_now_and_the_child_follows(self):
        kernel = await self.parent_kernel()
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('stand_hang'), 'process')
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.child_process_of(room_id) is not None, CHILD_DEADLINE))
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(room_id), 'запись снесена сразу')
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room_id) is not None, CHILD_DEADLINE),
                        'ребёнок получил finish и вышел (или добит по дедлайну)')
        self.assertEqual(kernel.rooms.reapers_pending(), 0)

    async def test_crash_of_the_child_is_an_error_with_its_last_words(self):
        kernel = await self.parent_kernel()
        outcomes = self.finished(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('stand_hang'), 'process')
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.child_process_of(room_id) is not None, CHILD_DEADLINE))
        child = kernel.rooms.child_process_of(room_id)
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, text('последние слова'))
        self.assertTrue(await wait_until_async(lambda: b'stand_rooms.last_words' in child.stderr_tail, CHILD_DEADLINE))
        await child.kill_async(tree=True)
        await self.gone(kernel, room_id)
        outcome, error_text = outcomes[room_id]
        self.assertEqual(outcome, OUTCOME_ERROR)
        self.assertIn('код выхода', error_text)
        self.assertIn('последние слова комнаты', error_text)
        self.assertTrue([n for n in self.notifications(kernel, 'errors.reported') if n.payload['kind'] == 'tool_body_error'])

    async def check_full_stderr(self, separate):
        import asyncio
        import contextlib
        import os
        import sys
        from unittest.mock import patch
        from kernel.channels import BROADCAST_ARRIVED
        from kernel.events import FORM_SYNC
        from kernel.rooms import launch
        from kernel.transport.child_process import ChildProcess
        if os.name == 'nt' and sys.version_info < (3, 12):
            self.skipTest('неблокирующая труба Windows с Python 3.12')
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        release = asyncio.Event()
        pump = ChildProcess._pump_stderr

        async def delayed(child):
            await release.wait()
            await pump(child)

        seen = []

        def observe(event):
            if event.kind == 'stand.pause_seen':
                seen.append(event.payload)

        async def observe_pause(expected):
            seen.clear()
            while True:
                kernel.channels.kernel_broadcast_atomic('stand.query_pause', None)
                self.assertTrue(await wait_until_async(lambda: bool(seen), CHILD_DEADLINE))
                if seen.pop() is expected:
                    return

        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic(BROADCAST_ARRIVED, observe, FORM_SYNC)
        with contextlib.ExitStack() as overrides:
            overrides.enter_context(patch.object(ChildProcess, '_pump_stderr', delayed))
            if separate:
                # Настоящие процессы на одной машине с отдельными сегментами, тот же обмен волнами.
                argv = launch.child_argv(kernel)
                overrides.enter_context(patch.object(launch, 'child_argv',
                                                     return_value=[a for a in argv if not a.startswith('--globals_segment=')]))
            with as_module('tester'):
                room = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'process')

            def send(line):
                with as_module('tester'):
                    kernel.activities.kernel_add_message_atomic(room, text(line))

            try:
                if separate:
                    self.assertTrue(await wait_until_async(lambda: kernel.rooms.channel_of(room) is not None, CHILD_DEADLINE))
                    kernel.channels.kernel_send_globals_snapshot_atomic(kernel.rooms.channel_of(room))
                send('заполнить stderr')
                self.assertTrue(await wait_until_async(lambda: 'труба заполнена' in logs[room], CHILD_DEADLINE))
                self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_exists_atomic('stand_pipe_full'),
                                                       CHILD_DEADLINE))
                peer = kernel.rooms.channel_of(room).peer_identity
                response = await kernel.channels.kernel_request_async('stand_rooms.echo', 'проверка', scope='world', target=peer)
                self.assertEqual(response.replies, {peer: 'проверка'})
                send('привет с заполненной трубой')
                self.assertTrue(await wait_until_async(lambda: 'эхо: привет с заполненной трубой' in logs[room], CHILD_DEADLINE))
                for paused in (True, False):
                    if paused:
                        kernel.globals.kernel_pause_world_atomic()
                    else:
                        kernel.globals.kernel_resume_world_atomic()
                    await asyncio.wait_for(observe_pause(paused), CHILD_DEADLINE)
                send('стоп')
                await self.gone(kernel, room)
                self.assertEqual(kernel.rooms.exit_code_of(room), 0)
            finally:
                release.set()
                if kernel.globals.kernel_is_world_paused_atomic():
                    kernel.globals.kernel_resume_world_atomic()

    async def test_full_stderr_shared_globals(self):
        await self.check_full_stderr(False)

    async def test_full_stderr_mirrored_globals(self):
        await self.check_full_stderr(True)

    async def test_orphan_child_destroys_itself_on_end_of_input(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'process')
        # Сирота — тот, кто уже жил: ребёнок получил заказ и поднял комнату (эхо возможно только после этого).
        # Процесс ребёнка появляется раньше, чем заказ записан в пайп; обрыв в этом окне — другой сценарий
        # («канал умер до заказа» — честный выход с ошибкой), и на медленной сборке тест в него попадал.
        # Сообщение — после появления процесса: перекачка вниз идёт только у комнаты, чьё тело уже работает.
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.child_process_of(room_id) is not None, CHILD_DEADLINE))
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, text('привет, сирота'))
        self.assertTrue(await wait_until_async(lambda: 'эхо: привет, сирота' in logs[room_id], CHILD_DEADLINE))
        kernel.rooms.channel_of(room_id).close_write()                    # как если бы родитель исчез: stdin ребёнка — конец
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'сирота вышел сам, штатно, не убитым')


    async def test_messages_added_before_the_body_starts_reach_the_child_in_order(self):
        """Вердикт к 1.14: сообщение, добавленное в процессную комнату сразу после создания (и даже обработчиком
        события «комната создана»), — до того, как заработало её тело, — доходит до ребёнка после заказа, в порядке
        ленты; молча не теряется."""
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        early = []

        def on_created(payload):
            if payload.kind == 'room' and payload.activity_id not in early:
                early.append(payload.activity_id)
                kernel.activities.kernel_add_message_atomic(payload.activity_id, text('привет из события'))
            return None
        from kernel.events import FORM_SYNC
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic('after_kernel_create_agent_room_atomic', on_created, FORM_SYNC)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'process')
            kernel.activities.kernel_add_message_atomic(room_id, text('привет сразу'))
        self.assertTrue(await wait_until_async(lambda: 'эхо: привет сразу' in logs[room_id], CHILD_DEADLINE),
                        'сообщение до старта тела дошло до ребёнка')
        self.assertIn('эхо: привет из события', logs[room_id], 'и добавленное обработчиком события создания')
        echoes = [line for line in logs[room_id] if line.startswith('эхо: ')]
        self.assertEqual(echoes[:2], ['эхо: привет из события', 'эхо: привет сразу'], 'в порядке ленты')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)

class TreeStandTest(ProcessRoomStandCase):
    async def test_waves_cross_two_process_hops_both_ways(self):
        from kernel.channels import BROADCAST_ARRIVED
        from kernel.events import FORM_SYNC
        kernel = await self.parent_kernel()
        ready = []
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic(
                BROADCAST_ARRIVED, lambda payload: ready.append(payload.kind) if payload.kind == 'stand.ready' else None,
                FORM_SYNC)
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('stand_nest'), 'process')
        log = logs[room_id]
        self.assertTrue(await wait_until_async(lambda: ready, CHILD_DEADLINE * 2), 'волна внука поднялась через ребёнка к корню')
        with as_module('tester'):
            kernel.channels.kernel_broadcast_atomic('stand.ping', None)
        await self.gone(kernel, room_id)
        self.assertIn('nest done', log, 'волна корня спустилась к внуку, его комната закрылась, ребёнок ответил')


class GlobalsStandTest(ProcessRoomStandCase):
    async def test_fat_variable_from_a_room_child_is_served_by_the_root_over_the_wave(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_write_fat', (('name', 'child_fat'),)), 'process')
        log = logs[room_id]
        await self.gone(kernel, room_id)
        self.assertIn('записано', log)
        found, value = kernel.globals.kernel_global_try_get_atomic('child_fat')
        self.assertTrue(found, 'переменная ребёнка видна корню физикой сегмента')
        self.assertEqual(len(value), 7)

    async def test_many_variables_from_a_room_child_refill_the_pool(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_fill', (('prefix', 'fill_'), ('count', '12'))), 'process')
        log = logs[room_id]
        await self.gone(kernel, room_id)
        self.assertIn('заполнено', log)
        self.assertEqual(kernel.globals.kernel_global_try_get_atomic('fill_11')[0], True)


class BatchStandTest(ProcessRoomStandCase):
    async def test_a_batch_added_to_the_room_feed_reaches_the_child_in_order(self):
        """ТЗ 1.15ж, пакет 1.5 (CH-15, N-02): пачка сообщений (`kernel_add_multi_messages_atomic`) в ленту процессной
        комнаты у родителя уходит ребёнку целиком и в порядке пачки — наравне с одиночными добавлениями."""
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'process')
            kernel.activities.kernel_add_multi_messages_atomic(((room_id, text('привет пачка 1')), (room_id, text('привет пачка 2'))))
            kernel.activities.kernel_add_message_atomic(room_id, text('привет одиночное'))
        self.assertTrue(await wait_until_async(lambda: 'эхо: привет одиночное' in logs[room_id], CHILD_DEADLINE))
        echoes = [line for line in logs[room_id] if line.startswith('эхо: ')]
        self.assertEqual(echoes[:3], ['эхо: привет пачка 1', 'эхо: привет пачка 2', 'эхо: привет одиночное'], 'пачка дошла, в порядке пачки')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)
