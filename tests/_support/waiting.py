# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ожидания в тестах: лестница дедлайнов и опрос состояния до дедлайна (`general-coding` §13.6).

Тест не спит реального времени: ожидание «пока освободится» идёт примитивами слоя с `sanity` по дедлайну, а
наблюдение состояния — опросом лестницей `SpinWait` (поток) или шагом цикла (корутина). Вечного ожидания нет:
каждое ограничено ступенью лестницы, и зависший тест падает с диагнозом, а не висит в CI.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import time

from sync.base import SpinWait
from sync.base import deadline_sanity as _layer_deadline_sanity

__all__ = ('QUANTUM', 'SILENCE', 'DEADLINE', 'CHILD_DEADLINE', 'TREE_DEADLINE', 'STEP', 'deadline_sanity', 'wait_until',
           'wait_until_async', 'within')

#: Квант ожидания в тестах: 5 мс — достаточно мал, чтобы ошибка «не позже одного кванта» была видна
#: миллисекундами, и достаточно велик, чтобы не превращать ожидание в spin на медленной машине CI.
QUANTUM = 0.005
#: Шаг опроса из корутины: 10 мс — цикл событий между шагами живёт (сток, таймеры), а опрос не греет процессор.
STEP = 0.01

#: Окно тишины: сколько ждём, прежде чем признать, что «этого не случилось». Негативная проверка («замороженный мир не
#: отвечает», «источнику не возвращается») не может покраснеть при верном коде ни при каком тайминге — окно лишь
#: решает, сколько ждём возможной ошибки; поэтому оно одно на все тесты, а не россыпь 0,1/0,2/0,3. Где можно, тест
#: ставит шлагбаум (сообщение, которое обязано пройти по тому же пути следом) и окна не использует вовсе.
SILENCE = 0.3

#: Лестница дедлайнов — три ступени по физике ожидаемого; других значений в тестах нет.
#: Любое ожидание внутри одного процесса: 20 с — на порядок больше самого долгого честного ожидания в процессе
#: (сборка ядра, тысяча потоков под GIL), но конечное.
DEADLINE = 20.0
#: Один дочерний процесс: запуск интерпретатора, сборка его ядра и загрузка модулей на медленной машине CI —
#: секунды, на свободно-поточной сборке под нагрузкой — десятки; 60 с — то, на что рассчитан потолок сторожа
#: раннера (`tests/_support/runner.py`, `DEFAULT_TEST_TIMEOUT` вдвое выше).
CHILD_DEADLINE = 60.0
#: Дерево процессов (контейнер, вложенная комната, дети детей): старт идёт последовательно по уровням,
#: 90 с — полтора ребёнка, ниже потолка сторожа раннера.
TREE_DEADLINE = 90.0


def deadline_sanity(seconds=DEADLINE):
    """`sanity` теста: ожидание осмысленно, пока не вышел дедлайн (не «вечно»); фабрика слоя, часы ОС."""
    return _layer_deadline_sanity(seconds, time.monotonic)


def wait_until(predicate, seconds=DEADLINE):
    """Дождаться истинности предиката лестницей `SpinWait` (без сна на фиксированное время).

    Возвращает `True`, если дождались, `False` — если вышел дедлайн; ассерт делает вызывающий.
    """
    spin = SpinWait()
    stop_at = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= stop_at:
            return False
        spin.spin_once()
    return True


async def wait_until_async(predicate, seconds=DEADLINE):
    """`wait_until` для асинхронного теста: шаг — `asyncio.sleep(STEP)`, цикл событий живёт (сток, таймеры)."""
    stop_at = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= stop_at:
            return False
        await asyncio.sleep(STEP)
    return True


async def within(awaitable, seconds=CHILD_DEADLINE):
    """Дождаться `awaitable` не дольше `seconds` (по умолчанию — ступень одного процесса): `asyncio.TimeoutError`
    вместо зависшего теста. Оснастка — не образец (вердикт 6.20 ТЗ 1.15ж): `asyncio.wait_for` в коде системы
    запрещён правилом линтера `no_asyncio_wait_for` — там срок квантами (`TaskHandle.result_within_async`)."""
    return await asyncio.wait_for(awaitable, seconds)
