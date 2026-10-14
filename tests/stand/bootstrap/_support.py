# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда бутстрапа: набор модулей во временной папке (настоящий `modules/bootstrap` + фикстура `boot_tools`),
настройки корня — переписанный `settings.toml` копии бутстрапа; процесс системы — `python -m launch.main`, разговор
по текстовому протоколу (строки `\\r\\n`) или родителем-ядром через процессную комнату.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import subprocess
import tempfile

from kernel.transport import ChildProcess
from tests._support.fixtures import toml_value
from tests._support.processes import process_alive
from tests.base import ROOT
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase

__all__ = ('BootstrapStandCase', 'CHILD_DEADLINE', 'PARENT_SETS', 'docker_reason')


def docker_reason():
    """Для стендов контейнерной комнаты: `None` — демон отвечает и образ есть; иначе — причина пропуска."""
    try:
        info = subprocess.run(('docker', 'info'), capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f'docker недоступен: {error}'
    if info.returncode != 0:
        return 'демон docker не отвечает (docker info)'
    image = subprocess.run(('docker', 'image', 'inspect', 'python:3.13-slim'), capture_output=True, timeout=20)
    if image.returncode != 0:
        return 'нет образа python:3.13-slim (docker pull python:3.13-slim)'
    return None

#: Набор родителя — внутри корня системы, вне git: его видит и процесс-ребёнок, и контейнер (примонтирован корень).
PARENT_SETS = os.path.join(ROOT, 'tests', '_out', 'bootstrap_sets')
#: Своп ребёнка набора родителя: в контейнере корень только на чтение, `/tmp` есть всегда.
PARENT_SWAP = '/tmp'
#: Набор родителя — один на процесс тестов: пакет `modules.bootstrap` грузится в процесс теста один раз (одна папка
#: на процесс — правило менеджера модулей); детям каждый раз свежий интерпретатор.
_PARENT_SET = []

BOOTSTRAP_DIR = os.path.join(ROOT, 'modules', 'bootstrap')
TOOLS_DIR = os.path.join(ROOT, 'tests', '_dummies', 'bootstrap', 'boot_tools')


def _remove_dead_sets():
    """Убрать каталоги наборов процессов тестов, которых уже нет; живых чужих (параллельный прогон на другой версии
    Python) не трогать — общий каталог, стёртый целиком, выбивал набор из-под соседнего прогона."""
    if not os.path.isdir(PARENT_SETS):
        return
    for name in os.listdir(PARENT_SETS):
        if name.isdigit() and int(name) != os.getpid() and process_alive(int(name)):
            continue
        shutil.rmtree(os.path.join(PARENT_SETS, name), ignore_errors=True)


class BootstrapStandCase(ProcessRoomStandCase):
    def module_set(self, base=None, swap_dir=None, keep=False, **sections):
        """Папка набора модулей: копия бутстрапа с настройками `sections` ({секция: {ключ: значение}}) + фикстура.
        `base` — где создать (контейнеру — внутри корня системы: он видит только примонтированный корень);
        `swap_dir` — каталог свопа ребёнка (в контейнере корень только на чтение); `keep` — папку убирает вызывающий
        (набор родителя — один на класс)."""
        if base is not None:
            os.makedirs(base, exist_ok=True)
        folder = tempfile.mkdtemp(prefix='fmaos-boot-', dir=base)
        if not keep:
            self.addCleanup(lambda: shutil.rmtree(folder, ignore_errors=True))
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        target = os.path.join(folder, 'modules')
        shutil.copytree(BOOTSTRAP_DIR, os.path.join(target, 'bootstrap'), ignore=ignore)
        shutil.copytree(TOOLS_DIR, os.path.join(target, 'boot_tools'), ignore=ignore)
        settings = os.path.join(target, 'bootstrap', 'settings.toml')
        with open(settings, encoding='utf-8') as stream:
            lines = stream.read().splitlines()
        kept, skipping = [], False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith('[') and stripped.endswith(']'):
                header = stripped[1:-1]
                skipping = header.split('.')[0] in sections           # секция целиком, с подтаблицами
            if not skipping:
                kept.append(line)
        for section, values in sections.items():
            kept.append(f'[{section}]')
            kept.extend(f'{key} = {toml_value(value)}' for key, value in values.items())
        with open(settings, 'w', encoding='utf-8') as stream:
            stream.write('\n'.join(kept) + '\n')
        swap = swap_dir or os.path.join(folder, 'swap')
        if swap_dir is None:
            os.makedirs(swap)
        global_settings = os.path.join(folder, 'global_settings.toml')
        with open(global_settings, 'w', encoding='utf-8') as stream:
            stream.write(f'block_swap_dir = {toml_value(swap)}\nkernel_language = "en"\n')
        return target, global_settings

    def parent_set(self):
        if not _PARENT_SET:
            import atexit
            _remove_dead_sets()                                       # остатки прошлых прогонов
            own = os.path.join(PARENT_SETS, str(os.getpid()))         # свой каталог: прогоны идут параллельно
            os.makedirs(own, exist_ok=True)
            atexit.register(shutil.rmtree, own, True)                 # набор живёт до конца процесса тестов
            _PARENT_SET.append(self.module_set(base=own, swap_dir=PARENT_SWAP, keep=True))
        return _PARENT_SET[0]

    def parent_kernel(self, **overrides):
        """Родитель процессной (контейнерной) комнаты: конфигурация запуска на общий набор, модули загружены."""
        from kernel.launch_config import LaunchConfiguration
        modules, settings = self.parent_set()
        launch = LaunchConfiguration.parse([f'--modules={modules}', f'--settings={settings}'])
        kernel, _ = self.make_channels_kernel(launch=launch, **overrides)
        kernel.modules.kernel_load_modules_non_atomic(modules, {})
        self.addAsyncCleanup(self._stop, kernel)
        return kernel

    async def spawn(self, kernel, modules_dir, settings_path, *extra):
        child = await ChildProcess.spawn_async(
            kernel, (kernel.executable, '-m', 'launch.main', f'--modules={modules_dir}', f'--settings={settings_path}',
                     *extra), cwd=ROOT, new_group=True, name='bootstrap-stand')
        self.addAsyncCleanup(child.close_async, kill_timeout=CHILD_DEADLINE, kill_tree=True)
        return child

    @staticmethod
    async def say(child, line):
        await child.channel().push_bytes_async(line.encode('utf-8') + b'\r\n')

    @staticmethod
    async def lines_until(child, predicate, received):
        """Читать stdout строками в `received`, пока предикат над ними не истинен или поток не кончился."""
        import asyncio
        buffer = b''

        async def pump():
            nonlocal buffer
            while not predicate(received):
                piece = await child.channel().pop_bytes_async()
                if piece is None:
                    return False
                buffer += piece
                while b'\r\n' in buffer:
                    line, buffer = buffer.split(b'\r\n', 1)
                    received.append(line.decode('utf-8', 'replace'))
            return True
        return await asyncio.wait_for(pump(), CHILD_DEADLINE)

    @staticmethod
    async def finish(child):
        code = await child.wait_async(CHILD_DEADLINE)
        await child.wait_stderr_async(CHILD_DEADLINE)
        return code, child.stderr_tail.decode('utf-8', 'replace')
