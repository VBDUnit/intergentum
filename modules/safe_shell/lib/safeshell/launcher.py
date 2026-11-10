# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рабочий процесс глазами хоста (ТЗ §1.3) — поверх двери хоста.

Либа не запускает процессы сама: запуск, запись, чтение, живость и снятие —
методы двери (`host_door`). Здесь — только то, что из них складывается для
канала: «отправить единицу», «принять единицу», «снять с ограниченным
ожиданием», «что процесс сказал перед смертью».

Подстановка двери нужна не только ради вкуса разворачивающего: в системе
процессы и трубы — только через её механизм, и дверь — единственное место, где
либа их касается.
"""

from __future__ import annotations

from .channel import ByteSource, read_unit
from .host_door import describe_worker

#: Сколько ждать снятия по умолчанию (хост передаёт свой срок, `Host.kill_wait`).
#: Убитый сигналом процесс умирает сразу, а ожидание входит в срок, обещанный
#: вызывающему: пять секунд здесь превращали `run(timeout=0.5)` в четыре. Не
#: умер за это время — застрял в ядре, и ждать дольше бессмысленно; неудача
#: докладывается хозяину.
KILL_WAIT = 0.5

#: Сколько ждать последних слов упавшего процесса по умолчанию
#: (`Host.stderr_wait`).
STDERR_WAIT = 1.0


class KillFailed(Exception):
    """Процесс не удалось снять за отведённое время."""


class DoorWorker:
    """Один рабочий процесс: хендл двери и чтение единиц канала."""

    def __init__(self, door, handle) -> None:
        self._door = door
        self._handle = handle
        self._source = ByteSource(lambda size: door.read_stdout(handle, size))

    async def send(self, data: bytes) -> None:
        await self._door.write(self._handle, data)

    async def receive(self, max_block: int) -> dict | None:
        """Одна единица канала; None — поток кончился на границе единицы."""
        return await read_unit(self._source, max_block)

    @property
    def alive(self) -> bool:
        return self._door.is_alive(self._handle)

    async def kill(self, wait: float = KILL_WAIT) -> None:
        """Снять процесс, ожидая ограниченно.

        Снятие - крайняя мера (§7.6): постоянно пользоваться нельзя, оно
        обесценивает пул. Но это единственный способ прекратить зависшую
        команду, и ради него отдельный процесс во многом и заведён (§1.2).

        ⚠ Неудача НЕ глотается: `KillFailed`, и хост докладывает её хозяину.
        Молча неснятый процесс - утечка, которую иначе не заметит никто.
        """
        try:
            await self._door.wait_for(self._door.kill(self._handle), wait)
        except TimeoutError:
            raise KillFailed(
                f"процесс не снялся за {wait} с - вероятно, застрял в ядре"
            ) from None

    async def failure_text(self, limit: int = 4000, wait: float = STDERR_WAIT) -> str:
        """Что процесс успел сказать перед смертью."""
        try:
            data = await self._door.wait_for(
                self._door.read_stderr(self._handle, limit), wait
            )
        except Exception:  # noqa: BLE001 - это лишь подробность к отказу
            return ""
        try:
            кодировки = tuple(self._door.os_text_encodings())
        except Exception:  # noqa: BLE001 - подробность к отказу, не новый отказ
            кодировки = ()
        return decode_os_text(data, кодировки)


def decode_os_text(data: bytes, encodings=()) -> str:
    """Текст процесса читаемым - в какой бы кодировке он ни пришёл.

    ⚠ Рабочий процесс пишет UTF-8 (`PYTHONIOENCODING` в `describe_worker`), но
    дверь системы могла окружение не передать, а до запуска Python пишет сама
    ОС. На Windows это кодировка ANSI или консоли: прежде сообщение приходило
    кракозябрами - `[WinError 6] ��������`.

    Порядок: UTF-8 строго; кодировки ОС, которые назвала ДВЕРЬ
    (`HostMethods.os_text_encodings`), - по порядку; UTF-8 с заменой. Сама
    функция ОС не спрашивает: правило системы, где живёт копия.
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for кодировка in encodings:
        try:
            return data.decode(кодировка)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


async def start_worker(door, argv: list[str]) -> DoorWorker:
    """Поднять рабочий процесс через дверь.

    Команду и окружение собирает дверь по описанию `describe_worker()`;
    аргументы рабочего процесса (пути к файлам команд, роли) дописываются в
    конец команды здесь.
    """
    command, env = door.worker_launch(describe_worker())
    handle = await door.spawn([*command, *argv], env)
    return DoorWorker(door, handle)
