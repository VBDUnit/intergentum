# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение фактов одной подготовленной позиции без регистрации сущностей в живом мире."""
from dataclasses import dataclass

from kernel.action_context import current_identity
from kernel.activities.search import search_ascending, trajectory
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import Identifier
from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL, MetaKey, split_value
from kernel.rules.errors import HistoricalFactsUnavailable


def _identifier(value):
    return None if value is None else Identifier.parse(value)


@dataclass(frozen=True, slots=True)
class _Card:
    kind: str
    activity_id: Identifier
    room_id: Identifier | None


@dataclass(frozen=True, slots=True)
class _Activity:
    id: Identifier
    kind: str
    room_id: Identifier | None
    lineage: tuple


class _Meta:
    __slots__ = ('_pairs',)

    def __init__(self, pairs):
        identity = current_identity()
        visible = []
        for area, name, owner, raw in pairs:
            if area == AREA_LOCAL and owner != identity:
                continue
            found, value, _ = split_value(raw)
            if found:
                visible.append((MetaKey(area, name, owner), value))
        self._pairs = tuple(visible)

    def __iter__(self):
        return iter(self._pairs)

    def find_visible(self, name):
        for area in (AREA_GLOBAL, AREA_SEMILOCAL, AREA_LOCAL):
            for key, value in self._pairs:
                if key.area == area and key.name == name.casefold():
                    return True, value
        return False, None


@dataclass(frozen=True, slots=True)
class _Message:
    id: Identifier
    author: Identifier | None
    meta: _Meta
    generation: int
    text: str

    @property
    def chunks(self):
        return (TextChunk(self.text),) if self.text else ()

    def chunks_non_atomic(self):
        return self.chunks


class Position:
    """Записи подготовлены читателем. Возвращаемые данные используются только для чтения."""
    __slots__ = ('_activities', '_globals', '_selection', '_removed')

    def __init__(self, value):
        self._activities = value['activities']
        self._globals = value['globals']
        self._selection = value['selection']
        self._removed = frozenset(value.get('removed', ()))

    def find_activity(self, activity_id):
        return self._lookup(activity_id)

    def find_ancestor(self, card):
        return self._lookup(card.activity_id, card.room_id)

    def _lookup(self, activity_id, room=None):
        activity = self._activities.get(activity_id.value)
        if activity is None:
            if activity_id.value in self._removed or self._selection is None or (room is not None and self._covers_room(room)):
                return None
            raise HistoricalFactsUnavailable(f'нет данных об активности {activity_id.value} в выборке')
        if not activity['alive']:
            return None
        return _Activity(activity_id, activity['kind'], _identifier(activity['room']),
                         tuple(_Card(kind, _identifier(identifier), _identifier(room_id))
                               for kind, identifier, room_id in activity['lineage']))

    def _covers_room(self, room_id):
        room = room_id.value
        seen = set()
        while room is not None and room not in seen:
            if room in self._selection:
                return True
            seen.add(room)
            record = self._activities.get(room)
            room = None if record is None else record['room']
        return False

    def _feed(self, activity):
        record = self._activities[activity.id.value]
        feed = record['feed']
        if feed is None and record['root'] is not None:
            root = self._activities.get(record['root'])
            feed = None if root is None else root['feed']
        if feed is None:
            raise HistoricalFactsUnavailable(f'лента {activity.id.value} отсутствует в позиции')
        return tuple(_Message(_identifier(message_id), _identifier(author), _Meta(meta), generation, text)
                     for message_id, author, meta, generation, text in feed)

    def collect_messages(self, activity_id, predicate, options):
        start = self._lookup(activity_id)
        if start is None:
            return ()
        activities = trajectory(start, options, self.find_ancestor)
        return search_ascending(activities, predicate, options, messages=self._feed, snapshot=lambda message: message)

    def global_pairs(self):
        return self._globals.items()

    def read_global(self, name):
        key = name.casefold()
        if key not in self._globals:
            raise HistoricalFactsUnavailable(f'в позиции нет глобальной переменной {name}')
        return self._globals[key]
