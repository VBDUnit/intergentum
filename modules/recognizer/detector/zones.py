# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разметка зон текста (концепт «Форматы», ТЗ 2.3 §2.5) — только по структуре, без анализа языка.

Рассуждения: пары маркеров из настроек; незакрытая пара тянется до конца текста — `thinking_open`, закрытая —
`thinking_closed`. Чанк с меткой инференса `inference.field=thinking` — рассуждение целиком: открытое, если после
него в сообщении нет обычного текста (модель так и не вышла из размышлений), иначе закрытое. Цитаты — строки
markdown `>`. Блоки кода — ```` ``` ```` с меткой языка или без; незакрытый блок тянется до конца. Внутренняя зона
побеждает внешнюю."""
import dataclasses

from modules.recognizer.detector.model import (ZONE_FENCE, ZONE_PLAIN, ZONE_QUOTE, ZONE_THINKING_CLOSED,
                                               ZONE_THINKING_OPEN)

FIELD_THINKING = 'thinking'
FENCE_MARK = '```'


@dataclasses.dataclass(frozen=True)
class Zone:
    start: int
    end: int
    kind: str
    label: str = ''                              # метка языка блока кода
    inner_start: int = 0                         # содержимое блока кода без строки-открывашки и закрывашки
    inner_end: int = 0


class ZoneMapper:
    def __init__(self, thinking_pairs):
        self._pairs = tuple((open_, close) for open_, close in thinking_pairs if open_)

    def map(self, text, field_thinking=None):
        """Зоны текста по порядку начала. `field_thinking` — `None` (метки нет) / `True` (открытое) / `False`."""
        if field_thinking is not None:
            return (Zone(0, len(text), ZONE_THINKING_OPEN if field_thinking else ZONE_THINKING_CLOSED),)
        zones = list(self._thinking(text))
        zones.extend(self._fences(text))
        zones.extend(self._quotes(text))
        return tuple(sorted(zones, key=lambda zone: (zone.start, -zone.end)))

    def _thinking(self, text):
        for open_, close in self._pairs:
            i = 0
            while True:
                at = text.find(open_, i)
                if at < 0:
                    break
                end = text.find(close, at + len(open_)) if close else -1
                if end < 0:
                    yield Zone(at, len(text), ZONE_THINKING_OPEN)
                    break
                yield Zone(at, end + len(close), ZONE_THINKING_CLOSED)
                i = end + len(close)

    @staticmethod
    def _fences(text):
        i = 0
        while True:
            at = text.find(FENCE_MARK, i)
            if at < 0:
                return
            if at > 0 and text[at - 1] not in '\n':
                i = at + len(FENCE_MARK)
                continue
            line_end = text.find('\n', at)
            if line_end < 0:
                return
            label = text[at + len(FENCE_MARK):line_end].strip()
            close = text.find('\n' + FENCE_MARK, line_end)
            if close < 0:
                yield Zone(at, len(text), ZONE_FENCE, label, line_end + 1, len(text))
                return
            yield Zone(at, close + 1 + len(FENCE_MARK), ZONE_FENCE, label, line_end + 1, close)
            i = close + 1 + len(FENCE_MARK)

    @staticmethod
    def _quotes(text):
        start = 0
        while start <= len(text):
            end = text.find('\n', start)
            end = len(text) if end < 0 else end
            if text[start:end].lstrip(' ').startswith('>'):
                yield Zone(start, end, ZONE_QUOTE)
            if end >= len(text):
                return
            start = end + 1


def zone_of(zones, start, end):
    """Самая внутренняя зона, целиком накрывающая спан `[start, end)`; нет — обычный текст."""
    best = None
    for zone in zones:
        if zone.start <= start and end <= zone.end:
            if best is None or (zone.end - zone.start) <= (best.end - best.start):
                best = zone
    return best if best is not None else Zone(0, 0, ZONE_PLAIN)
