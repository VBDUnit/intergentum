# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая обвязка сокетов всех доменов `net` (ТЗ модуля net §6.2): занять порт, разбудить и закрыть сокет из любого
потока, ждать данные квантами с проверкой «живо» и сроком молчания. Протокол сюда не входит — только ввод-вывод.

Модель домена (ТЗ §6.2): блокирующие сокеты stdlib; поток приёма и потоки соединений — слой `sync/`; шаги тел актов —
пул (`run_blocking`). Вечного ожидания нет: сокет ждёт квантами `SOCKET_QUANTUM`, между квантами — проверка «ресурс
жив» и срока. Разбудить ждущего из другого потока — `shutdown`: чтение и запись просыпаются сразу. Сроки — по часам ОС:
это сроки внешнего мира, паузе мира не подчинены (арх net §8б)."""
import socket
import time

from modules.net.acts.resource import IDLE_QUANTUM
from sync.errors import WaitExhaustedError
from sync.threads import run_blocking

#: Квант блокирующих операций сокета, с: закрытие и сроки замечаются быстрее, чем человек заметит, а простаивающий
#: сокет просыпается дважды в секунду — копейки (принцип фоновой экономности 110 §0а).
SOCKET_QUANTUM = 0.5
#: Кусок чтения: 64 КБ — окно чтения сокета без лишних копий; порция, отдаваемая потребителю, — не больше куска.
PIECE = 0x10000
#: Очередь соединений, ждущих `accept` в ядре ОС: 128 — умолчание Linux `somaxconn` старых ядер; поток приёма
#: разбирает её быстрее, чем она наполняется.
BACKLOG = 128
#: Срок короткого шага в пуле (bind, чтение пары TLS, пробный bind): локальные операции ОС — секунды с запасом.
STEP_DEADLINE = 30.0


class TlsConfigError(OSError):
    """Пара TLS не поднялась (нет файла, битый ключ, не та пара): ответ мира с причиной."""


def bind_socket(address, port, kind=socket.SOCK_STREAM):
    """Сокет, занявший порт (потоковый — уже слушает): на Windows — эксклюзивный адрес (`SO_REUSEADDR` там отдаёт
    порт чужому), на прочих — повторное использование адреса после рестарта (иначе порт занят минуты в TIME_WAIT)."""
    family = socket.AF_INET6 if ':' in address else socket.AF_INET
    sock = socket.socket(family, kind)
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((address, port))
        if kind == socket.SOCK_STREAM:
            sock.listen(BACKLOG)
    except BaseException:
        sock.close()
        raise
    return sock


def wake(sock):
    """Разбудить того, кто ждёт на сокете (из любого потока): `shutdown`; уже разорван — будить некого."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def close(sock):
    """Разбудить и закрыть; повтор — без эффекта."""
    wake(sock)
    try:
        sock.close()
    except OSError:
        pass


def receive(sock, *, closed, idle_timeout=0, what='соединение'):
    """Следующий кусок от собеседника (≤ `PIECE`); `b''` — собеседник закрыл передачу. Ждёт квантами: `closed()`
    истинно (закрыли мы сами — `shutdown` своего сокета будит чтение «концом» или ошибкой, это не ответ собеседника) —
    `ConnectionAbortedError`; молчание дольше `idle_timeout` секунд (0 — без срока) — `TimeoutError`."""
    sock.settimeout(SOCKET_QUANTUM)
    started = time.monotonic()
    while True:
        try:
            data = sock.recv(PIECE)
        except (TimeoutError, socket.timeout):
            if closed():
                raise ConnectionAbortedError(f'{what} закрыто, пока шло чтение') from None
            if idle_timeout and time.monotonic() - started > idle_timeout:
                raise TimeoutError(f'собеседник молчит дольше {idle_timeout} с') from None
            continue
        except OSError:
            if closed():
                raise ConnectionAbortedError(f'{what} закрыто, пока шло чтение') from None
            raise
        if not data and closed():
            raise ConnectionAbortedError(f'{what} закрыто, пока шло чтение')
        return data


async def step(resource, fn, *args, sanity):
    """Блокирующий шаг ввода-вывода ресурса в пуле (`run_blocking`, квант долгих ожиданий). Ресурс закрыли, пока шаг
    шёл без дедлайна (`sanity` — «ресурс жив»), — «закрыто» (`ConnectionAbortedError`), как у сокета, а не служебная
    ошибка слоя ожиданий."""
    try:
        return await run_blocking(fn, *args, sanity=sanity, quantum=IDLE_QUANTUM)
    except WaitExhaustedError:
        if not resource.alive():
            raise ConnectionAbortedError(f'{resource.domain}: ресурс закрыт, пока шёл шаг') from None
        raise
