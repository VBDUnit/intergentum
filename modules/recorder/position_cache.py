# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кеш фактов для чтения: опоры — проверенные префиксы цепочки I/P."""
import hashlib
from collections import OrderedDict
from sys import getsizeof

from kernel.entities.identifiers import Identifier
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.record import Record
from sync.locks import Lock

from modules.recorder import reading, state


def _prefixes(frames, progress):
    """Ключ включает байты I и каждого P, в том числе пустого, с границами кадров."""
    digest = hashlib.sha256()
    for end, frame in enumerate(frames, 1):
        if progress is not None:
            progress.check_non_atomic()
        digest.update(len(frame).to_bytes(8, 'big'))
        digest.update(frame)
        if frame != EMPTY_MAGIC or end == len(frames):
            yield end, digest.digest()


def _size(values):
    """Оценка размера объектов Python, общие внутри блока считаются один раз."""
    pending, seen, size = list(values), set(), 0
    while pending:
        value = pending.pop()
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        size += getsizeof(value)
        if isinstance(value, dict):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, (tuple, list, set, frozenset)):
            pending.extend(value)
        elif isinstance(value, Record):
            pending.extend((value.label, value.fields))
        elif isinstance(value, Identifier):
            pending.append(value.value)
    return size


class PositionCache:
    """LRU для нескольких окон. Позиции разделяют неизменённые активности и каталог распознавателя."""

    def __init__(self, max_entries, max_bytes):
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._lock = Lock('recorder.position-cache')
        self._positions = OrderedDict()
        self._blocks = {}                   # id блока → (байты, сколько позиций его держит)
        self._bytes = 0

    def prepare(self, frames, *, progress=None):
        if not self._max_entries or not self._max_bytes:
            return reading.prepare_position_frames(frames, progress=progress)
        frames = tuple(frames)
        prefixes = tuple(_prefixes(frames, progress))
        start, previous = self._nearest(prefixes)
        left = prefixes[start - 1][0] if start else 0
        for right, key in prefixes[start:]:
            previous = reading.prepare_position_frames(frames[left:right], previous, progress=progress)
            previous = self._remember(key, previous)
            left = right
        return previous

    def _nearest(self, prefixes):
        with self._lock.held(state.alive):
            for index in range(len(prefixes) - 1, -1, -1):
                _, key = prefixes[index]
                if key in self._positions:
                    self._positions.move_to_end(key)
                    return index + 1, self._positions[key][0]
        return 0, None

    def _remember(self, key, position):
        activities, globals_ = position['activities'], position['globals']
        blocks = {id(value): value for value in (*activities.values(), *globals_.values(), position['recognizer'])}
        identities = tuple(blocks)
        metadata = tuple(value for name, value in position.items() if name not in ('activities', 'globals', 'recognizer'))
        own = (getsizeof(position) + getsizeof(activities) + getsizeof(globals_) + getsizeof(key) + getsizeof(identities)
               + _size((*activities.keys(), *globals_.keys(), *metadata)))
        with self._lock.held(state.alive):
            costs = {identity: self._blocks[identity][0] for identity in identities if identity in self._blocks}
        for identity, value in blocks.items():
            if identity not in costs:
                costs[identity] = _size((value,))
        if own + sum(costs.values()) > self._max_bytes:
            return position
        with self._lock.held(state.alive):
            if key in self._positions:
                self._positions.move_to_end(key)
                return self._positions[key][0]
            self._positions[key] = position, own, identities
            self._bytes += own
            for identity, amount in costs.items():
                cost, refs = self._blocks.get(identity, (amount, 0))
                self._blocks[identity] = cost, refs + 1
                if not refs:
                    self._bytes += cost
            while len(self._positions) > self._max_entries or self._bytes > self._max_bytes:
                self._evict()
        return position

    def _evict(self):
        _, (_, own, identities) = self._positions.popitem(last=False)
        self._bytes -= own
        for identity in identities:
            cost, refs = self._blocks[identity]
            if refs == 1:
                del self._blocks[identity]
                self._bytes -= cost
            else:
                self._blocks[identity] = cost, refs - 1
