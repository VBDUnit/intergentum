# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Время аргумента тула — одна правда для тела тула и для права (утверждение `video_audio.time_in_range`).

Агент пишет время секундами числом (`12.5`) или часами-минутами-секундами (`1:02.3`, `00:01:02.300`). Разбор — здесь,
и его зовут и тулы (`tools/common.seconds`), и утверждение над аргументом: что пустит право, то и примет тело, ни больше
ни меньше. Прежде право расписывало разбор такой строки примитивами деревьев — по ~200 строк YAML на поле (трасса coral
12.11: блок прав навыка `video-audio-basics` — 316 тыс. знаков, две трети — поля времени).

Форма строгая — та, что держало прежнее дерево права: только ASCII-цифры и точка (без `+`, `_`, `e`, `inf`, юникодных
цифр и пробелов по краям); число — не длиннее 12 знаков; часы — одна-две цифры, минуты и секунды — до 59, доли — до шести
цифр."""
import re

#: Секунды числом: цифры с необязательной дробью (`5`, `1.5`, `5.`, `.5`). Статичный шаблон кода.
_NUMBER = re.compile(r'(?:\d+(?:\.\d*)?|\.\d+)', re.ASCII)
#: `ч:мм:сс.доли` / `мм:сс.доли`. Статичный шаблон кода.
_CLOCK = re.compile(r'(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2})(?:\.(\d{1,6}))?', re.ASCII)
NUMBER_LENGTH = 12
EXPECTED = 'seconds (such as 12.5) or hh:mm:ss.ff'


class MomentError(ValueError):
    """Строка — не время: текст причины по-английски (уходит агенту из тела тула и из права)."""


def parse_seconds(value):
    """Строка времени → секунды (`float`, не меньше нуля); пустая строка — `None`; не время — `MomentError`."""
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise MomentError(f'{EXPECTED}, got {value!r}')
    match = _CLOCK.fullmatch(value)
    if match:
        hours, minutes, secs, fraction = match.groups()
        if int(minutes) > 59 or int(secs) > 59:
            raise MomentError(f'minutes and seconds go up to 59, got {value!r}')
        return int(hours or 0) * 3600 + int(minutes) * 60 + int(secs) + float(f'0.{fraction or 0}')
    if len(value) <= NUMBER_LENGTH and _NUMBER.fullmatch(value):
        return float(value)
    raise MomentError(f'{EXPECTED}, got {value!r}')
