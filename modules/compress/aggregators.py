# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Механизмы обобщения метрик (концепт «Метрики»; арх справки §4) — единственное место лимитов чисел в системе.

`Aggregator` — вид (`SUM` | `MAX`) и числовой тип (`int` | `float` | `decimal`). Кламп — на каждом шаге: значение от
анализатора приводится к типу и зажимается, промежуточная сумма — тоже. Лимиты канона:
- `int` — от `-2^256` до `+2^256`;
- `float` — диапазон 32-битного числа с плавающей точкой (сознательный выбор архитектора, не описка);
- `decimal` — от `-10^100` до `10^100`, модуль показателя степени не больше 100.

Бесконечности зажимаются в край диапазона. Не-число (NaN) — тоже в верхний край: метрика, которую нельзя измерить,
считается недостигнутой (пессимистично: сжатие не объявит победу по неизмеримому; бесполезные итерации его остановят).
# CANON-QUESTION: канон говорит «±inf/NaN гасятся клампом», не называя, куда идёт NaN; выбран верхний край.

Пустой набор обобщается в ноль своего типа (концепт: «максимум» по единичкам даёт 0, если чанков нет)."""
import dataclasses
import decimal
import math

SUM = 'SUM'
MAX = 'MAX'
KINDS = (SUM, MAX)
INT = 'int'
FLOAT = 'float'
DECIMAL = 'decimal'
TYPES = (INT, FLOAT, DECIMAL)

INT_LIMIT = 2 ** 256
#: Наибольшее конечное 32-битное число с плавающей точкой (IEEE 754 binary32).
FLOAT_LIMIT = 3.4028234663852886e38
DECIMAL_EXPONENT_LIMIT = 100
DECIMAL_LIMIT = decimal.Decimal(10) ** DECIMAL_EXPONENT_LIMIT
#: Точность, при которой число до 10^100 с шагом 10^-100 представимо целиком (201 знак) — с запасом.
_CONTEXT = decimal.Context(prec=210, Emax=999, Emin=-999, rounding=decimal.ROUND_HALF_EVEN, traps=[])
_DECIMAL_STEP = decimal.Decimal(1).scaleb(-DECIMAL_EXPONENT_LIMIT)


class MetricValueError(TypeError):
    """Значение метрики — не число: анализатор вернул что-то иное (строку, `None`, структуру)."""


def _is_number(value):
    return isinstance(value, (int, float, decimal.Decimal))           # bool — подкласс int


def clamp_int(value):
    return max(-INT_LIMIT, min(INT_LIMIT, value))


def clamp_float(value):
    if math.isnan(value):
        return FLOAT_LIMIT
    return max(-FLOAT_LIMIT, min(FLOAT_LIMIT, value))


def clamp_decimal(value):
    with decimal.localcontext(_CONTEXT):
        if value.is_nan():
            return DECIMAL_LIMIT
        if value > DECIMAL_LIMIT:
            return DECIMAL_LIMIT
        if value < -DECIMAL_LIMIT:
            return -DECIMAL_LIMIT
        if value and value.as_tuple().exponent < -DECIMAL_EXPONENT_LIMIT:
            return value.quantize(_DECIMAL_STEP)
        return value


def coerce(value, number_type):
    """Значение анализатора → число типа `number_type`, зажатое в лимиты. `bool` — 0/1; не-число — `MetricValueError`.
    Дробное в `int` — отбрасыванием дробной части (к нулю)."""
    if not _is_number(value):
        raise MetricValueError(f'значение метрики — не число: {type(value).__name__}')
    if number_type == INT:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            return clamp_int(value)
        if isinstance(value, float):
            if math.isnan(value):
                return INT_LIMIT
            if math.isinf(value):
                return INT_LIMIT if value > 0 else -INT_LIMIT
            return clamp_int(int(value))
        with decimal.localcontext(_CONTEXT):
            if value.is_nan():
                return INT_LIMIT
            if value.is_infinite():
                return INT_LIMIT if value > 0 else -INT_LIMIT
            return clamp_int(int(clamp_decimal(value)))
    if number_type == FLOAT:
        if isinstance(value, int) and abs(value) > INT_LIMIT:
            value = clamp_int(value)
        return clamp_float(float(value))
    if number_type == DECIMAL:
        with decimal.localcontext(_CONTEXT):
            if isinstance(value, bool):
                return decimal.Decimal(int(value))
            if isinstance(value, float):
                if math.isnan(value):
                    return DECIMAL_LIMIT
                if math.isinf(value):
                    return DECIMAL_LIMIT if value > 0 else -DECIMAL_LIMIT
                return clamp_decimal(decimal.Decimal(repr(value)))
            return clamp_decimal(decimal.Decimal(value))
    raise ValueError(f'числовой тип — одно из {TYPES}, получено {number_type!r}')


def parse_number(source, number_type):
    """Число из файла политики в тип `number_type`: число как есть, строка — разбором (для чисел, которых формат
    файла не держит: целые больше 64 бит в TOML, Decimal в YAML и TOML). Строка не разбирается — `ValueError`."""
    if isinstance(source, str):
        text = source.strip().replace('_', '')
        try:
            if number_type == INT:
                source = int(text, 10)
            elif number_type == FLOAT:
                source = float(text)
            elif number_type == DECIMAL:
                with decimal.localcontext(_CONTEXT):
                    source = decimal.Decimal(text)
                    if not source.is_finite():
                        raise ValueError(text)
            else:
                raise ValueError(f'числовой тип — одно из {TYPES}, получено {number_type!r}')
        except (ValueError, decimal.InvalidOperation) as error:
            raise ValueError(f'не число типа {number_type}: {source!r}') from error
    return coerce(source, number_type)


def zero(number_type):
    return {INT: 0, FLOAT: 0.0, DECIMAL: decimal.Decimal(0)}[number_type]


@dataclasses.dataclass(frozen=True)
class Aggregator:
    """Обобщение набора чисел одного типа метрики в одно число; кламп — на каждом шаге."""
    kind: str
    type: str = INT

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f'вид обобщения — одно из {KINDS}, получено {self.kind!r}')
        if self.type not in TYPES:
            raise ValueError(f'числовой тип обобщения — одно из {TYPES}, получено {self.type!r}')

    def fold(self, accumulated, value):
        """Добавить значение анализатора к накопленному (`None` — пока ничего): приведение и кламп значения и
        результата. Так пачка растёт по кандидату без пересчёта всех (триплеты ограничения пачки)."""
        value = coerce(value, self.type)
        if accumulated is None:
            return value
        if self.kind == MAX:
            return value if value > accumulated else accumulated
        if self.type == DECIMAL:
            with decimal.localcontext(_CONTEXT):
                return clamp_decimal(accumulated + value)
        return coerce(accumulated + value, self.type)

    def result(self, accumulated):
        """Итог свёртки: пустой набор — ноль своего типа."""
        return zero(self.type) if accumulated is None else accumulated

    def aggregate(self, values):
        """Набор значений → одно число (максимум из отрицательных отрицателен; пустой набор — ноль)."""
        accumulated = None
        for value in values:
            accumulated = self.fold(accumulated, value)
        return self.result(accumulated)
