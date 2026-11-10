# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Журнал изменений мира для P-кадров (ТЗ 1.15 §1 п.3; записка `design_snapshots_and_world_lock.md` §5.2).

Один журнал на подсистему, много читателей (контекстов захвата) со своими курсорами. Две части:

- **входящая очередь** — неблокирующая `ConcurrentQueue` слоя: записи приходят из-под `KernelLock` (ленты,
  оповещения), из-под замка ключа меты (репортёр меты — самый внутренний замок, брать под ним другой нельзя), из тел
  актов (глобальные) и из задачи цикла (процессы); порядок постановки — порядок изменений;
- **нумерованная лента** — `deque` записей со сквозными номерами; её трогает только атомарная фаза захвата под
  `KernelLock` (`read_from`/`trim`/`drain`) — другого замка не нужно.

Вес записи оценивается без чтения тел; потолок — настройка `snapshot_journal_max_bytes` — держит каждую из двух частей
(ТЗ 1.15ж, пакет 1.8: snap-09): вес входящих считается на `append` атомарным счётчиком, лишнее отбрасывается с головы
входящих тут же (между снятиями память ограничена потолком, а не длиной интервала; ленту по входящим не режут — её
хвост нужен отстающим читателям, и режет его `drain`); отброшенное — «призраки»:
ближайший `drain` даёт им номера и ставит на них пол — курсоры ниже пола теряют базу (`lost(cursor)`), лента до пола
никому не нужна и пуста. Переполнение ленты при `drain` обрезает её с головы так же. Об отрезке — оповещение
менеджера **по фронту**: один раз на полосу переполнений, до ближайшего `drain` без отрезка (snap-05). Запись тяжелее
потолка роняется одна (snap-10а): `append` → `APPEND_OVERSIZED`, и либо это потеря для читателей (призрак — базы
гибнут), либо нет (`lose_readers=False`: кадр чужой линии — её чинит владелец). Без живых контекстов журнал выключен: `append` —
проверка одного флага и выход; выключение и `clear()` поднимают поколение — запись, положенная потоком, который
проверил флаг до выключения, в ленту не попадает (чужое поколение отбрасывает `drain`).
"""
import collections

from kernel.entities.activity import RoomActivity
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentQueue

#: Виды записей журнала.
ENTRY_ACTIVITY_CREATED = 'activity_created'
ENTRY_ACTIVITY_REMOVED = 'activity_removed'
ENTRY_MESSAGE_ADDED = 'message_added'
ENTRY_MESSAGE_INSERTED = 'message_inserted'
ENTRY_MESSAGE_REMOVED = 'message_removed'
ENTRY_MESSAGE_CHANGED = 'message_changed'
ENTRY_META = 'meta'
ENTRY_GLOBAL = 'global'
ENTRY_NOTIFICATION = 'notification'
ENTRY_PROCESS_APPEARED = 'process_appeared'
ENTRY_PROCESS_DISAPPEARED = 'process_disappeared'
ENTRY_CHILD_FRAME = 'child_frame'


def is_shell(activity):
    """Активность — оболочка процессной (удалённой) комнаты: её лента — зеркало ленты ребёнка."""
    return isinstance(activity, RoomActivity) and activity.shell_state is not None


class Departure(collections.namedtuple('Departure', ('activity_id', 'kind', 'room_id', 'shell'))):
    """Данные записи `ENTRY_ACTIVITY_REMOVED` — факты об активности на момент её ухода: при сборке кадра её в реестре
    уже нет, а сборке нужно знать, в какой комнате она жила (принадлежность выборке по цепочке комнат) и была ли она
    оболочкой процессной комнаты (лента-зеркало едет вложенным кадром ребёнка). Письмо сессии GUI 09.11."""

    __slots__ = ()

#: Исходы `append`: уложено; журнал выключен (читателей нет — запись никому не нужна); тяжелее потолка — уронена одна.
APPEND_OK = 'ok'
APPEND_INACTIVE = 'inactive'
APPEND_OVERSIZED = 'oversized'

#: Снимок состояния журнала для диагностики и тестов: записей (лента и входящие), голова, пол, вес (лента и входящие),
#: число полос переполнений.
JournalState = collections.namedtuple('JournalState', 'entries head floor weight overflows')


class Entry:
    """Запись ленты журнала: номер, вид, данные (живые объекты, не копии), оценка веса в байтах."""

    __slots__ = ('seq', 'kind', 'data', 'weight')

    def __init__(self, seq, kind, data, weight):
        self.seq = seq
        self.kind = kind
        self.data = data
        self.weight = weight

    def __repr__(self):
        return f'Entry({self.seq}, {self.kind})'


class ChangeJournal:
    """Журнал с курсорами читателей. `append` — из любого потока; остальное — под `KernelLock`."""

    __slots__ = ('_inbox', '_entries', '_seq', '_weight', '_floor', '_max_bytes', '_active', '_overflows',
                 '_on_overflow', '_generation', '_inbox_weight', '_ghosts', '_overflowing')

    def __init__(self, max_bytes, on_overflow=None):
        if type(max_bytes) is not int or max_bytes <= 0:
            raise ValueError(f'потолок журнала — положительное целое байт, получено {max_bytes!r}')
        self._inbox = ConcurrentQueue('snapshots.journal.inbox')
        self._entries = collections.deque()
        self._seq = 0            # номер последней занумерованной записи (голова)
        self._weight = 0         # вес ленты (под KernelLock)
        self._floor = 0          # номер последней записи, отрезанной переполнением
        self._max_bytes = max_bytes
        self._active = Atomic(0)
        self._generation = Atomic(0)      # поколение приёма: поднимается выключением и очисткой
        self._inbox_weight = Atomic(0)    # вес входящих (любой поток)
        self._ghosts = Atomic(0)          # записи, отброшенные с головы входящих до нумерации
        self._overflows = 0
        self._overflowing = False         # полоса переполнений открыта (оповещение уже было)
        self._on_overflow = on_overflow

    # --- запись (любой поток) ---

    def activate(self, active):
        """Включить/выключить приём записей (есть ли живые контексты); выключение — новое поколение."""
        if not active:
            self._generation.increment()
        self._active.set(1 if active else 0)

    @property
    def is_active(self):
        return self._active.get() == 1

    def append(self, kind, data, weight, *, lose_readers=True):
        """Положить запись; вернуть исход `APPEND_*`: журнал выключен — запись никому не нужна; тяжелее потолка —
        уронена одна (с `lose_readers` — как призрак: читатели теряют базу, запись была частью их потока; без — тихо,
        потерю чинит владелец записи). Входящие сверх потолка отбрасываются с головы — призраками."""
        if self._active.get() != 1:
            return APPEND_INACTIVE
        if weight > self._max_bytes:
            if lose_readers:
                self._ghosts.increment()
            return APPEND_OVERSIZED
        generation = self._generation.get()          # до укладки: очистка между чтением и укладкой — чужое поколение
        self._inbox.enqueue((generation, kind, data, weight))
        total = self._inbox_weight.add(weight) + weight
        while total > self._max_bytes:
            found, item = self._inbox.try_dequeue()
            if not found:
                break                                 # входящие уже забрал `drain` — дальше ленту ограничит он
            self._inbox_weight.add(-item[3])
            self._ghosts.increment()
            total -= item[3]
        return APPEND_OK

    # --- чтение (под KernelLock) ---

    def drain(self):
        """Занумеровать накопленное; вернуть, было ли переполнение на этом шаге (призраки входящих или отрезок ленты)."""
        overflowed = False
        ghosts = self._ghosts.exchange(0)
        if ghosts:
            # Призраки старше всего, что лежит во входящих, и моложе ленты: пол встаёт за ними, лента до пола никому
            # не нужна (всякий, кому она была нужна, стоит ниже пола).
            self._seq += ghosts
            self._floor = self._seq
            self._entries.clear()
            self._weight = 0
            overflowed = True
        generation = self._generation.get()
        for item_generation, kind, data, weight in self._inbox.drain():
            self._inbox_weight.add(-weight)
            if item_generation != generation:
                continue                              # уложено после выключения: запись мира без читателей
            self._seq += 1
            self._entries.append(Entry(self._seq, kind, data, weight))
            self._weight += weight
        while self._weight > self._max_bytes and self._entries:
            dropped = self._entries.popleft()
            self._weight -= dropped.weight
            self._floor = dropped.seq
            overflowed = True
        if overflowed and not self._overflowing:
            self._overflowing = True
            self._overflows += 1
            if self._on_overflow is not None:
                self._on_overflow()
        elif not overflowed:
            self._overflowing = False
        return overflowed

    @property
    def head(self):
        """Номер последней занумерованной записи (после `drain`)."""
        return self._seq

    def lost(self, cursor):
        """Курсор ниже отрезанного переполнением: читателю не хватает записей — база потеряна."""
        return cursor < self._floor

    def read_from(self, cursor):
        """Записи с номерами больше курсора (лента после `drain`); потерянная база — ошибка читателя, не здесь."""
        if not self._entries or cursor >= self._seq:
            return ()
        first = self._entries[0].seq
        start = max(0, cursor - first + 1)
        if start == 0:
            return tuple(self._entries)
        out = []
        for index, entry in enumerate(self._entries):
            if index >= start:
                out.append(entry)
        return tuple(out)

    def trim(self, min_cursor):
        """Отрезать записи, прочитанные всеми (с номерами не больше самого отстающего курсора)."""
        entries = self._entries
        while entries and entries[0].seq <= min_cursor:
            self._weight -= entries.popleft().weight

    def clear(self):
        """Без живых контекстов: лента и входящие — в ноль (номера продолжаются), поколение поднято."""
        self._generation.increment()
        self._entries.clear()
        for *_rest, weight in self._inbox.drain():
            self._inbox_weight.add(-weight)
        self._ghosts.exchange(0)
        self._weight = 0
        self._overflowing = False

    @property
    def max_bytes(self):
        return self._max_bytes

    def state(self):
        return JournalState(len(self._entries) + self._inbox.size(), self._seq, self._floor,
                            self._weight + self._inbox_weight.get(), self._overflows)


__all__ = ['ChangeJournal', 'Departure', 'is_shell', 'Entry', 'JournalState', 'APPEND_OK', 'APPEND_INACTIVE', 'APPEND_OVERSIZED', 'ENTRY_ACTIVITY_CREATED', 'ENTRY_ACTIVITY_REMOVED',
           'ENTRY_MESSAGE_ADDED', 'ENTRY_MESSAGE_INSERTED', 'ENTRY_MESSAGE_REMOVED', 'ENTRY_MESSAGE_CHANGED',
           'ENTRY_META', 'ENTRY_GLOBAL', 'ENTRY_NOTIFICATION', 'ENTRY_PROCESS_APPEARED', 'ENTRY_PROCESS_DISAPPEARED',
           'ENTRY_CHILD_FRAME']
