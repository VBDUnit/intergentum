# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment

"""Реализации двери хоста по умолчанию — на стандартной библиотеке.

Пометка `external-environment`: файл исполняется только тогда, когда библиотека работает сама
по себе, без подставленной двери. Загружается лениво — при подставленной двери не загружается.

Это единственный файл стороны хозяина, который сам обращается к процессам, окружению, часам,
сну, ожиданию с пределом, фоновым задачам, потокам и `atexit`. Остальной хостовый код зовёт
дверь (`host.get_host()`) или, на синхронном пути, функции этого файла.

`DefaultHost` — дверь по умолчанию (контракт — `host.HostMethods`). Для синхронного пути она
держит собственный цикл событий в фоновом потоке (`run_blocking`): синхронный вызов
исполняет в нём ту же асинхронную работу, что и `run_async`.
"""

import asyncio
import atexit
import itertools
import os
import sys
import threading
import time

from .host import HostMethods


def _launch_env(launch):
    """Окружение исполнителя: база — окружение хозяина, корень пакета — в начало PYTHONPATH,
    номер хозяина — в переменную из описания."""
    env = dict(os.environ)
    env.update(launch.get("env") or {})
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = launch["package_root"] + (os.pathsep + existing if existing else "")
    env[launch["parent_pid_variable"]] = str(os.getpid())
    return env


def build_worker_launch(launch):
    """(command, env) для запуска исполнителя по описанию `host.describe_worker()`."""
    return [sys.executable] + list(launch["python_args"]), _launch_env(launch)


class DefaultHost(HostMethods):
    """Дверь по умолчанию.

    `stderr` исполнителя — труба, а не `DEVNULL`: диагностика доступна через `read_stderr` и не
    теряется."""

    def __init__(self):
        self._procs = {}
        self._номера = itertools.count()     # дескрипторы выдаются из двух циклов событий
        self._замок_цикла = threading.Lock()
        self._цикл = None                    # цикл синхронного пути (в фоновом потоке)

    # ── процессы ──

    async def spawn(self, command, env):
        proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env)
        handle = next(self._номера)
        self._procs[handle] = proc
        return handle

    async def write(self, handle, data):
        proc = self._procs[handle]
        proc.stdin.write(data)
        await proc.stdin.drain()

    async def read_stdout(self, handle, size):
        # `readexactly` не годится: протокол сам решает, сколько ждать, а вернуть надо уметь
        # меньше — в том числе b"" при закрытом канале.
        return await self._procs[handle].stdout.read(size)

    async def read_stderr(self, handle, size):
        return await self._procs[handle].stderr.read(size)

    def is_alive(self, handle):
        proc = self._procs.get(handle)
        return proc is not None and proc.returncode is None

    async def kill(self, handle):
        proc = self._procs.pop(handle, None)
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.kill()
        except ProcessLookupError:
            return                            # уже умер сам — это не ошибка
        await proc.wait()

    def kill_now(self, handle):
        """Снять процесс синхронно, без цикла событий. Необязательный метод двери: нужен, когда
        цикл, в котором жил исполнитель, уже закрыт и асинхронно его не снять."""
        proc = self._procs.pop(handle, None)
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:                                  # noqa: BLE001
                pass

    def worker_launch(self, launch):
        return build_worker_launch(launch)

    # ── время, ожидание, фон ──

    def monotonic(self):
        return time.monotonic()

    async def sleep(self, seconds):
        await asyncio.sleep(seconds)

    async def wait_for(self, awaitable, seconds):
        try:
            return await asyncio.wait_for(awaitable, timeout=seconds)
        except asyncio.TimeoutError:
            raise TimeoutError()

    def start_background(self, coroutine, name):
        задача = asyncio.ensure_future(coroutine)
        try:
            задача.set_name(name)
        except AttributeError:
            pass
        return задача

    def make_condition(self):
        return asyncio.Condition()

    def at_exit(self, function):
        atexit.register(function)

    # ── синхронный путь ──

    def run_blocking(self, coroutine):
        future = asyncio.run_coroutine_threadsafe(coroutine, self._цикл_синхронного_пути())
        return future.result()

    def _цикл_синхронного_пути(self):
        """Цикл событий в фоновом потоке-демоне: создаётся при первом синхронном вызове и
        живёт до конца процесса. Пул синхронного пути и его исполнители живут в нём."""
        with self._замок_цикла:
            if self._цикл is None:
                цикл = asyncio.new_event_loop()
                поток = threading.Thread(target=цикл.run_forever, daemon=True,
                                         name="typhon-light: синхронный путь")
                поток.start()
                self._цикл = цикл
            return self._цикл
