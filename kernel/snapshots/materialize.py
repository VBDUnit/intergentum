# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Материализация снимка — фаза 1 загрузки (концепт 090 «Загрузка снимка»; арх 090 §6; ТЗ 1.15 §2.5; записка
`design_snapshots_and_world_lock.md` §8.2). Вне замка, асинхронно, мир не трогает: отказ оставляет его байт-в-байт.

Вход — байты I-кадра и хвоста P (объекты с полем `bytes` либо сами байты), коллекция тел «знак → байты | путь» и
параметры загрузки. Шаги: разворот каждого кадра (078; заголовок, версия), проверка цепочки, записи тел — контексту
восстановления, остальные записи — структурным слоем в живые сущности (сообщения, чанки, мета), карта переименования
при добавлении (коллизии по вердикту В-1), проверка внутренних ссылок; сообщения не склеиваются — чанки как в кадре
(решение владельца 03.11; `LoadParams.concatenate_text`). Результат
— `MaterializedWorld`: подготовленные записи активностей с живыми объектами, глобальные, состояния модулей и тулов,
счётчики таймаутов, хвост; вливается ровно один раз (`kernel_set_snapshot_long_atomic`).

Отложенные тела (`deferred`) разрешаются расширением контекста восстановления `SnapshotUnpackContext`: байты из
коллекции → блок из байт, путь → блок из файла (ссылка / копия / своп — решение менеджера блоков по его порогам),
знака нет, а кадр снят другим миром, до которого есть маршрут (ТЗ 1.15е §2.8; снятие п.34) → чанк с телом у
того мира: блок с удалённой подложкой, окна — запросами `chunks.read_window` владельцу (`CHUNK_WINDOW_REQUEST`);
иначе → по параметру `LoadParams.missing_body`, а без него — по настройке `snapshot_missing_body`: `refuse` —
знаки копятся, в конце — `SnapshotBodiesMissingError` с перечнем; `corrupted` — файл из записи есть → блок из него,
иначе блок не больше шапки с текстом о проблеме, помеченный ошибочным (вердикт В-3).

Матрёшка (1.15д; ТЗ §1 п.33, п.35; записка §9.4): оболочки удалённых комнат (процесс, контейнер) подготавливаются
без корневой — она живёт в ребёнке; записи «вложенный кадр» собираются в **линии детей** по id комнаты — последний
I ребёнка в диапазоне «I родителя + хвост» и P после него (`child_lines`); исходные байты кадров и коллекция тел
запоминаются (`frames`, `bodies_collection`) — ими родитель заказывает ребёнка.
"""
import dataclasses
import datetime
from collections import Counter

from kernel.acts import names as act_names
from kernel.blocks.model import COLD
from kernel.channels.errors import ReplyError, RequestDeadlineError
from kernel.channels.scopes import SCOPE_WORLD
from kernel.entities.activity import AGENT, ISOLATION_LOCAL, ROOM, ROOM_CLASSES, TOOL, AgentCard, ToolCard
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import KINDS, ChunkId, Identifier, IdentifierError, custom_tail, new_identifier_with_custom_tail
from kernel.action_context import acting_as_kernel_scope
from kernel.entities.meta import CARRIER_ACTIVITY, CARRIER_CHUNK, Meta
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.record import Record
from kernel.serialization.structural.context import KernelUnpackContext
from kernel.serialization.structural.registry import PackNeedsAsyncError
from kernel.serialization.structural.kinds import AUTHOR_ACTIVITY, LABEL_BODY, LABEL_MESSAGE, unpack_meta
from kernel.snapshots import records as fr
from kernel.snapshots.capture import STATE_I, STATE_P
from kernel.snapshots.model import (FRAME_I, FRAME_P, LOAD_ADD, MISSING_BODY_CORRUPTED, MISSING_BODY_REFUSE,
                                    SnapshotBodiesMissingError, SnapshotChainError, SnapshotLoadError,
                                    SnapshotReferenceError, SnapshotVersionError)
from kernel.snapshots.settings import LoadParams

#: Вид запроса окна тела чанка у мира-владельца (ТЗ 1.15е §2.8): `payload = {chunk, offset, size}`, охват `world`,
#: ответ — байты окна; обработчик — у подсистемы снимков владельца (`KernelSnapshotManager`).
CHUNK_WINDOW_REQUEST = 'chunks.read_window'
KEY_CHUNK = 'chunk'
KEY_OFFSET = 'offset'
KEY_SIZE = 'size'

#: Метки хвоста о сообщениях ленты: адресуют активность первым полем после версии (id → проверка ссылок и
#: переименование; накат — `SnapshotLoader._replay_message`).
TAIL_MESSAGE_LABELS = frozenset((fr.LABEL_MESSAGE_ADDED, fr.LABEL_MESSAGE_INSERTED, fr.LABEL_MESSAGE_REMOVED,
                                 fr.LABEL_MESSAGE_CHANGED, fr.LABEL_MESSAGE_APPENDED, fr.LABEL_MESSAGE_TEXT_EXTENDED))
#: Записи кадра, которые не состояние мира: в материализацию не входят (оповещения, процессы, факты).
_SKIPPED_LABELS = frozenset((fr.LABEL_NOTIFICATION, fr.LABEL_PROCESS, fr.LABEL_FACT, fr.LABEL_PROCESS_APPEARED,
                             fr.LABEL_PROCESS_DISAPPEARED))


@dataclasses.dataclass(frozen=True, slots=True)
class PreparedActivity:
    """Запись активности снимка, готовая к вливанию: идентификаторы объектами, карточки родословной объектами,
    пары меты с владельцами, кортеж живых сообщений ленты (`None` у комнаты: лента комнаты — у корневой)."""

    identifier: Identifier
    kind: str
    emitter_id: Identifier | None
    room_id: Identifier | None
    tool_name: str | None
    tool_owner: str | None
    arguments: tuple
    launch_checked: bool
    created: datetime.datetime | None
    lineage: tuple
    is_root: bool
    meta_pairs: tuple
    messages: tuple | None
    root_id: Identifier | None
    isolation: str | None
    shell_state: str | None = None


#: Запись хвоста P после материализации: метка и поля (у `ACTIVITY_CREATED` единственное поле — `PreparedActivity`).
@dataclasses.dataclass(frozen=True, slots=True)
class TailEntry:
    label: int
    fields: tuple
    # Вхождение после разрыва могло измениться вне ленты. Решение о восстановлении
    # принимает вливание по фактическим вхождениям на этом шаге.
    returning: tuple = ()


class MaterializedWorld:
    """Итог фазы 1 (неизменяемый снаружи; `consumed` взводит фаза 2 — живые сообщения и мета второй раз не лягут)."""

    __slots__ = ('header', 'params', 'activities', 'globals', 'module_states', 'tool_states', 'timeout_ticks',
                 'tail', 'renames', 'bodies', 'missing_bodies', 'frames', 'bodies_collection', 'child_lines', 'main_room',
                 '_consumed', 'chunk_aliases')

    def __init__(self, header, params, activities, globals_, module_states, tool_states, timeout_ticks, tail, renames,
                 bodies, missing_bodies, frames=(), bodies_collection=None, child_lines=None, main_room=None, chunk_aliases=None):
        self.header = header
        #: Главная комната мира по заголовку последнего кадра цепочки (id текстом с учётом переименований; `None` —
        #: главной нет). Кадр с выборкой называет её и тогда, когда её самой в кадре нет: загрузка с замещением ставит
        #: главной её, если она среди влитых, иначе первую влитую комнату без эмиттера.
        self.main_room = main_room
        self.params = params
        #: Исходные байты кадров (I, затем хвост P) и коллекция тел как даны: ими заказывается ребёнок (записка §9.4).
        self.frames = tuple(frames)
        self.bodies_collection = None if bodies_collection is None else dict(bodies_collection)
        #: Линии детей: `{id комнаты (текст): (байты последнего I ребёнка, (байты P после него, …))}`.
        self.child_lines = dict(child_lines or {})
        self.activities = tuple(activities)
        self.globals = tuple(globals_)
        self.module_states = dict(module_states)
        self.tool_states = dict(tool_states)
        self.timeout_ticks = dict(timeout_ticks)
        self.tail = tuple(tail)
        self.renames = dict(renames)
        self.bodies = int(bodies)
        self.missing_bodies = tuple(missing_bodies)
        self.chunk_aliases = chunk_aliases or {}
        self._consumed = False

    @property
    def consumed(self):
        return self._consumed

    def consume(self):
        """Отметить вливание; повторное — ложь (вызывающий отказывает `MaterializedConsumedError`)."""
        if self._consumed:
            return False
        self._consumed = True
        return True

    @property
    def tail_frames(self):
        return len(self.tail)

    def __repr__(self):
        return (f'MaterializedWorld(activities={len(self.activities)}, tail_frames={len(self.tail)}, '
                f'renames={len(self.renames)}, consumed={self._consumed})')


# --- контекст восстановления с коллекцией тел ------------------------------------------------------------------------

class SnapshotUnpackContext(KernelUnpackContext):
    """Получатель с ядром плюс коллекция тел, политика недостающих (записка §8.2 шаг 3) и мир-владелец кадра
    (`owner` — идентичность мира из заголовка кадра, `None` — кадр свой): тело, которого нет в коллекции, при живом
    маршруте к владельцу читается у него окнами (ТЗ 1.15е §2.8)."""

    def __init__(self, kernel, bodies, policy, missing, notify, owner=None, *, identities=None):
        super().__init__(kernel)
        self._collection = bodies if bodies is not None else {}
        self._policy = policy
        self._missing = missing
        self._notify = notify
        self._owner = owner
        self._exists = kernel.acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_EXISTS_ACT_NAME))
        self.created = 0
        self._identities = identities if identities is not None else _ChunkIdentities()
        self.returning = {}

    def _signature(self, record):
        # Знак блока стабилен между кадрами, локальный номер тела — нет.
        if record.label == fr.LABEL_BINARY_CHUNK_BODY_REF:
            number = record.fields[5]
            token = self.body_token(number)
            body = ('token', token) if token is not None else self.body(number, record.fields[1])
            return record.label, record.fields[2:5], body
        return record.label, record.fields[2:-1]

    def known_chunk(self, record):
        if len(record.fields) < 2 or not isinstance(record.fields[1], str):
            return None
        found = self._identities.full.get(record.fields[1])
        if found is None:
            return None
        chunk, signature = found
        if signature != self._signature(record):
            raise SnapshotReferenceError(f'неоднозначный ID чанка {record.fields[1]}: разные содержимые')
        self.returning[chunk.id] = (chunk, unpack_meta(record.fields[-1], self))
        return chunk

    def remember_chunk(self, record, chunk):
        if chunk.identifier_generated:
            self._identities.full[chunk.id.value] = chunk, self._signature(record)
            if chunk.id.value in self._identities.extensions:
                self.returning[chunk.id] = (chunk, unpack_meta(record.fields[-1], self))
        return chunk

    def configuration_non_atomic(self):
        return dict(kernel=self._kernel, bodies=self._collection, policy=self._policy, missing=self._missing,
                    notify=self._notify, owner=self._owner)

    def _from_bytes(self, data, deferred, hint, extension, identifier):
        self.created += 1
        return self._kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            bytes(data), type_hint=hint, extension=extension, want_cold=deferred.temperature == COLD)

    async def _from_file(self, path, deferred, hint, extension, identifier):
        self.created += 1
        return await self._kernel.activities.kernel_create_binary_chunk_from_file_async(
            path, type_hint=hint, extension=extension, want_cold=deferred.temperature == COLD)

    def _absent(self, deferred, hint, extension, identifier):
        """Тела нет нигде: знак — в перечень; чанк с телом не больше шапки блока — текст о проблеме (знак, исходный
        размер, расположение, путь, причина), блок помечен ошибочным (вердикт В-3)."""
        self._missing.append(deferred.token)
        reason = (f'тело {deferred.token} из {deferred.size} байт отсутствовало при загрузке снимка: расположение '
                 f'{deferred.placement}, путь {deferred.path}, причина отложенности {deferred.reason}')
        if self._policy == MISSING_BODY_REFUSE:
            # Фаза всё равно откажет перечнем отсутствующих (snap-17): блок-заглушка и WARNING `blocks.corrupted` на
            # каждое тело были бы шумом и мусором до сборщика — место чанка держит текст без блока.
            return TextChunk(reason)
        return self.make_corrupted_stub(reason, hint, extension, identifier)

    def _owner_reachable(self, identifier):
        """Кадр чужого мира, чанк с идентификатором, маршрут к владельцу есть — тело можно читать у него."""
        return (self._owner is not None and identifier is not None
                and self._kernel.channels.route(self._owner) is not None)

    async def _from_remote(self, deferred, hint, extension, identifier, name):
        """Чанк с телом у мира-владельца: окна — запросами `chunks.read_window` адресно владельцу; владелец молчит,
        маршрута нет или в ответе ошибка — исключение в источнике, менеджер блоков делает блок ошибочным."""
        kernel = self._kernel
        owner = self._owner
        chunk_text = identifier.value

        async def fetch(offset, size):
            outcome = await kernel.channels.kernel_request_async(
                CHUNK_WINDOW_REQUEST, {KEY_CHUNK: chunk_text, KEY_OFFSET: offset, KEY_SIZE: size},
                scope=SCOPE_WORLD, target=owner)
            if owner not in outcome.replies:
                raise RequestDeadlineError(f'мир-владелец {owner} не ответил на окно {offset}+{size} тела {chunk_text}')
            answer = outcome.replies[owner]
            if isinstance(answer, ReplyError):
                raise answer
            return answer
        self.created += 1
        return await kernel.activities.kernel_create_binary_chunk_from_remote_async(
            deferred.size, deferred.head, fetch, name=f'{chunk_text}@{owner}', type_hint=hint, extension=extension)

    def make_binary_deferred(self, deferred, hint, extension, identifier, name):
        source = self._collection.get(deferred.token)
        if isinstance(source, (bytes, bytearray, memoryview)):
            return self._from_bytes(source, deferred, hint, extension, identifier)
        if isinstance(source, str):
            raise PackNeedsAsyncError(f'чанк {name}: тело {deferred.token} лежит файлом — материализация асинхронна')
        if source is not None:
            raise TypeError(f'коллекция тел: у знака {deferred.token} ожидаются байты или путь, '
                            f'получено {type(source).__name__}')
        if self._owner_reachable(identifier):
            raise PackNeedsAsyncError(f'чанк {name}: тело {deferred.token} у мира {self._owner} — материализация асинхронна')
        if self._policy == MISSING_BODY_CORRUPTED and deferred.path:
            raise PackNeedsAsyncError(f'чанк {name}: проверка файла {deferred.path} из записи — асинхронна')
        return self._absent(deferred, hint, extension, identifier)

    async def make_binary_deferred_async(self, deferred, hint, extension, identifier, name):
        source = self._collection.get(deferred.token)
        if isinstance(source, str):
            return await self._from_file(source, deferred, hint, extension, identifier)
        if source is None and self._owner_reachable(identifier):
            return await self._from_remote(deferred, hint, extension, identifier, name)
        if source is None and self._policy == MISSING_BODY_CORRUPTED and deferred.path:
            if (await self._exists.run_async(deferred.path)).value:
                # Отпечаток не сошёлся — менеджер блоков пометит блок ошибочным сам (канон 010).
                return await self._from_file(deferred.path, deferred, hint, extension, identifier)
            return self._absent(deferred, hint, extension, identifier)
        return self.make_binary_deferred(deferred, hint, extension, identifier, name)


# --- разбор кадров -------------------------------------------------------------------------------------------------

def _frame_bytes(frame, what):
    data = getattr(frame, 'bytes', frame)
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f'{what}: кадр — объект с полем bytes либо байты, получено {type(frame).__name__}')
    return bytes(data)


def _parse_frame(data, what):
    """Байты → `(заголовок | None, значения после заголовка)`; вырожденный P — `(None, ())`."""
    if data == EMPTY_MAGIC:
        return None, ()
    values, offset = kernel_deserialize_non_atomic(data)
    if offset != len(data):
        raise SnapshotLoadError(f'{what}: за блоком кадра {len(data) - offset} лишних байт')
    if not values:
        raise SnapshotLoadError(f'{what}: в кадре нет записей')
    try:
        header = fr.parse_header(values[0])
    except ValueError as error:
        raise SnapshotVersionError(f'{what}: {error}') from None
    for value in values[1:]:
        if isinstance(value, Record) and value.label in fr.FRAME_LABELS and value.label != LABEL_BODY:
            if not value.fields or value.fields[0] != fr.VERSION:
                raise SnapshotVersionError(f'{what}: запись 0x{value.label:04X} версии '
                                           f'{value.fields[0] if value.fields else None!r} (знаю {fr.VERSION})')
    return header, tuple(values[1:])


def _check_chain(parsed):
    """Первый — I; у каждого P база равна номеру предыдущего кадра; вырожденный P номер не несёт — считается
    следующим по порядку."""
    header, _ = parsed[0]
    if header is None or header.kind != FRAME_I:
        raise SnapshotChainError('цепочка кадров начинается с I-кадра, получен '
                                 + ('вырожденный P' if header is None else f'кадр {header.kind}'))
    expected = header.number
    for index, (tail_header, _) in enumerate(parsed[1:], 1):
        if tail_header is None:
            expected += 1
            continue
        if tail_header.kind != FRAME_P:
            raise SnapshotChainError(f'кадр №{index} хвоста — {tail_header.kind}, ожидается P')
        if tail_header.base != expected:
            raise SnapshotChainError(f'кадр P №{tail_header.number} (№{index} хвоста) продолжает кадр '
                                     f'{tail_header.base}, а предыдущий — {expected}')
        expected = tail_header.number


def _identifier(text, what):
    """Идентификатор из текста записи — вид по префиксу (как у авторов сообщений в структурном слое)."""
    if text is None:
        return None
    kind = KINDS.get(text.split('_', 1)[0]) if isinstance(text, str) else None
    if kind is None:
        raise SnapshotReferenceError(f'{what}: идентификатор {text!r} неизвестного вида')
    try:
        return kind(text)
    except IdentifierError as error:
        raise SnapshotReferenceError(f'{what}: идентификатор {text!r} негоден: {error}') from None


# --- карта переименования (вердикт В-1; записка §8.2 шаг 7) ------------------------------------------------------------

def _activity_records(parsed):
    """Записи активностей всех кадров: `(id, вид, время создания)` из I и из `ACTIVITY_CREATED` хвоста."""
    out = []
    for header, values in parsed:
        for value in values:
            if not isinstance(value, Record):
                continue
            record = value
            if record.label == fr.LABEL_ACTIVITY_CREATED:
                record = fr.activity_of(record)
            if isinstance(record, Record) and record.label == fr.LABEL_ACTIVITY:
                out.append((record.fields[1], record.fields[2], record.fields[9]))
    return out


def _rename_map(kernel, notify, parsed):
    """Занятые в живом мире идентификаторы, не тождественные (вид и время создания разошлись), → новые того же вида."""
    renames = {}
    for text, kind, created in _activity_records(parsed):
        if text in renames:
            continue
        identifier = _identifier(text, 'запись активности')
        live = kernel.activities.kernel_find_activity_atomic(identifier)
        if live is None or (live.kind == kind and live.created == created):
            continue
        fresh = type(identifier).generate()
        renames[text] = fresh
        notify(SEVERITY_WARNING, 'snapshots.id_renamed',
               f'идентификатор {text} из снимка занят в мире другой активностью ({live.kind}, создана '
               f'{live.created}) — в мир входит как {fresh.value}')
    return renames


_CHUNK_LABELS = frozenset((fr.LABEL_TEXT_CHUNK, fr.LABEL_BINARY_CHUNK_BODY_REF,
                            fr.LABEL_BINARY_CHUNK_FILE, fr.LABEL_BINARY_CHUNK_INLINE))


def _chunk_renames(kernel, parsed):
    """Только добавление в населённый мир. По одному новому ID на все вхождения в данной цепочке."""
    occupied = {chunk.id.value for act in kernel.activities.kernel_get_all_activities_atomic()
                for message in act.feed.messages_non_atomic() for chunk in message.chunks_non_atomic()
                if chunk.identifier_generated}
    changes = {}
    if not occupied:
        return changes

    def visit(value):
        if isinstance(value, (tuple, list)):
            for child in value:
                visit(child)
        elif isinstance(value, Record):
            if value.label in _CHUNK_LABELS or value.label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
                old = value.fields[4 if value.label == fr.LABEL_MESSAGE_TEXT_EXTENDED else 1]
                if old in occupied and old not in changes:
                    tail = custom_tail(ChunkId(old))
                    changes[old] = ChunkId.generate() if tail is None else new_identifier_with_custom_tail(ChunkId, tail)
            if value.label not in _CHUNK_LABELS and value.label not in (fr.LABEL_CHILD_FRAME, LABEL_BODY, fr.LABEL_META):
                visit(value.fields)
    for _, values in parsed:
        visit(values)
    return changes


def _renamed(value, mapping):
    """Согласованная замена идентификаторов активностей по всем полям формата (значения меты не трогаются)."""
    if not mapping:
        return value
    if isinstance(value, tuple):
        return tuple(_renamed(item, mapping) for item in value)
    if not isinstance(value, Record):
        return value
    label, fields = value.label, list(value.fields)

    def swap(index):
        fields[index] = mapping.get(fields[index], fields[index])
    if label in _CHUNK_LABELS:
        swap(1)
    elif label == fr.LABEL_ACTIVITY:
        swap(1)
        fields[7] = _renamed(fields[7], mapping)
        swap(3)
        swap(4)
        swap(14)
        fields[10] = _renamed(fields[10], mapping)
        fields[13] = _renamed(fields[13], mapping)
    elif label == fr.LABEL_LINEAGE_CARD:
        swap(2)
        swap(3)
    elif label == fr.LABEL_FEED:
        fields[2] = _renamed(fields[2], mapping)
    elif label == LABEL_MESSAGE:
        fields[7] = _renamed(fields[7], mapping)
        if fields[2] == AUTHOR_ACTIVITY:
            swap(3)
    elif label == fr.LABEL_ACTIVITY_CREATED:
        fields[1] = _renamed(fields[1], mapping)
    elif label == fr.LABEL_ACTIVITY_REMOVED:
        swap(1)
        swap(3)
    elif label in TAIL_MESSAGE_LABELS:
        swap(1)
        if label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
            swap(4)
        fields[2:] = [_renamed(item, mapping) for item in fields[2:]]
    elif label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED):
        if fields[1] in (CARRIER_ACTIVITY, CARRIER_CHUNK):
            swap(2)
    elif label == fr.LABEL_TOOL_STATE:
        swap(1)
    elif label == fr.LABEL_KERNEL_STATE:
        fields[1] = tuple((mapping.get(text, text), ticks) for text, ticks in fields[1])
    elif label == fr.LABEL_CHILD_FRAME:
        swap(1)
    else:
        return value
    return Record(label, tuple(fields))


# --- подготовка записей ---------------------------------------------------------------------------------------------

def _card(record):
    if not isinstance(record, Record) or record.label != fr.LABEL_LINEAGE_CARD:
        raise SnapshotReferenceError(f'карточка родословной — запись 0x{fr.LABEL_LINEAGE_CARD:04X}, получено {record!r:.60}')
    _version, kind, activity_id, room_id, tool_name = record.fields
    what = 'карточка родословной'
    if kind == AGENT:
        return AgentCard(_identifier(activity_id, what), _identifier(room_id, what))
    return ToolCard(_identifier(activity_id, what), _identifier(room_id, what), tool_name, kind == ROOM)


def _meta_pairs(meta):
    if isinstance(meta, Meta):
        with acting_as_kernel_scope('snapshots.materialize_meta'):
            return tuple((key.area, key.name, key.owner, value) for key, value in meta.all_pairs_raw())
    return tuple(tuple(entry) for entry in fr.meta_pairs(meta))


def _prepare(record):
    """Распакованная запись активности → `PreparedActivity`."""
    if not isinstance(record, Record) or record.label != fr.LABEL_ACTIVITY or len(record.fields) != fr.ACTIVITY_FIELDS:
        raise SnapshotReferenceError(f'запись активности не по форме: {record!r:.80}')
    (_version, identifier, kind, emitter, room, tool_name, tool_owner, arguments, launch_checked, created, lineage,
     is_root, meta, feed, root_id, isolation, shell_state) = record.fields
    what = f'активность {identifier}'
    if kind not in (AGENT, TOOL, ROOM):
        raise SnapshotReferenceError(f'{what}: вид {kind!r} не существует')
    messages = None
    if feed is not None:
        messages = tuple(fr.feed_messages(feed))
    return PreparedActivity(_identifier(identifier, what), kind, _identifier(emitter, what), _identifier(room, what),
                            tool_name, tool_owner, tuple(arguments), bool(launch_checked), created,
                            tuple(_card(card) for card in lineage), bool(is_root), _meta_pairs(meta), messages,
                            _identifier(root_id, what), isolation, shell_state)


def _warn_chunks_without_id(notify, activities):
    """Чанк ленты без id в кадре (ТЗ 1.15ж, пакет 6.8; вердикт 7.3(а)): у живого мира id чанка рождается входом в
    ленту, без id чанк приезжает только со стороны без ядра — WARNING; id ему родит генератор при вливании."""
    count, where = 0, []
    for activity in activities:
        for message in activity.messages or ():
            orphans = sum(1 for chunk in message.chunks_non_atomic() if not chunk.identifier_generated)
            if orphans:
                count += orphans
                where.append(f'{activity.identifier.value}/{message.id.value}')
    if count:
        notify(SEVERITY_WARNING, 'snapshots.chunk_without_id',
               f'в кадре {count} чанк(ов) ленты без id (сообщения {where[:5]}): id родит генератор при вливании')


class _ChunkIdentities:
    """Одна таблица на загрузку мира. Номера тел локальны для кадра, ID чанков — для всей цепочки.

    Полная запись и дописывание могут встретиться в любом порядке, даже в одной записи (чанки после
    дописанного). Только после разбора всего хвоста известно, какие результаты имеют несколько описаний.
    """

    def __init__(self):
        self.full = {}              # ID → (экземпляр, неизменяемые поля полной записи)
        self.extensions = Counter()

    def resolve(self, activities, tail):
        """Проверить общие результаты до вливания. Для обычного потока остаются только добавки."""
        aliases = {key: self.full[key][0] if key in self.full else None
                   for key, count in self.extensions.items() if count > 1 or key in self.full}
        if not aliases:
            return {}

        # Нужны позиции только в сообщениях, из которых получены общие результаты. Мета здесь не
        # участвует: её читают у живого источника при накате соответствующей записи, в порядке журнала.
        targets = {entry.fields[:2] for frame in tail for entry in frame
                   if entry.label == fr.LABEL_MESSAGE_TEXT_EXTENDED and entry.fields[3].value in aliases}
        messages = {}

        def remember(activity_id, message):
            if message.identifier_generated and (activity_id, message.id) in targets:
                messages[activity_id, message.id] = (list(message.chunks_non_atomic()), {})

        for activity in activities:
            for message in activity.messages or ():
                remember(activity.identifier, message)
        for frame in tail:
            for entry in frame:
                label, fields = entry.label, entry.fields
                if label == fr.LABEL_ACTIVITY_CREATED:
                    for message in fields[0].messages or ():
                        remember(fields[0].identifier, message)
                elif label in (fr.LABEL_MESSAGE_ADDED, fr.LABEL_MESSAGE_INSERTED, fr.LABEL_MESSAGE_CHANGED):
                    remember(fields[0], fields[-1])
                elif label == fr.LABEL_MESSAGE_REMOVED:
                    messages.pop(fields[:2], None)
                elif label in (fr.LABEL_MESSAGE_APPENDED, fr.LABEL_MESSAGE_TEXT_EXTENDED) and fields[:2] in targets:
                    if fields[:2] not in messages:
                        raise SnapshotReferenceError(f'в снимке нет сообщения {fields[1]} для добавки')
                    chunks, suffixes = messages[fields[:2]]
                    if label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
                        self._extend(chunks, suffixes, fields, aliases)
                    chunks.extend(fields[-1])
        return aliases

    @staticmethod
    def _extend(chunks, suffixes, fields, aliases):
        _, message_id, position, identifier, addition, _, _ = fields
        if (type(position) is not int or not 0 <= position < len(chunks)
                or not isinstance(chunks[position], TextChunk)):
            raise SnapshotReferenceError(f'сообщение {message_id}: дописывание вне текстового чанка')
        # Храним ссылки на порции, без копий растущих префиксов. В точке сопоставления общий
        # экземпляр становится новой базой: исходный текст не придётся собирать повторно.
        parts = suffixes.setdefault(position, [])
        parts.append(addition)
        if identifier.value not in aliases:
            return
        source = chunks[position]
        text = ''.join((source.text, *parts))
        shared = aliases[identifier.value]
        if shared is None:
            # Несколько дописываний с одним результатом и ни одной полной записи.
            shared = TextChunk(text, type_hint=source.type_hint, extension=source.extension)
            with acting_as_kernel_scope('snapshots.materialize_extension'):
                shared._restore_chunk_id(identifier)
            aliases[identifier.value] = shared
        elif (not isinstance(shared, TextChunk) or shared.text != text or shared.type_hint != source.type_hint
              or shared.extension != source.extension):
            raise SnapshotReferenceError(f'неоднозначный ID чанка {identifier.value}: разные содержимые')
        chunks[position] = shared
        parts.clear()


def _check_references(activities, tail):
    """Комната у не-комнаты — в кадре; у локальной комнаты корневая — в кадре и корневая именно этой комнаты; у
    удалённой (процесс, контейнер) корневой в кадре нет — она живёт в ребёнке (ТЗ 1.15 §1 п.33), есть только её id;
    эмиттер и родительская комната комнаты вне кадра — верхний уровень (снимок выборки); адреса хвоста — активности
    кадра или рождённые ранее в хвосте."""
    known = {activity.identifier: activity for activity in activities}
    broken = []
    prepared = []
    for activity in activities:
        if activity.kind == ROOM:
            if activity.isolation not in ROOM_CLASSES:
                raise SnapshotReferenceError(f'комната {activity.identifier.value} из снимка — режим изоляции '
                                             f'«{activity.isolation}» неизвестен')
            root = known.get(activity.root_id)
            if activity.isolation == ISOLATION_LOCAL:
                if root is None or root.room_id != activity.identifier or root.emitter_id != activity.identifier:
                    broken.append(f'комната {activity.identifier.value}: корневой {activity.root_id} в кадре нет')
            elif activity.root_id is None:
                broken.append(f'оболочка {activity.identifier.value}: идентификатора корневой нет')
            elif root is not None:
                broken.append(f'оболочка {activity.identifier.value}: корневая {activity.root_id} в кадре родителя, '
                              f'а живёт она в ребёнке')
            if activity.room_id is not None and activity.room_id not in known:
                activity = dataclasses.replace(activity, emitter_id=None, room_id=None)
        elif activity.room_id is None or activity.room_id not in known or known[activity.room_id].kind != ROOM:
            broken.append(f'активность {activity.identifier.value}: комнаты {activity.room_id} в кадре нет')
        prepared.append(activity)
    for index, frame in enumerate(tail, 1):
        born_rooms = []
        for entry in frame:
            if entry.label == fr.LABEL_ACTIVITY_CREATED:
                created = entry.fields[0]
                known[created.identifier] = created
                if created.kind == ROOM:
                    born_rooms.append(created)
                elif created.room_id not in known:
                    broken.append(f'хвост №{index}: у рождённой {created.identifier.value} комнаты '
                                  f'{created.room_id} нет')
                continue
            target = None
            if entry.label in TAIL_MESSAGE_LABELS or entry.label == fr.LABEL_ACTIVITY_REMOVED:
                target = entry.fields[0]
            elif entry.label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED) and entry.fields[0] == CARRIER_ACTIVITY:
                target = entry.fields[1]
            if target is not None and target not in known:
                broken.append(f'хвост №{index}: запись 0x{entry.label:04X} адресует активность {target}, которой нет')
        # Комната, рождённая в окне хвоста (ТЗ 1.15ж, пакет 1.6: snap-06): локальная — парой с корневой из того же
        # окна (корневая именно этой комнаты), удалённая — одной оболочкой, корневая живёт в ребёнке.
        for room in born_rooms:
            root = known.get(room.root_id)
            if room.isolation == ISOLATION_LOCAL:
                if root is None or root.room_id != room.identifier:
                    broken.append(f'хвост №{index}: у рождённой локальной комнаты {room.identifier.value} корневой '
                                  f'{room.root_id} в том же окне нет')
            elif root is not None:
                broken.append(f'хвост №{index}: у рождённой оболочки {room.identifier.value} корневая {room.root_id} '
                              f'в кадре родителя, а живёт она в ребёнке')
    if broken:
        raise SnapshotReferenceError('внутренние ссылки снимка порваны: ' + '; '.join(broken))
    return tuple(prepared)


def _tail_entry(record):
    """Распакованная P-запись → `TailEntry`: `ACTIVITY_CREATED` несёт `PreparedActivity`, идентификаторы в адресах
    — объектами."""
    label = record.label
    fields = record.fields[1:]
    what = f'запись хвоста 0x{label:04X}'
    if label == fr.LABEL_ACTIVITY_CREATED:
        return TailEntry(label, (_prepare(fields[0]),))
    if label == fr.LABEL_ACTIVITY_REMOVED:
        return TailEntry(label, (_identifier(fields[0], what), fields[1], _identifier(fields[2], what)))
    if label in TAIL_MESSAGE_LABELS:
        head = (_identifier(fields[0], what),)
        rest = tuple(fields[1:])
        if label == fr.LABEL_MESSAGE_REMOVED:
            rest = (_identifier(rest[0], what),)
        elif label == fr.LABEL_MESSAGE_APPENDED:
            rest = (_identifier(rest[0], what), tuple(rest[1]))
        elif label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
            message_id, position, chunk_id, addition, meta_delta, after = rest
            result = _identifier(chunk_id, what)
            if not isinstance(result, ChunkId) or not isinstance(addition, str):
                raise SnapshotReferenceError(f'{what}: нужны ID чанка результата и текст добавки')
            rest = (_identifier(message_id, what), position, result, addition, meta_delta, tuple(after))
        return TailEntry(label, head + rest)
    if label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED):
        carrier_kind, carrier_id = fields[0], fields[1]
        carrier = _identifier(carrier_id, what) if carrier_kind != 'module' else carrier_id
        return TailEntry(label, (carrier_kind, carrier) + tuple(fields[2:]))
    return TailEntry(label, tuple(fields))


# --- линии детей (ТЗ 1.15 §1 п.35; записка §9.4) ----------------------------------------------------------------------

def child_lines_of(frames):
    """Записи «вложенный кадр» всех кадров по порядку → `{id комнаты: (байты последнего I ребёнка, (байты P после
    него, …))}`; комната, у которой в диапазоне нет ни одного I, линии не имеет (её P без базы бесполезны)."""
    lines = {}
    for values in frames:
        for value in values:
            if not isinstance(value, Record) or value.label != fr.LABEL_CHILD_FRAME:
                continue
            room, kind, data = fr.child_frame_room(value), value.fields[2], fr.child_frame_bytes(value)
            if kind == FRAME_I:
                lines[room] = [data, []]
            elif room in lines:
                lines[room][1].append(data)
    return {room: (i_frame, tuple(p_frames)) for room, (i_frame, p_frames) in lines.items()}


def read_frame_chain(frames):
    """Разобрать и проверить цепочку I/P без привязки к живому миру."""
    parsed = tuple(_parse_frame(data, 'I-кадр' if index == 0 else f'кадр P №{index}')
                   for index, data in enumerate(frames))
    _check_chain(parsed)
    return parsed


# --- вход -------------------------------------------------------------------------------------------------------------

async def materialize_async(kernel, notify, i_frame, p_frames=(), bodies=None, params=None):
    """Фаза 1 целиком (записка §8.2) — тело `kernel_materialize_snapshot_async`."""
    params = params if params is not None else LoadParams()
    if not isinstance(params, LoadParams):
        raise TypeError(f'параметры загрузки — LoadParams, получено {type(params).__name__}')
    if bodies is not None and not isinstance(bodies, dict):
        raise TypeError(f'коллекция тел — словарь «знак → байты | путь», получено {type(bodies).__name__}')
    frames = [_frame_bytes(i_frame, 'I-кадр')] + [_frame_bytes(frame, f'кадр P №{index}')
                                                  for index, frame in enumerate(p_frames, 1)]
    parsed = read_frame_chain(frames)
    # Карта переименования при занятом id — всегда, в любом режиме (ТЗ 1.15ж, пакет 6.9; вердикт 7.4; арх 090): дверь,
    # в которую пойдёт мир (вливание, комната из снимка), фазе 1 неизвестна; тождественный id не переименовывается.
    renames = _rename_map(kernel, notify, parsed)
    if params.mode == LOAD_ADD:
        renames.update(_chunk_renames(kernel, parsed))
    mapping = {old: fresh.value for old, fresh in renames.items()}
    child_lines = child_lines_of(_renamed(tuple(values for _header, values in parsed), mapping))
    policy = params.missing_body if params.missing_body is not None else kernel.settings.snapshot_missing_body
    missing = []
    activities, globals_, module_states, tool_states, timeout_ticks, tail = [], [], {}, {}, {}, []
    identities = _ChunkIdentities()
    created_bodies = 0
    own = kernel.channels.world_identity
    for index, (header, values) in enumerate(parsed):
        owner = None if header is None else tuple(header.world) + (header.pid,)
        context = SnapshotUnpackContext(kernel, bodies, policy, missing, notify, None if owner == own else owner,
                                        identities=identities)
        entries = []
        for value in _renamed(values, mapping):
            if isinstance(value, Record) and value.label == LABEL_BODY:
                context.feed_body_non_atomic(value)
                continue
            if isinstance(value, Record) and (value.label in _SKIPPED_LABELS or value.label == fr.LABEL_CHILD_FRAME):
                continue
            context.returning.clear()
            record = await context.unpack_value_async(value)
            if not isinstance(record, Record):
                continue
            label = record.label
            if label == fr.LABEL_MODULE_STATE:
                _version, name, kind, state = record.fields
                slot = module_states.setdefault(name, [None, []])
                if kind == STATE_I:
                    slot[0] = state
                elif kind == STATE_P:
                    slot[1].append(state)
            elif label == fr.LABEL_TOOL_STATE:
                _version, activity_id, kind, state, owner = record.fields
                slot = tool_states.setdefault(activity_id, [owner, None, []])
                if kind == STATE_I:
                    slot[1] = state
                elif kind == STATE_P:
                    slot[2].append(state)
            elif index == 0:
                if label == fr.LABEL_ACTIVITY:
                    activities.append(_prepare(record))
                elif label == fr.LABEL_GLOBAL_VAR:
                    globals_.append((record.fields[1], record.fields[2]))
                elif label == fr.LABEL_KERNEL_STATE:
                    timeout_ticks.update(record.fields[1])
            else:
                entry = _tail_entry(record)
                if label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
                    identities.extensions[entry.fields[3].value] += 1
                if context.returning and (label == fr.LABEL_ACTIVITY_CREATED or label in TAIL_MESSAGE_LABELS):
                    entry = dataclasses.replace(entry, returning=tuple(context.returning.values()))
                entries.append(entry)
        created_bodies += context.created
        if index > 0:
            tail.append(tuple(entries))
    _warn_chunks_without_id(notify, activities)
    if missing and policy == MISSING_BODY_REFUSE:
        raise SnapshotBodiesMissingError(f'тел нет ни в кадре, ни в коллекции: {", ".join(sorted(set(missing)))} '
                                         f'(настройка snapshot_missing_body = {MISSING_BODY_REFUSE})')
    activities = _check_references(activities, tail)
    aliases = identities.resolve(activities, tail)
    # Склейки текстовых чанков при загрузке нет (решение владельца 03.11): сообщение после загрузки ровно такое, каким
    # было в кадре; `LoadParams(concatenate_text=True)` отказывает при рождении параметров.
    main_room = None
    for header, _values in parsed:
        if header is not None:                       # вырожденный P главную не меняет
            main_room = header.main_room
    if main_room is not None:
        main_room = mapping.get(main_room, main_room)
    return MaterializedWorld(parsed[0][0], params, activities, globals_,
                             {name: (i_state, tuple(p_states)) for name, (i_state, p_states) in module_states.items()},
                             {text: (owner, i_state, tuple(p_states))
                              for text, (owner, i_state, p_states) in tool_states.items()},
                             timeout_ticks, tail, renames, created_bodies, missing, frames, bodies, child_lines,
                             main_room, aliases)


__all__ = ['MaterializedWorld', 'PreparedActivity', 'TAIL_MESSAGE_LABELS', 'TailEntry', 'SnapshotUnpackContext', 'materialize_async']
