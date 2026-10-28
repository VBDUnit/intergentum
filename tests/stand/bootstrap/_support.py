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

from kernel.entities.activity import SHELL_ATTACHED
from kernel.transport import ChildProcess
from tests._support.fixtures import toml_value
from tests._support.processes import process_alive
from tests.base import ROOT
from tests.stand.process_rooms._support import CLUSTER, CHILD_DEADLINE, ProcessRoomStandCase, wait_until_async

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
#: Основа свопа набора родителя: в контейнере корень только на чтение, `/tmp` есть всегда. Своп процесса тестов — его
#: подкаталог `boot-swap-<pid>` (каталог создаёт акт записи блока), убирается вместе с набором: сырой `/tmp` копил
#: своп-файлы после каждого прогона (T-12).
PARENT_SWAP = '/tmp'
PARENT_SWAP_PREFIX = 'boot-swap-'
#: Набор родителя — один на процесс тестов: пакет `modules.bootstrap` грузится в процесс теста один раз (одна папка
#: на процесс — правило менеджера модулей); детям каждый раз свежий интерпретатор.
_PARENT_SET = []

BOOTSTRAP_DIR = os.path.join(ROOT, 'modules', 'bootstrap')
TOOLS_DIR = os.path.join(ROOT, 'tests', '_dummies', 'bootstrap', 'boot_tools')
FIXTURES_DIR = os.path.join(ROOT, 'tests', '_dummies', 'bootstrap')
#: Корень набора родителя: корень из настроек создаётся и без канала (записка `design_bootstrap_and_run.md` §3.2), а
#: родитель стенда — обычный процесс со своим главным корнем; эхо живёт, пока его не попросят «стоп».
PARENT_ROOT = {'kind': 'tool', 'name': 'boot_echo'}


def _remove_dead_sets():
    """Убрать каталоги наборов процессов тестов, которых уже нет; живых чужих (параллельный прогон на другой версии
    Python) не трогать — общий каталог, стёртый целиком, выбивал набор из-под соседнего прогона."""
    if not os.path.isdir(PARENT_SETS):
        return
    for name in os.listdir(PARENT_SETS):
        if name.isdigit() and int(name) != os.getpid() and process_alive(int(name)):
            continue
        shutil.rmtree(os.path.join(PARENT_SETS, name), ignore_errors=True)


def _remove_dead_swaps():
    """Убрать своп-каталоги процессов тестов, которых уже нет (прогон, убитый без `atexit`)."""
    if not os.path.isdir(PARENT_SWAP):
        return
    for name in os.listdir(PARENT_SWAP):
        pid = name[len(PARENT_SWAP_PREFIX):]
        if name.startswith(PARENT_SWAP_PREFIX) and pid.isdigit() and int(pid) != os.getpid() and not process_alive(int(pid)):
            shutil.rmtree(os.path.join(PARENT_SWAP, name), ignore_errors=True)


def shared_parent_set(case):
    """Набор модулей родителя стендов — один на процесс тестов (пакет `modules.bootstrap` грузится в процесс один раз:
    одна папка на процесс — правило менеджера модулей): bootstrap с корнем `PARENT_ROOT` + фикстуры `boot_tools` и
    `stand_rooms`; детям каждый раз свежий интерпретатор."""
    if not _PARENT_SET:
        import atexit
        _remove_dead_sets()                                       # остатки прошлых прогонов
        own = os.path.join(PARENT_SETS, str(os.getpid()))         # свой каталог: прогоны идут параллельно
        os.makedirs(own, exist_ok=True)
        atexit.register(shutil.rmtree, own, True)                 # набор живёт до конца процесса тестов
        _remove_dead_swaps()
        swap = os.path.join(PARENT_SWAP, f'{PARENT_SWAP_PREFIX}{os.getpid()}')
        atexit.register(shutil.rmtree, swap, True)                # своп набора — туда же, до конца процесса
        _PARENT_SET.append(BootstrapStandCase.module_set(case, base=own, swap_dir=swap, keep=True, extra=('stand_rooms',),
                                                         settings_extra={'globals_cluster_bytes': CLUSTER},
                                                         root=PARENT_ROOT))
    return _PARENT_SET[0]


class BootstrapStandCase(ProcessRoomStandCase):
    def module_set(self, base=None, swap_dir=None, keep=False, extra=(), settings_extra=None, **sections):
        """Папка набора модулей: копия бутстрапа с настройками `sections` ({секция: {ключ: значение}}) + фикстура
        `boot_tools` + фикстуры `extra` (имена папок в `tests/_dummies/bootstrap/`).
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
        for name in extra:
            shutil.copytree(os.path.join(FIXTURES_DIR, name), os.path.join(target, name), ignore=ignore)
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
        # Настройки ядра ребёнка — текущий файл ядра в папке настроек набора (`--settings_dir`; ТЗ
        # `TZ_kernel_settings_storage_and_timers` §1): поверх умолчаний поставки — только своё.
        settings_dir = os.path.join(folder, 'settings')
        os.makedirs(os.path.join(settings_dir, 'kernel'))
        with open(os.path.join(settings_dir, 'kernel', 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(f'block_swap_dir = {toml_value(swap)}\nkernel_language = "en"\n')
            # Главный ключ защищённых настроек — в папке набора, не рядом с `kernel_table.toml` репозитория.
            stream.write(f'protected_settings_key_path = {toml_value(os.path.join(folder, "local.bin"))}\n')
            for key, value in (settings_extra or {}).items():
                stream.write(f'{key} = {toml_value(value)}\n')
        return target, settings_dir

    async def wait_shell_attached(self, kernel, room_id):
        """Дождаться, пока оболочка комнаты станет «тело подключено» (канал мира присоединён). Это ещё не «корневая
        поднята»: заказ корневой может быть в пути — признак поднятой корневой тест берёт у самого ребёнка."""
        self.assertTrue(await wait_until_async(
            lambda: kernel.activities.kernel_activity_exists_atomic(room_id)
            and kernel.activities.kernel_get_activity_atomic(room_id).shell_state == SHELL_ATTACHED, CHILD_DEADLINE),
            'тело ребёнка подключилось')

    def parent_set(self):
        return shared_parent_set(self)

    async def spawn(self, kernel, modules_dir, settings_dir, *extra):
        child = await ChildProcess.spawn_async(
            kernel, (kernel.executable, '-m', 'launch.main', f'--modules={modules_dir}', f'--settings_dir={settings_dir}',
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
        """Дождаться выхода ребёнка и дочитать его stdout до конца потока: тест читает stdout сам и бросает чтение,
        когда нужная строка пришла, а закрытие процесса (075 §5) ждёт конца идущего чтения — без дочитывания уборка
        простаивала бы весь срок `kill_timeout` (упор 60 с, найден в ТЗ 1.15и §2.3)."""
        import asyncio
        code = await child.wait_async(CHILD_DEADLINE)
        await child.wait_stderr_async(CHILD_DEADLINE)

        async def drain():
            while await child.channel().pop_bytes_async() is not None:
                pass
        await asyncio.wait_for(drain(), CHILD_DEADLINE)
        return code, child.stderr_tail.decode('utf-8', 'replace')
