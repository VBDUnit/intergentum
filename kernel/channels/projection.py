# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проекция ленты на канал — одна сущность на все места, где лента и канал зеркалят друг друга (ТЗ 1.15ж, пакет 4.12;
вердикт 2.2: «спроектировать единую сущность», а не удалить копии).

Мест два по канону и было три по коду: тело удалённой комнаты у родителя (перекачка, арх 030 §4.2 п.7: лента
комнаты-у-родителя ↔ канал мира над пайпами ребёнка), проекция корневой ленты модуля старта на канал процесса (арх
модуля bootstrap, справочный блок «Проекция») и копия последней в фикстуре стенда. Общее у них — и только оно —
здесь; что зеркалится (какая лента, чей автор у входа, что делать с концом входа, какие владельческие объекты) —
у владельца:

- **Выход.** Синхронный обработчик «сообщение добавлено» владельца зовёт `offer(сообщение)` — под замком ядра, из
  любого потока; проекция кладёт ССЫЛКУ в очередь (без укладки под замком: мегабайты бинарных чанков под замком не
  кодируются) по политике потолка владельца. Положенное входом этой же проекции не возвращается (анти-эхо по
  построению: флаг проекции на время записи входа). Писатель-задача (`writer_async`) укладывает по сообщению каналом:
  очередь записи канала полна — обратное давление (то же сообщение ждёт в голове, порядок цел); канал закрыт — выход;
  одно сообщение не уложилось — доклад владельцу, перекачка живёт.
- **Политика потолка** (`OutboxPolicy`): вытеснить старейшее, отказать новому — или (собеседник не читает) закрыть
  канал с причиной; доли потолка, на переходе через которые — доклад «отстаёт», по одному на долю.
- **Второй уровень** (ТЗ 1.15и, пакет А). Всё, что меняет ленту, кроме добавления в конец, — изменение `FeedChange`
  (правка, удаление, вставка с якорем): синхронный обработчик `MESSAGE_CHANGED_EVENTS` владельца зовёт
  `offer_change` — та же очередь, тот же потолок, то же анти-эхо; писатель шлёт его объектом канала в общем порядке с
  сообщениями. Правка, которую поглощает последняя лежащая правка того же сообщения, не ставится (конечный вид
  уложится при отправке; стриминг не множит копии). Протокол без объектов (текстовый собеседник) второго уровня не
  везёт: ему уходят только добавления — фрактальность «любая программа со stdin/stdout» сохраняется.
- **Вход.** Читатель-задача (`reader_async`) снимает сообщения собеседника и отдаёт их `deliver` владельца под флагом
  проекции; `deliver` может быть асинхронным — читатель ждёт его там же, под флагом, и следующее сообщение не читает,
  пока прежнее не доставлено (порядок входа); изменения ленты — `deliver_change` владельца там же, в том же порядке
  (без него изменения сбрасывает канал с WARNING); конец потока — `on_input_end` владельца.
- **Финиш.** `finish()` — писатель выписывает накопленное и выходит (подготовка модуля к выгрузке).

Доклады — вызываемые владельца (`ProjectionReports`): коды и тексты оповещений у владельца (у ядра — `rooms.*`, у
модуля — свои), проекция сообщает только факты. Задачи ставит владелец своей дверью (ядро — `spawn_kernel_task`,
модуль — `kernel_spawn_task_non_atomic` контекста): сущность о них не знает.
"""
import asyncio
import contextlib
import contextvars
import dataclasses
import inspect
from typing import Callable, Optional

from kernel.activities.model import FeedChange
from kernel.blocks.errors import BlockError
from kernel.channels.errors import ChannelOverflowError, StdioHandleClosedError
from kernel.serialization.errors import SerializationError
from kernel.serialization.structural import StructureError
from kernel.transport import TransportCapabilityError, TransportClosedError, TransportProtocolError
from sync.atomic import Atomic
from sync.base import validate_sanity
from sync.errors import WaitExhaustedError
from sync.mailbox import Mailbox

#: Политика полной очереди вывода: вытеснить старейшее сообщение и положить новое.
OVERFLOW_EVICT_OLDEST = 'evict_oldest'
#: Отказать новому сообщению: оно не уйдёт, очередь не растёт.
OVERFLOW_REFUSE_NEW = 'refuse_new'
#: Собеседник не читает: копить дальше нельзя — писатель закрывает канал с причиной политики.
OVERFLOW_CLOSE_CHANNEL = 'close_channel'
OVERFLOWS = (OVERFLOW_EVICT_OLDEST, OVERFLOW_REFUSE_NEW, OVERFLOW_CLOSE_CHANNEL)

#: Чья проекция сейчас кладёт вход в ленту: обработчик «добавлено», сработавший внутри этой записи, обратно в канал
#: не отправляет (анти-эхо по построению, записка комнат §4.3 п.4). Значение — пара «проекция, задача записи»: у
#: процесса проекций много, а задача, порождённая во время записи, наследует копию контекста вместе с флагом — её
#: ответ уже не запись входа и эхом не считается (сверка по задаче, а не только по значению переменной).
_PUMPING = contextvars.ContextVar('feed_projection_pumping', default=None)


def _current_flow():
    """Задача цикла, в которой идёт код; вне цикла — `None` (синхронный вызов: одна и та же «задача» на всё время)."""
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


@dataclasses.dataclass(frozen=True, slots=True)
class OutboxPolicy:
    """Потолок очереди вывода и что делать при нём."""
    limit: int
    overflow: str
    #: Доли потолка (по возрастанию), на переходе через которые — доклад «отстаёт»; по одному на долю за жизнь проекции.
    lagging_shares: tuple = ()
    #: Причина закрытия канала при `OVERFLOW_CLOSE_CHANNEL`.
    close_reason: Optional[str] = None

    def __post_init__(self):
        if isinstance(self.limit, bool) or not isinstance(self.limit, int) or self.limit <= 0:
            raise ValueError(f'потолок очереди вывода — положительное целое, получено {self.limit!r}')
        if self.overflow not in OVERFLOWS:
            raise ValueError(f'политика полной очереди — одна из {OVERFLOWS}, получено {self.overflow!r}')
        if self.overflow == OVERFLOW_CLOSE_CHANNEL and not self.close_reason:
            raise ValueError('политика «закрыть канал» требует причину закрытия')
        if tuple(sorted(self.lagging_shares)) != tuple(self.lagging_shares) or any(
                not 0 < share < 1 for share in self.lagging_shares):
            raise ValueError(f'доли потолка — по возрастанию, строго между 0 и 1, получено {self.lagging_shares!r}')


@dataclasses.dataclass(frozen=True, slots=True)
class ProjectionReports:
    """Доклады проекции владельцу: факты — проекции, коды и тексты оповещений — владельца."""
    #: `(потолок, вытеснено_старейшее)`: новое не положено (`False`) либо старейшее потеряно (`True`); у политики
    #: «закрыть канал» — один раз, канал закроет писатель.
    overflow: Callable[[int, bool], None]
    #: `(сообщение, ошибка)`: одно сообщение не уложилось — перекачка живёт.
    not_sent: Callable[[object, BaseException], None]
    #: `(размер, потолок)`: очередь перешла долю потолка.
    lagging: Optional[Callable[[int, int], None]] = None


class FeedProjection:
    """Проекция ленты на канал: выход (`offer` → писатель), вход (читатель → `deliver`), финиш (`finish`)."""

    def __init__(self, name, *, policy, reports, alive, quantum, deliver=None, on_input_end=None, channel=None,
                 deliver_change=None):
        if not isinstance(name, str) or not name:
            raise TypeError('имя проекции обязательно — по нему она видна в диагностике')
        if not isinstance(policy, OutboxPolicy):
            raise TypeError(f'политика очереди — OutboxPolicy, получено {type(policy).__name__}')
        if not isinstance(reports, ProjectionReports):
            raise TypeError(f'доклады — ProjectionReports, получено {type(reports).__name__}')
        validate_sanity(alive)
        self.name = name
        self.policy = policy
        self._reports = reports
        self._alive = alive
        self._quantum = quantum
        self._deliver = deliver
        self._deliver_change = deliver_change
        self._on_input_end = on_input_end
        self._channel = channel
        self._outbox = Mailbox(f'projection.{name}.outbox', quantum=quantum)
        self._lagging_reported = Atomic(0)
        self._overflowed = Atomic(0)
        self._finishing = Atomic(0)

    # --- канал ---

    def attach(self, channel):
        """Канал, если его не было при создании: очередь вывода копится с плана комнаты, канал открывается позже."""
        self._channel = channel

    @property
    def channel(self):
        return self._channel

    # --- выход ---

    def is_pumping(self):
        """Текущий контекст — запись входа этой проекции в ленту."""
        pumping = _PUMPING.get()
        return pumping is not None and pumping[0] is self and pumping[1] is _current_flow()

    def offer(self, message):
        """Сообщение ленты — в очередь вывода по политике потолка (из обработчика под замком, из любого потока).
        Положенное входом этой же проекции не возвращается."""
        if self.is_pumping():
            return
        self._post(message, None)

    def offer_change(self, change):
        """Изменение ленты (`FeedChange`) — в ту же очередь вывода, по той же политике и с тем же анти-эхо; правка,
        которую поглощает последняя лежащая правка того же сообщения, не ставится. Канал без объектов — мимо: его
        собеседнику второй уровень не доставить (текстовый протокол)."""
        if self.is_pumping():
            return
        if not isinstance(change, FeedChange):
            raise TypeError(f'изменение ленты — FeedChange, получено {type(change).__name__}')
        channel = self._channel
        if channel is not None and not channel.carries_objects:
            return
        self._post(change, lambda last: isinstance(last, FeedChange) and last.absorbs(change))

    def _post(self, item, absorbed_by):
        policy = self.policy
        accepted, evicted = self._outbox.post_bounded(item, policy.limit,
                                                      evict_oldest=policy.overflow == OVERFLOW_EVICT_OLDEST,
                                                      absorbed_by=absorbed_by)
        if not accepted:
            if policy.overflow != OVERFLOW_CLOSE_CHANNEL:
                self._reports.overflow(policy.limit, False)
            elif self._overflowed.compare_exchange(0, 1) == 0:
                self._reports.overflow(policy.limit, False)
                self._outbox.wake()                   # писатель закроет канал сейчас, не через квант
            return
        if evicted is not None:
            self._reports.overflow(policy.limit, True)
        self._report_lagging(self._outbox.size())

    def _report_lagging(self, size):
        """Переход через долю потолка — доклад один раз на долю; конкурентные посылки не докладывают дважды
        (`compare_exchange` на номер следующей доли)."""
        shares = self.policy.lagging_shares
        if self._reports.lagging is None:
            return
        while True:
            reported = self._lagging_reported.get()
            if reported >= len(shares) or size < self.policy.limit * shares[reported]:
                return
            if self._lagging_reported.compare_exchange(reported, reported + 1) == reported:
                self._reports.lagging(size, self.policy.limit)

    @property
    def overflowed(self):
        """Очередь вывода переросла потолок при политике «закрыть канал»: собеседник не читал."""
        return self._overflowed.get() == 1

    def outbox_snapshot(self):
        """Очередь вывода на момент (диагностика и тесты)."""
        return self._outbox.snapshot()

    def finish(self):
        """Писателю — выписать накопленное и выйти."""
        self._finishing.set(1)
        self._outbox.wake()

    def _stopping(self, channel):
        return channel.is_closed or self.overflowed or self._finishing.get() == 1

    async def writer_async(self):
        """Единственный, кто пишет в канал: по сообщению, целиком, в порядке очереди."""
        channel = self._channel
        if channel is None:
            raise RuntimeError(f'проекция «{self.name}»: писатель без канала — attach() до старта писателя')
        pending = None                           # сообщение в голове, не принятое каналом: ждёт места, порядок цел
        while not channel.is_closed:
            if self.overflowed:
                channel.close(self.policy.close_reason)
                return
            if pending is None:
                found, pending = self._outbox.try_take()
                if not found:
                    if self._finishing.get() == 1:
                        return
                    try:
                        await self._outbox.wait_async(lambda box: box.size() > 0 or self._stopping(channel),
                                                      self._alive, self._quantum)
                    except WaitExhaustedError:
                        return                   # ждать больше нечего: владелец сказал «не жив»
                    continue
            try:
                if isinstance(pending, FeedChange):
                    await channel.send_feed_change_async(pending)
                else:
                    await channel.send_message_async(pending)
            except ChannelOverflowError:
                # Очередь записи канала полна — обратное давление: квант; посылки в очередь вывода ждущего не будят.
                try:
                    await self._outbox.wait_async(lambda box: channel.is_closed or self.overflowed, self._alive,
                                                  self._quantum)
                except WaitExhaustedError:
                    return
                continue
            except (TransportClosedError, StdioHandleClosedError):
                return                           # собеседник ушёл или владелец выгружен — штатный выход
            except (SerializationError, StructureError, BlockError, OSError, TransportCapabilityError) as error:
                self._reports.not_sent(pending, error)
            pending = None

    # --- вход ---

    @contextlib.contextmanager
    def pumping_scope(self):
        """Запись в ленту от имени собеседника: всё, что кладётся в ленту внутри, обратно в канал не уходит — вход
        проекции и перестройка зеркала по снимку, который собеседник уже применил (вердикт 1(в) разбора bootstrap)."""
        token = _PUMPING.set((self, _current_flow()))
        try:
            yield
        finally:
            _PUMPING.reset(token)

    async def reader_async(self):
        """Читатель до конца входа: сообщения собеседника — `deliver` владельца; конец потока — `on_input_end`."""
        if self._deliver is None:
            raise RuntimeError(f'проекция «{self.name}»: читатель без deliver — вход не настроен')
        channel = self._channel
        pop = channel.pop_feed_unit_async if self._deliver_change is not None else channel.pop_message_async
        while True:
            try:
                unit = await pop()
            except (TransportClosedError, TransportProtocolError):
                if self._on_input_end is not None:
                    self._on_input_end()
                return
            except StdioHandleClosedError:
                return                           # владелец выгружен: вход не кончился, его просто некому читать
            with self.pumping_scope():
                result = (self._deliver_change if isinstance(unit, FeedChange) else self._deliver)(unit)
                if inspect.isawaitable(result):
                    await result

    def debug_snapshot(self):
        return {'name': self.name, 'outbox': self._outbox.size(), 'limit': self.policy.limit,
                'overflow': self.policy.overflow, 'overflowed': self.overflowed,
                'finishing': self._finishing.get() == 1, 'attached': self._channel is not None}
