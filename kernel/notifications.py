# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelNotifications` — оповещения ядра и boot-лог (арх 040 §1.1; концепт 040 «Оповещения»; навык `kernel` §11).

Логгера в системе нет: единственная летопись — кадры снимков (090), оповещения едут в них. Здесь — рождение
оповещения (атомарная копейка: запись в кольцо последних N) и boot-лог: до-ядерный `main` передаёт открытый
поток, ядро дублирует в него каждое оповещение и вехи сборки построчно с `flush` после строки, чтобы при
смерти в фазе сборки последняя строка была на диске; после «boot complete» поток закрывается (флаг «весь
запуск» держит открытым). Ядро файл не открывает — только пишет в переданный поток. Последний рубеж
(концепт 040): ERROR/CRITICAL дублируются прямым `sys.stderr.write` минуя всё — защита агонии.

Глобальное событие оповещения — менеджер событий (заход 1.4). Redaction конфиденциального — дисциплина
источника; заглушка-интерфейс `redact()` здесь (модуль безопасности — фаза 3).
"""
import collections
import dataclasses
import datetime
import sys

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


class BootLog:
    """Поток boot-лога: строка + `flush`; закрытый или отсутствующий поток — тихо ничего (это дубль, не летопись)."""

    __slots__ = ('_stream',)

    def __init__(self, stream):
        self._stream = stream

    @property
    def stream(self):
        stream = self._stream
        return stream if stream is not None and not getattr(stream, 'closed', False) else None

    def write(self, source, severity, code, text):
        stream = self.stream
        if stream is None:
            return
        stream.write(f'{system_acts.wall_clock_text_or_dash()} | {source} | {severity} | {code} | {text}\n')
        stream.flush()

    def close(self):
        stream = self.stream
        self._stream = None
        if stream is not None:
            stream.close()


def redact(payload):
    """Заглушка-интерфейс Redaction: модуль безопасности (фаза 3) подменит; сейчас — нагрузка как есть."""
    return payload


class KernelNotifications(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'notifications')
        self._ring = collections.deque(maxlen=kernel.settings.notification_ring)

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
        self._kernel.bootlog_writer.write(source, severity, code, str(payload))
        if SEVERITIES.index(severity) >= SEVERITIES.index(STDERR_FROM):
            sys.stderr.write(f'[{severity}] {source} {code}: {payload}\n')
        return entry

    def ring_snapshot(self):
        """Кортеж последних оповещений (диагностика; согласованность — на момент копии)."""
        return tuple(self._ring)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['ring'] = len(self._ring)
        snapshot['bootlog_open'] = self._kernel.bootlog is not None
        return snapshot
