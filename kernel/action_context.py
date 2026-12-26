# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контекст действия — стек кадров `ActionFrame` в `contextvars` (арх 040 §2.1; навык `kernel-lock` §5).

«Стек смысла»: кто сейчас действует и кто его запустил. Кадры тощие и неизменяемые; пушит и попит ТОЛЬКО
ядро в точках входа в чужой код, всегда через `frame_scope` (`try/finally`). В asyncio-задачи стек
копируется штатно (`contextvars`), в потоки — только обёртками слоя `sync/` (`copy_context`); голый поток
стартует с пустым стеком — и это правильно: гейты видят «чистые» флаги.

Стек хранится кортежем (неизменяемым): пуш — новый кортеж в переменную, поп — `reset(token)`; ни один
кадр не мутируется, снимок — сам кортеж.
"""
#: MECHANISM: Идентичность и контекст
import contextvars
import dataclasses

from kernel.entities.identifiers import Identifier

#: Виды кадров (арх 040 §2.1): функция модуля / тело тула / обработчик события / акт / публичная функция /
#: эффектор / атомарная операция ядра / задача. Кадр «задача» ставит ядро первым делом внутри любой своей
#: asyncio-задачи (`kernel/tasks.py`); форма обработчика по кадру не различается: обработчик с кадром «задача»
#: ниже в стеке — асинхронный.
FRAME_MODULE_FUNCTION = 'module_function'
FRAME_TOOL_BODY = 'tool_body'
FRAME_HANDLER = 'handler'
FRAME_ACT = 'act'
FRAME_PUBLIC_FUNCTION = 'public_function'
FRAME_EFFECTOR = 'effector'
FRAME_ATOMIC_OPERATION = 'atomic_operation'
FRAME_TASK = 'task'
#: Вливание снимка (1.15в; арх 090 §6): кадр открыт на всю фазу 2 — по нему `kernel_is_snapshot_loading_atomic()`
#: отвечает истину синхронным подписчикам и задачам, поставленным из них; воскрешённые тела стартуют без него.
FRAME_SNAPSHOT_LOAD = 'snapshot_load'
FRAME_KINDS = frozenset((FRAME_MODULE_FUNCTION, FRAME_TOOL_BODY, FRAME_HANDLER, FRAME_ACT, FRAME_PUBLIC_FUNCTION,
                         FRAME_EFFECTOR, FRAME_ATOMIC_OPERATION, FRAME_TASK, FRAME_SNAPSHOT_LOAD))

_stack = contextvars.ContextVar('fmaos_action_context', default=())


@dataclasses.dataclass(frozen=True, slots=True)
class ActionFrame:
    """Кадр контекста действия: вид + идентичность (имена и id, никаких снимков лент)."""

    kind: str
    module: str | None = None
    activity: Identifier | None = None       # id активности — сам идентификатор, не его текст (ноль разборов)
    room: Identifier | None = None
    entity: str | None = None

    def __post_init__(self):
        if self.kind not in FRAME_KINDS:
            raise ValueError(f'вид кадра {self.kind!r} не существует; допустимые: {sorted(FRAME_KINDS)}')
        for field in ('activity', 'room'):
            value = getattr(self, field)
            if value is not None and not isinstance(value, Identifier):
                raise TypeError(f'кадр: {field} — Identifier или None, получено {type(value).__name__}')


class _FrameScope:
    """`with frame_scope(frame):` — пуш на входе, поп в `finally` (парность гарантирована)."""

    __slots__ = ('_frame', '_token')

    def __init__(self, frame):
        if not isinstance(frame, ActionFrame):
            raise TypeError(f'кадр контекста — ActionFrame, получено {type(frame).__name__}')
        self._frame = frame
        self._token = None

    def __enter__(self):
        self._token = _stack.set(_stack.get() + (self._frame,))
        return self._frame

    def __exit__(self, *exc):
        _stack.reset(self._token)
        return False


def frame_scope(frame):
    return _FrameScope(frame)


def action_context_snapshot():
    """Снимок-кортеж кадров текущего контекста (внутреннее чтение; модулям — `kernel_get_action_context_atomic`)."""
    return _stack.get()


def current_frame():
    stack = _stack.get()
    return stack[-1] if stack else None


def current_module():
    """Имя модуля с вершины стека или `None` — структурный факт «чей код исполняется» (для кадров и гейтов);
    всё, что отвечает на вопрос «кто» наружу, — `current_identity()`."""
    for frame in reversed(_stack.get()):
        if frame.module is not None:
            return frame.module
    return None


#: Кадры, под которыми исполняется код самого ядра: атомарная операция и вливание снимка (ТЗ 1.15ж, пакет 6.13).
_KERNEL_FRAMES = frozenset((FRAME_ATOMIC_OPERATION, FRAME_SNAPSHOT_LOAD))


def in_kernel_frame():
    """Исполняется ли сейчас код ядра от своего имени: стек пуст (само ядро, поток читателя канала), на вершине —
    атомарная операция или вливание снимка, либо задача ядра, под которой нет модуля (задача модуля — не ядро)."""
    top = current_frame()
    if top is None or top.kind in _KERNEL_FRAMES:
        return True
    return top.kind == FRAME_TASK and current_module() is None


#: Идентичность вызывающего, когда в контексте действия нет модуля: само ядро (владелец его регистраций и ключей).
KERNEL_IDENTITY = 'kernel'


def identity_of(module):
    """Идентичность владения по имени модуля — единственное место вывода (арх 040 §2.1; арх 060 «Имя модуля»:
    каноническое имя строчное, сравнение — casefold): `None` (модуля в контексте нет) — само ядро. На ней стоят
    владение регистрациями и ключами, карантин актов, границы выгрузки модуля."""
    return module.casefold() if module is not None else KERNEL_IDENTITY


def module_of_identity(identity):
    """Обратно: имя модуля для кадра контекста по идентичности владения; у ядра модуля нет — `None`
    («модуля по имени kernel» не существует)."""
    return None if identity == KERNEL_IDENTITY else identity


def current_identity():
    """Идентичность вызывающего для владения: `identity_of` имени модуля с вершины стека."""
    return identity_of(current_module())


class _KernelIdentityScope:
    """`with acting_as_kernel_scope():` — участок ядерного кода, действующего от собственного имени, внутри чужого
    кадра (тело процессной комнаты под кадром тела комнатного тула): процессы и каналы миров принадлежат ядру,
    талоны их потоков — идентичности ядра. Стек на участке пуст; на выходе — прежний."""

    __slots__ = ('_token',)

    def __enter__(self):
        self._token = _stack.set(())
        return None

    def __exit__(self, *exc):
        _stack.reset(self._token)
        return False


#: Места, где код ядра действует от собственного имени внутри чужого кадра (ТЗ 1.15ж, пакет 6.16; вердикт 2.10) —
#: перечнем, не категорией: новое место — строка здесь и обоснование в отчёте захода.
KERNEL_SCOPE_SITES = frozenset((
    'rooms.remote_body',            # тело удалённой комнаты: процессы и каналы миров принадлежат ядру
    'tools.restore_execution',      # воскрешение записи исполнения тула из снимка: тело — ядра, владелец — из записи
    'globals.apply_mirrored',       # волна глобальных от родителя: запись в хранилище от имени ядра, без зеркала назад
    'serialization.pack_meta',      # структурная запись с полным набором областей
    'serialization.chunk_identity', # восстановление ID при распаковке
    'snapshots.materialize_meta',   # перенос владельцев при подготовке мира
    'snapshots.materialize_extension',  # ID общего результата дописываний без полной записи чанка
    'multimodal.result_values',     # назначение владельца результата в процессе ядра
    'serialization.restore_meta',   # разбор структурной записи меты: владельцы — как в записи (пакет 6.13)
    'multimodal.adopt_result',      # мета результата эффектора: владелец ключей — модуль-владелец эффектора (26.10)
))


def acting_as_kernel_scope(site):
    """`site` — имя места из `KERNEL_SCOPE_SITES`; незнакомое — `ValueError`."""
    if site not in KERNEL_SCOPE_SITES:
        raise ValueError(f'участок ядра от своего имени «{site}» не в перечне KERNEL_SCOPE_SITES (kernel/action_context.py)')
    return _KernelIdentityScope()
