# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель подсистемы снимков (заход 1.15б; концепт 090; арх 078 §3; ТЗ 1.15 §1 п.1–15; записка
`design_snapshots_and_world_lock.md` §5–§6): виды кадров, политики тел, режимы процессов, имена фактов, причины
отложенности тел, три смысловых события с нагрузками и ошибки подсистемы.

События объявляются на уровне процесса (`declare_event_kind`): менеджер событий заводит их при старте раньше, чем
стартует подсистема снимков, — как у актов (арх 041 §7).
"""
import dataclasses

from kernel.events.declared import declare_event_kind
from kernel.events.model import SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, EventPayload

#: Вид кадра (концепт 090): I — полный, самодостаточный; P — разность к базе.
FRAME_I = 'I'
FRAME_P = 'P'
FRAME_KINDS = (FRAME_I, FRAME_P)

#: Политика тел бинарных чанков в кадре (ТЗ 1.15 §1 п.5): вложить все / не вкладывать (описание) / вложить не
#: больше N байт / вложить только горячие (в ОЗУ).
BODIES_EMBED = 'embed'
BODIES_SKIP = 'skip'
BODIES_LIMIT = 'limit'
BODIES_HOT_ONLY = 'hot_only'
BODIES_POLICIES = (BODIES_EMBED, BODIES_SKIP, BODIES_LIMIT, BODIES_HOT_ONLY)

#: Режим перечня процессов в кадре (ТЗ 1.15 §1 п.10): никакие / дочерние миры / дочерние процессы / все.
PROCESSES_NONE = 'none'
PROCESSES_CHILD_WORLDS = 'child_worlds'
PROCESSES_CHILD_PROCESSES = 'child_processes'
PROCESSES_ALL = 'all'
PROCESSES_MODES = (PROCESSES_NONE, PROCESSES_CHILD_WORLDS, PROCESSES_CHILD_PROCESSES, PROCESSES_ALL)

#: Внешние факты (ТЗ 1.15 §1 п.10): память машины, число процессоров.
FACT_MEMORY = 'memory'
FACT_CPU_COUNT = 'cpu_count'
FACT_NAMES = (FACT_MEMORY, FACT_CPU_COUNT)

#: Причина, по которой тело не вложено в кадр (записка §5.4): политика контекста / уже отдано этому контексту с
#: последнего I / холодное при синхронной укладке.
DEFERRED_POLICY = 'policy'
DEFERRED_KNOWN = 'known'
DEFERRED_COLD = 'cold'
DEFERRED_REASONS = (DEFERRED_POLICY, DEFERRED_KNOWN, DEFERRED_COLD)

#: Три смысловых события подсистемы (записка §5.6; каталог событий, строки 28–30).
CAPTURE_CONTEXT_CREATING = declare_event_kind(
    'capture_context_creating_atomic', SCOPE_UNDER_LOCK,
    'создаётся контекст захвата снимков: владелец и настройки; вето — контекст не создан')
FRAME_COLLECTED = declare_event_kind(
    'frame_collected_atomic', SCOPE_UNDER_LOCK,
    'снимки мира для кадра собраны (конец атомарной фазы, укладка впереди): контекст, вид, номер, база, план кадра')
FRAME_CAPTURED = declare_event_kind(
    'frame_captured_atomic', SCOPE_UNDER_LOCK,
    'кадр снят (атомарная фаза, до укладки в байты): записи кадра подменяемы — цензура и дополнение')
FRAME_RELEASED = declare_event_kind(
    'frame_released_non_atomic', SCOPE_OUTSIDE_LOCK,
    'кадр уложен в байты и отдан владельцу контекста: вид, номер, размер')


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class CaptureContextPayload(EventPayload):
    """Нагрузка «создаётся контекст захвата»: владелец (идентичность) и настройки (`CaptureSettings`)."""

    owner: str = ''
    settings: object = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FrameCollectedPayload(EventPayload):
    """Нагрузка «снимки собраны»: контекст, владелец, вид, номер, база (`None` у I) и план кадра — кортеж `Planned`
    (лёгкие снимки под замком: пары меты, неизменяемые чанки, готовые записи); только чтение, подмены нет."""

    context_id: str = ''
    owner: str = ''
    kind: str = ''
    number: int = 0
    base: int | None = None
    plan: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FramePayload(EventPayload):
    """Нагрузка «кадр снят»: контекст, владелец, вид, номер и записи кадра (подменяемы: кортеж записей кадра)."""

    context_id: str = ''
    owner: str = ''
    kind: str = ''
    number: int = 0
    records: tuple = ()

    SUBSTITUTABLE = frozenset(('records',))


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FrameReleasedPayload(EventPayload):
    """Нагрузка «кадр отдан»: контекст, владелец, вид, номер, размер в байтах."""

    context_id: str = ''
    owner: str = ''
    kind: str = ''
    number: int = 0
    size: int = 0


class SnapshotError(RuntimeError):
    """База ошибок подсистемы снимков."""


class CaptureSettingsError(SnapshotError, ValueError):
    """Настройки контекста захвата не по форме или меняется стартовая настройка."""


class CaptureContextDeadError(SnapshotError):
    """Контекст захвата освобождён: снимать им нельзя."""


class CaptureVetoedError(SnapshotError, PermissionError):
    """Создание контекста захвата отвергнуто вето подписчика события «создаётся контекст захвата»."""


class FrameSubstitutionError(SnapshotError, TypeError):
    """Подмена записей кадра обработчиком события «кадр снят» не по форме: кадр сорван, база контекста потеряна."""


__all__ = ['FRAME_I', 'FRAME_P', 'FRAME_KINDS', 'BODIES_EMBED', 'BODIES_SKIP', 'BODIES_LIMIT', 'BODIES_HOT_ONLY',
           'BODIES_POLICIES', 'PROCESSES_NONE', 'PROCESSES_CHILD_WORLDS', 'PROCESSES_CHILD_PROCESSES', 'PROCESSES_ALL',
           'PROCESSES_MODES', 'FACT_MEMORY', 'FACT_CPU_COUNT', 'FACT_NAMES', 'DEFERRED_POLICY', 'DEFERRED_KNOWN',
           'DEFERRED_COLD', 'DEFERRED_REASONS', 'CAPTURE_CONTEXT_CREATING', 'FRAME_COLLECTED', 'FRAME_CAPTURED',
           'FRAME_RELEASED', 'CaptureContextPayload', 'FrameCollectedPayload', 'FramePayload', 'FrameReleasedPayload', 'SnapshotError', 'CaptureSettingsError',
           'CaptureContextDeadError', 'CaptureVetoedError', 'FrameSubstitutionError']
