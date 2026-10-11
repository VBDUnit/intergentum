# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объекты транспорта каналов миров — виды структурного слоя, зона меток 0x0400 (записка `design_process_rooms.md`
§9; ТЗ 1.14 §1 п.5; матрёшка — ТЗ 1.15 §2.7, записка §9.2, §9.4).

Закрытый перечень, на котором стоит разделение потоков канала по построению:
- **ядерные** (`KERNEL_KINDS`) — волна `Wave`, команда каскада `CaptureCommand` и кадр ребёнка `ChildFrame`: их
  разбирает ядро, к владельцу канала не попадают;
- **владельческие** (`OWNER_KINDS`) — заказ комнаты `LaunchParams`, просьба завершиться `Finish` и горячая загрузка
  снимка `ApplySnapshot`: их смысл — у того, кто захватил канал (бутстрап), ядро их только доставляет;
- `GlobalsSnapshot` — начальный слепок глобальных контейнерному ребёнку: ядерный.
Всё, что не из перечня, — «незнакомый объект»: оповещение и сброс, лазейки «по умолчанию к владельцу» нет.
Раскладка каждого вида — одна текущая версия (ТЗ 1.15 §1 п.32: совместимости форматов нет).
"""
import dataclasses

from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.identifiers import AgentActivityId, Identifier, RoomId, ToolActivityId
from kernel.serialization.record import Record
from kernel.serialization.structural import (StructureError, StructureKind,
                                             kernel_register_structure_kind_non_atomic)
from kernel.snapshots.model import FRAME_I, FRAME_KINDS
from kernel.snapshots.settings import CaptureSettings, LoadParams, MergeRules

LABEL_WAVE = 0x0400
LABEL_LAUNCH_PARAMS = 0x0401
LABEL_FINISH = 0x0402
LABEL_GLOBALS_SNAPSHOT = 0x0403
LABEL_CAPTURE_COMMAND = 0x0404
LABEL_CHILD_FRAME_OBJECT = 0x0405
LABEL_APPLY_SNAPSHOT = 0x0407
VERSION = 1
#: Действия команды каскада (записка §9.2): создать зеркальный контекст / снять кадр / сменить меняемые настройки /
#: освободить.
ACTION_CREATE = 'create'
ACTION_CAPTURE = 'capture'
ACTION_UPDATE = 'update'
ACTION_RELEASE = 'release'
ACTIONS = (ACTION_CREATE, ACTION_CAPTURE, ACTION_UPDATE, ACTION_RELEASE)
#: Запрос кадра (ТЗ 1.15 §1 п.21): «какой хочешь» (контекст решает сам) / «полный».
REQUEST_ANY = 'any'
REQUEST_FULL = 'full'
REQUESTS = (REQUEST_ANY, REQUEST_FULL)
#: Подсказка когерентности команды «полный» неответившему при freeze (записка §9.5): кадр едет «после таймаута».
COHERENCE_AFTER_TIMEOUT = 'after_timeout'
#: Длина пометки замера (токен мирового лока) у кадра ребёнка под freeze.
FREEZE_TOKEN_BYTES = 16
#: Длина номера волны: 16 случайных байт — вероятность совпадения двух волн дерева пренебрежима (2⁻¹²⁸).
WAVE_ID_BYTES = 16
#: Виды заказа корневой у ребёнка: корень-тул (или комнатный тул) — параметры запуска тула; корень-агент.
REQUEST_TOOL = 'tool'
REQUEST_AGENT = 'agent'


@dataclasses.dataclass(frozen=True, slots=True)
class Wave:
    """Волна рассылки (040 §5а): номер, тип-строка, нагрузка (значение 078)."""

    wave_id: bytes
    kind: str
    payload: object = None

    def __post_init__(self):
        if type(self.wave_id) is not bytes or len(self.wave_id) != WAVE_ID_BYTES:
            raise ValueError(f'номер волны — {WAVE_ID_BYTES} байт, получено {self.wave_id!r:.40}')
        if not isinstance(self.kind, str) or not self.kind:
            raise ValueError(f'тип волны — непустая строка, получено {self.kind!r}')


@dataclasses.dataclass(frozen=True, slots=True)
class ApplySnapshot:
    """Снимок ребёнку (записка §9.4): в поле заказа — «снимок при старте» (бутстрап вместо создания корневой зовёт
    загрузку), сам по себе — горячая загрузка живому миру. Байты I-кадра, байты хвоста P, коллекция тел «знак → байты |
    путь» (`None` — тела вложены), параметры загрузки."""

    i_frame: bytes
    p_frames: tuple = ()
    bodies: dict | None = None
    params: LoadParams = dataclasses.field(default_factory=LoadParams)

    def __post_init__(self):
        if type(self.i_frame) is not bytes:
            raise TypeError(f'I-кадр снимка — байты, получено {type(self.i_frame).__name__}')
        if not isinstance(self.p_frames, tuple) or not all(type(frame) is bytes for frame in self.p_frames):
            raise TypeError('хвост P снимка — кортеж байтов кадров')
        if self.bodies is not None and (not isinstance(self.bodies, dict) or not all(
                isinstance(token, str) and (type(value) is bytes or isinstance(value, str))
                for token, value in self.bodies.items())):
            raise TypeError('коллекция тел — словарь «знак (текст) → байты | путь к файлу» либо None')
        if not isinstance(self.params, LoadParams):
            raise TypeError(f'параметры загрузки — LoadParams, получено {type(self.params).__name__}')


@dataclasses.dataclass(frozen=True, slots=True)
class LaunchParams:
    """Заказ комнаты ребёнку (030 §4.2 шаг 3): идентификаторы комнаты и корневой от родителя; что заказано —
    `ToolLaunchParams` (корень-тул или вызов комнатного тула с аргументами) или `AgentActivityParams`; мета комнаты;
    снимок при старте (`ApplySnapshot`; 090 §6, 1.15д) — ребёнок поднимает мир из него, корневая — из снимка."""

    room_id: RoomId
    root_id: Identifier
    request: object
    meta: tuple = ()
    snapshot: ApplySnapshot | None = None

    def __post_init__(self):
        if not isinstance(self.room_id, RoomId):
            raise TypeError(f'room_id — RoomId, получено {type(self.room_id).__name__}')
        if not isinstance(self.root_id, (ToolActivityId, AgentActivityId)):
            raise TypeError(f'root_id — идентификатор активности, получено {type(self.root_id).__name__}')
        if not isinstance(self.request, (ToolLaunchParams, AgentActivityParams)):
            raise TypeError(f'заказ — ToolLaunchParams или AgentActivityParams, получено {type(self.request).__name__}')
        if isinstance(self.request, ToolLaunchParams) and self.request.launch_check is not None:
            raise ValueError('функция-проверка через границу процесса не едет: она исполняется у родителя')
        if self.snapshot is not None and not isinstance(self.snapshot, ApplySnapshot):
            raise TypeError(f'снимок при старте — ApplySnapshot или None, получено {type(self.snapshot).__name__}')


@dataclasses.dataclass(frozen=True, slots=True)
class CaptureCommand:
    """Команда сквозного контекста дочернему миру (ТЗ 1.15 §2.7; записка §9.2): `context_id` — id контекста
    **родителя** (ключ зеркала), `action` — `ACTION_*`; у `create` — `settings` (зеркальные `CaptureSettings`), у
    `capture` — `request` (`REQUEST_*`) и подсказка когерентности, у `update` — словарь меняемых настроек."""

    context_id: str
    action: str
    settings: CaptureSettings | None = None
    request: str | None = None
    changes: dict | None = None
    coherence: str | None = None

    def __post_init__(self):
        if not isinstance(self.context_id, str) or not self.context_id:
            raise ValueError('id контекста — непустая строка')
        if self.action not in ACTIONS:
            raise ValueError(f'действие команды каскада — одно из {ACTIONS}, получено {self.action!r}')
        if self.settings is not None and not isinstance(self.settings, CaptureSettings):
            raise TypeError(f'настройки зеркала — CaptureSettings, получено {type(self.settings).__name__}')
        if self.action == ACTION_CREATE and self.settings is None:
            raise ValueError('команда «создать» несёт настройки зеркального контекста')
        if self.action == ACTION_CAPTURE and self.request not in REQUESTS:
            raise ValueError(f'команда «снять» несёт запрос — одно из {REQUESTS}, получено {self.request!r}')
        if self.action != ACTION_CAPTURE and self.request is not None:
            raise ValueError(f'запрос кадра — только у команды «снять», не у «{self.action}»')
        if self.changes is not None and (not isinstance(self.changes, dict)
                                         or not all(isinstance(name, str) for name in self.changes)):
            raise TypeError('изменения настроек — словарь «имя → значение»')
        if self.action == ACTION_UPDATE and not self.changes:
            raise ValueError('команда «обновить» несёт непустой словарь меняемых настроек')
        if self.coherence not in (None, COHERENCE_AFTER_TIMEOUT):
            raise ValueError(f'подсказка когерентности — None или {COHERENCE_AFTER_TIMEOUT!r}, получено {self.coherence!r}')


@dataclasses.dataclass(frozen=True, slots=True)
class ChildFrame:
    """Кадр ребёнка вверх (ТЗ 1.15 §1 п.22; записка §9.2): id родительского контекста, вид, номер, база, байты кадра
    целиком (вырожденный P — 4 байта `EMPTY_MAGIC`); `token` — пометка замера под freeze (токен лока) либо `None`."""

    context_id: str
    kind: str
    number: int
    base: int | None
    data: bytes
    token: bytes | None = None

    def __post_init__(self):
        if not isinstance(self.context_id, str) or not self.context_id:
            raise ValueError('id контекста — непустая строка')
        if self.kind not in FRAME_KINDS:
            raise ValueError(f'вид кадра — одно из {FRAME_KINDS}, получено {self.kind!r}')
        if type(self.number) is not int or self.number < 1:
            raise ValueError(f'номер кадра — целое ≥ 1, получено {self.number!r}')
        if self.kind == FRAME_I:
            if self.base is not None:
                raise ValueError('у I-кадра базы нет')
        elif type(self.base) is not int or self.base < 0:
            raise ValueError(f'база P-кадра — целое ≥ 0, получено {self.base!r}')
        if type(self.data) is not bytes:
            raise TypeError(f'байты кадра — bytes, получено {type(self.data).__name__}')
        if self.token is not None and (type(self.token) is not bytes or len(self.token) != FREEZE_TOKEN_BYTES):
            raise ValueError(f'пометка замера — {FREEZE_TOKEN_BYTES} байт токена либо None')


@dataclasses.dataclass(frozen=True, slots=True)
class Finish:
    """Просьба родителя завершиться (030 §4.2 «снос снаружи»): ребёнок сносит свою корневую комнату."""

    reason: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class GlobalsSnapshot:
    """Начальный слепок глобальных контейнерному ребёнку одним объектом (бутстрап §18): пары «имя — значение»."""

    pairs: tuple = ()


KERNEL_KINDS = (Wave, GlobalsSnapshot, CaptureCommand, ChildFrame)
OWNER_KINDS = (LaunchParams, Finish, ApplySnapshot)


def _fields(record, count, what):
    if not isinstance(record, Record) or len(record.fields) != count:
        raise StructureError(f'запись {what}: ожидается {count} полей, получено {getattr(record, "fields", record)!r:.80}')
    if record.fields[0] != VERSION:
        raise StructureError(f'запись {what}: версия раскладки {record.fields[0]!r}, ожидается {VERSION}')
    return record.fields


def _pack_wave(wave, context):
    return Record(LABEL_WAVE, (VERSION, wave.wave_id, wave.kind, context.pack_value_non_atomic(wave.payload)))


def _unpack_wave(record, context):
    _version, wave_id, kind, payload = _fields(record, 4, 'волны')
    return Wave(wave_id, kind, context.unpack_value_non_atomic(payload))


def _request_from(request):
    # Заказ едет видами структурного слоя (0x0107 / 0x0108, заход 1.15в): здесь — только проверка класса.
    if not isinstance(request, (ToolLaunchParams, AgentActivityParams)):
        raise StructureError(f'заказ комнаты: ожидались параметры запуска, получено {type(request).__name__}')
    return request


def _launch_record(launch, packed, snapshot):
    root_kind = REQUEST_TOOL if isinstance(launch.root_id, ToolActivityId) else REQUEST_AGENT
    return Record(LABEL_LAUNCH_PARAMS, (VERSION, launch.room_id.value, root_kind, launch.root_id.value, packed, snapshot))


def _pack_launch(launch, context):
    snapshot = None if launch.snapshot is None else _pack_apply(launch.snapshot, context)
    return _launch_record(launch, context.pack_value_non_atomic((launch.request, launch.meta)), snapshot)


async def _pack_launch_async(launch, context):
    snapshot = None if launch.snapshot is None else _pack_apply(launch.snapshot, context)
    return _launch_record(launch, await context.pack_value_async((launch.request, launch.meta)), snapshot)


def _launch_from(room, root_kind, root, snapshot, request, meta):
    # Вид корневой — отдельным полем: у вызова комнатного тула с корнем-агентом заказ — параметры тула, а корень — агент.
    root_type = ToolActivityId if root_kind == REQUEST_TOOL else AgentActivityId
    return LaunchParams(RoomId(room), root_type(root), _request_from(request), tuple(meta),
                        None if snapshot is None else _unpack_apply(snapshot, None))


def _unpack_launch(record, context):
    _version, room, root_kind, root, packed, snapshot = _fields(record, 6, 'заказа комнаты')
    return _launch_from(room, root_kind, root, snapshot, *context.unpack_value_non_atomic(packed))


async def _unpack_launch_async(record, context):
    _version, room, root_kind, root, packed, snapshot = _fields(record, 6, 'заказа комнаты')
    return _launch_from(room, root_kind, root, snapshot, *(await context.unpack_value_async(packed)))


# --- снимок ребёнку (0x0407), команда каскада (0x0404), кадр ребёнка (0x0405): значения 078 без вложенных сущностей ---

def _settings_fields(settings):
    out = {field.name: getattr(settings, field.name) for field in dataclasses.fields(settings)}
    if out['rooms'] is not None:
        out['rooms'] = tuple(room.value for room in out['rooms'])
    return out


def _settings_from(fields):
    if not isinstance(fields, dict):
        raise StructureError('настройки контекста захвата — словарь полей')
    values = dict(fields)
    if values.get('rooms') is not None:
        values['rooms'] = tuple(RoomId(room) for room in values['rooms'])
    try:
        return CaptureSettings(**values)
    except (TypeError, ValueError) as error:
        raise StructureError(f'настройки контекста захвата не по форме: {error}') from None


def _params_fields(params):
    out = {field.name: getattr(params, field.name) for field in dataclasses.fields(params)}
    out['untouched_globals'] = tuple(sorted(out['untouched_globals']))
    if out['merge'] is not None:
        out['merge'] = {field.name: getattr(params.merge, field.name) for field in dataclasses.fields(params.merge)}
    return out


def _params_from(fields):
    if not isinstance(fields, dict):
        raise StructureError('параметры загрузки — словарь полей')
    values = dict(fields)
    values['untouched_globals'] = frozenset(values.get('untouched_globals') or ())
    try:
        if values.get('merge') is not None:
            values['merge'] = MergeRules(**values['merge'])
        return LoadParams(**values)
    except (TypeError, ValueError) as error:
        raise StructureError(f'параметры загрузки не по форме: {error}') from None


def _pack_apply(snapshot, context):
    bodies = None if snapshot.bodies is None else dict(snapshot.bodies)
    return Record(LABEL_APPLY_SNAPSHOT, (VERSION, snapshot.i_frame, tuple(snapshot.p_frames), bodies,
                                         _params_fields(snapshot.params)))


def _unpack_apply(record, context):
    _version, i_frame, p_frames, bodies, params = _fields(record, 5, 'снимка ребёнку')
    try:
        return ApplySnapshot(bytes(i_frame), tuple(bytes(frame) for frame in p_frames),
                             None if bodies is None else {token: (bytes(value) if not isinstance(value, str) else value)
                                                          for token, value in dict(bodies).items()},
                             _params_from(params))
    except TypeError as error:
        raise StructureError(f'снимок ребёнку не по форме: {error}') from None


def _pack_command(command, context):
    settings = None if command.settings is None else _settings_fields(command.settings)
    return Record(LABEL_CAPTURE_COMMAND, (VERSION, command.context_id, command.action, settings, command.request,
                                          command.changes, command.coherence))


def _unpack_command(record, context):
    _version, context_id, action, settings, request, changes, coherence = _fields(record, 7, 'команды каскада')
    try:
        return CaptureCommand(context_id, action, None if settings is None else _settings_from(settings), request,
                              None if changes is None else dict(changes), coherence)
    except (TypeError, ValueError) as error:
        raise StructureError(f'команда каскада не по форме: {error}') from None


def _pack_child_frame(frame, context):
    return Record(LABEL_CHILD_FRAME_OBJECT, (VERSION, frame.context_id, frame.kind, frame.number, frame.base, frame.data,
                                             frame.token))


def _unpack_child_frame(record, context):
    _version, context_id, kind, number, base, data, token = _fields(record, 7, 'кадра ребёнка')
    try:
        return ChildFrame(context_id, kind, number, base, bytes(data), None if token is None else bytes(token))
    except (TypeError, ValueError) as error:
        raise StructureError(f'кадр ребёнка не по форме: {error}') from None


def _pack_finish(finish, context):
    return Record(LABEL_FINISH, (VERSION, finish.reason))


def _unpack_finish(record, context):
    _version, reason = _fields(record, 2, 'просьбы завершиться')
    return Finish(reason)


def _pack_snapshot(snapshot, context):
    return Record(LABEL_GLOBALS_SNAPSHOT, (VERSION, context.pack_value_non_atomic(snapshot.pairs)))


def _unpack_snapshot(record, context):
    _version, pairs = _fields(record, 2, 'слепка глобальных')
    return GlobalsSnapshot(tuple(context.unpack_value_non_atomic(pairs)))


KINDS = (
    StructureKind(LABEL_WAVE, VERSION, _pack_wave, _unpack_wave, entity_types=(Wave,),
                  children=lambda wave: (wave.payload,)),
    StructureKind(LABEL_LAUNCH_PARAMS, VERSION, _pack_launch, _unpack_launch, _pack_launch_async, _unpack_launch_async,
                  entity_types=(LaunchParams,)),
    StructureKind(LABEL_FINISH, VERSION, _pack_finish, _unpack_finish, entity_types=(Finish,)),
    StructureKind(LABEL_GLOBALS_SNAPSHOT, VERSION, _pack_snapshot, _unpack_snapshot, entity_types=(GlobalsSnapshot,),
                  children=lambda snapshot: (snapshot.pairs,)),
    StructureKind(LABEL_APPLY_SNAPSHOT, VERSION, _pack_apply, _unpack_apply, entity_types=(ApplySnapshot,)),
    StructureKind(LABEL_CAPTURE_COMMAND, VERSION, _pack_command, _unpack_command, entity_types=(CaptureCommand,)),
    StructureKind(LABEL_CHILD_FRAME_OBJECT, VERSION, _pack_child_frame, _unpack_child_frame, entity_types=(ChildFrame,)),
)

for _kind in KINDS:
    kernel_register_structure_kind_non_atomic(_kind)
del _kind
