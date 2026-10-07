# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объекты транспорта каналов миров — виды структурного слоя, зона меток 0x0400 (записка `design_process_rooms.md`
§9; ТЗ 1.14 §1 п.5).

Закрытый перечень, на котором стоит разделение потоков канала по построению:
- **ядерные** (`KERNEL_KINDS`) — волна `Wave` (позже — лок и снимки): их разбирает ядро, к владельцу канала не попадают;
- **владельческие** (`OWNER_KINDS`) — заказ комнаты `LaunchParams` и просьба завершиться `Finish`: их смысл — у
  того, кто захватил канал (бутстрап), ядро их только доставляет;
- `GlobalsSnapshot` — начальный слепок глобальных контейнерному ребёнку: ядерный.
Всё, что не из перечня, — «незнакомый объект»: оповещение и сброс, лазейки «по умолчанию к владельцу» нет.
"""
import dataclasses

from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.identifiers import AgentActivityId, Identifier, RoomId, ToolActivityId
from kernel.serialization.record import Record
from kernel.serialization.structural import (StructureError, StructureKind,
                                             kernel_register_structure_kind_non_atomic)

LABEL_WAVE = 0x0400
LABEL_LAUNCH_PARAMS = 0x0401
LABEL_FINISH = 0x0402
LABEL_GLOBALS_SNAPSHOT = 0x0403
VERSION = 1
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
class LaunchParams:
    """Заказ комнаты ребёнку (030 §4.2 шаг 3): идентификаторы комнаты и корневой от родителя; что заказано —
    `ToolLaunchParams` (корень-тул или вызов комнатного тула с аргументами) или `AgentActivityParams`; мета комнаты."""

    room_id: RoomId
    root_id: Identifier
    request: object
    meta: tuple = ()

    def __post_init__(self):
        if not isinstance(self.room_id, RoomId):
            raise TypeError(f'room_id — RoomId, получено {type(self.room_id).__name__}')
        if not isinstance(self.root_id, (ToolActivityId, AgentActivityId)):
            raise TypeError(f'root_id — идентификатор активности, получено {type(self.root_id).__name__}')
        if not isinstance(self.request, (ToolLaunchParams, AgentActivityParams)):
            raise TypeError(f'заказ — ToolLaunchParams или AgentActivityParams, получено {type(self.request).__name__}')
        if isinstance(self.request, ToolLaunchParams) and self.request.launch_check is not None:
            raise ValueError('функция-проверка через границу процесса не едет: она исполняется у родителя')


@dataclasses.dataclass(frozen=True, slots=True)
class Finish:
    """Просьба родителя завершиться (030 §4.2 «снос снаружи»): ребёнок сносит свою корневую комнату."""

    reason: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class GlobalsSnapshot:
    """Начальный слепок глобальных контейнерному ребёнку одним объектом (бутстрап §18): пары «имя — значение»."""

    pairs: tuple = ()


KERNEL_KINDS = (Wave, GlobalsSnapshot)
OWNER_KINDS = (LaunchParams, Finish)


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


def _request_tuple(request):
    if isinstance(request, ToolLaunchParams):
        return (REQUEST_TOOL, request.tool_name, request.arguments, request.meta, request.start_messages)
    return (REQUEST_AGENT, None, (), request.meta, request.start_messages)


def _request_from(kind, tool_name, arguments, meta, start_messages):
    if kind == REQUEST_TOOL:
        return ToolLaunchParams(tool_name, tuple(arguments), tuple(meta), start_messages=tuple(start_messages))
    if kind == REQUEST_AGENT:
        return AgentActivityParams(tuple(meta), start_messages=tuple(start_messages))
    raise StructureError(f'заказ комнаты: вид {kind!r} неизвестен')


def _launch_record(launch, packed):
    root_kind = REQUEST_TOOL if isinstance(launch.root_id, ToolActivityId) else REQUEST_AGENT
    return Record(LABEL_LAUNCH_PARAMS, (VERSION, launch.room_id.value, root_kind, launch.root_id.value, packed))


def _pack_launch(launch, context):
    return _launch_record(launch, context.pack_value_non_atomic((_request_tuple(launch.request), launch.meta)))


async def _pack_launch_async(launch, context):
    return _launch_record(launch, await context.pack_value_async((_request_tuple(launch.request), launch.meta)))


def _launch_from(room, root_kind, root, request, meta):
    # Вид корневой — отдельным полем: у вызова комнатного тула с корнем-агентом заказ — параметры тула, а корень — агент.
    root_type = ToolActivityId if root_kind == REQUEST_TOOL else AgentActivityId
    return LaunchParams(RoomId(room), root_type(root), _request_from(*request), tuple(meta))


def _unpack_launch(record, context):
    _version, room, root_kind, root, packed = _fields(record, 5, 'заказа комнаты')
    return _launch_from(room, root_kind, root, *context.unpack_value_non_atomic(packed))


async def _unpack_launch_async(record, context):
    _version, room, root_kind, root, packed = _fields(record, 5, 'заказа комнаты')
    return _launch_from(room, root_kind, root, *(await context.unpack_value_async(packed)))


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
)

for _kind in KINDS:
    kernel_register_structure_kind_non_atomic(_kind)
del _kind
