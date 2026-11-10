# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Дверь хоста по умолчанию — на стандартной библиотеке.

Пометка `external-environment`: файл исполняется только тогда, когда либа
работает сама по себе, без подставленной двери. Загружается лениво — при
подставленной двери не загружается вовсе.

Это единственный файл стороны хозяина, который сам обращается к процессам,
окружению, часам, сну, ожиданию с пределом, фоновым задачам и замкам.
Остальной хостовый код зовёт дверь (`host_door.get_host()`).
"""

import asyncio
import importlib
import importlib.util
import itertools
import os
import sys
import time

from .host_door import HostMethods

#: Каталог пакета — для опознания встроенных файлов по настоящему пути.
_КАТАЛОГ_ПАКЕТА = os.path.dirname(__file__)


def build_worker_launch(launch):
    """(command, env) для запуска рабочего процесса по `describe_worker()`.

    ⚠ НЕ `python -m`. `-m` ставит первым в путь поиска ТЕКУЩИЙ каталог
    процесса, и пакет с тем же именем, подложенный туда, исполнился бы вместо
    либы. Поэтому интерпретатор зовётся с `-c`: первым элементом пути ставится
    каталог над пакетом, и модуль рабочего процесса запускается через `runpy`
    как `__main__` (с `alter_sys` — `sys.argv[0]` становится путём модуля,
    аргументы рабочего процесса остаются за ним).

    База окружения — окружение хозяина, корень пакета — и в начало PYTHONPATH:
    его видят процессы, которые рабочий процесс сам не запускает, но так он
    находит себя и без `sys.path[0]`.
    """
    env = dict(os.environ)
    env.update(launch.get("env") or {})
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = launch["package_root"] + (
        os.pathsep + existing if existing else ""
    )
    код = (
        "import sys, runpy; "
        f"sys.path[0] = {launch['package_root']!r}; "
        f"runpy.run_module({launch['module']!r}, run_name='__main__', alter_sys=True)"
    )
    return [sys.executable, "-c", код], env


def _имя_внутри_пакета(path):
    """Полное имя модуля, если файл по НАСТОЯЩЕМУ пути лежит внутри пакета.

    Реестр опознаёт встроенные файлы строкой; сюда доходит тот, что строкой не
    опознан (путь через символическую ссылку и т.п.). Внутри пакета файл
    обязан грузиться модулем пакета: иначе его относительные импорты падают.
    """
    настоящий = os.path.realpath(path)
    корень = os.path.realpath(_КАТАЛОГ_ПАКЕТА)
    # ⚠ На Windows файл и пакет могут лежать на РАЗНЫХ ДИСКАХ: `commonpath`
    # тогда бросает ValueError, и загрузка любого файла команд с другого диска
    # роняла хост. Разные диски - заведомо не внутри пакета.
    try:
        общий = os.path.commonpath([настоящий, корень])
    except ValueError:
        return None
    if os.path.normcase(общий) != os.path.normcase(корень):
        return None
    относительный, расширение = os.path.splitext(os.path.relpath(настоящий, корень))
    if расширение != ".py":
        return None
    части = относительный.split(os.sep)
    if части[-1] == "__init__":
        части = части[:-1]
    return ".".join((__package__, *части))


def load_command_file(path):
    """Файл команды по пути — модулем. Реализация двери по умолчанию.

    Встроенный файл пакета — модулем пакета; чужой — под своим именем
    `_safeshell_command_<хеш пути>`. Упал при загрузке — модуль убирается из
    `sys.modules`, исключение уходит как есть.
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(2, "No such file or directory", path)
    внутренний = _имя_внутри_пакета(path)
    if внутренний is not None:
        return importlib.import_module(внутренний)
    имя = f"_safeshell_command_{abs(hash(os.path.realpath(path)))}"
    spec = importlib.util.spec_from_file_location(имя, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"файл команды не загружается: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[имя] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(имя, None)
        raise
    return module


class DefaultHost(HostMethods):
    """Дверь по умолчанию.

    ⚠ stderr рабочего процесса — труба, а не DEVNULL: процесс, упавший на
    старте, иначе не оставляет никакого следа, и вызывающий получает вечное
    ожидание вместо причины. Диагностика доступна через `read_stderr`.
    """

    def __init__(self):
        self._procs = {}
        self._номера = itertools.count()

    # ── процессы ──

    async def spawn(self, command, env):
        proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        handle = next(self._номера)
        self._procs[handle] = proc
        return handle

    async def write(self, handle, data):
        proc = self._procs[handle]
        proc.stdin.write(data)
        await proc.stdin.drain()

    async def read_stdout(self, handle, size):
        # ⚠ Снятый процесс остаётся в таблице: насос чтения может прийти за
        # следующей порцией ПОСЛЕ снятия и обязан получить конец потока, а не
        # KeyError по исчезнувшему хендлу.
        return await self._procs[handle].stdout.read(size)

    async def read_stderr(self, handle, size):
        return await self._procs[handle].stderr.read(size)

    def is_alive(self, handle):
        proc = self._procs.get(handle)
        return proc is not None and proc.returncode is None

    async def kill(self, handle):
        proc = self._procs.get(handle)
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.kill()
        except ProcessLookupError:
            return                            # уже умер сам — это не ошибка
        await proc.wait()

    def worker_launch(self, launch):
        return build_worker_launch(launch)

    # ── файлы команд ──

    def load_command_file(self, path):
        return load_command_file(path)

    # ── время, ожидание, фон ──

    def monotonic(self):
        return time.monotonic()

    async def sleep(self, seconds):
        await asyncio.sleep(seconds)

    async def wait_for(self, awaitable, seconds):
        try:
            return await asyncio.wait_for(awaitable, timeout=seconds)
        except asyncio.TimeoutError:
            raise TimeoutError() from None

    def start_background(self, coroutine, name):
        задача = asyncio.ensure_future(coroutine)
        задача.set_name(name)
        return задача

    def make_condition(self):
        return asyncio.Condition()

    def make_lock(self):
        return asyncio.Lock()

    # ── машина ──

    def path_style(self):
        # Дверь по умолчанию — внешняя среда: ей ОС спрашивать можно.
        return os.name == "nt"

    def os_text_encodings(self):
        import locale

        кодировки = ["mbcs", "oem"] if os.name == "nt" else []
        кодировки.append(locale.getpreferredencoding(False))
        return tuple(кодировки)
