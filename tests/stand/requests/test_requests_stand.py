# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.12 на настоящих процессах (`python -m launch.main`, настоящий `modules/bootstrap` + фикстура
`boot_tools`): тело ребёнка зеркалом родителю — между процессами одной машины файлом по ссылке под удержанием
(§2.9), у родителя — копия в свой своп; кадр ребёнка сквозным контекстом с отложенным холодным телом — родитель
материализует его и читает тело у ребёнка окнами по запросам `chunks.read_window` (§2.8, снятие п.34); перечень
процессов сети в слепке режима `all` — с процессами ребёнка под именем мира (§2.10); толстая переменная ребёнка —
заявка корню запросом (§2.11) — стенд `tests/stand/process_rooms/`."""
import asyncio
import os
import time

from kernel.blocks import PLACEMENT_OWN_FILE, PLACEMENT_REMOTE
from kernel.entities.activity import SHELL_ATTACHED, ToolLaunchParams
from kernel.entities.chunks import BinaryChunk
from kernel.snapshots import BODIES_HOT_ONLY, PROCESSES_ALL, LoadParams
from kernel.snapshots import records as frame_records
from kernel.snapshots.facts import WORLD_NAME_PREFIX
from tests.contract.kernel.snapshots._support import _SnapshotsMixin
from tests.stand.bootstrap._support import CHILD_DEADLINE, BootstrapStandCase
from tests.stand.process_rooms._support import as_module, text, wait_until_async

#: Тело больше порога ссылки по умолчанию (`channel_body_file_ref_threshold`, 2 МиБ) — зеркалом едет ссылкой.
SIZE = 3 * 1024 * 1024 + 1992
PERIOD = 0.1


def _expected():
    from modules.boot_tools.tools import cold_body_bytes
    return cold_body_bytes(SIZE)


class RequestsStandTest(_SnapshotsMixin, BootstrapStandCase):
    async def _attached(self, kernel, room_id):
        self.assertTrue(await wait_until_async(
            lambda: kernel.activities.kernel_activity_exists_atomic(room_id)
            and kernel.activities.kernel_get_activity_atomic(room_id).shell_state == SHELL_ATTACHED, CHILD_DEADLINE),
            'тело ребёнка подключилось')

    async def _p_frames_until_child_frame(self, context):
        """P-кадры до того, в котором приехал кадр ребёнка (журнал пополняют и факты процессов — ждать «записей ≥ 1»
        мало)."""
        frames = []
        stop = time.monotonic() + CHILD_DEADLINE
        while time.monotonic() < stop:
            frame = context.try_capture_p_frame()
            frames.append(frame)
            if any(record.label == frame_records.LABEL_CHILD_FRAME for record in frame.records):
                return frames
            await asyncio.sleep(0.05)
        self.fail('кадр зеркала ребёнка не пришёл')

    @staticmethod
    def _binary_chunks(messages):
        return [chunk for message in messages for chunk in message.chunks_non_atomic() if isinstance(chunk, BinaryChunk)]

    async def test_cold_body_of_a_child_comes_by_file_ref_and_its_frame_body_is_read_remotely(self):
        # Окно копии тела — 1 МиБ, не 1 КиБ опоры контрактных тестов: три окна сохраняют нарезку, а три тысячи окон
        # (по акту чтения и акту записи на каждое) не укладывались под нагрузкой в дедлайн удержания отправителя —
        # родитель выбрасывал единицу (тот же механизм, что у стенда толстого ответа процессной комнаты).
        kernel = self.parent_kernel(snapshot_facts_period=PERIOD, block_chunk_size=1 << 20)
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('boot_cold_body', (('size', str(SIZE)),)), 'process')
        await self._attached(kernel, room_id)
        log = logs[room_id]
        self.assertTrue(await wait_until_async(lambda: 'тело положено' in log, CHILD_DEADLINE), log)
        # §2.9: зеркало привезло тело ссылкой на файл ребёнка, родитель достроил единицу копией в свой своп.
        chunks = self._binary_chunks(kernel.activities.kernel_get_feed_messages_non_atomic(room_id))
        self.assertEqual(len(chunks), 1, f'бинарное сообщение ребёнка — в ленте-зеркале; оповещения: '
                                         f'{[(n.code, n.payload) for n in kernel.notifications.ring_snapshot()]}')
        mirrored = chunks[0]
        self.assertEqual(mirrored.size, SIZE)
        self.assertFalse(mirrored.is_corrupted, mirrored.corruption_reason)
        location = mirrored.body_location_atomic()
        self.assertEqual(location.placement, PLACEMENT_OWN_FILE, 'копия в своём свопе, не ссылка на своп ребёнка')
        self.assertEqual(os.path.dirname(location.path), kernel.settings.block_swap_dir)
        self.assertEqual(bytes(await mirrored.read_all_async(limit=SIZE)), _expected())
        # §2.8: кадр ребёнка сквозным контекстом — холодное тело отложено; родитель читает его у ребёнка окнами.
        context = self.context(kernel, notifications=False, through=True, bodies=BODIES_HOT_ONLY, bodies_head=True,
                               processes=PROCESSES_ALL)
        i_frame = context.capture_frame()
        p_frames = await self._p_frames_until_child_frame(context)
        with as_module('tester'):
            parent_world = await kernel.snapshots.kernel_materialize_snapshot_async(
                i_frame.bytes, tuple(frame.bytes for frame in p_frames), None, LoadParams())
        self.assertIn(room_id.value, parent_world.child_lines)
        child_i, child_ps = parent_world.child_lines[room_id.value]
        with as_module('tester'):
            child_world = await kernel.snapshots.kernel_materialize_snapshot_async(child_i, child_ps, None, LoadParams())
        remote = self._binary_chunks(message for activity in child_world.activities for message in (activity.messages or ()))
        self.assertEqual(len(remote), 1, 'холодное тело ребёнка — чанк с телом у владельца')
        chunk = remote[0]
        self.assertEqual(chunk.body_location_atomic().placement, PLACEMENT_REMOTE)
        self.assertEqual(bytes(chunk.try_read_atomic(0, kernel.settings.block_header_size)),
                         _expected()[:kernel.settings.block_header_size], 'шапка из записи — мгновенно')
        self.assertEqual(bytes(await chunk.read_all_async(limit=SIZE)), _expected(), 'тело окнами у ребёнка')
        self.assertFalse(chunk.is_corrupted)
        # §2.10: перечень процессов сети — процессы ребёнка под именем мира.
        pid = kernel.rooms.child_process_of(room_id).pid
        self.assertTrue(await wait_until_async(
            lambda: any(isinstance(key, tuple) and key[1] == pid and key[0]
                        for key in kernel.snapshots.facts_state().pids(PROCESSES_ALL)),
            CHILD_DEADLINE), 'ребёнок ответил на processes.list своим перечнем')
        full = context.capture_i_frame()[1]
        names = [r.fields[3] for r in full.records if r.label == frame_records.LABEL_PROCESS and r.fields[2] == pid]
        self.assertTrue(any(name.startswith(WORLD_NAME_PREFIX) for name in names), names)
        self.release(kernel, context)
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)
        # Снимок материализуется в том же мире, где комната ещё жива: её id занят — переименование с WARNING на
        # каждое (ТЗ 1.15ж, пакет 6.9; вердикт 7.4), это и есть штатный исход.
        self.assert_no_warnings(kernel, allowed=('snapshots.id_renamed',))
