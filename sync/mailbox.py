# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Mailbox` — почтовый ящик с двумя тропами побудки (арх 006 §3; ТЗ 1.15е §2.3).

Кладут из любого потока (`post`); ждут **либо** из потока ОС (`wait`), **либо** из корутины (`wait_async`) — по
предикату над самим ящиком, квантами по Правилу 3: истёкший дедлайн — `False` (дедлайн здесь штатный исход:
«кто не ответил — в перечень»), `sanity` «нет» — `WaitExhaustedError`. Одна коробка на обе тропы — чтобы у
ящика ответов мирового лока (инициатор стоит под замком в потоке цикла, луп заморожен намеренно) и у ящика
обычного запроса (клиент в корутине) был один код: кто кладёт, не знает, какой тропой ждут.

Второе назначение (ТЗ 1.15ж, пакет 4.11: X-24) — очередь «из любых потоков — одному разбирающему»: разбирающий
берёт по одной (`try_take`), ждёт `wait_async` с предикатом «есть посылка или моё внешнее условие»; `wake` будит без
посылки (условие лежит вне ящика: канал закрыт); ящик без цикла приклеивает цикл первым асинхронным ожиданием. Так
устроены очереди потребителю канала мира и очередь вниз удалённой комнаты — ручной сборки «очередь + событие с
побудкой из потока» в ядре больше нет.

Это композиция примитивов слоя (`ReadWriteQueue`, `ManualResetEvent`, `AsyncManualResetEvent`), не новый
`WaitablePrimitive`: цикл Правила 3 не копируется — ожидание идёт ступенями `try_wait_for(квант)` с проверкой
`sanity` между ними, как у `AsyncPeriodicTimer`. Состояние счёта (перепись, ожидаемое число) — у владельца:
ящик только хранит и будит, поэтому гонок по построению нет — разбирает всегда один ждущий.
"""
import time

from sync.async_floor import AsyncManualResetEvent
from sync.base import in_loop_thread, resolve_quantum, running_loop_or_none, validate_sanity
from sync.collections_rw import ReadWriteQueue
from sync.errors import FloorViolationError, WaitExhaustedError
from sync.settings import DEBUG_OFF, current
from sync.signals import ManualResetEvent


def _check_deadline(deadline):
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or deadline < 0:
        raise ValueError(f'дедлайн — неотрицательные секунды, получено {deadline!r}')
    return float(deadline)


class Mailbox:
    """Почтовый ящик с двумя тропами побудки: кладут из любого потока, ждут из потока ОС или из корутины (арх 006)."""

    __slots__ = ('_name', '_quantum', '_items', '_signal', '_async_signal', '_loop')

    def __init__(self, name, *, loop=None, quantum=None):
        if not isinstance(name, str) or not name:
            raise TypeError(f'имя почтового ящика — непустая строка, получено {name!r}')
        self._name = name
        self._quantum = resolve_quantum(quantum)
        # Очередь с замком, не `deque` без замка: постановке с потолком нужна неделимая пара «проверить размер —
        # добавить» (`post_bounded`, ТЗ 1.15ж, пакет 4.12).
        self._items = ReadWriteQueue(f'{name}.items')
        self._signal = ManualResetEvent(f'{name}.signal', quantum=self._quantum)
        self._async_signal = AsyncManualResetEvent(f'{name}.async_signal', quantum=self._quantum)
        self._loop = loop

    @property
    def name(self):
        return self._name

    def attach_loop(self, loop):
        """Цикл для асинхронной тропы, если его не было при создании (ящик рождён до старта цикла)."""
        self._loop = loop

    # --- постановка (любой поток) ---

    def post(self, item):
        """Положить и разбудить обе тропы: поточную — событием, асинхронную — переходом в поток цикла."""
        self._items.enqueue(item)
        self._signal.set()
        loop = self._loop
        if loop is not None:
            self._async_signal.set_from_thread(loop)

    def post_bounded(self, item, limit, *, evict_oldest, absorbed_by=None):
        """Положить с потолком одной операцией очереди: место есть — положить; полон — при `evict_oldest` вытеснить
        старейшую посылку и положить, иначе отказать. Вернуть `(положено, вытесненная или None)`; положенное будит обе
        тропы, как `post`. Проверка размера и постановка неделимы: конкурентные посылки не переполняют ящик.
        `absorbed_by(последняя)` истинно — посылку поглощает последняя лежащая (`ReadWriteQueue.enqueue_bounded`)."""
        accepted, evicted = self._items.enqueue_bounded(item, limit, evict_oldest=evict_oldest, absorbed_by=absorbed_by)
        if accepted:
            self.wake()
        return accepted, evicted

    def wake(self):
        """Разбудить обе тропы без посылки: условие ожидающего лежит вне ящика (канал закрыт, цепочка опустела) — он
        перепроверит свой предикат сейчас, а не через квант."""
        self._signal.set()
        loop = self._loop
        if loop is not None:
            self._async_signal.set_from_thread(loop)

    def size(self):
        return self._items.size()

    def try_take(self):
        """Одна посылка по порядку прихода: `(True, посылка)` либо `(False, None)` — ящик пуст. Очередь «из любых
        потоков — одному разбирающему» (ТЗ 1.15ж, пакет 4.11: X-24): разбирающий берёт по одной, ждёт — `wait_async`."""
        return self._items.try_dequeue()

    def drain(self):
        """Забрать всё пришедшее по порядку (кортеж); разбирает ждущий."""
        return tuple(self._items.drain())

    def snapshot(self):
        """Посылки на момент, без выемки (диагностика)."""
        return self._items.snapshot()

    # --- ожидание ---

    @staticmethod
    def _check(predicate, sanity, deadline):
        if not callable(predicate):
            raise TypeError(f'предикат ожидания — вызываемое над ящиком, получено {type(predicate).__name__}')
        validate_sanity(sanity)
        return _check_deadline(deadline)

    def wait(self, predicate, sanity, deadline, *, floor_check=True):
        """Из потока ОС: ждать, пока `predicate(ящик)` ложен, не дольше `deadline` секунд. `True` — дождались,
        `False` — дедлайн; `sanity` «нет» — `WaitExhaustedError`. Из потока цикла — нарушение этажей; `floor_check=
        False` — вызывающий отвечает за то, что стоящий цикл — замысел (синхронный акт, ждущий другой процесс), а
        побудка придёт не из этого цикла."""
        seconds = self._check(predicate, sanity, deadline)
        if floor_check and current().debug != DEBUG_OFF and in_loop_thread():
            raise FloorViolationError(f'ожидание почтового ящика «{self._name}» из потока event loop: блокирующее '
                                      f'ожидание в потоке лупа — фриз всей системы; из корутины — wait_async '
                                      f'(арх 006 §3)')
        stop = time.monotonic() + seconds
        started = time.monotonic()
        quanta = 0
        while True:
            self._signal.clear()
            if predicate(self):
                return True
            remaining = stop - time.monotonic()
            if remaining <= 0:
                return False
            self._signal.try_wait_for(min(remaining, self._quantum))
            quanta += 1
            if not sanity():
                raise WaitExhaustedError(self._name, elapsed=time.monotonic() - started, quanta=quanta, holder=None,
                                         what='ожидание почтового ящика')

    async def wait_async(self, predicate, sanity, deadline):
        """То же из корутины: ожидание — асинхронным этажом, поток лупа не блокируется. Ящик без цикла приклеивает цикл
        ожидающего здесь, до первой проверки предиката: посылка, положенная после этой проверки, видит цикл (запись цикла
        предшествует захвату замка очереди проверкой, тот — захвату постановкой) и будит переходом в цикл; положенную
        до неё проверка видит сама."""
        seconds = self._check(predicate, sanity, deadline)
        if self._loop is None:
            self._loop = running_loop_or_none()
        stop = time.monotonic() + seconds
        started = time.monotonic()
        quanta = 0
        while True:
            self._async_signal.clear()
            if predicate(self):
                return True
            remaining = stop - time.monotonic()
            if remaining <= 0:
                return False
            await self._async_signal.try_wait_for(min(remaining, self._quantum))
            quanta += 1
            if not sanity():
                raise WaitExhaustedError(self._name, elapsed=time.monotonic() - started, quanta=quanta, holder=None,
                                         what='ожидание почтового ящика')

    def debug_snapshot(self):
        return {'name': self._name, 'pending': self._items.size(), 'loop_attached': self._loop is not None,
                'signal': self._signal.is_set(), 'async_signal': self._async_signal.is_set()}

    def __repr__(self):
        return f'Mailbox({self._name!r}, pending={self._items.size()})'
