# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки воркера и пула воркеров (ТЗ 1.11в §2.7) — различимые типы, по тексту понятно что и где.

Модуль ядра не импортирует: им пользуется и сторона воркера без ядра.
"""


class RemoteWorkerError(Exception):
    """Общий предок ошибок воркера и пула."""


class RemoteCallableError(RemoteWorkerError, TypeError):
    """Функция не может быть задачей: едет только путём (модуль и полное имя), а у этой путь не ведёт к ней же —
    лямбда, вложенная функция, функция из `__main__`, обёртка без сохранения имени, метод экземпляра."""


class RemoteTaskError(RemoteWorkerError):
    """Исключение в задаче на стороне воркера: тип, текст и трасса оттуда; воркер жив."""

    def __init__(self, type_name, text, traceback_text, *, worker=None):
        self.type_name = type_name
        self.text = text
        self.traceback_text = traceback_text
        self.worker = worker
        where = f' (воркер «{worker}»)' if worker else ''
        super().__init__(f'задача упала в воркере{where}: {type_name}: {text}\n{traceback_text}')


def _mark_text(last_mark):
    return f'; последняя метка хода: «{last_mark}»' if last_mark is not None else ''


class RemoteWorkerDiedError(RemoteWorkerError):
    """Воркер умер посреди задачи или до неё: код выхода, последняя метка хода текущей задачи (`mark_progress`,
    заход 1.11г; `None` — не отмечался или метка не успела доехать) и хвост stderr."""

    def __init__(self, text, *, exit_code=None, stderr_tail=b'', last_mark=None):
        self.exit_code = exit_code
        self.stderr_tail = stderr_tail
        self.last_mark = last_mark
        tail = stderr_tail.decode('utf-8', 'replace').strip()
        super().__init__(f'{text}; код выхода {exit_code}{_mark_text(last_mark)}'
                         + (f'; stderr: {tail[-2000:]}' if tail else ''))


class RemoteTaskTimeoutError(RemoteWorkerError):
    """Задача не уложилась в таймаут: воркер убит, повтора нет; последняя метка хода задачи — как у смерти."""

    def __init__(self, text, *, last_mark=None):
        self.last_mark = last_mark
        super().__init__(text + _mark_text(last_mark))


class RemoteWorkerBusyError(RemoteWorkerError):
    """Воркеру дали вторую задачу, пока идёт первая: очередь задач — забота пула."""


class RemoteWorkerStoppedError(RemoteWorkerError):
    """Воркер остановлен: задач он больше не принимает."""


class RemoteWorkerPoolClosedError(RemoteWorkerError):
    """Пул воркеров закрыт: задач он больше не принимает."""


class RemoteProtocolError(RemoteWorkerError):
    """Собеседник прислал не то, что обещает протокол пула (не задачу воркеру, не ответ родителю)."""


class RemoteObjectError(RemoteWorkerError):
    """Ссылка на удалённый объект неверна: чужого воркера, вложенная в аргумент глубже верхнего уровня, неизвестна
    воркеру (освобождена или не создавалась)."""


class RemoteLeaseExpiredError(RemoteWorkerError):
    """Аренда воркера истекла — по простою или по дедлайну аренды: воркер убит и списан, вызовов больше нет.
    `last_mark` — последняя метка хода вызова, оборванного дедлайном (`None` — вызова не было)."""

    def __init__(self, text, *, last_mark=None):
        self.last_mark = last_mark
        super().__init__(text + _mark_text(last_mark))
