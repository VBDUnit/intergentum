# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нагрузка лентовых точек модуля работы с файлами — только под `--slow`: тысячи вложений в ленте эмиттера (перечень
и чтение по имени — сканированием ленты заново на каждый вызов, словарей нет), холодное большое тело (синхронное
чтение честно отвечает «Resource temporarily unavailable», асинхронное и окнами — читает), шестнадцать потоков на
одном файле (дописывания не теряются), параллельные тулы, каждый в своей папке черновиков (чужое не видно, своё не
теряется).

Пороги — с пятикратным запасом над замером 22.10 на машине разработки (перечень 2000 вложений — около 0,05 с)."""
import asyncio
import errno
import unittest

from kernel.acts import names as act_names
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from sync.threads import run_blocking
from tests._support import world
from tests._support.frames import as_module
from tests.contract.kernel.tools_manager._support import A
from tests.contract.sync._support import deadline_sanity
from tests.stand.files._support import FilesStandCase

ATTACHMENTS = 2000
#: Потолок перечня вложений эмиттера с `ATTACHMENTS` вложениями и чтения каждого по имени, с.
LIST_CEILING = 1.0
READ_ALL_CEILING = 60.0
BIG = 64 * 1024 * 1024
WINDOW = 1024 * 1024
TOOLS = 16
FILES_PER_TOOL = 40


class FeedLoadTest(FilesStandCase):
    #: Кусок чтения блока — как по умолчанию в ядре (4 МиБ): у тестового ядра он 1 КиБ, и 64 МБ читались бы 65 тысячами
    #: актов — замер про оснастку, а не про модуль.
    KERNEL_OVERRIDES = {'block_chunk_size': 4 * 1024 * 1024}

    async def test_thousands_of_attachments(self):
        for i in range(ATTACHMENTS):
            self.attach(self.root, f'file{i:05d}', 'txt', f'body {i}'.encode())

        async def scenario():
            started = world.perf_counter()
            names = [entry.name for entry in self.act(act_names.FS_DIR_LIST_ACT_NAME).run(self.emitter_feed).value
                     if not entry.is_dir]
            listed = world.perf_counter() - started
            started = world.perf_counter()
            for i in range(0, ATTACHMENTS, 7):
                data = self.act(act_names.FS_FILE_READ_ACT_NAME).run(f'{self.emitter_feed}/file{i:05d}.txt').value
                assert data == f'body {i}'.encode(), (i, data)
            return len(names), listed, world.perf_counter() - started

        value, error, _feed = await self.in_tool(scenario, seconds=110)
        self.assertIsNone(error, repr(error))
        count, listed, read_all = value
        self.assertEqual(count, ATTACHMENTS)
        self.assertLess(listed, LIST_CEILING)
        self.assertLess(read_all, READ_ALL_CEILING)
        self.assert_no_warnings(self.kernel)

    async def test_cold_big_body(self):
        pattern = bytes(range(256)) * (BIG // 256)
        source = world.abspath(self.tmp_dir()) + '/big.bin'
        world.write_bytes(source, pattern)
        with as_module('tester'):          # тело под файлом — всегда холодное: синхронно не читается по построению
            chunk = await self.kernel.activities.kernel_create_binary_chunk_from_file_async(
                source, extension='bin', identifier=new_identifier_with_custom_tail(ChunkId, 'big'))
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((chunk,), author=self.root))
        self.assertIsNone(chunk.try_read(BIG // 2, 16))

        async def scenario():
            sync_error = None
            try:
                self.act(act_names.FS_FILE_READ_ACT_NAME).run(self.emitter_feed + '/big.bin')
            except OSError as error:
                sync_error = error.errno
            read_async = act_names.async_twin(act_names.FS_BINARY_READ_ACT_NAME)
            total = 0
            for offset in range(0, BIG, WINDOW * 8):
                window = (await self.act(read_async).run_async(self.emitter_feed + '/big.bin', offset, WINDOW)).value
                assert window == pattern[offset:offset + WINDOW], offset
                total += len(window)
            whole = (await self.act(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)).run_async(
                self.emitter_feed + '/big.bin')).value
            return sync_error, total, len(whole)

        value, error, _feed = await self.in_tool(scenario, seconds=110)
        self.assertIsNone(error, repr(error))
        sync_error, total, whole = value
        self.assertEqual(sync_error, errno.EAGAIN)
        self.assertEqual(total, (BIG // (WINDOW * 8)) * WINDOW)
        self.assertEqual(whole, BIG)

    async def test_heavy_contention_on_one_file(self):
        """16 потоков пула слоя дописывают в один файл по 30 раз: «сравнить и заменить» не теряет ни одной записи и
        не упирается в потолок повторов."""
        appenders, rounds = 16, 30
        append = self.act(act_names.FS_FILE_APPEND_ACT_NAME)

        def one(index):
            for i in range(rounds):
                append.run(self.draft_dir + '/log.txt', f'[{index}.{i}]'.encode())

        async def scenario():
            self.act(act_names.FS_FILE_WRITE_ACT_NAME).run(self.draft_dir + '/log.txt', b'')
            await asyncio.gather(*(run_blocking(one, index, sanity=deadline_sanity(100)) for index in range(appenders)))
            return self.act(act_names.FS_FILE_READ_ACT_NAME).run(self.draft_dir + '/log.txt').value

        value, error, _feed = await self.in_tool(scenario, seconds=110)
        self.assertIsNone(error, repr(error))
        pieces = sorted(value.decode().strip('[]').split(']['))
        self.assertEqual(pieces, sorted(f'{index}.{i}' for index in range(appenders) for i in range(rounds)))
        self.assert_no_warnings(self.kernel)

    async def test_parallel_tools_keep_their_own_temp(self):
        outcomes = {}

        async def body(n):
            index = int(n)
            write = self.act(act_names.async_twin(act_names.FS_FILE_WRITE_ACT_NAME))
            read = self.act(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME))
            listing = self.act(act_names.async_twin(act_names.FS_DIR_LIST_ACT_NAME))
            for i in range(FILES_PER_TOOL):
                await write.run_async(f'{self.draft_dir}/t{index}_{i}.txt', f'{index}:{i}'.encode())
                await asyncio.sleep(0)
            back = [(await read.run_async(f'{self.draft_dir}/t{index}_{i}.txt')).value for i in range(FILES_PER_TOOL)]
            names = sorted(entry.name for entry in (await listing.run_async(self.draft_dir)).value)
            outcomes[index] = (back, names)
            return None

        self.register(self.kernel, 'writer', body, (A('n'),), external=True)
        launched = [self.launch(self.kernel, self.root, 'writer', (('n', str(i)),)) for i in range(TOOLS)]
        for activity_id in launched:
            await self.wait_gone(self.kernel, activity_id, seconds=110)
        self.assertEqual(sorted(outcomes), list(range(TOOLS)))
        for index, (back, names) in outcomes.items():
            self.assertEqual(back, [f'{index}:{i}'.encode() for i in range(FILES_PER_TOOL)])
            self.assertEqual(names, sorted(f't{index}_{i}.txt' for i in range(FILES_PER_TOOL)))
        self.assert_no_warnings(self.kernel)


if __name__ == '__main__':
    unittest.main()
