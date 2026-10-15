# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Доклад об ошибке и его строка (арх 080 §1, §5; `general-coding` §4.6; записка `design_errors.md` §4).

Доклад — неизменяемая запись; снимок контекста тощий: имена кадров, не объекты (080 §5). Строка доклада одна на всё:
её несут оповещение `errors.reported`, примечание к исключению, которое уходит вызывающему, и событие.
"""
import dataclasses

from kernel.errors.kinds import ErrorAction, ErrorKind

#: Слова критичности в строке доклада.
CRITICAL_WORD = 'критический'
NONCRITICAL_WORD = 'некритический'


def frame_name(frame):
    """Тощее имя кадра: `вид(модуль/сущность)`; кадр без модуля — ядро."""
    who = frame.module if frame.module is not None else 'kernel'
    return f'{frame.kind}({who}/{frame.entity})' if frame.entity else f'{frame.kind}({who})'


@dataclasses.dataclass(frozen=True, slots=True)
class ErrorReport:
    """Класс, виновник и его критичность, где, класс и текст исключения, тощий контекст, действие политики, трасса
    исключения текстом (пустая, если исключение не поднималось)."""

    kind: ErrorKind
    culprit: str
    critical: bool
    where: str
    error_type: str
    error_text: str
    context: tuple
    action: ErrorAction
    trace: str = ''

    def describe(self):
        """`[класс] виновник «модуль» (критичность), где: …: Класс: текст; контекст: кадр ← кадр ← …`."""
        word = CRITICAL_WORD if self.critical else NONCRITICAL_WORD
        context = ' ← '.join(reversed(self.context)) if self.context else '—'
        return (f'[{self.kind.value}] виновник «{self.culprit}» ({word}), где: {self.where}: '
                f'{self.error_type}: {self.error_text}; контекст: {context}')

    def as_payload(self):
        """Нагрузка оповещения `errors.reported` — поля доклада простыми типами (они едут в кадр снимка сериализацией
        078) и строка `text` для людей (stderr, boot-лог)."""
        return {'text': self.describe(), 'kind': self.kind.value, 'culprit': self.culprit, 'critical': self.critical,
                'where': self.where, 'error_type': self.error_type, 'error_text': self.error_text,
                'context': list(self.context), 'action': self.action.value, 'trace': self.trace}
