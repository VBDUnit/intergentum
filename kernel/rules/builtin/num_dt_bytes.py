# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные `num.*`, `dt.*`, `bytes.*` (каталог 042_builtin §7–§9).

Не тот тип аргумента — провал с причиной «ожидалось число», не исключение: «аргумент — число от 1 до 3» для
строки ложно. NaN не попадает ни в один диапазон. Время «сейчас» — только из контекста проверки (`dt.now_asserts`),
никогда из системы.
"""
import calendar
import datetime
import math
from decimal import Decimal
from fractions import Fraction

from kernel.rules import kit
from kernel.rules.builtin._base import P, Why, composite, expect, in_range, is_num, leaf
from kernel.rules.model import dt_now

# --- num ---


def _finite(value):
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Decimal):
        return value.is_finite()
    return True


@leaf('num.is_number', (), 'аргумент — число', 'the argument is a number')
def num_is_number(argument):
    return is_num(argument)


@leaf('num.is_integer', (), 'аргумент — целое число', 'the argument is an integer')
def num_is_integer(argument):
    if not is_num(argument):
        return expect('num', argument)
    if isinstance(argument, int):
        return True
    if not _finite(argument):
        return False
    if isinstance(argument, float):
        return argument.is_integer()
    if isinstance(argument, Decimal):
        return argument == argument.to_integral_value()
    return argument.denominator == 1


@leaf('num.is_multiple_of', (P('divisor', 'number'),), 'аргумент кратен {divisor}', 'the argument is a multiple of {divisor}')
def num_is_multiple_of(argument, divisor):
    if not is_num(argument):
        return expect('num', argument)
    if divisor == 0:
        return Why('делитель 0: кратность не определена', 'divisor is 0: multiplicity is undefined')
    if not (_finite(argument) and _finite(divisor)):
        return False
    return Fraction(argument) % Fraction(divisor) == 0


def _number_leaf(name, ru, en, test):
    @leaf(name, (P('value', 'number'),), ru, en)
    def body(argument, value):
        if not is_num(argument):
            return expect('num', argument)
        try:
            return test(argument, value)
        except (TypeError, ArithmeticError):
            return False
    return body


num_greater_than = _number_leaf('num.greater_than', 'больше {value}', 'greater than {value}', lambda a, v: a > v)
num_less_than = _number_leaf('num.less_than', 'меньше {value}', 'less than {value}', lambda a, v: a < v)
num_greater_or_equal = _number_leaf('num.greater_or_equal', 'не меньше {value}', 'greater than or equal to {value}',
                                    lambda a, v: a >= v)
num_less_or_equal = _number_leaf('num.less_or_equal', 'не больше {value}', 'less than or equal to {value}',
                                 lambda a, v: a <= v)
num_abs_equals = _number_leaf('num.abs_equals', 'модуль равен {value}', 'absolute value equals {value}',
                              lambda a, v: abs(a) == v)
num_abs_greater_than = _number_leaf('num.abs_greater_than', 'модуль больше {value}', 'absolute value greater than {value}',
                                    lambda a, v: abs(a) > v)
num_abs_less_than = _number_leaf('num.abs_less_than', 'модуль меньше {value}', 'absolute value less than {value}',
                                 lambda a, v: abs(a) < v)
num_abs_greater_or_equal = _number_leaf('num.abs_greater_or_equal', 'модуль не меньше {value}',
                                        'absolute value greater than or equal to {value}', lambda a, v: abs(a) >= v)
num_abs_less_or_equal = _number_leaf('num.abs_less_or_equal', 'модуль не больше {value}',
                                     'absolute value less than or equal to {value}', lambda a, v: abs(a) <= v)


@leaf('num.in_range', (P('min', 'number'), P('max', 'number')), 'число от {min} до {max}', 'a number from {min} to {max}')
def num_in_range(argument, **bounds):
    if not is_num(argument):
        return expect('num', argument)
    return in_range(argument, bounds['min'], bounds['max'])


@composite('num.abs_asserts', (P('inner', 'assertion'),), 'для модуля числа верно: {inner}',
           'for the absolute value: {inner}')
def num_abs_asserts(argument, ctx, inner):
    if not is_num(argument):
        return kit.fail(ctx, 'ожидалось число', 'a number was expected')
    return (yield from kit.transform(abs(argument), inner, ctx, ('модуля числа', 'the absolute value')))


def _bits(value):
    if isinstance(value, int):
        return value.bit_length() if value >= 0 else (~value).bit_length() + 1
    if isinstance(value, float):
        return 64
    return None


@leaf('num.bit_length_in_range', (P('min', 'int'), P('max', 'int')), 'занимает от {min} до {max} бит',
      'takes from {min} to {max} bits')
def num_bit_length_in_range(argument, **bounds):
    if not is_num(argument):
        return expect('num', argument)
    bits = _bits(argument)
    if bits is None:
        return Why('разрядность определена для целых и float', 'bit length is defined for integers and floats')
    return in_range(bits, bounds['min'], bounds['max'])


def _digits(value):
    """Цифры модуля числа в десятичной записи без экспоненты; у бесконечности и NaN — `None`."""
    if isinstance(value, int):
        text = str(abs(value))
    elif not _finite(value):
        return None
    elif isinstance(value, Fraction):
        text = format(abs(Decimal(value.numerator) / Decimal(value.denominator)), 'f')
    else:
        text = format(abs(Decimal(value)), 'f')
    return [int(char) for char in text if char.isdigit()]


@composite('num.digits_as_list', (P('inner', 'assertion'),), 'для списка цифр числа верно: {inner}',
           'for the list of digits: {inner}')
def num_digits_as_list(argument, ctx, inner):
    if not is_num(argument):
        return kit.fail(ctx, 'ожидалось число', 'a number was expected')
    digits = _digits(argument)
    if digits is None:
        return kit.fail(ctx, 'у бесконечности и NaN нет цифр', 'infinity and NaN have no digits')
    return (yield from kit.transform(kit.limited(digits, 'цифры числа'), inner, ctx,
                                     ('списка цифр числа', 'the list of digits')))


@leaf('num.is_infinity', (P('sign', 'choice', 'any', ('plus', 'minus', 'any')),), 'бесконечность ({sign})',
      'infinity ({sign})')
def num_is_infinity(argument, sign):
    if not is_num(argument) or _finite(argument):
        return False
    if isinstance(argument, Decimal) and argument.is_nan() or isinstance(argument, float) and math.isnan(argument):
        return False
    positive = argument > 0
    return sign == 'any' or (sign == 'plus') == positive


def _is_nan(value):
    return isinstance(value, float) and math.isnan(value) or isinstance(value, Decimal) and value.is_nan()


@leaf('num.is_nan', (), 'не-число (NaN)', 'not a number (NaN)')
def num_is_nan(argument):
    return _is_nan(argument)


@leaf('num.is_finite', (), 'конечное число', 'a finite number')
def num_is_finite(argument):
    return is_num(argument) and _finite(argument)


@leaf('num.is_nan_or_infinity', (), 'NaN или бесконечность', 'NaN or infinity')
def num_is_nan_or_infinity(argument):
    return is_num(argument) and not _finite(argument)


@leaf('num.is_finite_in_range', (P('min', 'number'), P('max', 'number')), 'конечное число от {min} до {max}',
      'a finite number from {min} to {max}')
def num_is_finite_in_range(argument, **bounds):
    if not is_num(argument):
        return expect('num', argument)
    return _finite(argument) and in_range(argument, bounds['min'], bounds['max'])


# --- dt ---

def _is_dt(value):
    return isinstance(value, datetime.datetime)


@leaf('dt.in_range', (P('from', 'datetime'), P('to', 'datetime')), 'дата-время с {from} по {to}',
      'a datetime from {from} to {to}')
def dt_in_range(argument, **bounds):
    if not _is_dt(argument):
        return expect('datetime', argument)
    try:
        return bounds['from'] <= argument <= bounds['to']
    except TypeError:
        return Why('даты несравнимы: одна с часовым поясом, другая без', 'dates are incomparable: aware vs naive')


@leaf('dt.weekday_in', (P('days', 'weekdays'),), 'день недели — один из {days} (понедельник — 1)',
      'the weekday is one of {days} (Monday is 1)')
def dt_weekday_in(argument, days):
    if not _is_dt(argument):
        return expect('datetime', argument)
    return argument.isoweekday() in days


def _dt_part(name, ru_what, en_what, extract):
    @composite(name, (P('inner', 'assertion'),), f'для {ru_what} верно: {{inner}}', f'for the {en_what}: {{inner}}')
    def body(argument, ctx, inner):
        if not _is_dt(argument):
            return kit.fail(ctx, 'ожидалась дата-время', 'a datetime was expected')
        return (yield from kit.transform(extract(argument), inner, ctx, (ru_what, en_what)))
    return body


dt_day_asserts = _dt_part('dt.day_asserts', 'дня месяца', 'day of month', lambda value: value.day)
dt_month_asserts = _dt_part('dt.month_asserts', 'месяца', 'month', lambda value: value.month)
dt_year_asserts = _dt_part('dt.year_asserts', 'года', 'year', lambda value: value.year)
dt_hour_asserts = _dt_part('dt.hour_asserts', 'часа', 'hour', lambda value: value.hour)
dt_minute_asserts = _dt_part('dt.minute_asserts', 'минуты', 'minute', lambda value: value.minute)
dt_second_asserts = _dt_part('dt.second_asserts', 'секунды', 'second', lambda value: value.second)
dt_week_of_year_asserts = _dt_part('dt.week_of_year_asserts', 'номера недели года (ISO)', 'ISO week of year',
                                   lambda value: value.isocalendar()[1])


@leaf('dt.is_leap_year', (), 'год високосный', 'the year is a leap year')
def dt_is_leap_year(argument):
    if not _is_dt(argument):
        return expect('datetime', argument)
    return calendar.isleap(argument.year)


@composite('dt.now_asserts', (P('inner', 'assertion'),), 'для текущего времени верно: {inner}',
           'for the current time: {inner}')
def dt_now_asserts(argument, ctx, inner):
    return (yield from kit.transform(dt_now(ctx), inner, ctx, ('текущего времени', 'the current time')))


# --- bytes ---

def _data(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    return None


def _byte_value(value):
    return isinstance(value, int) and 0 <= value <= 255


@leaf('bytes.all_equal', (P('value', 'int'),), 'все байты равны {value}', 'all bytes equal {value}')
def bytes_all_equal(argument, value):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    return _byte_value(value) and data.count(value) == len(data)


@leaf('bytes.at_least_n_equal', (P('n', 'int'), P('value', 'int')), 'не менее {n} байт равны {value}',
      'at least {n} bytes equal {value}')
def bytes_at_least_n_equal(argument, n, value):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    return _byte_value(value) and data.count(value) >= n


@leaf('bytes.length_in_range', (P('min', 'int'), P('max', 'int')), 'байт от {min} до {max}', 'from {min} to {max} bytes')
def bytes_length_in_range(argument, **bounds):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    return in_range(len(data), bounds['min'], bounds['max'])


@leaf('bytes.starts_with', (P('sequence', 'bytes'), P('offset', 'int', 0)), 'с байта №{offset} идут байты {sequence}',
      'bytes {sequence} start at offset {offset}')
def bytes_starts_with(argument, sequence, offset):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    return offset >= 0 and data[offset:offset + len(sequence)] == sequence


@leaf('bytes.ends_with', (P('sequence', 'bytes'), P('offset_from_end', 'int', 0)),
      'байты {sequence} стоят в конце с отступом {offset_from_end}', 'bytes {sequence} end {offset_from_end} bytes before the end')
def bytes_ends_with(argument, sequence, offset_from_end):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    end = len(data) - offset_from_end
    start = end - len(sequence)
    return offset_from_end >= 0 and start >= 0 and data[start:end] == sequence


@leaf('bytes.filled_with_from', (P('value', 'int'), P('offset', 'int')), 'с байта №{offset} до конца все равны {value}',
      'from offset {offset} to the end all bytes equal {value}')
def bytes_filled_with_from(argument, value, offset):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    if not 0 <= offset <= len(data) or not _byte_value(value):
        return False
    tail = data[offset:]
    return tail.count(value) == len(tail)


@leaf('bytes.filled_with_until', (P('value', 'int'), P('offset_from_end', 'int')),
      'от начала до отступа {offset_from_end} от конца все байты равны {value}',
      'from the start up to {offset_from_end} bytes before the end all bytes equal {value}')
def bytes_filled_with_until(argument, value, offset_from_end):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    if not 0 <= offset_from_end <= len(data) or not _byte_value(value):
        return False
    head = data[:len(data) - offset_from_end]
    return head.count(value) == len(head)


@leaf('bytes.sequence_count_in_range', (P('sequence', 'bytes'), P('min', 'int'), P('max', 'int')),
      'последовательность {sequence} встречается от {min} до {max} раз', 'sequence {sequence} occurs {min} to {max} times')
def bytes_sequence_count_in_range(argument, sequence, **bounds):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    if not sequence:
        return Why('пустую последовательность не считают', 'an empty sequence is not counted')
    return in_range(data.count(sequence), bounds['min'], bounds['max'])


@leaf('bytes.has_magic', (P('min_len', 'int'), P('magic_variants', 'bytes_list')),
      'не менее {min_len} байт и начало — одно из: {magic_variants}', 'at least {min_len} bytes starting with one of: {magic_variants}')
def bytes_has_magic(argument, min_len, magic_variants):
    data = _data(argument)
    if data is None:
        return expect('bytes', argument)
    return len(data) >= min_len and any(data.startswith(magic) for magic in magic_variants)


SPECS = (num_is_number, num_is_integer, num_is_multiple_of, num_in_range, num_greater_than, num_less_than,
         num_greater_or_equal, num_less_or_equal, num_abs_equals, num_abs_greater_than, num_abs_less_than,
         num_abs_greater_or_equal, num_abs_less_or_equal, num_abs_asserts, num_bit_length_in_range, num_digits_as_list,
         num_is_infinity, num_is_nan, num_is_finite, num_is_nan_or_infinity, num_is_finite_in_range,
         dt_in_range, dt_weekday_in, dt_day_asserts, dt_month_asserts, dt_year_asserts, dt_hour_asserts,
         dt_minute_asserts, dt_second_asserts, dt_week_of_year_asserts, dt_is_leap_year, dt_now_asserts,
         bytes_all_equal, bytes_at_least_n_equal, bytes_length_in_range, bytes_starts_with, bytes_ends_with,
         bytes_filled_with_from, bytes_filled_with_until, bytes_sequence_count_in_range, bytes_has_magic)
