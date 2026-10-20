# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля менеджмента процессов: настоящее ядро с менеджером тулов и настоящий модуль
`modules/process_manager`, загруженный явной дверью из набора одного модуля (зависимостей у модуля нет, арх §3).

Свои процессы стенд порождает актом ядра `proc.spawn` от имени тестера — они потомки процесса тестов, то есть
«агентной системы» стенда. Номер порождённого ищется в перечне машины по метке в командной строке (талон `proc.spawn`
номера не раскрывает). Чужой процесс — процесс номер 1 (init): он не потомок процесса тестов, а снимать его стенд
не пытается — только проверяет отказ.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import sys
import tempfile
import uuid

from kernel.acts import names as act_names
from tests._support import world
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('ProcessStandCase', 'MODULE')

MODULE = 'process_manager'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []
#: Скрипт ребёнка: спит до снятия; с аргументом `stubborn` — не слушает мягкий сигнал; с `spawn N` — порождает N
#: внуков (тот же скрипт) и спит. Метка — последний аргумент, по ней стенд находит номер в перечне.
CHILD_SCRIPT = (
    'import signal, subprocess, sys, time\n'
    'args = sys.argv[1:]\n'
    'if "stubborn" in args:\n'
    '    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
    'if "spawn" in args:\n'
    '    for _ in range(int(args[args.index("spawn") + 1])):\n'
    '        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "grandchild", args[-1]])\n'
    'time.sleep(120)\n'
)

def module_set():
    """Папка набора с копией модуля — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-process-manager-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class ProcessStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.kernel.modules.kernel_load_modules_non_atomic(module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.spawned = []

    async def asyncTearDown(self):
        for handles in self.spawned:
            with as_module('tester'):
                self.act(act_names.PROC_KILL_ACT_NAME).run(handles.process, True)     # с внуками: своя группа
                await self.act(act_names.PROC_WAIT_ACT_NAME).run_async(handles.process, 10)
                for talon in (handles.stdin, handles.stdout, handles.stderr):
                    self.act(act_names.STDIO_CLOSE_ACT_NAME).run(talon)
        await super().asyncTearDown()

    def act(self, name):
        return self.kernel.acts.kernel_get_act_atomic(name)

    def run_act(self, name, *args):
        with as_module('tester'):
            return self.act(name).run(*args).value

    def system_pid(self):
        return self.run_act(act_names.PID_ACT_NAME)

    def token(self, pid):
        return self.run_act(act_names.PROCESS_START_TOKEN_ACT_NAME, pid)

    def handle(self, pid):
        return f'{pid}:{self.token(pid)}'

    def alive(self, pid, token):
        return self.run_act(act_names.PROCESS_ALIVE_ACT_NAME, pid) and self.token(pid) == token

    async def spawn(self, *flags):
        """Свой процесс актом `proc.spawn` → его номер (поиск по метке в командной строке среди детей тестов)."""
        marker = f'pm-{uuid.uuid4().hex}'
        argv = [world.PYTHON, '-c', CHILD_SCRIPT, *flags, marker]
        with as_module('tester'):
            handles = self.act(act_names.PROC_SPAWN_ACT_NAME).run(argv, None, None, True).value
        self.spawned.append(handles)
        found = []

        def located():
            found[:] = self.find(marker, parent=self.system_pid())
            return bool(found)
        self.assertTrue(await self.wait_for(located, 10), 'порождённый процесс не найден в перечне')
        return found[0]

    async def ignoring_soft_signal(self, pid):
        """Дождаться, пока упрямый ребёнок поставит игнор мягкого сигнала (иначе сигнал успеет раньше, чем Python
        дойдёт до первой строки скрипта). Linux — маской `SigIgn` из `/proc` (оснастка стенда); иначе — запас времени."""
        def ignoring():
            try:
                with open(f'/proc/{pid}/status', encoding='ascii') as status:
                    for line in status:
                        if line.startswith('SigIgn:'):
                            return bool(int(line.split()[1], 16) & (1 << 14))      # SIGTERM = 15
            except OSError:
                return False
            return False
        if not sys.platform.startswith('linux'):
            self.skipTest('готовность упрямого ребёнка стенд видит только по /proc (Linux); сон вместо неё запрещён')
        self.assertTrue(await self.wait_for(ignoring, 10), 'ребёнок не поставил игнор мягкого сигнала')

    def find(self, marker, parent=None):
        """Номера процессов, в командной строке которых есть метка (и у которых такой родитель, если задан)."""
        out = []
        for info in self.run_act(act_names.PROCESS_LIST_ACT_NAME, ('parent',)):
            if parent is not None and info.parent != parent or info.start is None:
                continue
            command = self.run_act('sys.process.command_line', info.pid, info.start)
            if command and marker in command:
                out.append(info.pid)
        return out

    async def call(self, name, **arguments):
        """Вызвать тул модуля и вернуть текст его финального сообщения."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0])
        last = feeds['feed'][-1]
        return ''.join(chunk.text for chunk in last.chunks if hasattr(chunk, 'text'))
