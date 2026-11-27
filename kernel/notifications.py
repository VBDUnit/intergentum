# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelNotifications` — оповещения ядра и boot-лог (арх 040 §1.1; концепт 040 «Оповещения»; навык `kernel` §11).

Логгера в системе нет: единственная летопись — кадры снимков (090), оповещения едут в них. Здесь — рождение
оповещения (атомарная копейка: запись в кольцо последних N) и boot-лог: до-ядерный `main` передаёт открытый
поток, ядро дублирует в него каждое оповещение и вехи сборки построчно с `flush` после строки, чтобы при
смерти в фазе сборки последняя строка была на диске; после «boot complete» поток закрывается (флаг «весь
запуск» держит открытым). Ядро файл не открывает — только пишет в переданный поток. Последний рубеж
(концепт 040): ERROR/CRITICAL дублируются выделенным писателем мимо актов — защита агонии.

Глобальное событие оповещения — менеджер событий (заход 1.4). Redaction конфиденциального — дисциплина
источника; заглушка-интерфейс `redact()` здесь (модуль безопасности — фаза 3).
"""
import collections
import dataclasses
import datetime

from kernel import system_acts
from kernel.action_context import action_context_snapshot, current_identity
from kernel.atomic import atomic_operation
from kernel.subsystem import KernelSubsystem

#: Уровни оповещений (концепт 040): TRACE..CRITICAL — константами, литералы вне этого файла ловит линтер
#: (`enumeration_literal_outside_owner`; второе ревью, S-08).
SEVERITY_TRACE = 'TRACE'
SEVERITY_DEBUG = 'DEBUG'
SEVERITY_INFO = 'INFO'
SEVERITY_WARNING = 'WARNING'
SEVERITY_ERROR = 'ERROR'
SEVERITY_CRITICAL = 'CRITICAL'
SEVERITIES = (SEVERITY_TRACE, SEVERITY_DEBUG, SEVERITY_INFO, SEVERITY_WARNING, SEVERITY_ERROR, SEVERITY_CRITICAL)

#: С этого уровня — дубль в stderr минуя всё (защита агонии).
STDERR_FROM = SEVERITY_ERROR


@dataclasses.dataclass(frozen=True, slots=True)
class Notification:
    """Оповещение ядра: время (`datetime`; `None` до старта актов), уровень, код `модуль.событие`, нагрузка,
    источник, контекст действия."""

    time: datetime.datetime | None       # `None` — до старта актов
    severity: str
    code: str
    payload: object
    source: str
    context: tuple


def payload_text(payload):
    """Текст оповещения для людей (stderr, boot-лог): у нагрузки-словаря с полем `text` — оно (поля — для машин и
    кадров снимков, заход 1.16), у прочих — `str`."""
    if isinstance(payload, dict) and isinstance(payload.get('text'), str):
        return payload['text']
    return str(payload)


def redact(payload):
    """Заглушка-интерфейс Redaction: модуль безопасности (фаза 3) подменит; сейчас — нагрузка как есть."""
    return payload


class KernelNotifications(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'notifications')
        self._ring = collections.deque(maxlen=kernel.settings.notification_ring)
        #: Крючок журнала снимков (1.15б): каждое оповещение — событие интервала кадра, кольцо его не ограничивает.
        self._snapshot_hooks = None

    def attach_snapshot_hooks(self, hooks):
        self._snapshot_hooks = hooks

    @atomic_operation('kernel.notify')
    def kernel_notify_atomic(self, severity, code, payload=None, *, source=None):
        """Родить оповещение: кольцо + boot-лог; ERROR/CRITICAL — ещё и stderr. Атомарная копейка."""
        if severity not in SEVERITIES:
            raise ValueError(f'уровень оповещения {severity!r} не существует; допустимые: {SEVERITIES}')
        if not isinstance(code, str) or '.' not in code or code.startswith('.') or code.endswith('.'):
            raise ValueError(f'код оповещения — «модуль.событие», получено {code!r}')
        if source is None:
            source = current_identity()           # одна сущность «кто»: идентичность, у ядра — KERNEL_IDENTITY
        payload = redact(payload)
        entry = Notification(system_acts.local_datetime_or_none(), severity, code, payload, source,
                             action_context_snapshot())
        self._ring.append(entry)
        hooks = self._snapshot_hooks
        if hooks is not None:
            hooks.note_notification(entry)
        text = payload_text(payload)
        self._kernel.bootlog_writer.write(source, severity, code, text)
        if SEVERITIES.index(severity) >= SEVERITIES.index(STDERR_FROM):
            self._kernel.stderr_writer.submit(severity, str(source), code, text)
        return entry

    def ring_snapshot(self):
        """Кортеж последних оповещений (диагностика; согласованность — на момент копии)."""
        return tuple(self._ring)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['stderr'] = self._kernel.stderr_writer.debug_snapshot()
        snapshot['ring'] = len(self._ring)
        snapshot['bootlog_open'] = self._kernel.bootlog_path is not None
        return snapshot
