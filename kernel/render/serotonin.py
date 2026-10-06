# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бюджет рендера — «серотонин» (концепт 040 «Защищённая функция генерации текста по шаблону»; арх 040 §6.4;
ТЗ 1.12 §1 п.11; записка §4).

Стресс — оценка вероятности опасности, а не вычислительной сложности: чем больше данных и глубже вложенность, тем
дороже. Порядок строгий: каждое слагаемое списывается отдельно и сразу проверяется; операция выполняется только
после последней проверки. Складывать слагаемые в сумму и вычитать одним махом запрещено: ответ на границе был бы
тем же, но операция, на которую не хватило, уже выполнилась бы. Нулевое слагаемое не списывается — «ничто не стоит
ноль» обеспечивает первое слагаемое любой операции, равное 1 или больше.
"""
import decimal
import math

from kernel.render.errors import RenderBurnoutError


class Serotonin:
    """Остаток бюджета одного рендера; `where()` даёт `(строка, столбец)` текущей операции для ошибки."""

    __slots__ = ('_left', '_where')

    def __init__(self, units, where):
        self._left = units
        self._where = where

    def charge(self, units):
        if units <= 0:
            return
        self._left -= units
        if self._left <= 0:
            line, column = self._where()
            raise RenderBurnoutError('burnout: бюджет рендера (серотонин) исчерпан', line, column)

    def text(self, length, level, value=None):
        """Добавление текста длиной `length` на уровне вложенности `level` (значение — для чисел до перевода)."""
        self.charge(1)
        self.charge(level)
        if isinstance(value, int) and not isinstance(value, bool):
            self.charge(max(0, value.bit_length() - 64) * level)
        elif isinstance(value, decimal.Decimal) and value.is_finite():
            sign, digits, exponent = value.as_tuple()
            self.charge(max(0, int(''.join(map(str, digits)) or '0').bit_length() - 64) * level)
            self.charge(abs(exponent) * level)
        self.charge(max(0, length.bit_length() - 12) * level)
        self.charge(length)
        self.charge(max(0, length - 1) * level)

    def enter(self, level):
        """Вход в блок (`if`, `iif`, `each`, вариативность, `lod`, ветка `else`): ⌈1.11^уровень⌉."""
        self.charge(math.ceil(1.11 ** level))
