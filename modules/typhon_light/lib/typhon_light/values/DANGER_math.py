# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Модуль `math` для языка Typhon — внешне зеркало питоновского `math` (вещественные числа).

Доступен в языке БЕЗ import под именем `math` (как `tre`); регистрируется в builtins `_MODULES`.
Функции — «методы» модуля (диспетчер `lookup`), константы (pi/e/tau/inf/nan) — читаемые члены
(`member_read_lookup`). Все питоновские math-функции позиционные (без именованных), поэтому spec=None
у всех, кроме `isclose` (у него допускаются rel_tol/abs_tol по имени).

СПИСАНИЕ СЕРОТОНИНА — по категориям стоимости:
  Кат.1 — float-домен (libm), фиксированная стоимость → stress(1).
  Кат.2 — целочисленное/точность, стоимость считается из разрядности → stress(1 + расчёт), потом вызов.
  Кат.3 — произвольно большой результат (factorial/comb/perm/prod-над-int) → СЧИТАЕМ САМИ циклом,
          списывая БУДУЩУЮ разрядность перед каждым умножением (bit_length(acc)+bit_length(множитель)),
          чтобы огромный вход выгорал ПО ХОДУ, а не после аллокации гигантского числа.

Особенности Decimal: isnan/isinf/isfinite на Decimal считаем по предикатам Dec (НЕ через float — огромный, но
КОНЕЧНЫЙ Dec при коэрции дал бы inf и соврал). floor/ceil/trunc на Decimal — через усечение to_int плюс
поправка по знаку и целочисленности. Остальные (sin/log/sqrt/…) коэрсят аргумент во float — ровно как
питоновский math (он делает float(arg)).

Комплексные и bytes-функции не поддержаны (естественно: в языке нет таких типов).
Перфоманс несущественен (питон-цикл вместо C — норма; проект не для счётных движков).
"""

import math as _py

from ..errors import TyphonError, ErrorKind
from . import DANGER_argbind as _ab


class MathModule:
    __slots__ = ()


MATH_MODULE = MathModule()


def is_math_module(value):
    return isinstance(value, MathModule)


# ───────────────────────── помощники ─────────────────────────

def _type_error(msg):
    raise TyphonError(ErrorKind.TYPE, msg, guest_type='TypeError')


def _value_error(msg):
    raise TyphonError(ErrorKind.VALUE, msg, guest_type='ValueError')


def _arity(serotonin, args, lo, hi, name):
    serotonin.stress(1)                               # хелпер списывает сам (дублирует заряд функции — защита)
    n = len(args)
    if n < lo or (hi is not None and n > hi):
        _type_error("%s() got the wrong number of arguments" % name)


def _to_float(serotonin, x):
    """Любое число Typhon (int/bool/float/Decimal) → Python float (как делает питоновский math), или TYPE."""
    serotonin.stress(1)                               # тривиальная ветка int/float тоже списывает сама
    if isinstance(x, bool) or isinstance(x, int):
        try:
            return float(x)
        except OverflowError:
            raise TyphonError(ErrorKind.VALUE, "int too large to convert to float", guest_type="OverflowError")
    if isinstance(x, float):
        return x
    from . import DANGER_decimal as _dec
    if isinstance(x, _dec.Dec):
        return _dec.to_float(x)                 # сама спишет стресс и обработает диапазон
    _type_error("must be real number")


# ── Пороги гейтов по величине: не «сколько работы», а когда величина сама по себе улика.
#
# _РАЗРЯДЫ_БИТ — разрядность целого операнда. Честная математика живёт в машинном слове;
#   криптография доходит до 4096 бит. Миллион разрядов честной программе не нужен никогда —
#   столько появляется только при построении бомбы. Порог 13 бит (8192 разряда).
# _ЦИФРЫ_БИТ — цифры мантиссы Decimal: потолок точности 256, ×10 → 2560. Порог 12 бит.
# _АРГУМЕНТЫ_БИТ — число аргументов вызова: типично единицы, тяжело-честно сотни,
#   ×10 → тысячи. Порог 14 бит (16384).
_РАЗРЯДЫ_БИТ = 13
_ЦИФРЫ_БИТ = 12
_АРГУМЕНТЫ_БИТ = 14


def _to_int(serotonin, x, who):
    """Целое (bool тоже) для isqrt/gcd/factorial/…; иначе TYPE (как math в Python: только __index__)."""
    serotonin.stress(1)                               # хелпер списывает сам
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, int):
        return x
    _type_error("%s() argument must be an integer" % who)


def _domain(serotonin, fn, *a):
    """Вызвать libm-функцию, переведя её ValueError/OverflowError/ZeroDivisionError в чистый VALUE.

    `ZeroDivisionError` добавлен позже, по находке: `math.log(x, 1)` делит на `log(1) == 0`,
    и Python бросает именно её, а не ValueError. Наружу выходила внутренняя ошибка
    интерпретатора."""
    serotonin.stress(1)                               # хелпер списывает сам
    try:
        return fn(*a)
    except ValueError as e:
        _value_error(str(e) or "math domain error")
    except OverflowError as e:
        raise TyphonError(ErrorKind.VALUE, str(e) or "math range error", guest_type="OverflowError")
    except ZeroDivisionError as e:
        raise TyphonError(ErrorKind.VALUE, str(e) or "float division by zero", guest_type="ZeroDivisionError")


# ───────────────────────── Кат.1: float-домен, stress(1) ─────────────────────────

_UNARY = {
    "sin": _py.sin, "cos": _py.cos, "tan": _py.tan,
    "asin": _py.asin, "acos": _py.acos, "atan": _py.atan,
    "sinh": _py.sinh, "cosh": _py.cosh, "tanh": _py.tanh,
    "asinh": _py.asinh, "acosh": _py.acosh, "atanh": _py.atanh,
    "exp": _py.exp, "expm1": _py.expm1, "exp2": _py.exp2,
    "log2": _py.log2, "log10": _py.log10, "log1p": _py.log1p,
    "sqrt": _py.sqrt, "cbrt": _py.cbrt,
    "fabs": _py.fabs, "degrees": _py.degrees, "radians": _py.radians,
    "gamma": _py.gamma, "lgamma": _py.lgamma, "erf": _py.erf, "erfc": _py.erfc,
}

_BINARY = {
    "atan2": _py.atan2, "pow": _py.pow, "copysign": _py.copysign,
    "fmod": _py.fmod, "remainder": _py.remainder,
}


def _make_unary(name, fn):
    def impl(serotonin, mod, *args):
        serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
        _arity(serotonin, args, 1, 1, name)
        serotonin.stress(1)
        return _domain(serotonin, fn, _to_float(serotonin, args[0]))
    return impl


def _make_binary(name, fn):
    def impl(serotonin, mod, *args):
        serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
        _arity(serotonin, args, 2, 2, name)
        serotonin.stress(1)
        return _domain(serotonin, fn, _to_float(serotonin, args[0]), _to_float(serotonin, args[1]))
    return impl


def _m_log(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 2, "log")
    serotonin.stress(1)
    x = _to_float(serotonin, args[0])
    if len(args) == 2:
        base = _to_float(serotonin, args[1])
        return _domain(serotonin, _py.log, x, base)
    return _domain(serotonin, _py.log, x)


def _m_ldexp(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 2, 2, "ldexp")
    serotonin.stress(1)
    x = _to_float(serotonin, args[0])
    i = _to_int(serotonin, args[1], "ldexp")
    return _domain(serotonin, _py.ldexp, x, i)


def _m_frexp(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "frexp")
    serotonin.stress(1)
    m, e = _py.frexp(_to_float(serotonin, args[0]))
    return (m, e)                                # кортеж (мантисса float, порядок int)


def _m_modf(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "modf")
    serotonin.stress(1)
    frac, ipart = _py.modf(_to_float(serotonin, args[0]))
    return (frac, ipart)


def _m_ulp(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "ulp")
    serotonin.stress(1)
    return _domain(serotonin, _py.ulp, _to_float(serotonin, args[0]))


def _m_nextafter(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 2, 2, "nextafter")
    serotonin.stress(1)
    return _domain(serotonin, _py.nextafter, _to_float(serotonin, args[0]), _to_float(serotonin, args[1]))


def _m_isclose(serotonin, mod, a, b, rel_tol=1e-09, abs_tol=0.0):
    serotonin.stress(1)
    return _py.isclose(_to_float(serotonin, a), _to_float(serotonin, b),
                       rel_tol=_to_float(serotonin, rel_tol), abs_tol=_to_float(serotonin, abs_tol))


# isnan/isinf/isfinite — по предикатам Dec для Decimal (НЕ через float), иначе соврёт на огромном конечном.

def _m_isnan(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "isnan")
    serotonin.stress(1)
    x = args[0]
    from . import DANGER_decimal as _dec
    if isinstance(x, _dec.Dec):
        return x.is_nan()
    if isinstance(x, bool) or isinstance(x, int):
        return False
    if isinstance(x, float):
        return _py.isnan(x)
    _type_error("must be real number")


def _m_isinf(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "isinf")
    serotonin.stress(1)
    x = args[0]
    from . import DANGER_decimal as _dec
    if isinstance(x, _dec.Dec):
        return x.is_inf()
    if isinstance(x, bool) or isinstance(x, int):
        return False
    if isinstance(x, float):
        return _py.isinf(x)
    _type_error("must be real number")


def _m_isfinite(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "isfinite")
    serotonin.stress(1)
    x = args[0]
    from . import DANGER_decimal as _dec
    if isinstance(x, _dec.Dec):
        return not x.is_special()
    if isinstance(x, bool) or isinstance(x, int):
        return True
    if isinstance(x, float):
        return _py.isfinite(x)
    _type_error("must be real number")


# ───────────────────────── floor/ceil/trunc (Кат.1 для int/float, Кат.2 для Decimal) ─────────────────────────

def _dec_is_integral(serotonin, d):
    """Целое ли значение Dec (нет дробной части). O(числа значащих цифр) — ограничено CAP=256."""
    serotonin.stress(1)
    serotonin.stress_magnitude(len(d.coeff), _ЦИФРЫ_БИТ)
    serotonin.stress(len(d.coeff))
    if d.exp >= 0:
        return True
    tz = 0                                        # хвостовые нули мантиссы
    for digit in reversed(d.coeff):
        if digit == 0:
            tz += 1
        else:
            break
    return tz >= -d.exp


def _m_trunc(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "trunc")
    serotonin.stress(1)
    x = args[0]
    if isinstance(x, bool) or isinstance(x, int):
        return int(x)
    if isinstance(x, float):
        return _domain(serotonin, _py.trunc, x)
    from . import DANGER_decimal as _dec
    if isinstance(x, _dec.Dec):
        return _dec.to_int(x)                      # усечение к нулю; сама спишет ∝ цифрам, бросит на nan/inf
    _type_error("type doesn't define __trunc__ method")


def _m_floor(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "floor")
    serotonin.stress(1)
    x = args[0]
    if isinstance(x, bool) or isinstance(x, int):
        return int(x)
    if isinstance(x, float):
        return _domain(serotonin, _py.floor, x)
    from . import DANGER_decimal as _dec
    if isinstance(x, _dec.Dec):
        t = _dec.to_int(x)                         # к нулю (бросит на nan/inf)
        if x.sign and not _dec_is_integral(serotonin, x):   # отрицательное нецелое → вниз
            return t - 1
        return t
    _type_error("must be real number")


def _m_ceil(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "ceil")
    serotonin.stress(1)
    x = args[0]
    if isinstance(x, bool) or isinstance(x, int):
        return int(x)
    if isinstance(x, float):
        return _domain(serotonin, _py.ceil, x)
    from . import DANGER_decimal as _dec
    if isinstance(x, _dec.Dec):
        t = _dec.to_int(x)
        if not x.sign and not x.is_zero() and not _dec_is_integral(serotonin, x):  # положит. нецелое → вверх
            return t + 1
        return t
    _type_error("must be real number")


# ───────────────────────── Кат.2: целое/длина, 1 + расчёт ─────────────────────────

def _m_isqrt(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "isqrt")
    n = _to_int(serotonin, args[0], "isqrt")
    if n < 0:
        _value_error("isqrt() argument must be nonnegative")
    serotonin.stress(1)
    serotonin.stress_magnitude(n, _РАЗРЯДЫ_БИТ)
    serotonin.stress(n.bit_length())          # результат МЕНЬШЕ входа — заряд по входу достаточен
    return _py.isqrt(n)


def _m_gcd(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    ints = [_to_int(serotonin, a, "gcd") for a in args]
    # Боимся на КАЖДОЙ капле (по каждому аргументу, с проверкой между ними). Раньше долг
    # копился в цикле и списывался один раз в конце — между каплями не было ни одной проверки.
    serotonin.stress(1)
    for v in ints:
        serotonin.stress_magnitude(v, _РАЗРЯДЫ_БИТ)
        serotonin.stress(v.bit_length())
    # Сама свёртка квадратична по разрядности (как деление нацело), а не линейна: платим
    # произведение размеров по каждой паре ДО шага, как у `*` и `//`.
    from . import DANGER_ops as _ops
    накопитель = 0
    for v in ints:
        _ops._stress_mul(serotonin, накопитель, v)
        накопитель = _py.gcd(накопитель, v)
    return накопитель


def _m_lcm(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    ints = [_to_int(serotonin, a, "lcm") for a in args]
    # Боимся на КАЖДОЙ капле (по каждому аргументу, с проверкой между ними). Раньше долг
    # копился в цикле и списывался один раз в конце — между каплями не было ни одной проверки.
    serotonin.stress(1)
    for v in ints:
        serotonin.stress_magnitude(v, _РАЗРЯДЫ_БИТ)
        serotonin.stress(v.bit_length())
    # Результат — почти произведение, и накопитель растёт на каждом шаге: платим как за
    # умножение накопителя на очередной аргумент (и как за НОД внутри), ДО шага. Иначе
    # `lcm` строил бы числа в миллионы разрядов по цене сложения.
    from . import DANGER_ops as _ops
    накопитель = 1
    for v in ints:
        _ops._stress_mul(serotonin, накопитель, v)          # НОД и умножение — по произведению размеров
        _ops._stress_mul(serotonin, накопитель, v)
        накопитель = _py.lcm(накопитель, v)
    return накопитель


def _seq_floats(serotonin, seq, who):
    """Список/кортеж чисел → список float; иначе TYPE. Длина уже оплачена при создании, но спишем ∝ длине."""
    if not isinstance(seq, (list, tuple)):
        _type_error("%s() argument must be iterable" % who)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(seq), _АРГУМЕНТЫ_БИТ)
    serotonin.stress(len(seq))
    return [_to_float(serotonin, v) for v in seq]


def _m_fsum(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "fsum")
    return _domain(serotonin, _py.fsum, _seq_floats(serotonin, args[0], "fsum"))


def _m_hypot(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(args), _АРГУМЕНТЫ_БИТ)
    serotonin.stress(len(args))
    return _domain(serotonin, _py.hypot, *[_to_float(serotonin, a) for a in args])


def _m_dist(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 2, 2, "dist")
    p = _seq_floats(serotonin, args[0], "dist")
    q = _seq_floats(serotonin, args[1], "dist")
    if len(p) != len(q):
        _value_error("both points must have the same number of dimensions")
    return _domain(serotonin, _py.dist, p, q)


# ───────────────────────── Кат.3: ручной ступенчатый цикл (будущая разрядность) ─────────────────────────

def _m_factorial(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 1, "factorial")
    n = _to_int(serotonin, args[0], "factorial")
    if n < 0:
        _value_error("factorial() not defined for negative values")
    serotonin.stress(1)
    acc = 1
    for k in range(2, n + 1):
        serotonin.stress_magnitude(acc, _РАЗРЯДЫ_БИТ)
        serotonin.stress_magnitude(k, _РАЗРЯДЫ_БИТ)
        serotonin.stress(acc.bit_length())
        serotonin.stress(k.bit_length())   # будущая разрядность ДО умножения
        acc *= k
    return acc


def _m_perm(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 2, "perm")
    n = _to_int(serotonin, args[0], "perm")
    k = _to_int(serotonin, args[1], "perm") if len(args) == 2 else n
    if n < 0 or k < 0:
        _value_error("n must be a non-negative integer")
    serotonin.stress(1)
    if k > n:
        return 0
    acc = 1
    for i in range(n - k + 1, n + 1):
        serotonin.stress_magnitude(acc, _РАЗРЯДЫ_БИТ)
        serotonin.stress_magnitude(i, _РАЗРЯДЫ_БИТ)
        serotonin.stress(acc.bit_length())
        serotonin.stress(i.bit_length())
        acc *= i
    return acc


def _m_comb(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 2, 2, "comb")
    n = _to_int(serotonin, args[0], "comb")
    k = _to_int(serotonin, args[1], "comb")
    if n < 0 or k < 0:
        _value_error("n must be a non-negative integer")
    serotonin.stress(1)
    if k > n:
        return 0
    if k > n - k:
        k = n - k                                 # симметрия: меньше итераций
    acc = 1
    for i in range(1, k + 1):
        m = n - k + i
        serotonin.stress_magnitude(acc, _РАЗРЯДЫ_БИТ)
        serotonin.stress_magnitude(m, _РАЗРЯДЫ_БИТ)
        serotonin.stress(acc.bit_length())
        serotonin.stress(m.bit_length())   # умножение
        acc *= m
        serotonin.stress_magnitude(acc, _РАЗРЯДЫ_БИТ)
        serotonin.stress_magnitude(i, _РАЗРЯДЫ_БИТ)
        serotonin.stress(acc.bit_length())
        serotonin.stress(i.bit_length())   # деление (∝ размерам операндов)
        acc //= i
    return acc


def _m_prod(serotonin, mod, *args):
    serotonin.stress(1)                # вход: самосписание ДО валидации (защита по слоям)
    _arity(serotonin, args, 1, 2, "prod")
    seq = args[0]
    if not isinstance(seq, (list, tuple)):
        _type_error("prod() argument must be iterable")
    serotonin.stress(1)
    from . import DANGER_ops as _ops              # лениво — иначе кольцо импорта
    acc = args[1] if len(args) == 2 else 1
    for x in seq:
        acc = _ops.mul(serotonin, acc, x)         # языковое умножение: коэрция + заряд size×size
    return acc


# ───────────────────────── диспетчеризация ─────────────────────────

# ════════════════════════════ ИНВАРИАНТ ОТКРЫТИЯ (см. тест-сторож) ════════════════════════════
# Все функции/константы math здесь — ГОСТЕДОСТУПНЫ. Каждая ОБЯЗАНА списывать серотонин САМА: stress(1)
# первой строкой (до валидации), плюс пропорционально работе (Кат.2/3); и O(1)-хелперы (_arity/_to_int/
# _to_float/_domain) тоже списывают — защита по слоям. НЕ полагайся на заряд диспетчера/эвалюатора.
# МАШИННЫЙ СТОРОЖ: tests/correctness/test_guardrail.py зовёт каждую функцию/константу на голодном
# Serotonin(1) и требует выгорания; добавил функцию → добавь ей сэмпл в стороже (иначе тест упадёт).
# ═══════════════════════════════════════════════════════════════════════════════════════════════
_DISPATCH = {
    "log": _m_log, "ldexp": _m_ldexp, "frexp": _m_frexp, "modf": _m_modf,
    "ulp": _m_ulp, "nextafter": _m_nextafter, "isclose": _m_isclose,
    "isnan": _m_isnan, "isinf": _m_isinf, "isfinite": _m_isfinite,
    "trunc": _m_trunc, "floor": _m_floor, "ceil": _m_ceil,
    "isqrt": _m_isqrt, "gcd": _m_gcd, "lcm": _m_lcm,
    "fsum": _m_fsum, "hypot": _m_hypot, "dist": _m_dist,
    "factorial": _m_factorial, "perm": _m_perm, "comb": _m_comb, "prod": _m_prod,
}
for _name, _fn in _UNARY.items():
    _DISPATCH[_name] = _make_unary(_name, _fn)
for _name, _fn in _BINARY.items():
    _DISPATCH[_name] = _make_binary(_name, _fn)

# Именованные аргументы принимают только те функции, у которых они есть и в Python.
# У `prod` параметр `start` в Python — ТОЛЬКО-ПО-ИМЕНИ, поэтому без этой записи он был
# недостижим из языка вовсе: сама реализация его принимала (позиционно), а записать вызов
# было нечем. Механизм существовал и просто не был подключён — как и в семействе поиска.
_SPECS = {
    "isclose": [_ab.req("a"), _ab.req("b"), _ab.opt("rel_tol", 1e-09), _ab.opt("abs_tol", 0.0)],
    "prod": [_ab.req("iterable"), _ab.opt("start", 1)],
}

# Константы — читаемые члены (без скобок), отдают float.
_CONSTS = {"pi": _py.pi, "e": _py.e, "tau": _py.tau, "inf": _py.inf, "nan": _py.nan}


def lookup(value, name):
    """Метод `name` модуля math как обёртка bound(serotonin, args, kwargs), или None."""
    if not isinstance(value, MathModule):
        return None
    impl = _DISPATCH.get(name)
    if impl is None:
        return None
    spec = _SPECS.get(name)                        # None → именованные не принимаются (позиционно)
    return lambda serotonin, args, kwargs: impl(serotonin, value, *_ab.bind(serotonin, name, spec, args, kwargs))


def member_read_lookup(value, name):
    """Читаемый член модуля math (константа), как геттер (serotonin) -> значение, или None."""
    if not isinstance(value, MathModule):
        return None
    if name in _CONSTS:
        v = _CONSTS[name]
        return lambda serotonin: _const(serotonin, v)
    return None


def _const(serotonin, v):
    serotonin.stress(1)
    return v


def render(value):
    """Короткий детерминированный repr (без адресов). None если не наш тип."""
    if isinstance(value, MathModule):
        return "<module 'math'>"
    return None
