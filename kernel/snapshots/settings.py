# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки контекста захвата (ТЗ 1.15 §1 п.5; записка §5.3): стартовые — что и как снимать, меняемые — ритм.

Стартовые настройки заданы при создании контекста и неизменны (выборка, тела, состояние модулей, оповещения,
процессы, факты); меняемые (`MUTABLE_SETTINGS`) правятся `CaptureContext.update_settings`. Проверка формы — при
рождении (`__post_init__`): неверная настройка — `CaptureSettingsError`, контекст с ней не создаётся.
"""
import dataclasses

from kernel.entities.identifiers import RoomId
from kernel.snapshots.model import (BODIES_LIMIT, BODIES_POLICIES, BODIES_EMBED, FACT_NAMES, PROCESSES_MODES,
                                    PROCESSES_NONE, CaptureSettingsError)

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
