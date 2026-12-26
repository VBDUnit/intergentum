# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд-хаос снятия с оракулом (хвост 1.15б по слову архитектора): жирные ленты агентов и комнаты редактируются —
добавления, вставки после якоря, удаления, добавки и вставки чанков, удаления чанков, замена содержимого, склейка
текстовых чанков, мета сообщений и активностей, рождение и смерть агентов, запись и удаление глобальных переменных
(ТЗ 1.15ж, пакет 1.9: оракул сравнивает и глобальные) — одновременно со снятием I- и P-кадров
двумя контекстами (с телами и без), синхронно и асинхронно, с принудительными I посреди потока.

Оракул. Мутаторы — корутины одной нити с ядром: каждая операция ядра и правка теневой модели мира идут без `await`
между ними, поэтому на момент атомарной фазы любого кадра тень точно равна миру. На каждый кадр тест накатывает его
записи на реплику (I — целиком, P — записями поверх) и сравнивает реплику с тенью, снятой перед снятием: живые
активности, их мета, ленты (идентификаторы сообщений, ID, атрибуты, точные данные и мета чанков, мета сообщений). Расхождение —
ошибка схлопывания, адресации или снимка, а не таймингов.

Потоки ОС. Два настоящих потока (обёртка слоя `sync`) безостановочно пишут в свои ленты и мету из чужих потоков —
тень за ними не ведётся (их правки не согласованы с нитью ядра), для них инварианты: ни одного исключения ни у
мутаторов, ни у снятия; каждый кадр разбирается; после останова потоков финальный I равен живому миру и их лент.
Числа стенда — из физики: 40 агентов × 40 сообщений дают тень в тысячи объектов, копируемую на каждый кадр за
миллисекунды; 2 Гц × 20 с × 2 контекста — под сотню кадров, из них I — каждый десятый у первого контекста и каждый тринадцатый такт у второго."""
import asyncio
import copy
import random
import sys
import time

from kernel.activities.model import KEEP_META
from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL, CARRIER_ACTIVITY, CARRIER_MESSAGE, CARRIER_CHUNK
from kernel.snapshots import BODIES_EMBED, BODIES_SKIP, FRAME_I, FRAME_P, records as fr
from sync.threads import spawn_thread
from tests.contract.kernel.block_manager._support import payload
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module
from tests.contract.kernel.structural_serialization._support import _StructuralMixin
from tests.contract.sync._support import deadline_sanity

AGENTS = 40
MESSAGES = 40
BATCH = 10
DURATION = 20.0
RATE = 2.0
I_INTERVAL = 10
MUTATORS = 4
THREADS = 2
MODULE = 'chaos'
BODIES = (payload(1992, seed=9), payload(1992, seed=10))
#: Чанки без меты, с подсказкой и расширением по умолчанию — склейка их всегда сливает.
TIMES = {'apply': 0.0, 'unpack': 0.0, 'view': 0.0, 'lock': 0.0, 'pack': 0.0, 'shadow_view': 0.0}
ALL_KINDS = frozenset(('add', 'insert_after', 'remove_message', 'append_chunk', 'insert_chunk', 'remove_chunk',
                       'replace_content', 'concatenate', 'message_meta', 'activity_meta', 'create_agent', 'delete_agent',
                       'via_room', 'global_set', 'global_delete'))
GLOBAL_NAMES = tuple(f'chaos_{index:04d}' for index in (1992, 905, 19, 92, 9, 5))
WORDS = ('альфа', 'бета', 'гамма', 'дельта', 'эпсилон', 'дзета', 'эта', 'тета', 'йота', 'каппа')


def _sig(chunk):
    """Ожидаемое содержимое строится по операциям. Реальные случайные ID сверяются отдельно."""
    if isinstance(chunk, TextChunk):
        kind, value = 't', chunk.text
    else:
        kind, value = 'b', (chunk.size, str(chunk.body_token[1]), bytes(chunk.try_read_all()))
    meta = {(k.area, k.name, k.owner): v for k, v in chunk.meta.pairs()}
    return kind, value, chunk.id.value, chunk.type_hint, chunk.extension, meta


def _pairs(meta_record):
    return {(area, name, owner): value for area, name, owner, value in fr.meta_pairs(meta_record)}


class Shadow:
    """Теневая модель мира: `activities[id] = {'kind', 'room', 'meta': {ключ: значение}, 'feed': [[mid, [sig…], meta]] | None}`."""

    def __init__(self):
        self.activities = {}
        self.owner_of = {}          # id сообщения → id активности-владельца ленты
        self.globals = {}           # глобальные переменные: имя → значение

    def add_activity(self, identifier, kind, room, feed=True):
        self.activities[identifier] = {'kind': kind, 'room': room, 'meta': {}, 'feed': [] if feed else None}

    def remove_activity(self, identifier):
        entry = self.activities.pop(identifier)
        for message in entry['feed'] or ():
            self.owner_of.pop(message[0], None)

    def feed(self, identifier):
        return self.activities[identifier]['feed']

    def message(self, identifier, message_id):
        for message in self.activities[identifier]['feed']:
            if message[0] == message_id:
                return message
        raise KeyError(message_id)

    def place(self, identifier, position, message_id, sigs, meta=None):
        entry = [message_id, list(sigs), dict(meta or {})]
        feed = self.feed(identifier)
        if position is None:
            feed.append(entry)
        else:
            feed.insert(position, entry)
        self.owner_of[message_id] = identifier

    def remove_message(self, identifier, message_id):
        feed = self.feed(identifier)
        feed[:] = [message for message in feed if message[0] != message_id]
        self.owner_of.pop(message_id, None)

    @staticmethod
    def merge_text(sigs, produced):
        out = []
        for sig in sigs:
            if sig[0] == 't' and out and out[-1][0] == 't':
                previous = out[-1]
                fresh = produced[len(out) - 1].id.value
                if fresh == sig[2]:
                    raise AssertionError('результат склейки унаследовал ID добавки')
                out[-1] = ('t', previous[1] + sig[1], fresh, *previous[3:])
            else:
                out.append(sig)
        return out

    def view(self, skip):
        """Сравнимый вид: живые активности без исключённых, ленты кортежами."""
        return {identifier: (entry['kind'], entry['room'], tuple(sorted(entry['meta'].items())),
                             None if entry['feed'] is None else tuple((m[0], tuple(m[1]), tuple(sorted(m[2].items())))
                                                                      for m in entry['feed']))
                for identifier, entry in self.activities.items() if identifier not in skip}


class Replica(Shadow):
    """Реплика по записям кадров: I — целиком, P — записями поверх."""

    def __init__(self):
        super().__init__()
        self.bodies = {}
        self.numbers = {}

    def _index_bodies(self, frame):
        # Номер живёт один кадр. Пропущенное тело берём через чанк, уже выданное — по знаку.
        self.numbers.clear()
        for deferred in frame.bodies:
            self.bodies[str(deferred.token)] = bytes(deferred.chunk.try_read_all())
        for record in frame.records:
            if record.label == fr.LABEL_BODY:
                _, number, token, form, data = record.fields
                if form == fr.BODY_PAYLOAD_BYTES:
                    self.bodies[token] = bytes(data)
                self.numbers[number] = token

    def _record_sig(self, record):
        fields = record.fields
        if record.label == fr.LABEL_TEXT_CHUNK:
            kind, value = 't', fields[4]
        else:
            token = self.numbers[fields[5]]
            kind, value = 'b', (fields[4], token, self.bodies[token])
        return kind, value, fields[1], fields[2], fields[3], _pairs(fields[-1])

    def load_i(self, frame):
        self._index_bodies(frame)
        self.activities.clear()
        self.owner_of.clear()
        self.globals.clear()
        for record in frame.records:
            if record.label == fr.LABEL_ACTIVITY:
                self._activity_record(record)
            elif record.label == fr.LABEL_GLOBAL_VAR:
                self.globals[record.fields[1]] = record.fields[2]

    def _activity_record(self, record):
        identifier, kind, room = record.fields[1], record.fields[2], record.fields[4]
        feed = fr.activity_feed(record)
        self.add_activity(identifier, kind, room, feed=feed is not None)
        self.activities[identifier]['meta'] = _pairs(fr.activity_meta(record))
        if feed is not None:
            for message in fr.feed_messages(feed):
                self._place_record(identifier, None, message)

    def _place_record(self, identifier, position, message):
        self.place(identifier, position, message.fields[1], [self._record_sig(c) for c in fr.message_chunks(message)],
                   _pairs(fr.message_meta(message)))

    def apply_p(self, frame):
        self._index_bodies(frame)
        for record in frame.records:
            label = record.label
            if label == fr.LABEL_ACTIVITY_CREATED:
                self._activity_record(fr.activity_of(record))
            elif label == fr.LABEL_ACTIVITY_REMOVED:
                if record.fields[1] in self.activities:
                    self.remove_activity(record.fields[1])
            elif label == fr.LABEL_MESSAGE_ADDED:
                self._place_record(record.fields[1], None, fr.message_of(record))
            elif label == fr.LABEL_MESSAGE_INSERTED:
                self._place_record(record.fields[1], record.fields[2], fr.message_of(record))
            elif label == fr.LABEL_MESSAGE_REMOVED:
                self.remove_message(record.fields[1], record.fields[2])
            elif label == fr.LABEL_MESSAGE_CHANGED:
                message = fr.message_of(record)
                entry = self.message(record.fields[1], message.fields[1])
                entry[1] = [self._record_sig(c) for c in fr.message_chunks(message)]
                entry[2] = _pairs(fr.message_meta(message))
            elif label == fr.LABEL_MESSAGE_APPENDED:
                entry = self.message(record.fields[1], record.fields[2])
                entry[1].extend(self._record_sig(c) for c in fr.appended_chunks(record))
            elif label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
                _v, activity_id, message_id, position, _chunk_id, addition, _meta_delta, after = record.fields
                entry = self.message(activity_id, message_id)
                kind, text, old, hint, ext, meta = entry[1][position]
                if old == _chunk_id:
                    raise AssertionError('продолжение не сменило ID')
                entry[1][position] = (kind, text + addition, _chunk_id, hint, ext, dict(meta))
                entry[1].extend(self._record_sig(c) for c in after)
            elif label == fr.LABEL_GLOBAL_SET:
                self.globals[record.fields[1]] = record.fields[2]
            elif label == fr.LABEL_GLOBAL_DELETED:
                self.globals.pop(record.fields[1], None)
            elif label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED):
                carrier_kind, carrier_id, area, name, owner = record.fields[1:6]
                key = (area, name, owner)
                if carrier_kind == CARRIER_ACTIVITY:
                    target = self.activities.get(carrier_id)
                    meta = target['meta'] if target is not None else None
                elif carrier_kind == CARRIER_MESSAGE:
                    owner_id = self.owner_of.get(carrier_id)
                    meta = self.message(owner_id, carrier_id)[2] if owner_id is not None else None
                else:
                    if carrier_kind == CARRIER_CHUNK:
                        for activity in self.activities.values():
                            for _, chunks, _ in activity['feed'] or ():
                                for chunk in chunks:
                                    if chunk[2] == carrier_id:
                                        if label == fr.LABEL_META_SET:
                                            chunk[5][key] = record.fields[6]
                                        else:
                                            chunk[5].pop(key, None)
                    continue
                if meta is None:
                    continue                                   # носитель уже снесён в этом же окне
                if label == fr.LABEL_META_SET:
                    meta[key] = record.fields[6]
                else:
                    meta.pop(key, None)


class ChaosOracleStandTest(_StructuralMixin, SnapshotsAsyncContractCase):
    def _text(self, rng, count=None):
        count = count if count is not None else rng.randint(1, 3)
        return tuple(TextChunk(rng.choice(WORDS) + ' ') for _ in range(count))

    def _mutate_once(self, kernel, shadow, rng, agents, room_id, root_id, state):
        acts = kernel.activities
        alive = [a for a in agents if a.value in shadow.activities]
        target = rng.choice(alive)
        feed_owner = target
        if rng.random() < 0.1:                                  # лента комнаты — через идентификатор комнаты
            target, feed_owner = room_id, root_id
            state['kinds'].add('via_room')
        feed = shadow.feed(feed_owner.value)
        roll = rng.random()
        with as_module(MODULE):
            if roll < 0.04:
                name = rng.choice(GLOBAL_NAMES)
                if rng.random() < 0.3 and name in shadow.globals:
                    state['kinds'].add('global_delete')
                    kernel.globals.kernel_global_delete_atomic(name)
                    del shadow.globals[name]
                else:
                    state['kinds'].add('global_set')
                    value = rng.choice((rng.randint(0, 1992), rng.choice(WORDS)))
                    kernel.globals.kernel_global_set_atomic(name, value)
                    shadow.globals[name] = value
            elif roll < 0.25 or not feed:
                state['kinds'].add('add')
                chunks = self._text(rng)
                if rng.random() < 0.05:
                    chunks += (self.hot_chunk(kernel, rng.choice(BODIES), extension='bin'),)
                message_id = acts.kernel_add_message_atomic(target, Message(chunks))
                shadow.place(feed_owner.value, None, message_id.value, [_sig(c) for c in chunks])
            elif roll < 0.35:
                state['kinds'].add('insert_after')
                anchor = rng.choice(feed)
                chunks = self._text(rng)
                message_id = acts.kernel_insert_message_after_atomic(target, _mid(kernel, feed_owner, anchor[0]),
                                                                     Message(chunks))
                position = [m[0] for m in feed].index(anchor[0]) + 1
                shadow.place(feed_owner.value, position, message_id.value, [_sig(c) for c in chunks])
            elif roll < 0.45:
                state['kinds'].add('remove_message')
                victim = rng.choice(feed)
                acts.kernel_remove_message_atomic(target, _mid(kernel, feed_owner, victim[0]))
                shadow.remove_message(feed_owner.value, victim[0])
            elif roll < 0.60:
                state['kinds'].add('append_chunk')
                entry = rng.choice(feed)
                chunk = self._text(rng, 1)[0]
                concatenate = rng.random() < 0.5
                acts.kernel_append_chunk_atomic(target, _mid(kernel, feed_owner, entry[0]), chunk, concatenate=concatenate)
                if concatenate and entry[1] and entry[1][-1][0] == 't':
                    before = entry[1][-1]
                    fresh = acts.kernel_get_message_atomic(target, _mid(kernel, feed_owner, entry[0])).chunks_non_atomic()
                    identifier = fresh[-1].id.value
                    self.assertNotEqual(before[2], identifier)
                    entry[1][-1] = ('t', before[1] + chunk.text, identifier, *before[3:])
                else:
                    entry[1].append(_sig(chunk))
            elif roll < 0.68:
                state['kinds'].add('insert_chunk')
                entry = rng.choice(feed)
                chunk = self._text(rng, 1)[0]
                index = rng.randint(0, len(entry[1]))
                acts.kernel_insert_chunk_at_atomic(target, _mid(kernel, feed_owner, entry[0]), index, chunk)
                entry[1].insert(index, _sig(chunk))
            elif roll < 0.74:
                state['kinds'].add('remove_chunk')
                entry = rng.choice([m for m in feed if len(m[1]) > 1] or feed)
                if len(entry[1]) > 1:
                    index = rng.randrange(len(entry[1]))
                    acts.kernel_remove_chunk_atomic(target, _mid(kernel, feed_owner, entry[0]), index)
                    del entry[1][index]
            elif roll < 0.80:
                state['kinds'].add('replace_content')
                entry = rng.choice(feed)
                chunks = self._text(rng)
                acts.kernel_replace_message_content_atomic(target, _mid(kernel, feed_owner, entry[0]), Message(chunks),
                                                           KEEP_META)
                entry[1] = [_sig(c) for c in chunks]
            elif roll < 0.84:
                state['kinds'].add('concatenate')
                entry = rng.choice(feed)
                acts.kernel_concatenate_text_chunks_atomic(target, _mid(kernel, feed_owner, entry[0]))
                fresh = acts.kernel_get_message_atomic(target, _mid(kernel, feed_owner, entry[0])).chunks_non_atomic()
                entry[1] = Shadow.merge_text(entry[1], fresh)
            elif roll < 0.92:
                state['kinds'].add('message_meta')
                entry = rng.choice(feed)
                meta = acts.kernel_get_message_atomic(target, _mid(kernel, feed_owner, entry[0])).meta
                name = rng.choice(('tag', 'score', 'flag'))
                area = AREA_GLOBAL if name == 'flag' else AREA_SEMILOCAL
                key = (area, name, None if area == AREA_GLOBAL else MODULE)
                if rng.random() < 0.3 and key in entry[2]:
                    meta.delete(area, name)
                    del entry[2][key]
                else:
                    value = rng.randint(0, 1992)
                    meta.set(area, name, value)
                    entry[2][key] = value
            elif roll < 0.96:
                state['kinds'].add('activity_meta')
                meta = acts.kernel_get_activity_meta_atomic(target)
                owner = feed_owner if target is not room_id else room_id    # мета комнаты — её собственная
                shadow_meta = shadow.activities[owner.value]['meta']
                key = (AREA_SEMILOCAL, 'mood', MODULE)
                if rng.random() < 0.3 and key in shadow_meta:
                    meta.delete(AREA_SEMILOCAL, 'mood')
                    del shadow_meta[key]
                else:
                    value = rng.choice(WORDS)
                    meta.set(AREA_SEMILOCAL, 'mood', value)
                    shadow_meta[key] = value
            elif roll < 0.98 or len(alive) <= AGENTS // 2:
                state['kinds'].add('create_agent')
                new_id = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
                agents.append(new_id)
                shadow.add_activity(new_id.value, 'agent', room_id.value)
            else:
                state['kinds'].add('delete_agent')
                victim = rng.choice(alive)
                acts.kernel_delete_activity_atomic(victim)
                shadow.remove_activity(victim.value)
        state['mutations'] += 1

    async def _mutator(self, kernel, shadow, seed, agents, room_id, root_id, stop, state):
        rng = random.Random(seed)
        while not stop.is_set():
            self._mutate_once(kernel, shadow, rng, agents, room_id, root_id, state)
            await asyncio.sleep(0.002)

    @staticmethod
    def _thread_body(kernel, agent_id, flag, counter):
        acts = kernel.activities
        index = 0
        with as_module('thread'):
            while flag[0]:
                message_id = acts.kernel_add_message_atomic(agent_id, Message((TextChunk(f'поток {index}'),)))
                if index % 3 == 0:
                    acts.kernel_get_message_atomic(agent_id, message_id).meta.set(AREA_SEMILOCAL, 'n', index)
                if index % 5 == 0:
                    acts.kernel_get_activity_meta_atomic(agent_id).set(AREA_SEMILOCAL, 'beat', index)
                index += 1
                counter[0] += 1
                time.sleep(0.003)

    def _check(self, context, frame, replica, expected, skip, label):
        shadow_view, shadow_globals = expected
        started = time.monotonic()
        if frame.kind == FRAME_I:
            replica.load_i(frame)
        else:
            replica.apply_p(frame)
        TIMES['apply'] += time.monotonic() - started
        started = time.monotonic()
        if frame.kind == FRAME_P and not frame.is_degenerate:
            self.unpack(frame.bytes)        # P разбирается стороной без ядра на каждом такте; I — финальный (разбор I в
        TIMES['unpack'] += time.monotonic() - started   # тысячи сообщений занимает секунды и голодом морит мутаторов)
        started = time.monotonic()
        got = replica.view(skip)
        TIMES['view'] += time.monotonic() - started
        TIMES['lock'] += frame.lock_seconds
        TIMES['pack'] += frame.pack_seconds
        if got != shadow_view:
            self._explain(got, shadow_view, label)
        self.assertEqual(replica.globals, shadow_globals, f'{label}: глобальные переменные реплики ≠ тени')

    def _explain(self, got, expected, label):
        for identifier in sorted(set(got) | set(expected)):
            if got.get(identifier) != expected.get(identifier):
                g, e = got.get(identifier), expected.get(identifier)
                if g is None or e is None:
                    self.fail(f'{label}: активность {identifier}: реплика {g is not None}, тень {e is not None}')
                for index, part in enumerate(('вид', 'комната', 'мета', 'лента')):
                    if g[index] != e[index]:
                        if part == 'лента':
                            gm = {m[0]: m for m in g[3]}
                            em = {m[0]: m for m in e[3]}
                            for mid in sorted(set(gm) | set(em)):
                                if gm.get(mid) != em.get(mid):
                                    self.fail(f'{label}: {identifier}: сообщение {mid}: реплика {gm.get(mid)} ≠ тень '
                                              f'{em.get(mid)}; порядок реплики {[m[0][-6:] for m in g[3]]}, '
                                              f'тени {[m[0][-6:] for m in e[3]]}')
                            self.fail(f'{label}: {identifier}: порядок ленты: реплика {[m[0][-6:] for m in g[3]]} ≠ '
                                      f'тень {[m[0][-6:] for m in e[3]]}')
                        self.fail(f'{label}: {identifier}: {part}: реплика {g[index]} ≠ тень {e[index]}')
        self.fail(f'{label}: расхождение без локализации')

    async def test_frames_under_chaos_replay_to_the_exact_world(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        shadow = Shadow()
        room_info = kernel.activities.kernel_get_activity_info_atomic(room_id)
        shadow.add_activity(room_id.value, 'room', room_info.room_id.value if room_info.room_id is not None else None,
                            feed=False)
        shadow.add_activity(root_id.value, kernel.activities.kernel_get_activity_info_atomic(root_id).kind, room_id.value)
        shadow.globals = dict(kernel.globals.kernel_global_get_pairs_atomic())
        agents = [self.agent(kernel, room_id) for _ in range(AGENTS)]
        rng = random.Random(0x1992)
        with as_module(MODULE):
            for agent_id in agents:
                shadow.add_activity(agent_id.value, 'agent', room_id.value)
                for start in range(0, MESSAGES, BATCH):
                    pairs = tuple((agent_id, Message(self._text(rng))) for _ in range(BATCH))
                    ids = kernel.activities.kernel_add_multi_messages_atomic(pairs)
                    for message_id, (_, message) in zip(ids, pairs):
                        shadow.place(agent_id.value, None, message_id.value, [_sig(c) for c in message.chunks_non_atomic()])
            left, right = (self.hot_chunk(kernel, data, extension='bin') for data in BODIES)
            self.assertNotEqual(BODIES[0], BODIES[1])
            self.assertEqual(left.size, right.size)
            left.meta.set(AREA_SEMILOCAL, 'marker', 1)
            for binary in ((left, right, left), (left,)):
                mid = kernel.activities.kernel_add_message_atomic(root_id, Message(binary))
                shadow.place(root_id.value, None, mid.value, [_sig(chunk) for chunk in binary])
        thread_agents = [self.agent(kernel, room_id) for _ in range(THREADS)]
        skip = {a.value for a in thread_agents}
        embed = self.context(kernel, bodies=BODIES_EMBED, i_frame_interval=I_INTERVAL)
        skipping = self.context(kernel, bodies=BODIES_SKIP)
        replicas = {embed: Replica(), skipping: Replica()}
        first = embed.capture_frame()
        self.assertEqual(first.kind, FRAME_I)
        replicas[embed].load_i(first)
        first.release()
        second = skipping.capture_frame()
        replicas[skipping].load_i(second)
        second.release()
        self.assertEqual(replicas[embed].view(skip), shadow.view(skip), 'стартовый I равен тени')
        self.assertEqual(replicas[embed].globals, shadow.globals, 'глобальные стартового I равны тени')
        stop = asyncio.Event()
        state = {'mutations': 0, 'kinds': set()}
        flag = [True]
        thread_counter = [0]
        mutators = [asyncio.ensure_future(self._mutator(kernel, shadow, 19920905 + seed, agents, room_id, root_id, stop, state))
                    for seed in range(MUTATORS)]
        threads = [spawn_thread(self._thread_body, sanity=deadline_sanity(), name=f'chaos-writer-{i}',
                                args=(kernel, agent_id, flag, thread_counter)) for i, agent_id in enumerate(thread_agents)]
        frames = {FRAME_I: 0, FRAME_P: 0}
        try:
            deadline = time.monotonic() + DURATION
            next_tick = time.monotonic()
            tick = 0
            while time.monotonic() < deadline:
                tick += 1
                next_tick += 1.0 / RATE
                for context in (embed, skipping):
                    started = time.monotonic()
                    expected = (shadow.view(skip), dict(shadow.globals))   # тень на момент атомарной фазы: между ней и вызовом нет await
                    TIMES['shadow_view'] += time.monotonic() - started
                    if tick % 13 == 0 and context is skipping:
                        tail, whole = await context.capture_i_frame_async()
                        for frame in (tail, whole):
                            if frame is not None:
                                frames[frame.kind] += 1
                                self._check(context, frame, replicas[context], expected, skip, f'такт {tick}, {frame.kind}')
                                frame.release()
                        continue
                    frame = context.capture_frame() if tick % 2 else await context.capture_frame_async()
                    frames[frame.kind] += 1
                    self._check(context, frame, replicas[context], expected, skip, f'такт {tick}, {frame.kind}')
                    frame.release()
                await asyncio.sleep(max(0.0, next_tick - time.monotonic()))
        finally:
            stop.set()
            flag[0] = False
            for task in mutators:
                task.cancel()
            results = await asyncio.gather(*mutators, return_exceptions=True)
            thread_results = await asyncio.gather(*(handle.result_async(deadline_sanity()) for handle in threads),
                                                  return_exceptions=True)     # из корутины — только асинхронный этаж
        for result in (*results, *thread_results):
            if isinstance(result, Exception) and not isinstance(result, asyncio.CancelledError):
                raise result
        final = embed.capture_i_frame()[1]
        frames[FRAME_I] += 1
        replicas[embed].load_i(final)
        self.assertGreater(len(self.unpack(final.bytes)), AGENTS, 'финальный I разбирается стороной без ядра')
        self.assertEqual(replicas[embed].view(skip), shadow.view(skip), 'финальный I равен тени')
        self.assertEqual(replicas[embed].globals, shadow.globals, 'глобальные финального I равны тени')
        for agent_id in thread_agents:
            live = [''.join(c.text for c in m.chunks_non_atomic())
                    for m in kernel.activities.kernel_get_feed_messages_non_atomic(agent_id)]
            self.assertEqual(self.feed_texts(self.activity_record(final, agent_id)), live, 'лента потока — как в мире')
        final.release()
        print(f'\n[stand chaos] мутаций {state["mutations"]} (+{thread_counter[0]} из потоков), кадров I {frames[FRAME_I]}, '
              f'P {frames[FRAME_P]}, агентов в конце {len(shadow.activities) - 2}; '
              f'время: {", ".join(f"{k} {v:.2f}" for k, v in TIMES.items())}', file=sys.stderr)
        # Нижние планки — не производительность, а полнота хаоса: на загруженной машине CI корутины-мутаторы делятся
        # временем с укладкой и разбором кадров, и число мутаций плавает в разы; инвариант — каждая операция над лентой
        # случилась не раз, потоки писали всё время.
        self.assertEqual(state['kinds'], ALL_KINDS, 'все виды операций над лентой случились')
        self.assertGreater(state['mutations'], 200)
        self.assertGreater(thread_counter[0], 100)
        self.assertGreaterEqual(frames[FRAME_I], 5)
        self.assert_no_warnings(kernel, allowed=('kernel.lock.long_hold', 'snapshots.slow_module_state'))


def _mid(kernel, activity_id, text):
    """Идентификатор сообщения по тексту тени: живой объект ленты знает свои id."""
    for message in kernel.activities.kernel_get_feed_messages_non_atomic(activity_id):
        if message.id.value == text:
            return message.id
    raise KeyError(text)
