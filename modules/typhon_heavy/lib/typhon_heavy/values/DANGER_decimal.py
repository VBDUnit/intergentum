# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Собственный тип `Dec` — десятичное число ОГРАНИЧЕННОЙ точности (слой значений).

Зачем свой тип, а не питоновский `Decimal`. Питоновский `Decimal` — произвольной точности:
один литерал может нести миллион цифр, и тогда его арифметика делает неограниченную работу
под фиксированным/линейным стрессом (дыра, доказанная замерами). Поэтому пишем свой тип с
ПОТОЛКОМ значащих цифр (`CAP = DECIMAL_MAX_DIGITS = 256`): потолок применяется ПРИ СОЗДАНИИ
(разбор, приведения, результат каждой операции), значит любое значение в системе ≤ CAP цифр,
и работа любой операции ограничена сверху — стресс становится тривиальным (плата по реальному
числу цифр, ≤ CAP), без хитрых формул.

Представление (неизменяемое):
  - `sign` — 0 (плюс) или 1 (минус);
  - `kind` — 'fin' | 'inf' | 'nan' | 'snan';
  - для 'fin': `coeff` — кортеж цифр 0..9 без ведущих нулей (кроме самого нуля = (0,)),
    длина ≤ CAP; `exp` — целый показатель; значение = (−1)^sign · coeff · 10^exp;
  - для спец-значений `coeff`/`exp` не используются (хранятся как (0,)/0 для единообразия).

Знаковый ноль и ноль с показателем существуют (как в Python): `Decimal('1.00')-Decimal('1.00')`
= 0.00 (exp = −2), знак сохраняется. Показатель НЕ ограничен по величине: его держит посимвольный
стресс на выводе (огромный показатель → длинный вывод → большой стресс → смерть на серотонине).

Округление — всегда «к ближайшему чётному» (умолчание Python). Глобальный контекст не читаем.

Эталон поведения — нативный `decimal.Decimal` в контексте `prec=256, ROUND_HALF_EVEN` (но сам
нативный тип в боевой код не попадает — только в тесты для сверки).

Грабли Python, на которые опираемся: `as_tuple()` спец-значений — inf=(sign,(0,),'F'),
nan=(sign,(),'n'), snan=(sign,(),'N'); строки — 'Infinity'/'NaN'/'sNaN'. Хэш числа в Python
совместим между int/float/Decimal (равные значения → равный хэш); мы это воспроизводим
МОДУЛЯРНО, не материализуя 10^показатель (иначе огромный показатель в ключе словаря давал бы
неоплаченную работу).
"""

import sys

from ..config import DECIMAL_MAX_DIGITS as CAP
from ..errors import TyphonError, ErrorKind
from ..serotonin import stress_square

# ── Пороги. Вопрос такой: когда величина сама по себе улика, а не сколько работы.
#
# _ЦИФРЫ_БИТ — цифры мантиссы. Потолок точности CAP = 256 цифр — ЖЁСТКИЙ структурный лимит
#   самого типа, а не наш страх. Мантисса длиннее приходит только с разбора, где каждый
#   символ уже оплачен. ×10 от потолка → 2560. Порог 12 бит (4096).
# _РАЗРЯДЫ_БИТ — разрядность целого в арифметике. Честная математика в машинном слове,
#   криптография до 4096 бит. Миллион разрядов честной программе не нужен никогда.
#   Порог 13 бит (8192).
# _ПОЗИЦИИ_БИТ — число позиций выравнивания и десятичный порядок. Порядок приходит ИЗВНЕ и
#   ничем не ограничен: `Decimal('1E+999999999')` создаётся дёшево, а работа по нему —
#   нет. Порог 14 бит (16384) стоит НИЗКО сознательно: за ним показатель сам по себе улика.
_ЦИФРЫ_БИТ = 12
_РАЗРЯДЫ_БИТ = 13
_ПОЗИЦИИ_БИТ = 14


# Модуль хэширования Python (2**61−1 на 64-битных сборках). Берём из самого Python, чтобы хэш
# нашего Dec совпадал с хэшем равных int/float (нужно для словарных ключей).
_HASH_MODULUS = sys.hash_info.modulus
_HASH_INF = sys.hash_info.inf
_HASH_NAN = sys.hash_info.nan          # 0; константа вместо id-зависимого hash(float("nan"))


# ───────────────────────── ошибки-помощники ─────────────────────────

def _value_error(message):
    raise TyphonError(ErrorKind.VALUE, message, guest_type='ValueError')


def _type_error(message):
    raise TyphonError(ErrorKind.TYPE, message, guest_type='TypeError')


# ───────────── протокол операторов ─────────────
# Dec носит серотонин в self._serotonin (даётся в конструкторе). Поэтому питоновские операторы (==, <,
# +, … , hash) — НАСТОЯЩИЕ: они сами списывают self._serotonin. Никаких ловушек/спецтеста: оператор
# можно звать откуда угодно, он всегда оплачен. Серотонин указывается только при создании Dec.


# ───────────────────────── сам тип ─────────────────────────

class Dec:
    """Неизменяемое десятичное число ограниченной точности. Создаётся только через фабрики
    `make_fin`/`make_inf`/`make_nan` (они применяют потолок и нормализацию); прямой конструктор —
    внутренний кирпич, входы считаются уже нормализованными."""

    __slots__ = ("_serotonin", "sign", "kind", "coeff", "exp")

    def __init__(self, serotonin, kind, sign, coeff, exp):
        if serotonin is None or not hasattr(serotonin, "stress"):
            raise TyphonError(ErrorKind.INTERNAL,
                              "Decimal created without a valid metering handle", None)
        self._serotonin = serotonin
        self.kind = kind
        self.sign = sign
        self.coeff = coeff
        self.exp = exp

    # --- предикаты ---
    def is_special(self):
        return self.kind != "fin"

    def is_nan(self):
        return self.kind == "nan" or self.kind == "snan"

    def is_qnan(self):
        return self.kind == "nan"

    def is_snan(self):
        return self.kind == "snan"

    def is_inf(self):
        return self.kind == "inf"

    def is_zero(self):
        return self.kind == "fin" and self.coeff == (0,)

    # --- представление как у Python `as_tuple()` (для сверки в тестах и round-trip) ---
    def as_tuple(self):
        if self.kind == "inf":
            return (self.sign, (0,), "F")
        if self.kind == "nan":
            return (self.sign, (), "n")
        if self.kind == "snan":
            return (self.sign, (), "N")
        return (self.sign, tuple(self.coeff), self.exp)

    def __repr__(self):
        return "Dec(%r)" % (self.as_tuple(),)

    # --- операторы (настоящие питоновские; сами списывают self._serotonin) ---
    # Интерпретатор и тесты зовут их напрямую: a == b, a < b, a + b, … — серотонин берётся из объекта.
    def __eq__(self, other):
        return __safe__eq__(self, other)

    def __ne__(self, other):
        return __safe__ne__(self, other)

    def __lt__(self, other):
        return __safe__lt__(self, other)

    def __le__(self, other):
        return __safe__le__(self, other)

    def __gt__(self, other):
        return __safe__gt__(self, other)

    def __ge__(self, other):
        return __safe__ge__(self, other)

    def __add__(self, other):
        return add(self, other)

    def __sub__(self, other):
        return sub(self, other)

    def __mul__(self, other):
        return mul(self, other)

    def __truediv__(self, other):
        return truediv(self, other)

    def __floordiv__(self, other):
        return floordiv(self, other)

    def __mod__(self, other):
        return mod(self, other)

    def __pow__(self, other):
        return power(self, other)

    def __neg__(self):
        return neg(self)

    def __pos__(self):
        return pos(self)

    def __abs__(self):
        return abs_(self)

    def __hash__(self):
        self._serotonin.stress(1)
        self._serotonin.stress_magnitude(len(self.coeff), _ЦИФРЫ_БИТ)
        self._serotonin.stress(len(self.coeff))
        return _dec_hash(self)


# ───────────────────────── цифры ↔ целое ─────────────────────────

def _digits_to_int(serotonin, digits):
    """Кортеж цифр 0..9 → целое (старший разряд первым). Самозаряд ∝ числу цифр (независимый слой);
    обычно ≤ CAP (коэффициент Dec), но заряжаем за свой счёт, не полагаясь на вызывающего."""
    serotonin.stress(1)
    serotonin.stress_magnitude(len(digits), _ЦИФРЫ_БИТ)
    serotonin.stress(len(digits))
    n = 0
    for d in digits:
        n = n * 10 + d
    return n


def _int_to_digits(serotonin, n):
    """Неотрицательное целое → кортеж цифр 0..9 (старший первым). Ноль → (0,).
    Самозаряд ∝ размеру n (через bit_length, O(1)) ДО извлечения цифр: n бывает огромным
    (coeff*10**shift при выравнивании), и этот слой заряжает независимо от вызывающего."""
    serotonin.stress(1)
    serotonin.stress_magnitude(n, _РАЗРЯДЫ_БИТ)
    serotonin.stress(n.bit_length())         # ∝ размеру, ДО цикла извлечения цифр
    if n == 0:
        return (0,)
    out = []
    while n > 0:
        out.append(n % 10)
        n //= 10
    out.reverse()
    return tuple(out)


# ───────────────────────── поэтапный заряд по величине ─────────────────────────

def _stress_magnitude(serotonin, k, square=False):
    """Поэтапно списать стресс за работу масштаба `k` (k = число десятичных разрядов величины,
    которую вот-вот материализуем; k >= 0). `square=True` — наивная реализация O(k²) (умножение/
    деление длинных чисел): берём k² «на всякий случай», даже если в популярных интерпретаторах
    это O(k·log k). `square=False` — линейная работа (материализация k цифр), берём k.

    ВНИМАНИЕ про square=True: показатель Dec НЕ ограничен, поэтому `k` (= разница показателей и т.п.)
    может оказаться бигнумом — особенно если приехал через границу входа (`to_typhon`), где
    квадратичный инвариант парсера не действует. Тогда `stress(1 + k*k)` одной строкой сам стал бы
    дорогой работой (умножение чудовищного k) ДО того, как stress успеет отрубить — это ловушка.
    Поэтому квадрат идёт через `stress_square`: он гейтит k по аффордабельности (по числу разрядов и
    корню остатка) и НЕ вычисляет k*k, если оно не влезет в серотонин. Защита локальна — не зависит от
    того, откуда приехал k. (Линейная ветка безопасна и так: `stress(1 + k)` для бигнума k считается
    дёшево — обычное сложение — и сам огромный стресс корректно дренит остаток.)"""
    if k <= 0:
        serotonin.stress(1)
        return
    if square:
        stress_square(serotonin, k)               # гейт по аффордабельности, k*k не считаем вслепую
    else:
        serotonin.stress(1)
        serotonin.stress_magnitude(k, _ПОЗИЦИИ_БИТ)
        serotonin.stress(k)


def _stress_exp_arith(serotonin, *exps):
    """Стресс за целочисленную арифметику над ПОКАЗАТЕЛЯМИ (вычитание, сложение, сравнение, перенос).
    Показатель — неограниченное целое, и операция над ним сама O(размера показателя). Заряжаем по
    разрядности (`bit_length`, посчитать O(1)). Для нормальных мелких показателей — копейки; для
    гигантских — честная плата, что убирает мягкую амплификацию при их повторном использовании в
    дешёвых операциях. `bit_length` берёт модуль автоматически (для отрицательных).

    Списываем ПОЭТАПНО, по каждому показателю отдельно (не копим сумму): даже если когда-нибудь
    вызовут с большим числом показателей, выгорим по ходу, а не насчитав всё наперёд. База 1 — как у
    любой операции. Нулевую разрядность (показатель 0) пропускаем: stress требует ≥1."""
    serotonin.stress(1)
    for e in exps:
        bl = e.bit_length()
        if bl:
            serotonin.stress(bl)


def _int_order_bounds(n):
    """Для положительного целого n вернуть (lo, hi) — гарантированные нижнюю/верхнюю границы его
    десятичного порядка floor(log10 n), посчитанные из `bit_length()` (O(1), без материализации
    цифр). Границы намеренно с запасом: 0.301 < log10(2) < 0.302. Нужны, чтобы сравнивать величину
    Dec с целым ПО ПОРЯДКУ, материализуя `10**…` лишь когда порядки совпали (а тогда работа
    ограничена размером самого целого, который уже оплачен)."""
    b = n.bit_length()                       # n >= 1 → n ∈ [2^(b−1), 2^b)
    lo = ((b - 1) * 301) // 1000 - 1
    hi = (b * 302) // 1000 + 1
    return (lo if lo > 0 else 0), hi


# ───────────────────────── фабрики ─────────────────────────

def make_inf(serotonin, sign=0):
    serotonin.stress(1)
    return Dec(serotonin, "inf", sign & 1, (0,), 0)


def make_nan(serotonin, sign=0, signaling=False):
    serotonin.stress(1)
    return Dec(serotonin, "snan" if signaling else "nan", sign & 1, (0,), 0)


def make_fin(serotonin, sign, digits, exp):
    """Единственная точка рождения конечного Dec: нормализует и применяет потолок CAP с
    округлением к ближайшему чётному.

    `digits` — последовательность цифр 0..9 (старший разряд первым), может быть длиннее CAP.
    Шаги: убрать ведущие нули (оставив хотя бы одну цифру); если длина > CAP — округлить к CAP
    значащим цифрам к чётному (с переносом через разряд); вернуть Dec('fin', ...).

    Стресс: 1 + число осмотренных цифр (ДО округления). Вход бывает > CAP только при разборе/
    приведении, где длина уже оплачена; так что плата здесь честная и ограниченная.
    """
    digits = tuple(digits)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(digits), _ЦИФРЫ_БИТ)
    serotonin.stress(len(digits))
    sign = sign & 1

    # убрать ведущие нули, оставив хотя бы одну цифру
    k = 0
    last = len(digits) - 1
    while k < last and digits[k] == 0:
        k += 1
    digits = digits[k:]
    if not digits:
        digits = (0,)

    if len(digits) <= CAP:
        return Dec(serotonin, "fin", sign, digits, exp)

    # округление к CAP значащим цифрам, к ближайшему чётному
    m = len(digits) - CAP            # сколько младших цифр отбрасываем
    kept = digits[:CAP]
    dropped = digits[CAP:]
    _stress_exp_arith(serotonin, exp)      # exp += m — арифметика над показателем
    exp += m                          # отброшено m младших десятичных разрядов

    f = dropped[0]
    round_up = False
    if f > 5:
        round_up = True
    elif f == 5:
        if any(d != 0 for d in dropped[1:]):
            round_up = True
        else:
            # ровно половина → к чётному: вверх, только если последняя оставленная нечётна
            round_up = (kept[-1] % 2 == 1)
    # f < 5 → вниз

    if round_up:
        value = _digits_to_int(serotonin, kept) + 1
        new_digits = _int_to_digits(serotonin, value)
        if len(new_digits) > CAP:
            # перенос через разряд: 999…9 → 1000…0, стало CAP+1 цифр → отбросить младший ноль
            new_digits = new_digits[:CAP]
            exp += 1
        kept = new_digits

    return Dec(serotonin, "fin", sign, tuple(kept), exp)


def from_components(serotonin, sign, digits, exp):
    """Псевдоним make_fin для читаемости в местах разбора/сборки из компонентов."""
    return make_fin(serotonin, sign, digits, exp)


# ───────────────────────── округление к показателю / к значащим цифрам ─────────────────────────

def _round_int_half_even(value, drop):
    """Округлить неотрицательное целое `value`, отбросив `drop` младших десятичных цифр, к
    ближайшему чётному. Возвращает (новое_целое, был_ли_остаток_ненулевым_до_округления).
    `drop` >= 0. Чистая арифметика, без стресса (объём ограничен CAP у вызывающих)."""
    if drop <= 0:
        return value, False
    pow10 = 10 ** drop
    kept = value // pow10
    rem = value - kept * pow10
    if rem == 0:
        return kept, False
    half = pow10 // 2
    if rem > half:
        kept += 1
    elif rem == half:
        if kept % 2 == 1:
            kept += 1
    return kept, True


def rescale(d, new_exp):
    """Привести конечный Dec к показателю `new_exp`, округляя к чётному при необходимости.
    Используется выводом-в-формате (f/%) для фиксированного числа дробных знаков.
    Стресс: 1 + число значащих цифр (ограничено). Спец-значения возвращаются как есть."""
    serotonin = d._serotonin
    if d.is_special():
        return d
    serotonin.stress(1)
    serotonin.stress_magnitude(len(d.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(len(d.coeff))
    _stress_exp_arith(serotonin, d.exp, new_exp)   # сравнение d.exp>=new_exp и вычитание — над показателями
    if d.exp >= new_exp:
        # просто дописать нули (увеличить коэффициент) — точность не теряется
        shift = d.exp - new_exp
        if d.is_zero():
            return Dec(serotonin, "fin", d.sign, (0,), new_exp)
        _stress_magnitude(serotonin, shift, square=True)   # 10**shift + умножение — наперёд, поэтапно
        digits = _int_to_digits(serotonin, _digits_to_int(serotonin, d.coeff) * (10 ** shift))
        return Dec(serotonin, "fin", d.sign, digits, new_exp)
    # d.exp < new_exp: отбрасываем младшие (new_exp − exp) десятичных разрядов, округляем
    drop = new_exp - d.exp
    _stress_magnitude(serotonin, drop, square=True)        # 10**drop + деление — наперёд, поэтапно
    value = _digits_to_int(serotonin, d.coeff)
    kept, _ = _round_int_half_even(value, drop)
    digits = _int_to_digits(serotonin, kept)
    return Dec(serotonin, "fin", d.sign, digits, new_exp)


def round_to_sig(d, ndigits):
    """Округлить конечный Dec к `ndigits` значащим цифрам (>=1), к чётному. Возвращает Dec.
    Стресс: 1 + число значащих цифр."""
    serotonin = d._serotonin
    if d.is_special():
        return d
    serotonin.stress(1)
    serotonin.stress_magnitude(len(d.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(len(d.coeff))
    if ndigits < 1:
        ndigits = 1
    cur = len(d.coeff)
    if cur <= ndigits or d.is_zero():
        return d
    drop = cur - ndigits
    value = _digits_to_int(serotonin, d.coeff)
    kept, _ = _round_int_half_even(value, drop)
    new_digits = _int_to_digits(serotonin, kept)
    new_exp = d.exp + drop
    if len(new_digits) > ndigits:        # перенос 99→100
        new_digits = new_digits[:ndigits]
        new_exp += 1
    return Dec(serotonin, "fin", d.sign, tuple(new_digits), new_exp)


# ───────────────────────── равенство / сравнение (без серотонина) ─────────────────────────

def _adjusted(d):
    """Порядок старшей цифры: exp + len(coeff) − 1. Для нуля Python даёт exp + len − 1 тоже,
    но при сравнении ноль обрабатываем отдельно."""
    return d.exp + len(d.coeff) - 1


def _fin_value_key(d):
    """Каноничный ключ значения конечного НЕнулевого Dec: (хвостовые нули убраны).
    Возвращает (adjusted, digits_без_хвостовых_нулей). Два значения равны ⇔ равны их ключи."""
    d._serotonin.stress(1)        # самозаряд слоя ∝ цифрам (через серотонин Dec)
    d._serotonin.stress_magnitude(len(d.coeff), _ЦИФРЫ_БИТ)
    d._serotonin.stress(len(d.coeff))
    digits = d.coeff
    last = len(digits)
    while last > 1 and digits[last - 1] == 0:
        last -= 1
    trimmed = digits[:last]
    return (_adjusted(d), trimmed)


def _dec_equal(a, b):
    """Равенство двух Dec по значению.

    NaN (тихий или сигнальный) НЕ равен ничему, включая себя → здесь возвращаем False (это
    совпадает с поведением Python для ТИХОГО NaN в ==/!=). СИГНАЛЬНЫЙ sNaN в Python трапит
    InvalidOperation в ==/!=; эту ошибку поднимает НЕ эта функция (она лишь отвечает bool), а
    оператор равенства `__safe__eq__` через `_check_snan`.
    См. также _rich_compare: там трап для УПОРЯДОЧЕННЫХ сравнений с любым NaN. Всё это — как
    Python в контексте по умолчанию (нативный Decimal)."""
    if a.is_nan() or b.is_nan():
        return False
    if a.is_inf() or b.is_inf():
        if a.is_inf() and b.is_inf():
            return a.sign == b.sign
        return False
    # оба конечные
    az, bz = a.is_zero(), b.is_zero()
    if az or bz:
        return az and bz          # ноль равен нулю независимо от знака и показателя
    if a.sign != b.sign:
        return False
    return _fin_value_key(a) == _fin_value_key(b)


def _eq_dec_int(d, n):
    if d.is_special():
        return False
    # сравнить d с целым n точно, без построения огромных степеней где можно. n обычно мал.
    if n == 0:
        return d.is_zero()
    if d.is_zero():
        return False
    nsign = 1 if n < 0 else 0
    if nsign != d.sign:
        return False
    # величины: |d| = coeff·10^exp ; |n|
    an = -n if n < 0 else n
    return _cmp_fin_abs_to_int(d, an) == 0


def _eq_dec_float(d, x):
    serotonin = d._serotonin
    # воспроизводим Python: Decimal == float сравнивает ТОЧНЫЕ значения.
    import math
    if d.is_nan():
        return False
    if math.isnan(x):
        return False
    if d.is_inf():
        return math.isinf(x) and ((x < 0) == bool(d.sign))
    if math.isinf(x):
        return False
    if x == 0.0:
        return d.is_zero()
    if d.is_zero():
        return False
    if (x < 0) != bool(d.sign):
        return False
    # |d| = C·10^e ; |x| = p/q (точная двоичная дробь). Сравнить C·10^e и p/q без потерь:
    # C·10^e·q ?= p. НО показатель e не ограничен, а величина float ограничена 64 битами
    # (|x| ∈ [~5e-324, ~1.8e308]). Если ПОРЯДОК d вне этого диапазона — d не равен никакому
    # конечному ненулевому float, отвечаем без материализации 10**e. Порядок проверяем за O(1) по
    # сырому показателю (сложение e+len было бы O(размер показателя)).
    e = d.exp
    lenC = len(d.coeff)
    if e > 310:                       # adj = e+lenC-1 >= e > 309 → вне диапазона double
        return False
    if e < -324 - lenC:               # adj < -324 → вне диапазона
        return False
    adj = e + lenC - 1                # e ограничен → дёшево
    if adj > 309 or adj < -324:
        return False
    # здесь adj ограничен ⇒ |e| ≤ ~adj+CAP ограничено ⇒ 10**|e| ограничено константой
    p, q = abs(x).as_integer_ratio()
    C = _digits_to_int(serotonin, d.coeff)
    e = d.exp
    if e >= 0:
        left = C * (10 ** e) * q
        return left == p
    else:
        # C·q ?= p·10^(−e)
        return C * q == p * (10 ** (-e))


def _cmp_fin_abs_to_int(d, an):
    """Сравнить |конечный ненулевой Dec d| с положительным целым an → -1/0/1.

    Сначала отсечка ПО ПОРЯДКУ величины (границы порядка an из bit_length, O(1)): если порядок d
    заведомо выше/ниже — ответ без материализации 10**e. Это убивает дешёвую атаку (огромный
    показатель против мелкого целого решается за O(1), а не строит 10**показатель). В оставшемся
    узком окне порядки совпали ⇒ an ≈ |d| ⇒ показатель ограничен числом цифр an, т.е. материализация
    ограничена размером самого an (а он уже оплачен созданием). Дандер серотонина не имеет, поэтому
    защита тут — по построению, а не списанием. И сам ПОРЯДОК d считаем за O(1) по сырому показателю
    `d.exp`: сложение `d.exp + len` было бы O(размер показателя) — для показателя в миллионы цифр это
    уже работа. Поэтому сперва дешёвое сравнение сырого `e` с мелкими границами, а точное `e+len` —
    лишь когда показатель уже ограничен размером an."""
    serotonin = d._serotonin
    e = d.exp
    lenC = len(d.coeff)
    lo, hi = _int_order_bounds(an)
    # O(1) по сырому показателю (без сложения e+lenC, которое O(размер показателя)):
    if e > hi:                       # dec_order = e+lenC-1 >= e > hi  ⇒  |d| > an
        return 1
    if e < lo - lenC:                # dec_order = e+lenC-1 < lo       ⇒  |d| < an
        return -1
    # здесь lo-lenC <= e <= hi  ⇒  показатель ограничен размером an ⇒ дальнейшее ограничено
    dec_order = e + lenC - 1
    if dec_order > hi:
        return 1
    if dec_order < lo:
        return -1
    # порядки близки → материализуем (ограничено размером an)
    C = _digits_to_int(serotonin, d.coeff)
    if e >= 0:
        left = C * (10 ** e)
        if left < an:
            return -1
        if left > an:
            return 1
        return 0
    # e < 0: |d| = C / 10^(−e). Сравнить C ? an·10^(−e)
    right = an * (10 ** (-e))
    if C < right:
        return -1
    if C > right:
        return 1
    return 0


def compare(a, b):
    """Упорядоченное сравнение двух Dec → -1/0/1. NaN неупорядочен: в Python (дефолтный контекст,
    трап InvalidOperation) упорядоченное сравнение с NaN БРОСАЕТ → у нас TyphonError(VALUE).
    Стресс: 1 + max числа значащих цифр."""
    serotonin = a._serotonin
    serotonin.stress(1)
    serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress_magnitude(len(b.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(max(len(a.coeff), len(b.coeff)))
    if a.is_nan() or b.is_nan():
        _value_error("comparison with NaN is not allowed")
    # бесконечности
    if a.is_inf() or b.is_inf():
        av = (1 if a.sign == 0 else -1) if a.is_inf() else 0
        bv = (1 if b.sign == 0 else -1) if b.is_inf() else 0
        if a.is_inf() and b.is_inf():
            return -1 if av < bv else (1 if av > bv else 0)
        if a.is_inf():
            return av                      # ±inf против конечного: знак inf и есть ответ
        return -bv
    # оба конечные
    if _dec_equal(a, b):
        return 0
    # знаки (ноль уже учтён в _dec_equal; разные ненулевые знаки решают)
    sa = -1 if a.sign else 1
    sb = -1 if b.sign else 1
    if a.is_zero():
        return -sb
    if b.is_zero():
        return sa
    if sa != sb:
        return -1 if sa < sb else 1
    # одинаковый знак, оба ненулевые: сравнить величины, затем применить знак
    c = _cmp_abs(a, b)
    return c if sa > 0 else -c


def _cmp_abs(a, b):
    """Сравнить |a| и |b| двух конечных ненулевых Dec → -1/0/1 (без материализации степеней)."""
    a._serotonin.stress(1)        # самозаряд слоя ∝ цифрам (через серотонин Dec)
    a._serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
    a._serotonin.stress(len(a.coeff))
    aa, ba = _adjusted(a), _adjusted(b)
    if aa != ba:
        return -1 if aa < ba else 1
    # одинаковый порядок: сравнить цифры слева направо
    da, db = a.coeff, b.coeff
    i = 0
    while i < len(da) and i < len(db):
        if da[i] != db[i]:
            return -1 if da[i] < db[i] else 1
        i += 1
    # один префикс другого: остаток должен быть нулями, иначе у кого длиннее ненулевой хвост — больше
    if len(da) == len(db):
        return 0
    if len(da) < len(db):
        # a короче: если у b есть ненулевой хвост — |a| < |b|
        return -1 if any(x != 0 for x in db[i:]) else 0
    # a длиннее: если у a есть ненулевой хвост — |a| > |b|
    return 1 if any(x != 0 for x in da[i:]) else 0


def _rich_compare(a, other, op):
    """Поддержка дандеров Dec.__lt__/__le__/__gt__/__ge__ для смешанных операндов (Dec vs int/float).
    Своего списания нет: плату за сравнение берёт вызывающий (`__stress_compare`), помощники
    по цифрам доплачивают сами.

    СЕМАНТИКА NaN — как Python в контексте ПО УМОЛЧАНИЮ. Нетрапящий IEEE-754 ответил бы на
    сравнение с NaN ложью, но Python трапит InvalidOperation: любое УПОРЯДОЧЕННОЕ сравнение
    (< <= > >=) с участием NaN (тихого ИЛИ сигнального) ВОЗБУЖДАЕТ исключение, а не возвращает
    False. Мы воспроизводим трапящее поведение нативного decimal.Decimal: упорядоченное сравнение
    с NaN → TyphonError(VALUE). (Равенство ==/!= с ТИХИМ NaN остаётся «молчаливым» — см.
    _dec_equal: даёт False/True без ошибки; сигнальный sNaN в ==/!= возбуждает ошибку в операторе
    равенства `__safe__eq__`.)"""
    import math
    # привести other к виду, сравнимому с a
    if isinstance(other, Dec):
        if a.is_nan() or other.is_nan():
            _value_error("comparison with NaN is not allowed")
        # эмулируем сравнение через знак разности порядка
        c = _signed_cmp_dd(a, other)
    elif isinstance(other, bool) or isinstance(other, int):
        if a.is_nan():
            _value_error("comparison with NaN is not allowed")
        c = _signed_cmp_d_int(a, int(other))
    elif isinstance(other, float):
        if a.is_nan() or math.isnan(other):
            _value_error("comparison with NaN is not allowed")
        c = _signed_cmp_d_float(a, other)
    else:
        return NotImplemented
    if op == "lt":
        return c < 0
    if op == "le":
        return c <= 0
    if op == "gt":
        return c > 0
    return c >= 0


def _signed_cmp_dd(a, b):
    if a.is_inf() or b.is_inf():
        av = (1 if a.sign == 0 else -1) if a.is_inf() else 0
        bv = (1 if b.sign == 0 else -1) if b.is_inf() else 0
        if a.is_inf() and b.is_inf():
            return (av > bv) - (av < bv)
        if a.is_inf():
            return av
        return -bv
    if _dec_equal(a, b):
        return 0
    sa = -1 if a.sign else 1
    sb = -1 if b.sign else 1
    if a.is_zero():
        return -sb
    if b.is_zero():
        return sa
    if sa != sb:
        return (sa > sb) - (sa < sb)
    c = _cmp_abs(a, b)
    return c if sa > 0 else -c


def _signed_cmp_d_int(d, n):
    if d.is_inf():
        return 1 if d.sign == 0 else -1
    if _eq_dec_int(d, n):
        return 0
    sd = -1 if d.sign else 1
    sn = -1 if n < 0 else (1 if n > 0 else 0)
    if d.is_zero():
        return (0 > sn) - (0 < sn)
    if n == 0:
        return sd
    if sd != sn:
        return (sd > sn) - (sd < sn)
    c = _cmp_fin_abs_to_int(d, abs(n))
    return c if sd > 0 else -c


def _signed_cmp_d_float(d, x):
    serotonin = d._serotonin
    import math
    if d.is_inf():
        return 1 if d.sign == 0 else -1
    if math.isinf(x):
        return -1 if x > 0 else 1
    if _eq_dec_float(d, x):
        return 0
    # сравнить точные значения через рациональные представления
    sd = -1 if d.sign else 1
    sx = -1 if x < 0 else (1 if x > 0 else 0)
    if d.is_zero():
        return (0 > sx) - (0 < sx)
    if x == 0.0:
        return sd
    if sd != sx:
        return (sd > sx) - (sd < sx)
    # одинаковый ненулевой знак. Величина float ограничена 64 битами: если порядок d вне диапазона
    # float — сравнение решается порядком, без материализации 10**e. Порядок — за O(1) по сырому
    # показателю (сложение e+len было бы O(размер показателя)).
    e = d.exp
    lenC = len(d.coeff)
    if e > 310:                       # adj >= e > 309 → |d| больше любого конечного |x|
        return sd
    if e < -324 - lenC:               # adj < -324 → |d| меньше любого ненулевого |x|
        return -sd
    adj = e + lenC - 1                # e ограничен → дёшево
    if adj > 309:
        return sd            # |d| больше любого конечного |x| → знак d и есть ответ
    if adj < -324:
        return -sd           # |d| меньше любого конечного ненулевого |x|
    # здесь порядок ограничен ⇒ |e| ограничено ⇒ 10**|e| ограничено константой
    p, q = abs(x).as_integer_ratio()
    C = _digits_to_int(serotonin, d.coeff)
    e = d.exp
    if e >= 0:
        left = C * (10 ** e) * q
    else:
        left = C * q
        p = p * (10 ** (-e))
    c = (left > p) - (left < p)
    return c if sd > 0 else -c


# ───────────── безопасные (списывающие стресс) операторы Dec ─────────────
# Их вызывают дандеры класса Dec; серотонин берётся из Dec-операнда.

def __stress_compare(serotonin, a, b):
    """Стресс за сравнение с участием Dec: коэффициент(ы) ≤ CAP + арифметика над показателями
    (вычисление порядка) + размер целого-операнда (при близких порядках он материализуется).
    Всё O(1) на расчёт."""
    # ДЫРА, найденная разбором условных списаний. Предыдущая правка заменила накопление
    # `cost` на списания по веткам, но ветки `Dec` и `bool` остались копить в переменную,
    # которую больше никто не списывал: сравнение двух Decimal проходило БЕСПЛАТНО.
    # Теперь платит каждый путь, пол вынесен над циклом.
    serotonin.stress(1)                             # пол: плата за сам шаг
    for v in (a, b):
        serotonin.stress(1)                         # пол за операнд — на любом пути
        if isinstance(v, Dec):
            serotonin.stress_magnitude(len(v.coeff), _ЦИФРЫ_БИТ)
            serotonin.stress(len(v.coeff))          # цифры мантиссы
            serotonin.stress_magnitude(v.exp, _ПОЗИЦИИ_БИТ)
            serotonin.stress(v.exp.bit_length())    # разряды показателя
        elif isinstance(v, bool):
            pass                                    # пол выше уже взят
        elif isinstance(v, int):
            serotonin.stress_magnitude(v, _РАЗРЯДЫ_БИТ)
            serotonin.stress(v.bit_length())
        else:                       # float — ограничен 64 битами
            serotonin.stress(8)


def _dec_eq_any(d, other):
    """Равенство Dec с произвольным значением (Dec/bool/int/float — как ==; иначе не равно)."""
    if isinstance(other, Dec):
        return _dec_equal(d, other)
    if isinstance(other, bool):
        other = int(other)
    if isinstance(other, int):
        return _eq_dec_int(d, other)
    if isinstance(other, float):
        return _eq_dec_float(d, other)
    return False


def _operand_serotonin(a, b):
    """Серотонин берётся из того операнда, который Dec (второй может быть int/float/bool)."""
    return (a if isinstance(a, Dec) else b)._serotonin


def __safe__eq__(a, b):
    """Равенство: один из a/b — Dec. Берёт серотонин из Dec-операнда, заряжает, сравнивает.
    Сигнальный NaN (sNaN) в сравнении на равенство сигналит → TyphonError(VALUE)."""
    _check_snan(a, b)
    serotonin = _operand_serotonin(a, b)
    __stress_compare(serotonin, a, b)
    d, other = (a, b) if isinstance(a, Dec) else (b, a)
    return _dec_eq_any(d, other)


def __safe__ne__(a, b):
    return not __safe__eq__(a, b)


def __safe__cmp3__(a, b):
    """Упорядочивающее сравнение → -1/0/1. Один из a/b — Dec. Сравнение по порядку с NaN
    поднимает TyphonError(VALUE), как в Python-оракуле (см. _rich_compare)."""
    serotonin = _operand_serotonin(a, b)
    __stress_compare(serotonin, a, b)
    if isinstance(a, Dec):
        if _rich_compare(a, b, "lt"):
            return -1
        if _rich_compare(a, b, "gt"):
            return 1
        return 0
    # a не Dec (значит b — Dec): a<b ⇔ b>a ; a>b ⇔ b<a
    if _rich_compare(b, a, "gt"):
        return -1
    if _rich_compare(b, a, "lt"):
        return 1
    return 0


def __safe__lt__(a, b):
    return __safe__cmp3__(a, b) < 0


def __safe__le__(a, b):
    return __safe__cmp3__(a, b) <= 0


def __safe__gt__(a, b):
    return __safe__cmp3__(a, b) > 0


def __safe__ge__(a, b):
    return __safe__cmp3__(a, b) >= 0


# ───────────────────────── хэш (совместимый с int/float Python) ─────────────────────────

def _dec_hash(d):
    """Хэш, совместимый с питоновскими int/float для равных значений. Воспроизводит хэш
    нативного Decimal модулярно (без материализации 10^показатель) — по документированному
    алгоритму хеширования чисел Python (раздел «Hashing of numeric types»)."""
    serotonin = d._serotonin
    if d.kind == "nan":
        # Было: hash(float("nan")) — в Python 3.10+ он зависит от адреса объекта, то есть
        # недетерминирован. Теперь константа sys.hash_info.nan (0), как и у sNaN.
        return _HASH_NAN
    if d.kind == "snan":
        # ⚠ sNaN не хэшируется, как у Python: ни `hash()`, ни ключом словаря, ни в множество.
        # Раньше здесь возвращалась константа — `{Decimal('sNaN')}` молча работал.
        _type_error("Cannot hash a signaling NaN value")    # с заглавной — буква в букву как у Python
    if d.is_inf():
        return _HASH_INF if d.sign == 0 else -_HASH_INF
    # конечное: значение = (−1)^sign · C · 10^exp
    C = _digits_to_int(serotonin, d.coeff)
    exp = d.exp
    if exp >= 0:
        t = (C % _HASH_MODULUS) * pow(10, exp, _HASH_MODULUS) % _HASH_MODULUS
    else:
        # 10^exp = (10^(−exp))^{−1} mod MODULUS (10 и MODULUS взаимно просты)
        inv10 = pow(pow(10, -exp, _HASH_MODULUS), _HASH_MODULUS - 2, _HASH_MODULUS)
        t = (C % _HASH_MODULUS) * inv10 % _HASH_MODULUS
    if d.sign:
        t = -t
    if t == -1:
        t = -2
    return t


# ───────────────────────── арифметика ─────────────────────────
#
# Каждая операция: стресс ДО вычисления (плата по реальному числу цифр ≤ CAP), затем
# алгоритм, затем результат через make_fin (округление к CAP, к чётному). Спец-значения (inf/nan)
# — по правилам Python (NaN заражает; inf по знакам; 0·inf, inf−inf, inf/inf, 0/0 → ошибка).
# sNaN в любой арифметике у Python сигналит → у нас TyphonError(VALUE).


def _check_snan(*xs):
    charged = False
    for x in xs:
        if isinstance(x, Dec):
            if not charged:
                x._serotonin.stress(1)           # самозаряд слоя через серотонин Dec
                charged = True
            if x.is_snan():
                _value_error("signaling NaN is not allowed in an operation")


def _propagate_nan(serotonin, a, b):
    """Если есть NaN — вернуть тихий NaN (как Python: NaN заражает). sNaN отсеян раньше."""
    if a.is_nan():
        return make_nan(serotonin, a.sign)
    if b.is_nan():
        return make_nan(serotonin, b.sign)
    return None


def neg(a):
    serotonin = a._serotonin
    serotonin.stress(1)
    serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(len(a.coeff))
    if a.is_nan():
        _check_snan(a)
        return make_nan(serotonin, a.sign)
    if a.is_inf():
        return make_inf(serotonin, a.sign ^ 1)
    # ⚠ У нуля минус даёт ПЛЮС-ноль, как у Python: `-Decimal('0')` — `Decimal('0')`,
    # `-Decimal('-0')` — тоже. Знак нуля у Python меняет только округление к полу, а оно у
    # нас не бывает. Раньше здесь стояло «знак меняем и у нуля (как Python)» — неправда:
    # `-Decimal('0')` давал `-0`, и скрипт молча получал другой текст.
    if a.is_zero():
        return make_fin(serotonin, 0, a.coeff, a.exp)
    return make_fin(serotonin, a.sign ^ 1, a.coeff, a.exp)


def abs_(a):
    serotonin = a._serotonin
    serotonin.stress(1)
    serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(len(a.coeff))
    if a.is_nan():
        _check_snan(a)
        return make_nan(serotonin, a.sign)         # NaN возвращается как есть: abs(-NaN) — -NaN
    if a.is_inf():
        return make_inf(serotonin, 0)
    return make_fin(serotonin, 0, a.coeff, a.exp)


def pos(a):
    """Унарный плюс: вернуть как есть, но прогнать через make_fin (округление к CAP)."""
    serotonin = a._serotonin
    serotonin.stress(1)
    serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(len(a.coeff))
    if a.is_nan():
        _check_snan(a)
        return make_nan(serotonin, a.sign)
    if a.is_inf():
        return make_inf(serotonin, a.sign)
    if a.is_zero():
        return make_fin(serotonin, 0, a.coeff, a.exp)   # `+Decimal('-0')` — `Decimal('0')`, как у Python
    return make_fin(serotonin, a.sign, a.coeff, a.exp)


# запасной разряд при выравнивании сложения (далёкое мелкое слагаемое уходит в «липкий» бит)
_ALIGN_GUARD = CAP + 2


def add(a, b):
    serotonin = a._serotonin
    _check_snan(a, b)
    n = _propagate_nan(serotonin, a, b)
    if n is not None:
        serotonin.stress(1)
        return n
    # бесконечности
    if a.is_inf() or b.is_inf():
        serotonin.stress(1)
        if a.is_inf() and b.is_inf():
            if a.sign != b.sign:
                _value_error("infinity - infinity is undefined")
            return make_inf(serotonin, a.sign)
        return make_inf(serotonin, a.sign if a.is_inf() else b.sign)

    # стресс по числу позиций после выравнивания (ограничено CAP + запас)
    _stress_exp_arith(serotonin, a.exp, b.exp)   # abs(a.exp-b.exp) и перенос — над показателями
    # Слагаемые списываются ПОРОЗНЬ: гейт по величине, потом плата, потом работа. Потолок
    # `2 * CAP + 4` — жёсткий структурный лимит самого типа.
    serotonin.stress(1)                                    # пол: плата за сам шаг
    serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress_magnitude(len(b.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress_magnitude(a.exp, _ПОЗИЦИИ_БИТ)        # порядок приходит ИЗВНЕ
    serotonin.stress_magnitude(b.exp, _ПОЗИЦИИ_БИТ)
    serotonin.stress(max(len(a.coeff), len(b.coeff)))      # цифры
    # Сдвиг выравнивания. Разность порядков НЕ вычисляем: `abs(a.exp - b.exp)` — арифметика
    # над числами, пришедшими извне, и её результат собрался бы до проверки. Платим по
    # ВЕРХНЕЙ границе — структурному потолку типа, который работа выравнивания не превысит
    # (округление цены в сторону опасности; честной программе этот запас не мешает).
    # Потолок `2 * CAP + 4` — арифметика над КОНСТАНТАМИ типа и гейта не требует, но
    # арифметика в аргументе stress не допускается без исключений, чтобы под тем же предлогом
    # не прошло `2 * n + 4`. Поэтому потолок списан ступенями, без сложения.
    serotonin.stress(CAP)                                  # выравнивание слева
    serotonin.stress(CAP)                                  # и справа
    serotonin.stress(4)                                    # запас на перенос и округление

    # выровнять по меньшему показателю, ограничив разнос _ALIGN_GUARD (липкий разряд)
    ea, eb = a.exp, b.exp
    A = _digits_to_int(serotonin, a.coeff)
    B = _digits_to_int(serotonin, b.coeff)
    sa = -1 if a.sign else 1
    sb = -1 if b.sign else 1

    if ea == eb:
        result_exp = ea
        total = sa * A + sb * B
        sticky = 0
    else:
        # привести к меньшему показателю
        if ea > eb:
            hi_val, hi_sign, hi_exp = A, sa, ea
            lo_val, lo_sign, lo_exp = B, sb, eb
        else:
            hi_val, hi_sign, hi_exp = B, sb, eb
            lo_val, lo_sign, lo_exp = A, sa, ea
        gap = hi_exp - lo_exp
        result_exp = lo_exp
        if gap <= _ALIGN_GUARD:
            total = hi_sign * (hi_val * (10 ** gap)) + lo_sign * lo_val
            sticky = 0
        else:
            # старшее слагаемое домножаем лишь на запас; младшее — целиком в липкий разряд
            shifted = hi_val * (10 ** _ALIGN_GUARD)
            result_exp = hi_exp - _ALIGN_GUARD
            total = hi_sign * shifted
            sticky = lo_sign         # знак учтённого «есть остаток»
            lo_is_zero = (lo_val == 0)
            # липкий: добавим в младший разряд единицу нужного знака, если остаток ненулевой
            if not lo_is_zero:
                total += sticky      # сдвигает округление в нужную сторону (как half-even «есть хвост»)

    if total == 0:
        # полное взаимоуничтожение. Знак нуля по правилу Python: '+' (кроме округления вниз).
        # 1.5 − 1.5 = 0 (плюс); знак минус только если оба слагаемых отрицательны и т.п. — для
        # сложения с разными знаками Python даёт +0.
        zsign = 0
        if a.sign == 1 and b.sign == 1:
            zsign = 1
        return make_fin(serotonin, zsign, (0,), result_exp)

    rsign = 1 if total < 0 else 0
    digits = _int_to_digits(serotonin, abs(total))
    return make_fin(serotonin, rsign, digits, result_exp)


def sub(a, b):
    serotonin = a._serotonin
    _check_snan(a, b)
    return add(a, neg_nostress(serotonin, b) if not b.is_special() else neg_special(serotonin, b))


def neg_special(serotonin, b):
    if b.is_inf():
        return make_inf(serotonin, b.sign ^ 1)
    if b.is_nan():
        return make_nan(serotonin, b.sign)
    return b


def neg_nostress(serotonin, b):
    """Смена знака конечного Dec без стресса и без округления (значение уже нормализовано).
    Знак меняется и у нуля."""
    return Dec(serotonin, "fin", b.sign ^ 1, b.coeff, b.exp)


def mul(a, b):
    serotonin = a._serotonin
    _check_snan(a, b)
    n = _propagate_nan(serotonin, a, b)
    if n is not None:
        serotonin.stress(1)
        return n
    rsign = a.sign ^ b.sign
    if a.is_inf() or b.is_inf():
        serotonin.stress(1)
        if a.is_zero() or b.is_zero():
            _value_error("0 * infinity is undefined")
        return make_inf(serotonin, rsign)
    # стресс: 1 + произведение длин коэффициентов (≤ CAP²)
    # Умножение мантисс: работа ~ произведение длин. Классический прямоугольник.
    serotonin.stress(1)                                    # пол: плата за сам шаг
    serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress_magnitude(len(b.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(len(a.coeff))                         # «списать ширину»
    # безопасно: оба множителя ограничены гейтами по _ЦИФРЫ_БИТ выше и оплачены по отдельности
    serotonin.stress(len(a.coeff) * len(b.coeff))          # доплата до произведения
    coeff = _digits_to_int(serotonin, a.coeff) * _digits_to_int(serotonin, b.coeff)
    _stress_exp_arith(serotonin, a.exp, b.exp)   # exp = a.exp + b.exp — над показателями
    exp = a.exp + b.exp
    if coeff == 0:
        return make_fin(serotonin, rsign, (0,), exp)
    return make_fin(serotonin, rsign, _int_to_digits(serotonin, coeff), exp)


# Наименьший показатель контекста Python по умолчанию: Etiny = Emin − prec + 1 =
# −999999 − 28 + 1. Нужен ровно одному ответу — `x / Infinity` (см. `truediv`).
_ETINY_PYTHON = -1000026

# Сколько цифр частного считаем сверх потолка: два «сторожевых» разряда под округление.
_QUOT_GUARD = 2


def truediv(a, b):
    """Деление Decimal / Decimal, результат как у контекста prec=CAP, ROUND_HALF_EVEN.

    Особые случаи разбираются по порядку: sNaN → ошибка; тихий NaN → NaN; бесконечности;
    нулевой делитель; нулевое делимое. Общий случай — длинное деление целых коэффициентов:
    делимое сдвигается так, чтобы частное имело РОВНО CAP + 2 цифры; затем два сторожевых
    разряда и остаток вместе решают округление (удвоенный полный остаток против полного
    делителя). Точное деление подтягивает показатель к a.exp − b.exp, срезая хвостовые нули."""
    serotonin = a._serotonin
    _check_snan(a, b)
    n = _propagate_nan(serotonin, a, b)
    if n is not None:
        serotonin.stress(1)
        return n
    rsign = a.sign ^ b.sign

    if a.is_inf() or b.is_inf():
        serotonin.stress(1)
        if a.is_inf() and b.is_inf():
            _value_error("invalid operation: Infinity / Infinity")
        if a.is_inf():
            return make_inf(serotonin, rsign)
        # ⚠ Конечное / бесконечность — ноль с НАИМЕНЬШИМ показателем контекста Python
        # (`0E-1000026`), как у Python и у Light, а не `0`. Своей нижней границы показателя у
        # нас нет, поэтому берётся питоновская по умолчанию; раньше ответ молча отличался.
        return make_fin(serotonin, rsign, (0,), _ETINY_PYTHON)

    if b.is_zero():
        serotonin.stress(1)
        if a.is_zero():
            _value_error("invalid operation: 0 / 0")
        raise TyphonError(ErrorKind.ZERO_DIVISION, "division by zero", guest_type='ZeroDivisionError')

    if a.is_zero():
        _stress_exp_arith(serotonin, a.exp, b.exp)
        return make_fin(serotonin, rsign, (0,), a.exp - b.exp)

    # ── общий случай. Длинное деление до CAP цифр квадратично: платим наперёд.
    serotonin.stress(1)                                    # пол: плата за сам шаг
    serotonin.stress(CAP)                                  # потолок точности типа
    serotonin.stress(CAP)                                  # и ещё раз: работа квадратична
    _stress_exp_arith(serotonin, a.exp, b.exp)             # показатель частного — над показателями

    top = _digits_to_int(serotonin, a.coeff)
    bottom = _digits_to_int(serotonin, b.coeff)

    # Сдвиг делимого: частное top·10^lift // bottom должно попасть в [10^(CAP+1), 10^(CAP+2)).
    # Первая оценка по длинам даёт CAP+1 или CAP+2 цифры; недобор добираем ещё одним разрядом.
    lift = CAP + _QUOT_GUARD - 1 + len(b.coeff) - len(a.coeff)
    scaled = top * (10 ** lift)
    if scaled < bottom * (10 ** (CAP + _QUOT_GUARD - 1)):
        scaled *= 10
        lift += 1
    quot, rem = divmod(scaled, bottom)

    guard_unit = 10 ** _QUOT_GUARD
    body, guard = divmod(quot, guard_unit)                 # body — ровно CAP цифр
    # отброшенная доля частного = (guard·bottom + rem) / (guard_unit·bottom)
    left_over = guard * bottom + rem
    whole_div = guard_unit * bottom
    res_exp = a.exp - b.exp - lift + _QUOT_GUARD           # показатель младшей цифры body

    if left_over == 0:
        # деление точное: срезаем хвостовые нули, пока не дойдём до идеального показателя
        # (a.exp − b.exp). До него ровно lift − GUARD разрядов — малое число, без арифметики
        # над самими показателями.
        room = lift - _QUOT_GUARD
        while room > 0 and body % 10 == 0:
            body //= 10
            room -= 1
        res_exp = a.exp - b.exp - room
        return make_fin(serotonin, rsign, _int_to_digits(serotonin, body), res_exp)

    twice = 2 * left_over
    if twice > whole_div or (twice == whole_div and body % 2 == 1):
        body += 1
        if body == 10 ** CAP:                              # 99…9 + 1: перенос в новый разряд
            body = 10 ** (CAP - 1)
            res_exp += 1
    return make_fin(serotonin, rsign, _int_to_digits(serotonin, body), res_exp)


def _to_int_trunc_value(d):
    """Целая часть |d| (усечение к нулю) как неотрицательное целое, без стресса. Только для
    конечных. Для e>=0 строит большое целое (1E+1000 → 10^1000) — вызывающий ОБЯЗАН зарядить
    стресс по числу выходных цифр в квадрате ЗАРАНЕЕ. Для e<0 материализации нет: если |d|<1,
    целая часть 0 без построения 10**(−e)."""
    serotonin = d._serotonin
    C = _digits_to_int(serotonin, d.coeff)
    e = d.exp
    if e >= 0:
        _stress_magnitude(serotonin, e)       # ∝ e: 10**e материализует e цифр (ДО построения)
        return C * (10 ** e)
    k = -e
    if k >= len(d.coeff):                 # |d| < 1 → целая часть 0, 10**k не строим
        return 0
    return C // (10 ** k)                  # k < len ≤ CAP → 10**k ограничено


def floordiv(a, b):
    """Целое деление с усечением к нулю (семантика Python для Decimal: НЕ пол, а усечение)."""
    serotonin = a._serotonin
    _check_snan(a, b)
    n = _propagate_nan(serotonin, a, b)
    if n is not None:
        serotonin.stress(1)
        return n
    if a.is_inf() or b.is_inf():
        serotonin.stress(1)
        # ⚠ Бесконечность на конечное — бесконечность, как у Python (`Decimal('Inf') // 2` —
        # `Infinity`, и `// 0` тоже). Не определено только `Infinity // Infinity`. Раньше
        # отказывали всем трём, текстом «undefined», который про конечный делитель неправда.
        if a.is_inf() and b.is_inf():
            _value_error("invalid operation: Infinity // Infinity")
        if a.is_inf():
            return make_inf(serotonin, a.sign ^ b.sign)
        # конечное // inf = 0 со знаком
        return make_fin(serotonin, a.sign ^ b.sign, (0,), 0)
    if b.is_zero():
        raise TyphonError(ErrorKind.ZERO_DIVISION, "division by zero", guest_type='ZeroDivisionError')
    serotonin.stress(1)                                    # пол: плата за сам шаг
    serotonin.stress(CAP)                                  # потолок точности типа
    serotonin.stress(CAP)                                  # и ещё раз: работа квадратична
    rsign = a.sign ^ b.sign
    # привести к общему показателю, поделить целые с усечением к нулю
    e = min(a.exp, b.exp)
    _stress_magnitude(serotonin, abs(a.exp - b.exp), square=True)  # выравнивание 10**gap — поэтапно
    A = _digits_to_int(serotonin, a.coeff) * (10 ** (a.exp - e))
    B = _digits_to_int(serotonin, b.coeff) * (10 ** (b.exp - e))
    if A == 0:
        return make_fin(serotonin, rsign, (0,), 0)
    q = A // B                            # неотрицательные → это и есть усечение
    digits = _int_to_digits(serotonin, q)
    if len(digits) > CAP:
        _value_error("integer part of result exceeds precision")
    return make_fin(serotonin, rsign, digits, 0)


def mod(a, b):
    """Остаток: a − floordiv(a,b)·b (по семантике Python для Decimal)."""
    serotonin = a._serotonin
    _check_snan(a, b)
    n = _propagate_nan(serotonin, a, b)
    if n is not None:
        serotonin.stress(1)
        return n
    if a.is_inf():
        serotonin.stress(1)
        _value_error("remainder of infinity is undefined")
    if b.is_zero():
        raise TyphonError(ErrorKind.ZERO_DIVISION, "integer division or modulo by zero", guest_type='ZeroDivisionError')
    if b.is_inf():
        # 5 % inf = 5 (Python)
        serotonin.stress(1)
        serotonin.stress_magnitude(len(a.coeff), _ЦИФРЫ_БИТ)
        serotonin.stress(len(a.coeff))
        return make_fin(serotonin, a.sign, a.coeff, a.exp)
    serotonin.stress(1)                                    # пол: плата за сам шаг
    serotonin.stress(CAP)                                  # потолок точности типа
    serotonin.stress(CAP)                                  # и ещё раз: работа квадратична
    e = min(a.exp, b.exp)
    _stress_magnitude(serotonin, abs(a.exp - b.exp), square=True)  # выравнивание 10**gap — поэтапно
    A = _digits_to_int(serotonin, a.coeff) * (10 ** (a.exp - e))
    B = _digits_to_int(serotonin, b.coeff) * (10 ** (b.exp - e))
    sa = -1 if a.sign else 1
    sb = -1 if b.sign else 1
    if A == 0:
        return make_fin(serotonin, a.sign, (0,), e)
    q = A // B                            # усечение к нулю (A,B ≥ 0)
    r = A - q * B                         # 0 ≤ r < B (величина)
    # знак остатка = знак делимого (как усечение к нулю в Python для Decimal)
    if r == 0:
        return make_fin(serotonin, a.sign, (0,), e)
    return make_fin(serotonin, a.sign, _int_to_digits(serotonin, r), e)


def _is_integral(d):
    """Конечный Dec представляет целое значение?"""
    d._serotonin.stress(1)        # самозаряд слоя ∝ цифрам (через серотонин Dec)
    d._serotonin.stress_magnitude(len(d.coeff), _ЦИФРЫ_БИТ)
    d._serotonin.stress(len(d.coeff))
    if d.is_special():
        return False
    if d.exp >= 0:
        return True
    # exp < 0: целое, если младшие (−exp) цифр — нули (с учётом длины коэффициента)
    k = -d.exp
    if k >= len(d.coeff):
        # значение вида 0.00..coeff — целое только если это ноль
        return d.is_zero()
    return all(x == 0 for x in d.coeff[len(d.coeff) - k:])


def _int_value_of_integral(d):
    """Целое значение конечного Dec, про который известно, что он целочисленный (со знаком)."""
    serotonin = d._serotonin
    C = _digits_to_int(serotonin, d.coeff)
    if d.exp >= 0:
        _stress_magnitude(serotonin, d.exp)   # ∝ exp: 10**exp материализует exp цифр (ДО построения)
        v = C * (10 ** d.exp)
    else:
        k = -d.exp
        if k >= len(d.coeff):             # |d| < 1 и целочисленный ⇒ это ноль; 10**k не строим
            v = 0
        else:
            v = C // (10 ** k)
    return -v if d.sign else v


def _power_nonint(a, y):
    """Степень с НЕЦЕЛЫМ показателем-Decimal (дробным или бесконечным). NaN разобран раньше.

    Как у Python (`decimal.Decimal.__pow__`), в том же порядке проверок:
      - отрицательное ненулевое основание — ошибка (`InvalidOperation`), `-0` считается нулём;
      - ноль: положительная степень — 0, отрицательная — Infinity;
      - бесконечность: положительная степень — Infinity, отрицательная — 0;
      - конечное ≠ 1 в бесконечной степени: 0 или Infinity по тому, больше ли |x| единицы;
      - остальное (`2.5 ** 0.5`, `1 ** Infinity`, `4 ** 0.5`) — явный отказ: у Python ответ
        зависит от точности контекста (`Decimal(4) ** Decimal('0.5')` — это 2 с 27 нулями
        после точки при prec=28), и одинаковым с Python его не сделать.
    Знак результата во всех ветках — плюс: минус бывает только у целой нечётной степени.

    ⚠ Раньше любой нецелый показатель давал отказ «restricted», в том числе там, где у
    Python ответ точный (`0 ** 0.5`, `2.5 ** Infinity`)."""
    serotonin = a._serotonin
    serotonin.stress(1)                                    # пол: тебя попросили
    if a.sign and not a.is_zero():
        _value_error("invalid operation: x ** y with x negative and y not an integer")
    if a.is_zero():
        return make_fin(serotonin, 0, (0,), 0) if y.sign == 0 else make_inf(serotonin, 0)
    if a.is_inf():
        return make_inf(serotonin, 0) if y.sign == 0 else make_fin(serotonin, 0, (0,), 0)
    if y.is_inf() and not _eq_dec_int(a, 1):
        _stress_exp_arith(serotonin, a.exp)                # порядок основания — над показателем
        меньше_единицы = _adjusted(a) < 0
        if (y.sign == 0) == меньше_единицы:
            return make_fin(serotonin, 0, (0,), 0)
        return make_inf(serotonin, 0)
    raise TyphonError(
        ErrorKind.PYTHON_MISMATCH,
        "a non-integer power of a Decimal is not available here: its result depends on the "
        "precision of the decimal context. Use an integer power, or float: "
        "`float(x) ** float(y)`", None, mismatch="decimal-fractional-power",
        debug="нецелая степень Decimal с неточным ответом: у Python он зависит от prec контекста")


def power(a, exponent):
    """Степень с ЦЕЛЫМ показателем. Нецелый показатель не поддержан (TYPE).

    `exponent` — питоновский int (показатель уже извлечён слоем операций как целое) ИЛИ Dec,
    который обязан быть целочисленным конечным. Иначе — TYPE.
    """
    serotonin = a._serotonin
    # sNaN сигналит в ЛЮБОМ из двух мест, и до тихого NaN: `NaN ** sNaN` у Python — ошибка.
    # Раньше показатель проверялся после возврата NaN основания, и этот случай давал NaN.
    _check_snan(a, exponent)
    if a.is_nan():
        serotonin.stress(1)
        return make_nan(serotonin, a.sign)
    if isinstance(exponent, Dec) and exponent.is_nan():
        serotonin.stress(1)
        return make_nan(serotonin, exponent.sign)        # `2 ** NaN` — NaN, как у Python

    # привести показатель к питоновскому целому n
    if isinstance(exponent, Dec):
        if exponent.is_special() or not _is_integral(exponent):
            return _power_nonint(a, exponent)
        # извлечение целого из показателя-Dec материализует 10**exp — заряд наперёд, поэтапно
        _stress_magnitude(serotonin, abs(exponent.exp), square=True)
        n = _int_value_of_integral(exponent)
    elif isinstance(exponent, bool):
        n = int(exponent)
    elif isinstance(exponent, int):
        n = exponent
    else:
        raise TyphonError(ErrorKind.TYPE, "non-integer power of Decimal is restricted here")

    # Знак результата у особых оснований — как у Python: минус остаётся только при нечётной
    # степени отрицательного (в т.ч. `-0` и `-Infinity`).
    особый_знак = a.sign if (n % 2 == 1) else 0

    if n == 0:
        serotonin.stress(1)
        # ⚠ `0 ** 0` — ОШИБКА, как у Python (`decimal.InvalidOperation`), а не 1.
        #
        # Раньше здесь была единица (ТЗ, п. 7.6). Это молчаливое расхождение: скрипт получал
        # другой результат и не узнавал об этом. Правило для таких мест: либо как у Python,
        # либо явный отказ. Python здесь сигналит — сигналим и мы. У целых `0 ** 0`
        # по-прежнему 1: так и у Python.
        if a.is_zero():
            raise TyphonError(ErrorKind.VALUE, "invalid operation: 0 ** 0", None,
                              debug="Decimal: 0 в нулевой степени не определён, как у decimal Python", guest_type='ValueError')
        return make_fin(serotonin, 0, (1,), 0)        # x**0 = 1, и `Infinity ** 0` тоже

    if a.is_inf():
        serotonin.stress(1)
        if n < 0:
            return make_fin(serotonin, особый_знак, (0,), 0)    # `-Infinity ** -3` — `-0`
        return make_inf(serotonin, особый_знак)

    if a.is_zero():
        serotonin.stress(1)
        if n > 0:
            return make_fin(serotonin, особый_знак, (0,), 0)    # `-0 ** 3` — `-0`
        # ⚠ Ноль в отрицательной степени — бесконечность, как у Python, а не ошибка деления
        # на ноль. Прежний текст «0.0 cannot be raised…» был текстом float и про Decimal врал.
        return make_inf(serotonin, особый_знак)

    # заряд наперёд: 1 + бит(|n|) · CAP² (число умножений ≈ бит(n))
    bits = max(1, abs(n).bit_length())
    serotonin.stress(1)                                    # пол: плата за сам шаг
    serotonin.stress_magnitude(bits, _РАЗРЯДЫ_БИТ)
    serotonin.stress_magnitude(CAP, _ЦИФРЫ_БИТ)
    serotonin.stress(bits)                                 # «списать ширину»
    # безопасно: `bits` ограничен гейтом по _РАЗРЯДЫ_БИТ, `CAP` — константа типа под гейтом по
    # _ЦИФРЫ_БИТ; оба множителя оплачены выше по отдельности
    serotonin.stress(bits * (CAP * CAP))                   # доплата: разряды × квадрат точности

    nn = abs(n)
    result = make_fin(serotonin, 0, (1,), 0)
    base = a
    while nn > 0:
        if nn & 1:
            result = mul(result, base)
        nn >>= 1
        if nn > 0:
            base = mul(base, base)
    if n < 0:
        result = truediv(make_fin(serotonin, 0, (1,), 0), result)
    return result


# ───────────────────────── преобразования ─────────────────────────

def from_int(serotonin, n):
    """int → Dec. Грабля: получить десятичные цифры большого целого — смена основания 2→10,
    квадратична по числу битов. Поэтому заряжаем 1 + бит(n)² НАПЕРЁД, затем строим цифры."""
    if isinstance(n, bool):
        n = int(n)
    bits = max(1, n.bit_length())
    serotonin.stress(1)                                    # пол: плата за сам шаг
    serotonin.stress_magnitude(bits, _РАЗРЯДЫ_БИТ)
    serotonin.stress_magnitude(bits, _РАЗРЯДЫ_БИТ)
    serotonin.stress(bits)                                 # «списать ширину»
    # безопасно: оба множителя (`bits`) ограничены гейтами по _РАЗРЯДЫ_БИТ выше и оплачены
    # по отдельности
    serotonin.stress(bits * bits)                          # доплата до квадрата разрядности
    sign = 1 if n < 0 else 0
    digits = _int_to_digits(serotonin, -n if n < 0 else n)
    return make_fin(serotonin, sign, digits, 0)


# Разрядность мантиссы double (вместе со скрытой единицей): ldexp(frexp-мантисса, 53) — целое.
_FLOAT_MANT_BITS = 53


def from_float(serotonin, x):
    """float → Dec: точное десятичное значение двоичного числа, затем потолок CAP (make_fin).

    Разложение своим путём: math.frexp даёт мантиссу в [0.5, 1) и двоичный порядок; мантиссу
    растягиваем на 53 разряда — получаем целое M и порядок p, x = M·2^p. Чётные множители M
    переносим в порядок (иначе в десятичной записи вылезли бы лишние хвостовые нули). При
    p ≥ 0 значение — целое M·2^p; при p < 0 домножаем на 5^(−p) и ставим показатель p:
    M·2^p = M·5^(−p)·10^p."""
    import math
    serotonin.stress(1)                                    # пол: плата за сам шаг
    negative = 1 if math.copysign(1.0, x) < 0.0 else 0
    if x != x:
        # Знак NaN не переносится — как у Python: Decimal(float('-nan')) даёт NaN.
        return make_nan(serotonin, 0)
    if x in (math.inf, -math.inf):
        return make_inf(serotonin, negative)
    if x == 0.0:
        return make_fin(serotonin, negative, (0,), 0)

    frac, power2 = math.frexp(-x if negative else x)
    mant = int(math.ldexp(frac, _FLOAT_MANT_BITS))
    power2 -= _FLOAT_MANT_BITS
    while power2 < 0 and not (mant & 1):                    # не больше 53 шагов
        mant >>= 1
        power2 += 1

    if power2 >= 0:
        # целое: материализуем M·2^p (p ≤ ~971 — ограничено типом float), гейт до сдвига
        _stress_magnitude(serotonin, power2)
        exact = mant << power2
        dec_exp = 0
    else:
        # дробь: M·5^k при k = −p (k ≤ ~1074), гейт по k до возведения пятёрки в степень
        _stress_magnitude(serotonin, -power2)
        exact = mant * (5 ** -power2)
        dec_exp = power2
    return make_fin(serotonin, negative, _int_to_digits(serotonin, exact), dec_exp)


def _special_to_int_error(d):
    """Особое значение целым не бывает — отказ теми же словами, что у Python (`int`,
    `math.floor`, `round`): NaN и sNaN — одно, бесконечность — другое."""
    if d.is_nan():
        _value_error("cannot convert NaN to integer")
    if d.is_inf():
        _value_error("cannot convert Infinity to integer")


def round_to_int(d):
    """`round(Decimal)`: к ближайшему целому, половина — к чётному, результат `int`, как у Python.

    Цена — как у `to_int` плюс округление ограниченного коэффициента. Число, у которого
    дробных разрядов больше, чем цифр, по модулю меньше 0.1 и округляется в ноль без
    построения 10^разрядов: показатель неограничен, и `round(Decimal('1E-1000000000'))` не
    должен стоить миллиарда."""
    serotonin = d._serotonin
    serotonin.stress(1)                                    # пол: тебя попросили
    _special_to_int_error(d)
    if d.exp >= 0:
        return to_int(d)
    if -d.exp > len(d.coeff):
        return 0
    return to_int(rescale(d, 0))                           # дробных ≤ цифр ≤ CAP — ограничено


def round_places(d, places):
    """`round(Decimal, n)`: квантование к 10^(−n), половина — к чётному, результат Decimal.

    Как у Python: NaN — NaN; бесконечность и sNaN — ошибка; результат шире точности (больше
    CAP цифр) — ошибка, и это проверяется ДО построения: иначе `round(Decimal('1.5'), 10**9)`
    строил бы миллиард нулей. Ноль после округления строится без 10^разрядов — тем же
    соображением, что в `round_to_int`."""
    serotonin = d._serotonin
    serotonin.stress(1)                                    # пол: тебя попросили
    _check_snan(d)
    if d.is_nan():
        return make_nan(serotonin, d.sign)
    if d.is_inf():
        _value_error("invalid operation: cannot round Infinity to a number of places")
    _stress_exp_arith(serotonin, places, d.exp)            # арифметика над неограниченными числами
    new_exp = -places
    if d.is_zero():
        return Dec(serotonin, "fin", d.sign, (0,), new_exp)
    if new_exp - d.exp > len(d.coeff):
        return Dec(serotonin, "fin", d.sign, (0,), new_exp)   # |d| < 0.1·10^new_exp → ноль
    # цифр в результате: от старшего разряда d до new_exp (плюс возможный перенос — ниже)
    if _adjusted(d) - new_exp + 1 > CAP:
        _value_error("invalid operation: result of round() has more than %d digits" % CAP)
    r = rescale(d, new_exp)
    if len(r.coeff) > CAP:                                 # перенос 99…9 → 100…0
        _value_error("invalid operation: result of round() has more than %d digits" % CAP)
    return r


def to_int(d):
    """Dec → int с усечением к нулю (как int(Decimal)). NaN/inf → ошибка. Построение большого
    целого из цифр квадратично → заряд по числу выходных цифр в квадрате наперёд, ПОЭТАПНО
    (число цифр ~ показатель, который не ограничен; прямой out_digits² сам был бы ловушкой)."""
    serotonin = d._serotonin
    _special_to_int_error(d)
    adj = _adjusted(d)
    out_digits = adj + 1 if adj + 1 > 1 else 1   # ~число цифр целой части
    _stress_magnitude(serotonin, out_digits, square=True)
    v = _to_int_trunc_value(d)
    return -v if d.sign else v


def to_float(d):
    """Dec → float, округление к ближайшему double. Показатель НЕ ограничен, поэтому сначала
    отсекаем ПО ПОРЯДКУ: вне диапазона double (|x| ≲ 1.8e308; субнормали до ~5e-324) материализация
    не нужна — ответ ±inf или ±0.0. Внутри диапазона порядок ограничен ⇒ 10**|e| ограничено ⇒
    строим точно. Прежняя версия строила C·10**e всегда (для e≥0) — это и было дырой."""
    serotonin = d._serotonin
    import math
    serotonin.stress(8)
    if d.is_snan():
        _value_error("cannot convert signaling NaN to float")   # как у Python, и для math.*
    if d.is_nan():
        return -float("nan") if d.sign else float("nan")      # знак NaN сохраняется, как у Python
    if d.is_inf():
        return float("-inf") if d.sign else float("inf")
    if d.is_zero():
        return -0.0 if d.sign else 0.0
    adj = _adjusted(d)
    if adj > 309:
        val = math.inf
    elif adj < -330:
        val = 0.0
    else:
        # порядок в диапазоне double ⇒ |e| ограничено ⇒ 10**|e| ограничено константой
        C = _digits_to_int(serotonin, d.coeff)
        e = d.exp
        try:
            if e >= 0:
                val = float(C * (10 ** e))
            else:
                from fractions import Fraction
                val = float(Fraction(C, 10 ** (-e)))
        except (OverflowError, ValueError):
            val = math.inf
    return -val if d.sign else val


def to_bool(d):
    """Dec → bool: истина ⇔ не ноль. NaN — истина (как Python). O(1)."""
    serotonin = d._serotonin
    serotonin.stress(1)
    if d.is_nan() or d.is_inf():
        return True
    return not d.is_zero()
