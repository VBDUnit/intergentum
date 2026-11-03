# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки контекста захвата (ТЗ 1.15 §1 п.5; записка §5.3) и параметры загрузки (ТЗ §2.5; записка §8.5).

Стартовые настройки заданы при создании контекста и неизменны (выборка, тела, состояние модулей, оповещения,
процессы, факты); меняемые (`MUTABLE_SETTINGS`) правятся `CaptureContext.update_settings`. Проверка формы — при
рождении (`__post_init__`): неверная настройка — `CaptureSettingsError`, контекст с ней не создаётся.
"""
import dataclasses

from kernel.entities.identifiers import RoomId
from kernel.snapshots.model import (BODIES_LIMIT, BODIES_POLICIES, BODIES_EMBED, FACT_NAMES, LOAD_MODES, LOAD_REPLACE,
                                    MERGE_ADDED, MERGE_CHANGED, MERGE_REMOVED, MODULE_STATE_LOAD, MODULE_STATE_MODES,
                                    MISSING_BODY_POLICIES, PROCESSES_MODES, PROCESSES_NONE, CaptureSettingsError,
                                    LoadParamsError)

#: Потолок операции вливания по умолчанию: как у обхода мира при снятии — секунды на деле, минута как страховка.
LOAD_DEADLINE = 60.0

#: Настройки, которые можно менять у живого контекста (`update_settings`); остальные — стартовые.
MUTABLE_SETTINGS = frozenset(('i_frame_interval', 'facts_period'))


@dataclasses.dataclass(frozen=True, slots=True)
class CaptureSettings:
    """Настройки контекста захвата.

    `rooms` — выборка: `None` — весь мир процесса, иначе кортеж `RoomId` (комнаты с содержимым и вложенными);
    `through` — сквозной контекст по дереву миров (1.15д; здесь только форма);
    `module_state` — звать функции состояния модулей и тулов;
    `bodies` — политика тел бинарных чанков (`BODIES_*`), `bodies_limit` — потолок байт для `limit`; `bodies_head` —
    отложенное тело везёт шапку (первые байты в размер шапки блока: тип по сигнатуре без тела; шапка всегда в ОЗУ);
    `notifications` — возить оповещения интервала;
    `processes` — режим перечня процессов (`PROCESSES_*`); `facts` — имена внешних фактов (`FACT_*`);
    `i_frame_interval` — каждый N-й кадр `capture_frame()` — I (`None` — только по надобности);
    `facts_period` — период сбора фактов, секунды (`None` — настройка ядра `snapshot_facts_period`).
    """

    rooms: tuple | None = None
    through: bool = False
    module_state: bool = True
    bodies: str = BODIES_EMBED
    bodies_limit: int | None = None
    bodies_head: bool = False
    notifications: bool = True
    processes: str = PROCESSES_NONE
    facts: tuple = ()
    i_frame_interval: int | None = None
    facts_period: float | None = None

    def __post_init__(self):
        if self.rooms is not None:
            if not isinstance(self.rooms, tuple) or not self.rooms:
                raise CaptureSettingsError('rooms — None (весь мир) либо непустой кортеж RoomId')
            for room in self.rooms:
                if not isinstance(room, RoomId):
                    raise CaptureSettingsError(f'rooms: ожидается RoomId, получено {room!r}')
        for name in ('through', 'module_state', 'notifications', 'bodies_head'):
            if not isinstance(getattr(self, name), bool):
                raise CaptureSettingsError(f'{name} — булево, получено {getattr(self, name)!r}')
        if self.bodies not in BODIES_POLICIES:
            raise CaptureSettingsError(f'bodies — одно из {BODIES_POLICIES}, получено {self.bodies!r}')
        if self.bodies == BODIES_LIMIT:
            if type(self.bodies_limit) is not int or self.bodies_limit < 0:
                raise CaptureSettingsError('bodies=limit требует bodies_limit — целое ≥ 0 байт')
        elif self.bodies_limit is not None:
            raise CaptureSettingsError(f'bodies_limit имеет смысл только при bodies=limit (сейчас {self.bodies!r})')
        if self.processes not in PROCESSES_MODES:
            raise CaptureSettingsError(f'processes — одно из {PROCESSES_MODES}, получено {self.processes!r}')
        if not isinstance(self.facts, tuple):
            raise CaptureSettingsError('facts — кортеж имён фактов')
        for fact in self.facts:
            if fact not in FACT_NAMES:
                raise CaptureSettingsError(f'facts: факта {fact!r} не существует; известны {FACT_NAMES}')
        check_mutable('i_frame_interval', self.i_frame_interval)
        check_mutable('facts_period', self.facts_period)

    def with_changes(self, **changes):
        """Копия с заменой только меняемых настроек; чужое имя — `CaptureSettingsError`."""
        unknown = set(changes) - MUTABLE_SETTINGS
        if unknown:
            raise CaptureSettingsError(f'у живого контекста меняются только {sorted(MUTABLE_SETTINGS)}; '
                                       f'{sorted(unknown)} — стартовые настройки')
        return dataclasses.replace(self, **changes)


def check_mutable(name, value):
    """Проверка меняемой настройки по имени (та же форма при рождении и при `update_settings`)."""
    if name == 'i_frame_interval':
        if value is not None and (type(value) is not int or value < 1):
            raise CaptureSettingsError(f'i_frame_interval — целое ≥ 1 или None, получено {value!r}')
    elif name == 'facts_period':
        if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0):
            raise CaptureSettingsError(f'facts_period — положительные секунды или None, получено {value!r}')
    else:
        raise CaptureSettingsError(f'настройки {name!r} среди меняемых нет')


__all__ = ['CaptureSettings', 'MUTABLE_SETTINGS', 'check_mutable']


@dataclasses.dataclass(frozen=True, slots=True)
class MergeRules:
    """Правила слияния для непустого мира (арх 090 §6; записка §8.3): «добавленные» (есть только в снимке) —
    `add` | `skip`; «удалённые» (есть только в живом мире внутри охвата снимка) — `delete` | `keep`; «изменённые»
    (та же активность — идентификатор, вид и время создания совпали) — `new` (версия снимка) | `old` (живая).
    Умолчания — самые бережные к живому миру: добавить новое, живое не трогать."""

    added: str = 'add'
    removed: str = 'keep'
    changed: str = 'old'

    def __post_init__(self):
        for name, allowed in (('added', MERGE_ADDED), ('removed', MERGE_REMOVED), ('changed', MERGE_CHANGED)):
            value = getattr(self, name)
            if value not in allowed:
                raise LoadParamsError(f'правило слияния {name} — одно из {allowed}, получено {value!r}')


@dataclasses.dataclass(frozen=True, slots=True)
class LoadParams:
    """Параметры загрузки (ТЗ 1.15 §2.5; записка §8.5): режим (`replace` | `add`), правила слияния (обязательны при
    добавлении в непустой мир), множество имён глобальных «не трогать» поверх префикса `kernel_` (он не вливается
    всегда — вердикт В-7), режим состояния модулей, порог и коэффициент джиттера воскрешения (`None` — настройки
    ядра), дедлайн операции вливания, склейка текстовых чанков (только `False`: загрузка восстанавливает сообщения
    ровно — решение владельца 03.11; поле — ради раскладки `ApplySnapshot`), реакция на
    тело, которого нет ни в кадре, ни в коллекции (`None` — настройка ядра `snapshot_missing_body`; родитель задаёт
    её контейнерному ребёнку, когда сам выбросил тело по подварианту «ошибочный чанк» — ТЗ 1.15 §1 п.36)."""

    mode: str = LOAD_REPLACE
    merge: MergeRules | None = None
    untouched_globals: frozenset = frozenset()
    module_state: str = MODULE_STATE_LOAD
    jitter_threshold: int | None = None
    jitter_factor: float | None = None
    deadline: float = LOAD_DEADLINE
    concatenate_text: bool = False
    missing_body: str | None = None

    def __post_init__(self):
        if self.mode not in LOAD_MODES:
            raise LoadParamsError(f'режим загрузки — одно из {LOAD_MODES}, получено {self.mode!r}')
        if self.merge is not None and not isinstance(self.merge, MergeRules):
            raise LoadParamsError(f'правила слияния — MergeRules или None, получено {type(self.merge).__name__}')
        if not isinstance(self.untouched_globals, frozenset) or not all(
                isinstance(name, str) and name for name in self.untouched_globals):
            raise LoadParamsError('множество «не трогать» — frozenset непустых имён глобальных переменных')
        if self.module_state not in MODULE_STATE_MODES:
            raise LoadParamsError(f'режим состояния модулей — одно из {MODULE_STATE_MODES}, получено {self.module_state!r}')
        if self.jitter_threshold is not None and (type(self.jitter_threshold) is not int or self.jitter_threshold < 0):
            raise LoadParamsError(f'порог джиттера — целое ≥ 0 или None, получено {self.jitter_threshold!r}')
        if self.jitter_factor is not None and (not isinstance(self.jitter_factor, (int, float))
                                               or isinstance(self.jitter_factor, bool) or self.jitter_factor < 0):
            raise LoadParamsError(f'коэффициент джиттера — секунды ≥ 0 или None, получено {self.jitter_factor!r}')
        if not isinstance(self.deadline, (int, float)) or isinstance(self.deadline, bool) or self.deadline <= 0:
            raise LoadParamsError(f'дедлайн — положительные секунды, получено {self.deadline!r}')
        if not isinstance(self.concatenate_text, bool):
            raise LoadParamsError('склейка текстовых чанков — bool')
        # CANON-QUESTION: склейка при загрузке (обещание 1.15б, записка §8.2 п.6) противоречит решению владельца 03.11
        # «после загрузки сообщение ровно такое, каким было в момент снимка» (чанки, порядок, текст, мета, id): чанк с
        # метой поглощал соседей без меты. Поле оставлено ради раскладки `ApplySnapshot` (словарь полей), включить —
        # отказ, а не тихая пустышка; склеить после загрузки — явной операцией `kernel_concatenate_text_chunks_atomic`.
        if self.concatenate_text:
            raise LoadParamsError('concatenate_text=True is withdrawn: loading a snapshot restores every message '
                                  'exactly as captured (same chunks, order, text, meta and ids); concatenate after '
                                  'loading with kernel_concatenate_text_chunks_atomic if a caller needs it')
        if self.missing_body is not None and self.missing_body not in MISSING_BODY_POLICIES:
            raise LoadParamsError(f'реакция на недостающее тело — одно из {MISSING_BODY_POLICIES} или None, '
                                  f'получено {self.missing_body!r}')
        object.__setattr__(self, 'untouched_globals', frozenset(name.casefold() for name in self.untouched_globals))


__all__ = ['CaptureSettings', 'MUTABLE_SETTINGS', 'LoadParams', 'MergeRules', 'LOAD_DEADLINE']
