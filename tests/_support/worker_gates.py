# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ворота между тестом и телом, исполняемым в другом процессе (воркер пула, сеанс эффектора): файловые метки.

Тело в чужом процессе не видит событий этого процесса: `ManualResetEvent` слоя `sync/` туда не доехать (в задачу
уходит только то, что умеет сериализация 078). Метки — файлы в каталоге теста: тело отмечает «вошёл» и держится, пока
тест не откроет «пущено»; тест ждёт отметки «вошёл» предикатом с дедлайном и открывает ворота сам. Исход определяется
порядком отметок, а не временем: «шло одновременно» — обе метки «вошёл» стоят, а «пущено» ещё нет; «ждёт работающего»
— тело держится до явного сигнала теста.

Ожидание тела ограничено лестницей дедлайнов (`DEADLINE`): забытые ворота не вешают процесс навечно, тело
возвращает `False`/падает диагностируемой ошибкой. Модуль зовётся и из процесса без ядра — внешний мир только через
`tests/_support/world.py`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from tests._support import world
from tests._support.waiting import DEADLINE, wait_until, wait_until_async

__all__ = ('mark', 'is_marked', 'wait_marked', 'wait_marked_async', 'enter', 'open_gate', 'wait_entered',
           'wait_entered_async', 'hold', 'hold_quiet', 'journal')

#: Имя журнала порядка: тело дописывает в него `<тег>:in` / `<тег>:out` (дозапись короткой строки атомарна).
JOURNAL = 'journal'


def _path(directory, name):
    return os.path.join(directory, name)


def mark(directory, name):
    """Поставить метку `name` (пустой файл): для наблюдателя она есть или её нет, полупустого состояния нет."""
    world.write_text(_path(directory, name), '')


def is_marked(directory, name):
    return world.exists(_path(directory, name))


def wait_marked(directory, name, seconds=DEADLINE):
    """Дождаться метки (тело или поточный тест): `True` — стоит, `False` — вышел дедлайн; ассерт у вызывающего."""
    return wait_until(lambda: is_marked(directory, name), seconds)


async def wait_marked_async(directory, name, seconds=DEADLINE):
    """`wait_marked` для асинхронного теста: цикл событий между шагами живёт."""
    return await wait_until_async(lambda: is_marked(directory, name), seconds)


def enter(directory, tag):
    """Отметить «вошёл» и записать вход в журнал порядка."""
    world.append_bytes(_path(directory, JOURNAL), f'{tag}:in\n'.encode('utf-8'))
    mark(directory, f'{tag}.in')


def open_gate(directory, tag):
    """Открыть ворота `tag`: тело, ждущее их, идёт дальше."""
    mark(directory, f'{tag}.go')


def wait_entered(directory, tag, seconds=DEADLINE):
    return wait_marked(directory, f'{tag}.in', seconds)


async def wait_entered_async(directory, tag, seconds=DEADLINE):
    return await wait_marked_async(directory, f'{tag}.in', seconds)


def journal(directory):
    """Журнал порядка по строкам (`<тег>:in` / `<тег>:out`), пустой список — журнала ещё нет."""
    path = _path(directory, JOURNAL)
    return world.read_text(path).split() if world.exists(path) else []


def hold(directory, tag, value=None):
    """Тело задачи: отметить «вошёл», держаться до `open_gate(directory, tag)`, отметить «вышел», вернуть `value`.

    Не дождавшись ворот за дедлайн, падает `TimeoutError`: зависшие ворота — ошибка теста, а не вечное ожидание.
    """
    enter(directory, tag)
    if not wait_marked(directory, f'{tag}.go'):
        raise TimeoutError(f'ворота «{tag}» не открыты за {DEADLINE} с')
    world.append_bytes(_path(directory, JOURNAL), f'{tag}:out\n'.encode('utf-8'))
    mark(directory, f'{tag}.out')
    return value


def hold_quiet(directory, tag):
    """То же ожидание, что у `hold`, но без исключения: для `__del__` и мест, где исключение проглотит интерпретатор.

    Возвращает `True`, если ворота открыли, и `False`, если вышел дедлайн или процесс убили до них.
    """
    enter(directory, tag)
    return wait_marked(directory, f'{tag}.go')
