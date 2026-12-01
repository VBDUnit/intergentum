# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.7: акты `proc.*` и `stdio.*` — гейт блокировок запуска, непрозрачные талоны, тройка чтения с
таймаутом, запись и закрытие stdin, ожидание с кодом и гашением талона, живость, завершение, собственные потоки,
двойники `_async`; ни один акт не берёт `KernelLock`."""
import asyncio
import os
from unittest import skipUnless

from kernel.acts import ActBlockedError, ActNotRegisteredError, TalonError
from kernel.acts import names as act_names
from kernel.acts.errors import ProcessTreeUnavailableError
from kernel.acts.model import KIND_ATOMIC, KIND_BARE, KIND_WRAPPED
from tests._support import world
from tests._support.processes import process_alive
from tests.contract.kernel.transport_075._support import TransportAsyncContractCase, TransportContractCase, as_module
from tests.contract.sync._support import DEADLINE

ECHO = [world.PYTHON, '-u', '-c',
        'import sys\n'
        'for line in sys.stdin.buffer:\n'
        '    sys.stdout.buffer.write(line); sys.stdout.buffer.flush()\n'
        'sys.stderr.write("bye\\n"); sys.exit(0)\n']
SLEEPER = [world.PYTHON, '-c', 'import time; time.sleep(60)']


def _exit_with(code):
    return [world.PYTHON, '-c', f'import sys; sys.exit({code})']



def _own_talons(kernel, read_fd, write_fd):
    """Талоны на концы пайпа теста — карантином ядра, как их выдал бы `proc.spawn` для пайпов ребёнка (акта на «свои
    дескрипторы» больше нет: собственные байты процесса — домен `environment`)."""
    import collections
    import io
    quarantine = kernel.acts.quarantine_for_kernel()
    talons = collections.namedtuple('Talons', 'stdin stdout')
    return talons(quarantine.issue_talon(io.FileIO(read_fd, 'rb', closefd=False)),
                  quarantine.issue_talon(io.FileIO(write_fd, 'wb', closefd=False)))


class ContainerStopTest(TransportAsyncContractCase):
    """ТЗ 1.15ж, пакет 6.12 (вердикт 2.13, CH-05; арх 030 §4.3): контейнер запускается с именем по id комнаты, а
    остановка после дедлайна — акт `proc.container.kill` (`<runtime> kill <имя>`): `killpg` клиента `docker run`
    контейнер у демона не убивает."""

    async def test_container_command_names_the_container_by_the_room(self):
        from kernel.rooms.launch import container_command
        kernel = self.make_transport_kernel(container_enabled=True)
        command = container_command(kernel, ['--x'], name='room_1992_0905')
        index = command.index('--name')
        self.assertEqual(command[index + 1], 'room_1992_0905')
        self.assertLess(index, command.index(kernel.settings.container_image), 'ключ docker run — до образа')

    async def test_container_kill_act_runs_the_runtime_kill_and_returns_its_code(self):
        kernel = self.make_transport_kernel()
        act = kernel.acts.kernel_get_act_atomic(act_names.PROC_CONTAINER_KILL_ACT_NAME)
        self.assertEqual(act.kind, KIND_BARE)
        with as_module('user'):
            # Вместо docker — интерпретатор: «python kill <имя>» — файла kill нет, код выхода 2; акт его отдаёт.
            code = (await act.run_async(world.PYTHON, 'room_1992_0905')).value
        self.assertEqual(code, 2)


class ProcActsTest(TransportAsyncContractCase):
    async def test_spawn_is_a_bare_act_blocked_by_the_common_act_blocking(self):
        """Рубильника запуска процессов нет (ТЗ блокировки актов §5): `proc.spawn` — голый акт, запрет — штатная
        блокировка акта; заблокирован — процесс не запущен, побочных эффектов нет."""
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        witness = os.path.join(self.tmp_dir(), 'w.txt')
        argv = [world.PYTHON, '-c', f'open({witness!r}, "w").write("x")']
        with as_module('guard'):
            first = kernel.acts.kernel_block_act_atomic(act_names.PROC_SPAWN_ACT_NAME)
            second = kernel.acts.kernel_block_act_atomic(act_names.PROC_SPAWN_ACT_NAME)
        with as_module('user'):
            with self.assertRaises(ActBlockedError):
                get(act_names.PROC_SPAWN_ACT_NAME).run(argv, None, None)
        with as_module('guard'):
            self.assertTrue(kernel.acts.kernel_unblock_act_atomic(first))
        with as_module('user'):
            with self.assertRaises(ActBlockedError):
                get(act_names.PROC_SPAWN_ACT_NAME).run(argv, None, None)
            self.assertFalse(world.exists(witness), 'побочных эффектов у отказа нет')
        with as_module('guard'):
            self.assertTrue(kernel.acts.kernel_unblock_act_atomic(second))
        with as_module('user'):
            handles = get(act_names.PROC_SPAWN_ACT_NAME).run(argv, None, None).value
            code = await get(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, DEADLINE)
            self.assertEqual(code.value, 0)
        self.assertTrue(world.exists(witness))
        self.assertEqual(get(act_names.PROC_SPAWN_ACT_NAME).kind, KIND_BARE)
        for name in ('kernel_block_process_spawn_atomic', 'kernel_unblock_process_spawn_atomic',
                     'process_spawn_block_count'):
            self.assertFalse(hasattr(kernel, name), f'прежняя дверь рубильника {name} отсутствует')
        self.assertIn('irreversible', get(act_names.PROC_SPAWN_ACT_NAME).categories)
        self.assertIn('process', get(act_names.PROC_SPAWN_ACT_NAME).categories)

    async def test_talons_are_opaque_and_bound_to_identity(self):
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        with as_module('owner'):
            handles = get(act_names.PROC_SPAWN_ACT_NAME).run(_exit_with(0), None, None).value
        talons = (handles.process, handles.stdin, handles.stdout, handles.stderr)
        for talon in talons:
            self.assertIsInstance(talon, str)
            self.assertEqual(len(talon), 32, 'талон — 128 бит в hex, не pid и не fd')
        self.assertEqual(len(set(talons)), 4)
        self.assertIsInstance(handles.pid, int, 'pid процесса — открытое число рядом с талонами (перечень дочерних миров, 1.15б)')
        with as_module('stranger'):
            with self.assertRaises(TalonError):
                get(act_names.PROC_ALIVE_ACT_NAME).run(handles.process)
        with as_module('owner'):
            await get(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, DEADLINE)
            for talon in (handles.stdin, handles.stdout, handles.stderr):
                get(act_names.STDIO_CLOSE_ACT_NAME).run(talon)

    async def test_wait_returns_code_and_revokes_talon_kill_and_alive_are_honest(self):
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        with as_module('owner'):
            handles = get(act_names.PROC_SPAWN_ACT_NAME).run(SLEEPER, None, None).value
            self.assertTrue(get(act_names.PROC_ALIVE_ACT_NAME).run(handles.process).value)
            self.assertTrue((await get(act_names.PROC_ALIVE_ASYNC_ACT_NAME).run_async(handles.process)).value)
            self.assertIsNone((await get(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, 0.05)).value,
                              'таймаут — None, не исключение')
            self.assertTrue(get(act_names.PROC_KILL_ACT_NAME).run(handles.process).value)
            code = (await get(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, DEADLINE)).value
            self.assertIsNotNone(code)
            self.assertNotEqual(code, 0)
            with self.assertRaises(TalonError):
                get(act_names.PROC_ALIVE_ACT_NAME).run(handles.process)
            exited = get(act_names.PROC_SPAWN_ACT_NAME).run(_exit_with(3), None, None).value
            self.assertEqual((await get(act_names.PROC_WAIT_ACT_NAME).run_async(exited.process, DEADLINE)).value, 3)
            dead = get(act_names.PROC_SPAWN_ACT_NAME).run(_exit_with(0), None, None).value
            # Дать процессу завершиться, затем kill мёртвого → False; wait убирает зомби и отдаёт 0.
            self.assertEqual((await get(act_names.PROC_WAIT_ACT_NAME).run_async(dead.process, DEADLINE)).value, 0)
            for h in (handles, exited, dead):
                for talon in (h.stdin, h.stdout, h.stderr):
                    get(act_names.STDIO_CLOSE_ACT_NAME).run(talon)

    @skipUnless(os.name == 'nt' or hasattr(os, 'killpg'), 'нужна поддержка групп процессов')
    async def test_kill_tree_kills_the_group_even_after_leader_exits(self):
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        witness = os.path.join(self.tmp_dir(), 'pid.txt')
        parent = [world.PYTHON, '-c',
                  'import subprocess, sys, time\n'
                  'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
                  f'open({witness!r}, "w").write(str(child.pid))\n'
                  'time.sleep(60)\n']
        with as_module('owner'):
            handles = get(act_names.PROC_SPAWN_ACT_NAME).run(parent, None, None, True).value
            deadline = world.monotonic() + DEADLINE
            while not (world.exists(witness) and world.read_text(witness)) and world.monotonic() < deadline:
                await asyncio.sleep(0.02)
            grandchild = int(world.read_text(witness))
            try:
                self.assertTrue(get(act_names.PROC_KILL_ACT_NAME).run(handles.process, False).value)
                while get(act_names.PROC_ALIVE_ACT_NAME).run(handles.process).value and world.monotonic() < deadline:
                    await asyncio.sleep(0.02)                    # не wait: он погасил бы талон процесса
                self.assertFalse(not process_alive(grandchild, kernel=kernel), 'без tree убит только сам процесс, потомок жив')
                self.assertFalse(get(act_names.PROC_KILL_ACT_NAME).run(handles.process, True).value,
                                 'сам процесс уже завершён')
                for _ in range(100):
                    if not process_alive(grandchild, kernel=kernel):
                        break
                    await asyncio.sleep(0.05)
                self.assertTrue(not process_alive(grandchild, kernel=kernel), 'tree=True убивает группу и после выхода лидера')
            finally:
                if not not process_alive(grandchild, kernel=kernel):
                    world.kill(grandchild, 9)
            await get(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, DEADLINE)
            for talon in (handles.stdin, handles.stdout, handles.stderr):
                get(act_names.STDIO_CLOSE_ACT_NAME).run(talon)

    async def test_strict_kill_tree_requires_an_owned_group(self):
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        with as_module('owner'):
            plain = get(act_names.PROC_SPAWN_ACT_NAME).run(SLEEPER, None, None).value
            try:
                with self.assertRaises(ProcessTreeUnavailableError) as caught:
                    get(act_names.PROC_KILL_ACT_NAME).run(plain.process, True)
                self.assertIsInstance(caught.exception, ValueError)
                self.assertTrue(get(act_names.PROC_ALIVE_ACT_NAME).run(plain.process).value)
            finally:
                get(act_names.PROC_KILL_ACT_NAME).run(plain.process)
                await get(act_names.PROC_WAIT_ACT_NAME).run_async(plain.process, DEADLINE)
                for talon in (plain.stdin, plain.stdout, plain.stderr):
                    get(act_names.STDIO_CLOSE_ACT_NAME).run(talon)

    async def test_kill_of_finished_process_is_false(self):
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        with as_module('owner'):
            handles = get(act_names.PROC_SPAWN_ACT_NAME).run(_exit_with(0), None, None).value
            deadline = world.monotonic() + DEADLINE
            while get(act_names.PROC_ALIVE_ACT_NAME).run(handles.process).value and world.monotonic() < deadline:
                await asyncio.sleep(0.02)
            self.assertFalse(get(act_names.PROC_ALIVE_ACT_NAME).run(handles.process).value)
            self.assertFalse(get(act_names.PROC_KILL_ACT_NAME).run(handles.process).value, 'мёртвого не убить')
            self.assertEqual((await get(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, DEADLINE)).value, 0)
            for talon in (handles.stdin, handles.stdout, handles.stderr):
                get(act_names.STDIO_CLOSE_ACT_NAME).run(talon)


class StdioActsTest(TransportAsyncContractCase):
    async def test_read_triple_write_and_close(self):
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        with as_module('owner'):
            handles = get(act_names.PROC_SPAWN_ACT_NAME).run(ECHO, None, None).value
            reader = (await get(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(handles.stdout, 4096)).value
            self.assertEqual((await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, 0.05)).value, b'',
                             'ребёнок молчит — пустые байты по таймауту, не исключение и не None')
            await get(act_names.STDIO_WRITE_ACT_NAME).run_async(handles.stdin, b'ping\n')
            got = b''
            while not got.endswith(b'ping\n'):
                piece = (await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, DEADLINE)).value
                self.assertIsNotNone(piece)
                got += piece
            get(act_names.STDIO_CLOSE_ACT_NAME).run(handles.stdin)      # конец потока ребёнку
            while True:
                piece = (await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, DEADLINE)).value
                if piece is None:
                    break
            await get(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader)
            with self.assertRaises(TalonError):
                await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, 0.01)
            err_reader = (await get(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(handles.stderr, 4096)).value
            tail = b''
            while True:
                piece = (await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(err_reader, DEADLINE)).value
                if piece is None:
                    break
                tail += piece
            self.assertEqual(tail, b'bye\n')
            await get(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(err_reader)
            self.assertEqual((await get(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, DEADLINE)).value, 0)
            get(act_names.STDIO_CLOSE_ACT_NAME).run(handles.stdout)
            get(act_names.STDIO_CLOSE_ACT_NAME).run(handles.stderr)
            get(act_names.STDIO_CLOSE_ACT_NAME).run(handles.stderr)   # повтор своего — тихий успех (вердикт 3.7)
            with as_module('stranger'), self.assertRaises(TalonError):
                get(act_names.STDIO_CLOSE_ACT_NAME).run(handles.stderr)  # чужому — ошибка, как и раньше

    async def test_a_descriptor_closed_by_foreign_hands_is_an_error_and_eof_is_only_for_the_pipe_end_or_own_close(self):
        """ТЗ 1.15ж, пакет 1.4 (TRN-11): конец потока — только конец пайпа (собеседник закрыл запись) и своё закрытие;
        дескриптор, закрытый чужими руками, — ошибка наверх, не ложный EOF."""
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        read_fd, write_fd = world.pipe()
        self.addCleanup(lambda: [world.close_fd(fd) for fd in (read_fd, write_fd) if fd in alive_fds])
        alive_fds = {read_fd, write_fd}
        own = _own_talons(kernel, read_fd, write_fd)
        reader = (await get(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(own.stdin, 64)).value
        await get(act_names.STDIO_WRITE_ACT_NAME).run_async(own.stdout, b'\x19\x92')
        self.assertEqual((await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, DEADLINE)).value, b'\x19\x92')
        world.close_fd(read_fd)                                   # чужие руки: дескриптор под потоком закрыт
        alive_fds.discard(read_fd)
        with self.assertRaises(OSError):
            await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, DEADLINE)
        self.assertEqual(get(act_names.STDIO_CLOSE_ACT_NAME).run(own.stdin).value, None, 'своё закрытие — штатное')
        self.assertIsNone((await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, DEADLINE)).value,
                          'после своего закрытия — конец потока, не ошибка')
        await get(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader)
        get(act_names.STDIO_CLOSE_ACT_NAME).run(own.stdout)
        # Конец пайпа: собеседник закрыл сторону записи — конец потока.
        read_fd2, write_fd2 = world.pipe()
        own2 = _own_talons(kernel, read_fd2, write_fd2)
        reader2 = (await get(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(own2.stdin, 64)).value
        world.close_fd(write_fd2)
        self.assertIsNone((await get(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader2, DEADLINE)).value)
        await get(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader2)
        get(act_names.STDIO_CLOSE_ACT_NAME).run(own2.stdin)
        get(act_names.STDIO_CLOSE_ACT_NAME).run(own2.stdout)
        world.close_fd(read_fd2)

    def test_registration_shape(self):
        kernel = self.make_transport_kernel()
        get = kernel.acts.kernel_get_act_atomic
        for name in act_names.PROC_ACT_NAMES + act_names.STDIO_ACT_NAMES:
            act = get(name)
            self.assertTrue(act.is_kernel_act, name)
            self.assertNotEqual(act.kind, KIND_ATOMIC, f'{name}: ввод-вывод и процессы атомарными не бывают')
            self.assertIn(act.kind, (KIND_BARE, KIND_WRAPPED))
        self.assertEqual(get(act_names.PROC_ALIVE_ASYNC_ACT_NAME).name, 'proc.alive_async')
        for name in ('proc.spawn', 'proc.kill', 'stdio.close'):
            self.assertIsNotNone(get(f'{name}_async'), f'у синхронного {name} есть двойник')
        with self.assertRaises(ActNotRegisteredError):
            get('proc.list')
