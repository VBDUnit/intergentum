# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microqrdetect -- read QR codes out of a photograph. Standard library only.

Takes raw pixels as a byte array in BGRA8 or BGR8, finds the code by itself and
reads it. No neural network, no training: the classical computer-vision
pipeline.

    from microqrdetect import read
    found = read(pixels, width, height, "bgra8")
    if found:
        print(found.text)

"No code found" is not an error: ``read`` returns ``None``.

Resource safety
---------------
A photograph is hostile input. Every stage is guarded against runaway work and
memory; a request that is too heavy is refused with ``Exhausted`` (too much
work) or ``Overload`` (too much memory at once). Both derive from
``VegetativeError`` and from the library root ``MicroqrdetectError``. There are
no fixed size caps: the larger and stranger the picture, the sooner it is
refused.

Two knobs belong to the host:

    multiplier=1.0     0..1000; scales the tolerance for heavy honest work
    homeostasis=None   an external organism to account against instead of
                       the built-in one (see ``Organism`` for its four calls)

What is not read
----------------
A code shot almost edge-on that takes a hundredth of the frame (a module of
one or two pixels after downscaling); a code on a strongly curved surface,
where a single projective model is wrong by construction; a code whose glare
has saturated more modules than error correction restores.
"""

from types import MappingProxyType

__all__ = [
    "MicroqrdetectError", "ImageError", "PipelineError", "CorrectionFailed",
    "VegetativeError", "Exhausted", "Overload",
    "Organism", "BuiltinOrganism",
    "PIXEL_FORMATS", "Found",
    "read", "read_all", "read_matrix",
    "correct", "read_format", "read_version", "read_codewords", "deinterleave",
    "parse_payload",
]

__version__ = "1.1.0"


# ═══════════════════════════════════════════════════════════════════════════
#  ОШИБКИ
#
#  Всё, что либа бросает наружу, — подклассы MicroqrdetectError. Различимые
#  сигналы: битый вход — вина вызывающего; сетка не читается; выгорание —
#  слишком много работы; перегрузка — слишком много памяти разом.
#
#  ⚠ «Код не найден» — НЕ ошибка. Это штатный исход, и он возвращается
#  значением, а не исключением: искать код на картинке, где его нет, — обычное
#  дело.
# ═══════════════════════════════════════════════════════════════════════════

class MicroqrdetectError(Exception):
    """Root of every exception this library raises."""


class ImageError(MicroqrdetectError, ValueError):
    """The pixels or the parameters are malformed. The caller's fault."""


class VegetativeError(MicroqrdetectError):
    """Base for vegetative exhaustion raised by the built-in organism.

    ⚠ The message says only what is blocked and what to use instead. It never
    names the machinery behind the refusal -- no hormone, no organism, no
    counter. An agent that knows which kind of barrier it faces recalls the
    known ways around that kind; one that does not probes a barrier that is not
    there and leaves a trail. The diagnosis lives in the fields instead.
    """

    def __init__(self, message, operation=None, hormone=None):
        MicroqrdetectError.__init__(self, message)
        self.message = message
        self.operation = operation
        self.hormone = hormone


class Exhausted(VegetativeError):
    """Serotonin ran out: the work was too long or too repetitive."""


class Overload(VegetativeError):
    """Cortisol hit its ceiling: too much memory wanted at once."""


# ═══════════════════════════════════════════════════════════════════════════
#  ОРГАНИЗМ
# ═══════════════════════════════════════════════════════════════════════════

class Organism:
    """The four calls this library makes on whatever organism it is given.

    Not an implementation -- a declaration of the contract. Anything with these
    four methods will do; the type is never checked.
    """

    __slots__ = ()

    def stress(self, amount):
        """`amount` units of work were done."""

    def stress_magnitude(self, value, bits):
        """Work proportional to how far `value`'s width exceeds `bits`."""

    def charge(self, nbytes):
        """`nbytes` of memory are about to be taken."""

    def release(self, nbytes):
        """`nbytes` of memory have been released."""


# ── калибровка встроенного организма ───────────────────────────────────────
#
# ⚠ Запас ПЛОСКИЙ и не выводится из размера картинки.
#
# Декодер обязан тронуть каждую точку: и перевод в яркость, и бинаризация
# проходят по всей картинке. Но размер картинки приходит СНАРУЖИ, и заявленный
# размер обязан только повышать страх, никогда не покупать терпимость. Дать
# запас по площади значит выдать нападающему запас за то, что он прислал
# картинку побольше.
#
# ⚠ Прямое следствие, без которого схема не сходится: раз запас плоский, а
# честная фотография на двенадцать мегапикселей — это двенадцать миллионов
# касаний, ТОЧКА ОБЯЗАНА СТОИТЬ СИЛЬНО МЕНЬШЕ ЕДИНИЦЫ. Заряд идёт на строку,
# на блок, на батч. Единица за точку пробьёт запас на первой же честной
# фотографии.
_BASE_SEROTONIN = 200_000_000

# Терпимость к пиковой памяти: не «сколько в машине есть», а сколько разумно
# занять под одну фотографию. Намеренно трусливая.
_BASE_CORTISOL_CEILING = 512 * 1024 * 1024

_MULTIPLIER_MAX = 1000.0


class BuiltinOrganism(object):
    """The organism used when the caller supplies none.

    Counts for real and panics for real. ``serotonin`` and ``cortisol`` are
    public so the caller can look at what the work cost.
    """

    __slots__ = ("serotonin", "cortisol", "cortisol_peak", "ceiling", "_where")

    def __init__(self, multiplier=1.0):
        m = _check_multiplier(multiplier)
        # Множитель поднимает ОБА гормона.
        self.serotonin = int(_BASE_SEROTONIN * m)
        self.ceiling = int(_BASE_CORTISOL_CEILING * m)
        self.cortisol = 0
        self.cortisol_peak = 0
        self._where = "?"

    def _at(self, where):
        self._where = where

    def stress(self, amount):
        # Серотонин только падает: отрицательный стресс приравнивается к нулю.
        if amount < 0:
            amount = 0
        self.serotonin -= int(amount)
        if self.serotonin <= 0:
            self.serotonin = 0
            raise Exhausted(
                "%s is blocked here: the picture is too large or too busy to "
                "work through. Use a smaller image, or crop it closer to the "
                "code." % self._where,
                operation=self._where, hormone="serotonin")

    def stress_magnitude(self, value, bits):
        # Разрядность через bit_length — она хранится в объекте и почти
        # бесплатна. Никакой арифметики над самим значением здесь нет: именно
        # этот метод и защищает последующую арифметику.
        try:
            width = int(value).bit_length()
        except (TypeError, ValueError, OverflowError):
            raise ImageError("expected an integer, got %r" % (value,))
        excess = width - int(bits)
        if excess > 0:
            self.stress(excess * excess)
        else:
            self.stress(1)

    def charge(self, nbytes):
        n = int(nbytes)
        if n < 0:
            n = 0
        self.cortisol += n
        if self.cortisol > self.cortisol_peak:
            self.cortisol_peak = self.cortisol
        if self.cortisol > self.ceiling:
            self.cortisol -= n
            raise Overload(
                "%s is blocked here: the picture needs more memory at once "
                "than is allowed. Use a smaller image." % self._where,
                operation=self._where, hormone="cortisol")

    def release(self, nbytes):
        # Кортизол ходит в ОБЕ стороны — он про пик, а не про интеграл.
        n = int(nbytes)
        if n < 0:
            n = 0
        self.cortisol -= n
        if self.cortisol < 0:
            self.cortisol = 0


def _check_multiplier(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ImageError("multiplier must be a number between 0 and 1000")
    # ⚠ Гейт по битам ДО перевода во float. Целое произвольной точности длиной
    # в сто тысяч цифр роняет float() переполнением — то есть до проверки
    # диапазона дело не доходит, и вызывающий получает невнятную аварию вместо
    # понятного отказа. Дешёвый структурный гейт идёт первым и делает
    # законной последующую точную арифметику.
    if isinstance(value, int) and value.bit_length() > 64:
        raise ImageError("multiplier must be between 0 and %d"
                         % int(_MULTIPLIER_MAX))
    m = float(value)
    if not (m == m) or m in (float("inf"), float("-inf")):
        raise ImageError("multiplier must be a finite number")
    if m < 0.0 or m > _MULTIPLIER_MAX:
        raise ImageError("multiplier must be between 0 and %d"
                         % int(_MULTIPLIER_MAX))
    return m


# ═══════════════════════════════════════════════════════════════════════════
#  СТРАХ: наши числа. Организм — только слушатель.
# ═══════════════════════════════════════════════════════════════════════════

# ⚠ Единица упорства — БАТЧ, не точка и не строка. Точек миллионы; экспонента
# на точку убила бы честную работу мгновенно. Батч — это предсказуемый
# кусок: строка при переводе в яркость, полоса блоков при бинаризации, отрезок
# строк при сканировании.
#
# Точки из жизни: батчей за честный прогон сотни, тяжело-честно десять тысяч,
# точка — сто тысяч.
_SENSITIZE_THRESHOLD = 10_000
_SENSITIZE_BASE = 1.0001

# Атом (точка, модуль, кодовое слово) стоит ≪ 1. Делитель грубый и круглый.
_ATOM_DIVISOR = 256

# Заведомо смертельная сумма. Не потолок, а страж бесконечности.
_LETHAL = 1 << 62


def _exp2_guarded(value, divisor):
    """2 ** (value / divisor), on float, with an infinity guard.

    ⚠ The estimate must not become the bomb: no arbitrary precision here,
    float is hardware 64-bit and O(1). The width
    of `value` must already have been paid for before this is called.
    """
    if value.bit_length() > 64:
        return _LETHAL
    e = float(value) / divisor
    if e > 200.0:
        return _LETHAL
    if e < 0.0:
        return 0
    return int(2.0 ** e)


def _sensitize(n):
    """Persistence surcharge for the n-th batch in this run."""
    k = n - _SENSITIZE_THRESHOLD
    if k <= 0:
        return 0
    if k > 1_000_000:
        return _LETHAL
    v = _SENSITIZE_BASE ** float(k)
    if v > 4.6e18:
        return _LETHAL
    return int(v)


class _Fear(object):
    """Our numbers. The organism is only the listener.

    One instance per process: one call to read a picture. Never attached to a
    long-lived object.
    """

    __slots__ = ("organism", "batches", "held", "_builtin")

    def __init__(self, organism=None, multiplier=1.0):
        if organism is None:
            self._builtin = True
            self.organism = BuiltinOrganism(multiplier)
        else:
            # ⚠ Организм пришёл снаружи — тратим на НЁМ, а не подменяем своим.
            self._builtin = False
            self.organism = organism
            _check_multiplier(multiplier)
        self.batches = 0
        self.held = 0

    def at(self, where):
        if self._builtin:
            self.organism._at(where)

    # ── серотонин ─────────────────────────────────────────────────────────
    def tick(self):
        """Floor of one: being asked at all is never free."""
        self.organism.stress(1)

    def stress(self, amount):
        """One fright, one check. Never negative."""
        if amount is None:
            return
        if amount < 0:
            amount = 0
        self.organism.stress(int(amount))

    def magnitude(self, value, bits):
        self.organism.stress_magnitude(value, bits)

    def batch(self, atoms):
        """A predictable run of atomic work, paid for whole and in advance.

        ⚠ This is where persistence rides. The batch is the unit, and the
        atoms inside it cost far less than one each -- otherwise an honest
        twelve-megapixel photograph would not fit in a flat reserve.
        """
        self.batches += 1
        self.organism.stress(1)
        self.organism.stress(int(atoms) // _ATOM_DIVISOR)
        self.organism.stress(_sensitize(self.batches))

    # ── кортизол ──────────────────────────────────────────────────────────
    def charge(self, nbytes):
        amount = int(max(0, nbytes))
        # release_all owns only reservations accepted by the host.
        self.organism.charge(amount)
        self.held += amount

    def release(self, nbytes):
        amount = int(max(0, nbytes))
        if amount > self.held:
            amount = self.held
        self.held -= amount
        self.organism.release(amount)

    def release_all(self):
        """Give back everything this run is still holding."""
        if self.held:
            self.organism.release(self.held)
            self.held = 0


class _Held(object):
    """Charge before, release after -- on success and on the way out.

    ⚠ Net-zero is not a nicety: cortisol measures a peak, and a charge that is
    never released turns it into a second, monotonic serotonin.
    """

    __slots__ = ("fear", "nbytes")

    def __init__(self, fear, nbytes):
        self.fear = fear
        self.nbytes = int(max(0, nbytes))

    def __enter__(self):
        self.fear.charge(self.nbytes)
        return self

    def __exit__(self, exc_type, exc, tb):
        self.fear.release(self.nbytes)
        return False


# ═══════════════════════════════════════════════════════════════════════════
#  GF(256)
#
#  По ISO/IEC 18004:2015, 7.5.2: поле GF(2^8) по модулю
#  x^8 + x^4 + x^3 + x^2 + 1, примитивный элемент a = 2.
# ═══════════════════════════════════════════════════════════════════════════

_GF_MODULUS = 0x11D


def _gf_tables():
    """Antilog (doubled, so a sum of two logs needs no reduction) and log."""
    antilog = []
    value = 1
    for _ in range(255):
        antilog.append(value)
        value *= 2
        if value > 255:
            value ^= _GF_MODULUS
    log = [0] * 256
    for power, v in enumerate(antilog):
        log[v] = power
    return tuple(antilog + antilog), tuple(log)


_GF_EXP, _GF_LOG = _gf_tables()


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _gf_inv(a):
    if a == 0:
        raise CorrectionFailed("no inverse of zero in GF(256)")
    return _GF_EXP[255 - _GF_LOG[a]]


def _poly_eval(p, x):
    """Horner. Coefficients highest degree first."""
    y = 0
    for c in p:
        y = _gf_mul(y, x) ^ c
    return y


# ═══════════════════════════════════════════════════════════════════════════
#  РИД-СОЛОМОН: ДЕКОДИРОВАНИЕ
#
#  Синдромы -> локатор ошибок (Берлекэмп-Мэсси) -> корни локатора (перебор
#  Ченя) -> величины ошибок (Форни).
#
#  ⚠⚠ Корни порождающего многочлена QR начинаются с a^0 (ISO/IEC 18004:2015,
#  7.5.2), и это ловушка, которая молчит. Синдромы берутся в a^0, a^1, ... ,
#  а в формуле Форни дополнительное умножение на обратный локатор при таком
#  начале НЕ НУЖНО. Перепутаешь — декодер не упадёт, а станет уверенно выдавать
#  неверные данные. Проверяется векторами с известными ошибками (см. тесты).
# ═══════════════════════════════════════════════════════════════════════════

class CorrectionFailed(MicroqrdetectError):
    """The grid does not decode: too much damage, or not a QR grid at all."""


def _syndromes(data, count):
    """S_i = R(alpha^i) for i = 0..count-1. Generator base is zero."""
    return [_poly_eval(data, _GF_EXP[i]) for i in range(count)]


def _berlekamp_massey(syn):
    """The error locator sigma, lowest degree first.

    Berlekamp-Massey: every loop is bounded by the number of syndromes, so a
    hostile block cannot keep it spinning. The evaluator comes out of a plain
    multiplication afterwards.
    """
    sigma = [1]
    previous = [1]
    length = 0
    shift = 1
    last = 1
    for n, s_n in enumerate(syn):
        discrepancy = s_n
        for i in range(1, length + 1):
            if i < len(sigma):
                discrepancy ^= _gf_mul(sigma[i], syn[n - i])
        if discrepancy == 0:
            shift += 1
            continue
        factor = _gf_mul(discrepancy, _gf_inv(last))
        if len(sigma) < len(previous) + shift:
            sigma = sigma + [0] * (len(previous) + shift - len(sigma))
        if 2 * length <= n:
            keep = sigma[:]
            for i, c in enumerate(previous):
                sigma[i + shift] ^= _gf_mul(factor, c)
            length = n + 1 - length
            previous = keep
            last = discrepancy
            shift = 1
        else:
            for i, c in enumerate(previous):
                sigma[i + shift] ^= _gf_mul(factor, c)
            shift += 1
    while len(sigma) > 1 and sigma[-1] == 0:
        sigma.pop()
    return sigma


def _evaluator(syn, sigma, count):
    """omega = (S * sigma) mod x^count, lowest degree first."""
    omega = [0] * count
    for i, s in enumerate(syn):
        if not s:
            continue
        for j, c in enumerate(sigma):
            if c and i + j < count:
                omega[i + j] ^= _gf_mul(s, c)
    while len(omega) > 1 and omega[-1] == 0:
        omega.pop()
    return omega


def _eval_low(poly, x):
    """Evaluate a lowest-degree-first polynomial."""
    value = 0
    power = 1
    for c in poly:
        if c:
            value ^= _gf_mul(c, power)
        power = _gf_mul(power, x)
    return value


def _chien(sigma, length):
    """Chien search. Returns (positions in the block, error locators X)."""
    degree = len(sigma) - 1
    positions = []
    locators = []
    for j in range(255):
        inverse = _GF_EXP[(255 - j) % 255]
        if _eval_low(sigma, inverse) == 0:
            pos = length - 1 - j
            if 0 <= pos < length:
                positions.append(pos)
                locators.append(_GF_EXP[j])
    if len(positions) != degree:
        raise CorrectionFailed(
            "found %d error positions for a locator of degree %d"
            % (len(positions), degree))
    return positions, locators


def _forney(omega, locators):
    """Error magnitudes.

    ⚠ The generator roots start at a^0 for QR, so the extra multiply by the
    inverse locator that other starting powers need is SKIPPED. Getting this
    backwards produces confident wrong data, not an exception -- which is why
    the tests feed in errors of known position and value.

    The denominator is the product form, not the formal derivative: it is
    unambiguous about which base it belongs to.
    """
    magnitudes = []
    for i, x_i in enumerate(locators):
        inverse = _gf_inv(x_i)
        denominator = 1
        for j, x_j in enumerate(locators):
            if i == j:
                continue
            denominator = _gf_mul(denominator,
                                  _gf_mul(x_j, inverse) ^ 1)
        if denominator == 0:
            raise CorrectionFailed("zero denominator in the error evaluator")
        magnitudes.append(_gf_mul(_eval_low(omega, inverse),
                                  _gf_inv(denominator)))
    return magnitudes


def correct(block, ecc_count, fear=None):
    """Restore one Reed-Solomon block in place. Returns (data, errors_fixed).

    `block` is data codewords followed by `ecc_count` correction codewords.
    Raises ``CorrectionFailed`` when the block is beyond repair, ``ImageError``
    when the arguments cannot describe a Reed-Solomon block at all.
    """
    if fear is not None:
        fear.tick()
    if not isinstance(block, (bytes, bytearray, list, tuple)):
        raise ImageError("block must be a sequence of codewords")
    if isinstance(ecc_count, bool) or not isinstance(ecc_count, int):
        raise ImageError("ecc_count must be an integer")
    # Блок QR не длиннее 255 слов (это и есть длина кода над GF(256)), а слов
    # коррекции меньше, чем всего слов.
    if not 0 < len(block) <= 255 or not 0 < ecc_count < len(block):
        raise ImageError("block length and ecc_count do not describe a block")
    if fear is not None:
        fear.batch(len(block) * ecc_count)
    data = list(block)
    for value in data:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
            raise ImageError("codewords must be integers 0..255")
    syn = _syndromes(data, ecc_count)
    if not any(syn):
        return bytes(data), 0
    sigma = _berlekamp_massey(syn)
    omega = _evaluator(syn, sigma, ecc_count)
    positions, locators = _chien(sigma, len(data))
    magnitudes = _forney(omega, locators)
    for pos, mag in zip(positions, magnitudes):
        data[pos] ^= mag
    if any(_syndromes(data, ecc_count)):
        raise CorrectionFailed("the block still does not check out")
    return bytes(data), len(positions)


PIXEL_FORMATS = ("bgra8", "bgr8")


# ═══════════════════════════════════════════════════════════════════════════
#  ТАБЛИЦЫ QR
#
#  Числа — из ISO/IEC 18004:2015. Либа самодостаточна: с генератором у неё
#  общий стандарт, а не общий код.
# ═══════════════════════════════════════════════════════════════════════════

_ECC_ORDER = ("L", "M", "Q", "H")

# Индикатор уровня в слове формата: ISO/IEC 18004:2015, таблица 12. Порядок не
# по возрастанию стойкости — так в стандарте.
_ECC_FROM_FORMAT = MappingProxyType({1: "L", 0: "M", 3: "Q", 2: "H"})
_FORMAT_FROM_ECC = MappingProxyType({v: k for k, v in _ECC_FROM_FORMAT.items()})

# Структура коррекции: ISO/IEC 18004:2015, таблица 9. Для каждой версии и
# уровней L, M, Q, H — пара (кодовых слов коррекции в блоке, число блоков).
_EC_STRUCTURE = MappingProxyType({
     1: ((7, 1), (10, 1), (13, 1), (17, 1)),
     2: ((10, 1), (16, 1), (22, 1), (28, 1)),
     3: ((15, 1), (26, 1), (18, 2), (22, 2)),
     4: ((20, 1), (18, 2), (26, 2), (16, 4)),
     5: ((26, 1), (24, 2), (18, 4), (22, 4)),
     6: ((18, 2), (16, 4), (24, 4), (28, 4)),
     7: ((20, 2), (18, 4), (18, 6), (26, 5)),
     8: ((24, 2), (22, 4), (22, 6), (26, 6)),
     9: ((30, 2), (22, 5), (20, 8), (24, 8)),
    10: ((18, 4), (26, 5), (24, 8), (28, 8)),
    11: ((20, 4), (30, 5), (28, 8), (24, 11)),
    12: ((24, 4), (22, 8), (26, 10), (28, 11)),
    13: ((26, 4), (22, 9), (24, 12), (22, 16)),
    14: ((30, 4), (24, 9), (20, 16), (24, 16)),
    15: ((22, 6), (24, 10), (30, 12), (24, 18)),
    16: ((24, 6), (28, 10), (24, 17), (30, 16)),
    17: ((28, 6), (28, 11), (28, 16), (28, 19)),
    18: ((30, 6), (26, 13), (28, 18), (28, 21)),
    19: ((28, 7), (26, 14), (26, 21), (26, 25)),
    20: ((28, 8), (26, 16), (30, 20), (28, 25)),
    21: ((28, 8), (26, 17), (28, 23), (30, 25)),
    22: ((28, 9), (28, 17), (30, 23), (24, 34)),
    23: ((30, 9), (28, 18), (30, 25), (30, 30)),
    24: ((30, 10), (28, 20), (30, 27), (30, 32)),
    25: ((26, 12), (28, 21), (30, 29), (30, 35)),
    26: ((28, 12), (28, 23), (28, 34), (30, 37)),
    27: ((30, 12), (28, 25), (30, 34), (30, 40)),
    28: ((30, 13), (28, 26), (30, 35), (30, 42)),
    29: ((30, 14), (28, 28), (30, 38), (30, 45)),
    30: ((30, 15), (28, 29), (30, 40), (30, 48)),
    31: ((30, 16), (28, 31), (30, 43), (30, 51)),
    32: ((30, 17), (28, 33), (30, 45), (30, 54)),
    33: ((30, 18), (28, 35), (30, 48), (30, 57)),
    34: ((30, 19), (28, 37), (30, 51), (30, 60)),
    35: ((30, 19), (28, 38), (30, 53), (30, 63)),
    36: ((30, 20), (28, 40), (30, 56), (30, 66)),
    37: ((30, 21), (28, 43), (30, 59), (30, 70)),
    38: ((30, 22), (28, 45), (30, 62), (30, 74)),
    39: ((30, 24), (28, 47), (30, 65), (30, 77)),
    40: ((30, 25), (28, 49), (30, 68), (30, 81)),
})

# Центры выравнивающих узоров по строкам и столбцам: ISO/IEC 18004:2015,
# приложение E, таблица E.1. Узоры стоят во всех сочетаниях координат, кроме
# трёх, занятых искателями.
_ALIGNMENT_CENTRES = MappingProxyType({
     1: (),
     2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34),
     7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50),
    11: (6, 30, 54), 12: (6, 32, 58), 13: (6, 34, 62),
    14: (6, 26, 46, 66), 15: (6, 26, 48, 70), 16: (6, 26, 50, 74),
    17: (6, 30, 54, 78), 18: (6, 30, 56, 82), 19: (6, 30, 58, 86),
    20: (6, 34, 62, 90),
    21: (6, 28, 50, 72, 94), 22: (6, 26, 50, 74, 98), 23: (6, 30, 54, 78, 102),
    24: (6, 28, 54, 80, 106), 25: (6, 32, 58, 84, 110), 26: (6, 30, 58, 86, 114),
    27: (6, 34, 62, 90, 118),
    28: (6, 26, 50, 74, 98, 122), 29: (6, 30, 54, 78, 102, 126),
    30: (6, 26, 52, 78, 104, 130), 31: (6, 30, 56, 82, 108, 134),
    32: (6, 34, 60, 86, 112, 138), 33: (6, 30, 58, 86, 114, 142),
    34: (6, 34, 62, 90, 118, 146),
    35: (6, 30, 54, 78, 102, 126, 150), 36: (6, 24, 50, 76, 102, 128, 154),
    37: (6, 28, 54, 80, 106, 132, 158), 38: (6, 32, 58, 84, 110, 136, 162),
    39: (6, 26, 54, 82, 110, 138, 166), 40: (6, 30, 58, 86, 114, 142, 170),
})

# Набор алфавитно-цифрового режима: ISO/IEC 18004:2015, таблица 5.
_ALNUM_CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"

# Индикаторы режима: ISO/IEC 18004:2015, таблица 2.
_MODE_NUMERIC = 1
_MODE_ALNUM = 2
_MODE_BYTE = 4
_MODE_KANJI = 8
_MODE_ECI = 7
_MODE_TERMINATOR = 0

# Длина счётчика символов по группам версий 1-9, 10-26, 27-40: таблица 3.
_COUNT_BITS = MappingProxyType({
    _MODE_NUMERIC: (10, 12, 14),
    _MODE_ALNUM: (9, 11, 13),
    _MODE_BYTE: (8, 16, 16),
    _MODE_KANJI: (8, 10, 12),
})


def _check_version(version):
    # ⚠ Версия может прийти из публичного параметра целым произвольной
    # точности. Ниже идёт арифметика и индексация по ней; проверка — стена у
    # атомарной операции с порогом из самого формата, а не потолок размера.
    if not isinstance(version, int) or isinstance(version, bool):
        raise ImageError("the version must be an integer")
    if version < 1 or version > 40:
        raise ImageError("the version must be between 1 and 40")


def _count_bits(mode, version):
    _check_version(version)
    if version <= 9:
        group = 0
    elif version <= 26:
        group = 1
    else:
        group = 2
    return _COUNT_BITS[mode][group]


def _ec_structure(version, ecc):
    """(error-correction codewords per block, number of blocks)."""
    return _EC_STRUCTURE[version][_ECC_ORDER.index(ecc)]


def _data_modules(version):
    """Modules left for codewords once every function pattern is placed.

    Counted from the layout of the symbol (ISO/IEC 18004:2015, 6.3): three
    finders with their separators take 8x8 each; the timing lines run between
    the separators; each alignment pattern takes 5x5, except that those whose
    centre lies on row or column 6 share five modules with a timing line;
    format information takes 2x15 plus the dark module; version information,
    from version 7, takes 2x18.
    """
    _check_version(version)
    size = 4 * version + 17
    k = len(_ALIGNMENT_CENTRES[version])
    alignments = k * k - 3 if k else 0
    on_timing = 2 * (k - 2) if k > 2 else 0
    taken = 3 * 64 + 2 * (size - 16)
    taken += 25 * alignments - 5 * on_timing
    taken += 2 * 15 + 1
    if version >= 7:
        taken += 2 * 18
    return size * size - taken


def _total_codewords(version):
    return _data_modules(version) // 8


def _data_codewords(version, ecc):
    per_block, blocks = _ec_structure(version, ecc)
    return _total_codewords(version) - per_block * blocks


def _alignment_positions(version):
    _check_version(version)
    return _ALIGNMENT_CENTRES[version]


def _mask_hits(mask, i, j):
    """Mask condition for row i, column j: ISO/IEC 18004:2015, table 10."""
    if mask == 0:
        return (i + j) % 2 == 0
    if mask == 1:
        return i % 2 == 0
    if mask == 2:
        return j % 3 == 0
    if mask == 3:
        return (i + j) % 3 == 0
    if mask == 4:
        return (i // 2 + j // 3) % 2 == 0
    if mask == 5:
        return (i * j) % 2 + (i * j) % 3 == 0
    if mask == 6:
        return ((i * j) % 2 + (i * j) % 3) % 2 == 0
    return ((i * j) % 3 + (i + j) % 2) % 2 == 0


# ═══════════════════════════════════════════════════════════════════════════
#  ЧТЕНИЕ МАТРИЦЫ
#
#  Здесь картинка уже кончилась: на входе сетка булей, на выходе — данные.
#  Эта часть проверяется без единого пикселя, кольцом с генератором.
# ═══════════════════════════════════════════════════════════════════════════

def _bch_word(data, data_bits, generator):
    """data followed by its BCH remainder over GF(2), as one integer."""
    degree = generator.bit_length() - 1
    remainder = data << degree
    for shift in range(data_bits - 1, -1, -1):
        if (remainder >> (shift + degree)) & 1:
            remainder ^= generator << shift
    return (data << degree) | remainder


# Слово формата: BCH(15,5), G(x) = x^10+x^8+x^5+x^4+x^2+x+1, затем XOR с
# 101010000010010 — ISO/IEC 18004:2015, 7.9.1. Слово версии: BCH(18,6),
# G(x) = x^12+x^11+x^10+x^9+x^8+x^5+x^2+1 — 7.10. Все допустимые слова
# строятся здесь один раз, а читаются поиском ближайшего по Хэммингу: слова
# разнесены далеко, и перебор тридцати двух короче и надёжнее разбора BCH.
_FORMAT_GENERATOR = 0b10100110111
_FORMAT_XOR = 0b101010000010010
_VERSION_GENERATOR = 0b1111100100101

# Индекс в таблице = (биты уровня << 3) | маска.
_FORMAT_TABLE = tuple(_bch_word(index, 5, _FORMAT_GENERATOR) ^ _FORMAT_XOR
                      for index in range(32))
# Индекс в таблице = версия - 7.
_VERSION_TABLE = tuple(_bch_word(version, 6, _VERSION_GENERATOR)
                       for version in range(7, 41))


def _hamming(a, b):
    return bin(a ^ b).count("1")


def _format_cells(size):
    """The thirty format cells as (col, row, bit), both copies.

    ISO/IEC 18004:2015, 7.9.1, figure 25. Bit 0 is the least significant.
    The first copy wraps the top-left finder: down column 8 (skipping the
    timing row), then left along row 8 (skipping the timing column). The
    second copy is split: bits 0-7 along row 8 under the top-right finder,
    right to left; bits 8-14 down column 8 beside the bottom-left finder.
    """
    first = [(8, row) for row in (0, 1, 2, 3, 4, 5, 7, 8)]
    first += [(col, 8) for col in (7, 5, 4, 3, 2, 1, 0)]
    second = [(size - 1 - k, 8) for k in range(8)]
    second += [(8, size - 7 + k) for k in range(7)]
    cells = []
    for bit, (col, row) in enumerate(first):
        cells.append((col, row, bit))
    for bit, (col, row) in enumerate(second):
        cells.append((col, row, bit))
    return cells


def _version_cells(size):
    """The version cells as two lists of (col, row, bit): one per copy.

    ISO/IEC 18004:2015, 7.10, figure 27. A 6x3 block above the bottom-left
    finder and its transpose left of the top-right finder; bit 0 is the least
    significant and runs across the short side first.
    """
    lower_left = []
    upper_right = []
    for along in range(6):
        for across in range(3):
            bit = along * 3 + across
            lower_left.append((along, size - 11 + across, bit))
            upper_right.append((size - 11 + across, along, bit))
    return upper_right, lower_left


def _check_grid(modules):
    """A square list of rows whose side is a QR size. Refused otherwise."""
    if not isinstance(modules, (list, tuple)):
        raise ImageError("the module grid must be a list of rows")
    size = len(modules)
    if size < 21 or size > 177 or (size - 17) % 4:
        raise ImageError("the module grid must be 21..177 wide in steps of 4")
    for row in modules:
        if not isinstance(row, (list, tuple)) or len(row) != size:
            raise ImageError("the module grid must be square")
    return size


def read_format(modules, fear=None):
    """Error correction level and mask from the format information.

    Both copies are read and the closest valid string by Hamming distance
    wins. Returns (ecc, mask) or raises ``CorrectionFailed``.
    """
    if fear is not None:
        fear.tick()
        fear.batch(60)
    size = _check_grid(modules)
    first = 0
    second = 0
    cells = _format_cells(size)
    for index, (col, row, bit) in enumerate(cells):
        value = 1 if modules[row][col] else 0
        if index < 15:
            first |= value << bit
        else:
            second |= value << bit

    best = None
    best_distance = 99
    for index, valid in enumerate(_FORMAT_TABLE):
        for candidate in (first, second):
            distance = _hamming(candidate, valid)
            if distance < best_distance:
                best_distance = distance
                best = index
    if best is None or best_distance > 3:
        raise CorrectionFailed("the format information does not check out")
    return _ECC_FROM_FORMAT[best >> 3], best & 0x07


def read_version(modules, fear=None):
    """Version from the version information, for sizes that carry it."""
    if fear is not None:
        fear.tick()
        fear.batch(36)
    size = _check_grid(modules)
    version = (size - 17) // 4
    if version < 7:
        return version
    readings = []
    for copy in _version_cells(size):
        word = 0
        for col, row, bit in copy:
            word |= (1 if modules[row][col] else 0) << bit
        readings.append(word)
    best = None
    best_distance = 99
    for index, valid in enumerate(_VERSION_TABLE):
        for candidate in readings:
            distance = _hamming(candidate, valid)
            if distance < best_distance:
                best_distance = distance
                best = index + 7
    if best is not None and best_distance <= 3:
        return best
    # ⚠ Геометрия надёжнее битов: размер сетки уже известен точно.
    return version


def _function_map(size, version):
    """Which modules are function patterns and must not carry data.

    ISO/IEC 18004:2015, 6.3: finders with separators (8x8 at three corners),
    timing row and column 6, alignment patterns (5x5), format and version
    areas, and the dark module.
    """
    used = [[False] * size for _ in range(size)]

    def mark(top, left, height, width):
        for row in range(max(0, top), min(size, top + height)):
            for col in range(max(0, left), min(size, left + width)):
                used[row][col] = True

    mark(0, 0, 8, 8)
    mark(0, size - 8, 8, 8)
    mark(size - 8, 0, 8, 8)
    mark(6, 0, 1, size)
    mark(0, 6, size, 1)
    centres = _alignment_positions(version)
    last = len(centres) - 1
    for i, row in enumerate(centres):
        for j, col in enumerate(centres):
            if (i, j) in ((0, 0), (0, last), (last, 0)):
                continue
            mark(row - 2, col - 2, 5, 5)
    for col, row, _bit in _format_cells(size):
        used[row][col] = True
    used[size - 8][8] = True
    if version >= 7:
        for copy in _version_cells(size):
            for col, row, _bit in copy:
                used[row][col] = True
    return used


def read_codewords(modules, version, mask, fear=None):
    """Unmask and walk the placement order. Returns the raw codeword stream.

    Placement by ISO/IEC 18004:2015, 7.7.3: two-module-wide columns from the
    right edge, alternately upwards and downwards, right module before left;
    column 6 (the timing line) is skipped as a whole.

    ⚠ Takes the organism EXPLICITLY even though the pipeline above has already
    paid for this work: the function is public, walks the whole grid -- up to
    thirty thousand modules at version 40 -- and may be called directly.
    """
    if fear is not None:
        fear.tick()
    size = _check_grid(modules)
    _check_version(version)
    if size != 4 * version + 17:
        raise ImageError("the grid size does not match the version")
    if isinstance(mask, bool) or not isinstance(mask, int) or not 0 <= mask <= 7:
        raise ImageError("the mask must be 0..7")
    if fear is not None:
        fear.batch(size * size)
    used = _function_map(size, version)
    bits = []
    right = size - 1
    upward = True
    while right > 0:
        if right == 6:
            right = 5
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for col in (right, right - 1):
                if used[row][col]:
                    continue
                value = bool(modules[row][col])
                if _mask_hits(mask, row, col):
                    value = not value
                bits.append(1 if value else 0)
        upward = not upward
        right -= 2
    out = bytearray()
    for i in range(0, len(bits) // 8 * 8, 8):
        byte = 0
        for bit in bits[i:i + 8]:
            byte = (byte << 1) | bit
        out.append(byte)
    return bytes(out)


def deinterleave(stream, version, ecc, fear=None):
    """Undo the block interleaving. Returns a list of (data, ecc) per block."""
    if fear is not None:
        fear.tick()
        fear.batch(len(stream))
    _check_version(version)
    if ecc not in _ECC_ORDER:
        raise ImageError("the level must be one of L, M, Q, H")
    if not isinstance(stream, (bytes, bytearray)):
        raise ImageError("the codeword stream must be bytes")
    if len(stream) < _total_codewords(version):
        raise ImageError("the codeword stream is shorter than the version holds")
    ecc_len, blocks = _ec_structure(version, ecc)
    data_total = _data_codewords(version, ecc)
    short_len = data_total // blocks
    short_count = blocks - data_total % blocks

    lengths = [short_len + (0 if i < short_count else 1) for i in range(blocks)]
    data_parts = [bytearray() for _ in range(blocks)]
    index = 0
    for step in range(short_len + 1):
        for block in range(blocks):
            if step < lengths[block]:
                data_parts[block].append(stream[index])
                index += 1
    ecc_parts = [bytearray() for _ in range(blocks)]
    for step in range(ecc_len):
        for block in range(blocks):
            ecc_parts[block].append(stream[index])
            index += 1
    return [(bytes(data_parts[i]), bytes(ecc_parts[i])) for i in range(blocks)]


# ── разбор потока данных ───────────────────────────────────────────────────

class _BitReader(object):
    """Read the data stream bit by bit."""

    __slots__ = ("data", "pos")

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def left(self):
        """Bits not yet read.

        ⚠ Called `left`, not `remaining`. The word is innocent here -- it is
        about a bit stream, not a reserve -- but it sits three screens from the
        vegetative code, where `remaining` means something else entirely. Where
        two meanings share a word, the one that can be confused with accounting
        loses it.
        """
        return len(self.data) * 8 - self.pos

    def read(self, count):
        if count > self.left():
            raise CorrectionFailed("the data stream ended early")
        value = 0
        for _ in range(count):
            byte = self.data[self.pos >> 3]
            bit = (byte >> (7 - (self.pos & 7))) & 1
            value = (value << 1) | bit
            self.pos += 1
        return value


def parse_payload(data, version, fear=None):
    """Turn the corrected data codewords into text.

    Byte segments use UTF-8 with a Latin-1 fallback for display.
    """
    return _payload_parts(data, version, fear)[0]


def _payload_parts(data, version, fear):
    """Keep the original octets alongside display text, including mixed modes."""
    payload = bytearray()
    reader = _BitReader(data)
    pieces = []
    while reader.left() >= 4:
        mode = reader.read(4)
        if mode == _MODE_TERMINATOR:
            break
        if fear is not None:
            fear.tick()
        if mode == _MODE_ECI:
            # Назначение ECI (ISO/IEC 18004:2015, 7.4.2.2): один, два или три
            # байта по старшим битам первого. Пропускается, дальше — байты.
            first = reader.read(8)
            if first & 0xC0 == 0x80:
                reader.read(8)
            elif first & 0xE0 == 0xC0:
                reader.read(16)
            continue
        if mode not in _COUNT_BITS:
            raise CorrectionFailed("unknown segment mode %d" % mode)
        count = reader.read(_count_bits(mode, version))
        if fear is not None:
            fear.batch(count)
        if mode == _MODE_NUMERIC:
            piece = []
            while count >= 3:
                piece.append("%03d" % reader.read(10))
                count -= 3
            if count == 2:
                piece.append("%02d" % reader.read(7))
            elif count == 1:
                piece.append("%d" % reader.read(4))
            pieces.append("".join(piece))
            payload.extend(pieces[-1].encode("ascii"))
        elif mode == _MODE_ALNUM:
            piece = []
            while count >= 2:
                value = reader.read(11)
                piece.append(_ALNUM_CHARSET[value // 45])
                piece.append(_ALNUM_CHARSET[value % 45])
                count -= 2
            if count == 1:
                piece.append(_ALNUM_CHARSET[reader.read(6)])
            pieces.append("".join(piece))
            payload.extend(pieces[-1].encode("ascii"))
        elif mode == _MODE_BYTE:
            raw = bytes(reader.read(8) for _ in range(count))
            payload.extend(raw)
            try:
                pieces.append(raw.decode("utf-8"))
            except UnicodeDecodeError:
                pieces.append(raw.decode("latin-1"))
        else:
            raise CorrectionFailed("kanji segments are not read here")
    return "".join(pieces), bytes(payload)


class Found(object):
    """A code that was read. Truthy; a failure is falsy.

    ``corners`` and ``box`` say where the code is in the picture the caller
    passed, in its pixels. They are ``None`` when the code came from
    ``read_matrix``, where there is no picture.

    ``corners`` -- four (x, y) points, the outer corners of the symbol
    (quiet zone excluded) in the symbol's own order: top-left, top-right,
    bottom-right, bottom-left. On a rotated photograph "top-left" is the
    corner with the finder pattern that the other two meet at, wherever it
    lies in the frame. Points may fall outside the frame when the code is
    cut by its edge.

    ``box`` -- (left, top, width, height) in whole pixels: the smallest
    rectangle holding the four corners, clipped to the frame.
    """

    __slots__ = ("text", "data", "version", "ecc", "mask", "errors", "mirrored",
                 "corners", "box")

    def __init__(self, text, version, ecc, mask, errors=0, mirrored=False, data=None):
        self.text = text
        self.data = text.encode("utf-8") if data is None else data
        self.version = version
        self.ecc = ecc
        self.mask = mask
        self.errors = errors
        self.mirrored = mirrored
        self.corners = None
        self.box = None

    def __bool__(self):
        return True

    def __repr__(self):
        return ("Found(%r, version=%d, ecc=%r, mask=%d, errors=%d%s)"
                % (self.text, self.version, self.ecc, self.mask, self.errors,
                   ", mirrored" if self.mirrored else ""))


def read_matrix(modules, fear=None):
    """Read a grid of dark modules. No pixels involved.

    ⚠ On failure this tries the MIRRORED grid before giving up. A flipped code
    has valid geometry and reads as noise, and the retry costs a transpose.

    Returns a ``Found`` or ``None``; a grid that is not square or not a QR
    size raises ``ImageError``.
    """
    if fear is None:
        fear = _Fear(None)
    fear.at("read")
    size = _check_grid(modules)
    fear.batch(size * size)
    for mirrored in (False, True):
        grid = modules
        if mirrored:
            grid = [[modules[x][y] for x in range(len(modules))]
                    for y in range(len(modules))]
        try:
            return _read_once(grid, fear, mirrored)
        except CorrectionFailed:
            continue
    return None


def _read_once(modules, fear, mirrored):
    try:
        size = _check_grid(modules)
    except ImageError:
        raise CorrectionFailed("that is not a QR grid")
    fear.batch(size * size)
    version = read_version(modules, fear)
    if 4 * version + 17 != size:
        # Биты версии прочитались словом другой версии: сетка снята не того
        # размера, и читать её дальше бессмысленно.
        raise CorrectionFailed("the version information disagrees with the grid")
    ecc, mask = read_format(modules, fear)
    stream = read_codewords(modules, version, mask, fear)
    total = _total_codewords(version)
    if len(stream) < total:
        raise CorrectionFailed("the module grid is short")
    parts = deinterleave(stream[:total], version, ecc, fear)
    data = bytearray()
    fixed = 0
    for block_data, block_ecc in parts:
        restored, count = correct(block_data + block_ecc, len(block_ecc), fear)
        data.extend(restored[:len(block_data)])
        fixed += count
    text, payload = _payload_parts(bytes(data), version, fear)
    return Found(text, version, ecc, mask, fixed, mirrored, payload)


# ═══════════════════════════════════════════════════════════════════════════
#  ОБЪЕКТНАЯ МОДЕЛЬ: АРТЕФАКТЫ И СТУПЕНИ
#
#  ⚠ Не «фильтр картинка -> картинка». Такая модель ломается на первом же шаге
#  после бинаризации: поиск finder-паттернов принимает матрицу, а отдаёт СПИСОК
#  ТОЧЕК. Дальше идут геометрия, биты, кодовые слова, текст — и ни одно из них
#  не картинка.
#
#  Поэтому ступень преобразует АРТЕФАКТ в АРТЕФАКТ и объявляет, что принимает и
#  что отдаёт. Фильтр — частный случай, у которого вход и выход одного типа.
#
#  И сразу, чтобы снять вопрос: никаких частотных пространств здесь нет. Уход
#  от картинки — это переход к ГЕОМЕТРИИ (точки, преобразования), а затем к
#  АЛГЕБРЕ (биты, поле Галуа).
# ═══════════════════════════════════════════════════════════════════════════

class Artifact(object):
    """Base of everything that flows between stages. Immutable by contract."""

    __slots__ = ()


class Pixels(Artifact):
    """Raw bytes as the caller handed them over."""

    __slots__ = ("data", "width", "height", "fmt")

    def __init__(self, data, width, height, fmt):
        self.data = data
        self.width = width
        self.height = height
        self.fmt = fmt


class Gray(Artifact):
    """One luminance byte per point."""

    __slots__ = ("data", "width", "height", "scale")

    def __init__(self, data, width, height, scale=1):
        self.data = data
        self.width = width
        self.height = height
        # Во сколько раз эта плоскость мельче исходной картинки. Нужно, чтобы
        # найденные здесь точки вернуть в полное разрешение.
        self.scale = scale


class Mask(Artifact):
    """Dark/light decision per point, one byte each: 1 dark, 0 light."""

    __slots__ = ("data", "width", "height", "scale")

    def __init__(self, data, width, height, scale=1):
        self.data = data
        self.width = width
        self.height = height
        self.scale = scale


class Spot(object):
    """One candidate pattern: centre and the module size it implies."""

    __slots__ = ("x", "y", "module", "count")

    def __init__(self, x, y, module, count=1):
        self.x = x
        self.y = y
        self.module = module
        self.count = count

    def near(self, other):
        """Same spot seen again? Within one module in each axis."""
        limit = max(self.module, other.module)
        return (abs(self.x - other.x) <= limit
                and abs(self.y - other.y) <= limit
                and abs(self.module - other.module) <= max(1.0, limit / 2.0))

    def merge(self, other):
        total = self.count + other.count
        self.x = (self.x * self.count + other.x) / total
        self.y = (self.y * self.count + other.y) / total
        self.module = (self.module * self.count + other.module) / total
        self.count = total

    def __repr__(self):
        return "Spot(%.1f, %.1f, module=%.2f, seen=%d)" % (
            self.x, self.y, self.module, self.count)


class Features(Artifact):
    """Candidate finder patterns found on a mask."""

    __slots__ = ("spots", "scale")

    def __init__(self, spots, scale=1):
        self.spots = spots
        self.scale = scale


class Layout(Artifact):
    """Ordered corners, size of the grid, and the map into the picture."""

    __slots__ = ("top_left", "top_right", "bottom_left", "dimension",
                 "version", "module", "transform")

    def __init__(self, top_left, top_right, bottom_left, dimension, version,
                 module, transform):
        self.top_left = top_left
        self.top_right = top_right
        self.bottom_left = bottom_left
        self.dimension = dimension
        self.version = version
        self.module = module
        self.transform = transform


class Modules(Artifact):
    """The grid of dark modules. Here the picture ends."""

    __slots__ = ("grid",)

    def __init__(self, grid):
        self.grid = grid


class Stage(object):
    """One step of the pipeline. Declares what it takes and what it gives.

    ⚠ `accepts` and `produces` are declared, and the pipeline checks them WHEN
    IT IS BUILT, not when it runs. A mis-linked chain must show itself at
    construction, not halfway through somebody's photograph.
    """

    accepts = Artifact
    produces = Artifact
    name = "stage"

    def run(self, artifact, fear):
        raise NotImplementedError

    def __repr__(self):
        return "<%s %s -> %s>" % (self.name, self.accepts.__name__,
                                  self.produces.__name__)


class Filter(Stage):
    """A stage whose input and output are the same kind."""

    accepts = Gray
    produces = Gray


class PipelineError(MicroqrdetectError, ValueError):
    """The stages do not link up. Raised when the pipeline is built."""


class Pipeline(object):
    """A chain of stages, checked at construction."""

    __slots__ = ("stages",)

    def __init__(self, stages):
        if not stages:
            raise PipelineError("a pipeline needs at least one stage")
        for before, after in zip(stages, stages[1:]):
            if not issubclass(before.produces, after.accepts):
                raise PipelineError(
                    "%s gives %s but %s takes %s"
                    % (before.name, before.produces.__name__,
                       after.name, after.accepts.__name__))
        self.stages = tuple(stages)

    def run(self, artifact, fear):
        for stage in self.stages:
            fear.at(stage.name)
            artifact = stage.run(artifact, fear)
            if artifact is None:
                return None
        return artifact

    def __repr__(self):
        return " -> ".join(stage.name for stage in self.stages)


class Failure(object):
    """Nothing was read, and this says at which stage it stopped.

    ⚠ Falsy, so `if read(...)` works. Not an exception: a picture without a
    code is an ordinary outcome, not an accident.

    ⚠ The reason never names the machinery -- no hormone, no organism, no
    counter.
    """

    __slots__ = ("stage", "reason", "detail")

    def __init__(self, stage, reason, **detail):
        self.stage = stage
        self.reason = reason
        self.detail = detail

    def __bool__(self):
        return False

    def __repr__(self):
        extra = "".join(", %s=%r" % kv for kv in sorted(self.detail.items()))
        return "Failure(stage=%r, %s%s)" % (self.stage, self.reason, extra)


# ═══════════════════════════════════════════════════════════════════════════
#  ПРИЁМ ПИКСЕЛЕЙ И ЯРКОСТЬ
# ═══════════════════════════════════════════════════════════════════════════

_BYTES_PER_POINT = MappingProxyType({"bgra8": 4, "bgr8": 3})

# Свободная разрядность числового параметра до битового гейта. 16 бит = 65536,
# заведомо больше любой честной стороны картинки.
_PARAM_FREE_BITS = 16

# Экспонента на сторону картинки.
#
# Точки из жизни: типично 1000-2000 (1-3 Мпикс), тяжело-честно 3464 (двенадцать
# мегапикселей, телефон), точка — 11000 (сто двадцать мегапикселей).
#
# ⚠ Основание выведено, а не назначено: на точке экспонента обязана съесть
# запас целиком, то есть 2^(11000/D) ~ 2e8 -> D ~ 400. Проверка формы:
#
#     сторона  3464 (12 Мпикс)   ->  2^8.7  = 415          даром
#     сторона  5000 (25 Мпикс)   ->  2^12.5 = 5 800        незаметно
#     сторона  7000 (49 Мпикс)   ->  2^17.5 = 190 000      ощутимо
#     сторона 11000 (120 Мпикс)  ->  2^27.5 = 190 000 000  насмерть
#
# Делитель заметно больше (например, 1200) уводит точку смерти в бесконечность:
# она обязана лежать на порядке от честного максимума.
_SIDE_EXP_DIVISOR = 400.0

# Честная цена площади. Атом стоит ≪ 1 — иначе плоский запас не выдержит
# двенадцати миллионов касаний.
_AREA_DIVISOR = 4096


def _gate_side(fear, value, name):
    """Charge for, validate and return a dimension from the caller.

    ⚠ Cheap structural gates first: they are what MAKES the later exact
    arithmetic legal. A width of 10**100000 dies on the bit gate, never
    reaching the multiplication.
    """
    fear.tick()
    if isinstance(value, bool) or not isinstance(value, int):
        raise ImageError("%s must be an integer" % name)
    fear.magnitude(value, _PARAM_FREE_BITS)
    fear.stress(max(value.bit_length() - _PARAM_FREE_BITS, 0) ** 2)
    if value < 1:
        raise ImageError("%s must be at least 1" % name)
    fear.stress(_exp2_guarded(value, _SIDE_EXP_DIVISOR))
    return value


class Luminance(Stage):
    """Pixels -> Gray. Integer weights, no floating point per point."""

    accepts = Pixels
    produces = Gray
    name = "luminance"

    def run(self, pixels, fear):
        width, height = pixels.width, pixels.height
        step = _BYTES_PER_POINT[pixels.fmt]
        data = pixels.data
        # ⚠ Кортизол ДО выделения, не после. Плоскость яркости — байт на
        # точку, и это первый крупный буфер во всей работе.
        fear.charge(width * height)
        out = bytearray(width * height)
        row_bytes = width * step
        # ⚠ Батч — строка, не точка. Точек миллионы; экспонента упорства на
        # точку убила бы честную фотографию мгновенно.
        for y in range(height):
            fear.batch(width)
            base = y * row_bytes
            target = y * width
            for x in range(width):
                off = base + x * step
                out[target + x] = (data[off] * 29 + data[off + 1] * 150
                                   + data[off + 2] * 77) >> 8
        return Gray(out, width, height, 1)


class Downscale(Filter):
    """Halve the picture until it is small enough to hunt through.

    ⚠ Detection runs on a reduced copy and sampling comes from the full one.
    This is not an afterthought optimisation: in pure Python a full-resolution
    hunt costs seconds, and the module centres have to be read from the sharp
    original anyway.
    """

    name = "downscale"

    def __init__(self, target=640):
        self.target = target

    def run(self, gray, fear):
        width, height, scale = gray.width, gray.height, gray.scale
        data = gray.data
        while width > self.target * 2 and height > self.target * 2:
            new_w, new_h = width // 2, height // 2
            fear.batch(new_w * new_h)
            # Уменьшенная копия живёт до конца поиска, поэтому заряжается и
            # НЕ отпускается здесь: её отпустит вызывающий процесс.
            fear.charge(new_w * new_h)
            out = bytearray(new_w * new_h)
            for y in range(new_h):
                src0 = (y * 2) * width
                src1 = src0 + width
                dst = y * new_w
                for x in range(new_w):
                    sx = x * 2
                    out[dst + x] = (data[src0 + sx] + data[src0 + sx + 1]
                                    + data[src1 + sx] + data[src1 + sx + 1]) >> 2
            data, width, height = out, new_w, new_h
            scale *= 2
        return Gray(data, width, height, scale)


# ═══════════════════════════════════════════════════════════════════════════
#  БИНАРИЗАЦИЯ
#
#  ⚠ Здесь выигрывается или проигрывается неравномерное освещение. Глобальный
#  порог на фотографии с тенью разваливается сразу: гистограмма перестаёт быть
#  двугорбой, и половина кода уходит целиком в чёрное или целиком в белое.
# ═══════════════════════════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════════════════════
#  ЛОКАЛЬНЫЙ ПОРОГ ПО ИНТЕГРАЛЬНЫМ СУММАМ
#
#  Задача: на фотографии освещение неравномерно, и один порог на всю картинку
#  теряет тёмную или светлую половину — замерено, глобальный порог под тенью
#  вчетверо даёт 0.75 совпадения с истиной против 1.00 у локального.
#
#  Значит порог обязан считаться в окрестности каждой точки. Прямой способ
#  стоил бы окно на точку, то есть в сотни раз дороже; интегральные суммы
#  сводят его к четырём обращениям.
#
#  ⚠ Три бинаризатора отличаются НЕ качеством, а слепыми зонами, и это
#  измерено: поодиночке каждый берёт меньше снимков, чем любые два вместе.
#  Поэтому они не соперничают, а идут лестницей попыток.
# ═══════════════════════════════════════════════════════════════════════════

def _integral(gray, fear, with_squares=False):
    """Summed-area tables: sums, and optionally sums of squares."""
    width, height, data = gray.width, gray.height, gray.data
    span = width + 1
    cells = span * (height + 1)
    sums = [0] * cells
    squares = [0] * cells if with_squares else None
    for y in range(height):
        fear.batch(width)
        row_sum = 0
        row_square = 0
        base = y * width
        above = y * span
        below = above + span
        for x in range(width):
            value = data[base + x]
            row_sum += value
            sums[below + x + 1] = sums[above + x + 1] + row_sum
            if with_squares:
                row_square += value * value
                squares[below + x + 1] = squares[above + x + 1] + row_square
    return sums, squares, span


def _window(table, span, left, top, right, bottom):
    """Sum over an inclusive rectangle, four lookups."""
    top_row = top * span
    bottom_row = (bottom + 1) * span
    return (table[bottom_row + right + 1] - table[bottom_row + left]
            - table[top_row + right + 1] + table[top_row + left])


class LocalMean(Stage):
    """Gray -> Mask. A point is dark when it is darker than its surroundings.

    ⚠ The offset ``_LOCAL_BIAS`` is essential: without it a flat field -- the
    quiet zone, the white of the paper -- breaks into noise, because half of
    its points are darker than their own mean by chance. The offset says
    "darker than the surroundings BY A NOTICEABLE AMOUNT", and a flat field
    stays flat.

    Its blind spot: a module darker than its surroundings by less than the
    offset, i.e. a small code on a busy background. In exchange it handles
    glare, where the spread is large and Sauvola pulls the threshold down.
    """

    accepts = Gray
    produces = Mask
    name = "local mean"

    def __init__(self, radius=12, bias=8):
        self.radius = radius
        self.bias = bias

    def run(self, gray, fear):
        width, height, data = gray.width, gray.height, gray.data
        if width < 3 or height < 3:
            return _threshold_whole(gray, fear)
        cells = (width + 1) * (height + 1)
        fear.charge(cells * 8)
        sums, _squares, span = _integral(gray, fear)
        radius = self.radius
        bias = self.bias
        fear.charge(width * height)
        out = bytearray(width * height)
        for y in range(height):
            fear.batch(width)
            top = y - radius
            bottom = y + radius
            if top < 0:
                top = 0
            if bottom >= height:
                bottom = height - 1
            base = y * width
            for x in range(width):
                left = x - radius
                right = x + radius
                if left < 0:
                    left = 0
                if right >= width:
                    right = width - 1
                count = (bottom - top + 1) * (right - left + 1)
                total = _window(sums, span, left, top, right, bottom)
                if data[base + x] * count <= total - bias * count:
                    out[base + x] = 1
        fear.release(cells * 8)
        return Mask(out, width, height, gray.scale)


# Sauvola: k = 0.2, R = 128 — числа из работы Sauvola и Pietikainen (2000).
_SAUVOLA_K = 0.2
_SAUVOLA_R = 128.0
_SAUVOLA_WINDOW = 15


class Sauvola(Stage):
    """Gray -> Mask. Threshold from the local mean AND the local spread.

    ⚠ The threshold depends on the SPREAD as well as on the window mean:
    ``T = m * (1 + k * (s/R - 1))`` (Sauvola and Pietikainen, 2000). Where
    contrast is high the threshold approaches the mean; where there is almost
    none it drops and does not turn a flat background into noise.

    ⚠ Mean and spread come from SUMMED-AREA TABLES: sums and sums of squares
    in one pass, then any window in four lookups. Without them a local
    threshold would cost a window per point.
    """

    accepts = Gray
    produces = Mask
    name = "sauvola"

    def run(self, gray, fear):
        width, height, data = gray.width, gray.height, gray.data
        if width < _SAUVOLA_WINDOW * 2 or height < _SAUVOLA_WINDOW * 2:
            return _threshold_whole(gray, fear)
        span = width + 1
        # ⚠ Кортизол до выделения: две таблицы целых по (ш+1)x(в+1) — самый
        # крупный буфер во всей либе, восемь байт на элемент против одного у
        # плоскости яркости.
        cells = span * (height + 1)
        fear.charge(cells * 16)
        sums = [0] * cells
        squares = [0] * cells
        for y in range(height):
            fear.batch(width)
            row_sum = 0
            row_square = 0
            base = y * width
            above = y * span
            below = above + span
            for x in range(width):
                value = data[base + x]
                row_sum += value
                row_square += value * value
                sums[below + x + 1] = sums[above + x + 1] + row_sum
                squares[below + x + 1] = squares[above + x + 1] + row_square

        radius = _SAUVOLA_WINDOW // 2
        out = bytearray(width * height)
        fear.charge(width * height)
        for y in range(height):
            fear.batch(width)
            top = max(0, y - radius)
            bottom = min(height - 1, y + radius)
            base = y * width
            top_row = top * span
            bottom_row = (bottom + 1) * span
            for x in range(width):
                left = max(0, x - radius)
                right = min(width - 1, x + radius)
                count = (bottom - top + 1) * (right - left + 1)
                total = (sums[bottom_row + right + 1] - sums[bottom_row + left]
                         - sums[top_row + right + 1] + sums[top_row + left])
                total_square = (squares[bottom_row + right + 1]
                                - squares[bottom_row + left]
                                - squares[top_row + right + 1]
                                + squares[top_row + left])
                mean = total / count
                variance = total_square / count - mean * mean
                spread = variance ** 0.5 if variance > 0 else 0.0
                threshold = mean * (1.0 + _SAUVOLA_K * (spread / _SAUVOLA_R - 1.0))
                out[base + x] = 1 if data[base + x] <= threshold else 0
        fear.release(cells * 16)
        return Mask(out, width, height, gray.scale)


def _otsu(values):
    """Threshold that best splits a set of levels into two groups.

    Maximises the spread BETWEEN the two groups: for every cut, the two group
    weights times the squared gap between their means. One pass over a
    histogram, no iteration.
    """
    histogram = [0] * 256
    for value in values:
        histogram[value] += 1
    total = len(values)
    weighted = sum(level * histogram[level] for level in range(256))
    best = 128
    best_spread = -1.0
    weight_low = 0
    sum_low = 0
    for level in range(256):
        weight_low += histogram[level]
        if weight_low == 0:
            continue
        weight_high = total - weight_low
        if weight_high == 0:
            break
        sum_low += level * histogram[level]
        mean_low = sum_low / weight_low
        mean_high = (weighted - sum_low) / weight_high
        spread = weight_low * weight_high * (mean_low - mean_high) ** 2
        if spread > best_spread:
            best_spread = spread
            best = level
    return best


def _threshold_whole(gray, fear):
    """Otsu for pictures too small for blocks. A fallback, not the main road."""
    data = gray.data
    fear.batch(len(data))
    histogram = [0] * 256
    for value in data:
        histogram[value] += 1
    total = len(data)
    sum_all = sum(i * histogram[i] for i in range(256))
    best = 128
    best_variance = -1.0
    weight_low = 0
    sum_low = 0
    for level in range(256):
        weight_low += histogram[level]
        if weight_low == 0:
            continue
        weight_high = total - weight_low
        if weight_high == 0:
            break
        sum_low += level * histogram[level]
        mean_low = sum_low / weight_low
        mean_high = (sum_all - sum_low) / weight_high
        variance = weight_low * weight_high * (mean_low - mean_high) ** 2
        if variance > best_variance:
            best_variance = variance
            best = level
    out = bytearray(1 if value <= best else 0 for value in data)
    return Mask(out, gray.width, gray.height, gray.scale)


class QuietZone(Filter):
    """Add a light border so a code running to the edge still has one.

    ⚠ The 1:1:3:1:1 test needs the outer dark ring to END. When the frame
    cuts it, the run comes out short and a real finder is rejected. A painted
    light border restores what is physically on the paper but outside the
    frame: the quiet zone.

    The bordered copy takes memory, and that is charged as cortisol.
    """

    name = "quiet zone"

    def __init__(self, margin=6):
        self.margin = margin

    def run(self, gray, fear):
        margin = self.margin
        width = gray.width + 2 * margin
        height = gray.height + 2 * margin
        fear.charge(width * height)
        out = bytearray(b"\xff" * (width * height))
        source = gray.data
        for y in range(gray.height):
            fear.batch(gray.width)
            start = (y + margin) * width + margin
            out[start:start + gray.width] = source[y * gray.width:
                                                   (y + 1) * gray.width]
        return Gray(out, width, height, gray.scale)


# ═══════════════════════════════════════════════════════════════════════════
#  ПОИСК ИСКАТЕЛЕЙ
#
#  По описанию эталонного алгоритма ISO/IEC 18004:2015 (приложение,
#  «эталонный алгоритм декодирования»): строки картинки пересекают искатель
#  по узору тёмный-светлый-тёмный-светлый-тёмный 1:1:3:1:1. Попадания на
#  соседних строках, чьи центральные отрезки накладываются, — это один и тот
#  же искатель; его центр — середина центрального квадрата, найденная по
#  строкам и подтверждённая по столбцу.
#
#  Узор 1:1:3:1:1 по одной строке встречается и в тексте, и в решётках, и в
#  клетчатой ткани. Поэтому одиночное попадание кандидатом не считается:
#  нужен столбец через найденный центр с тем же узором и кольца на диагоналях.
# ═══════════════════════════════════════════════════════════════════════════

# Допуск на ширину элемента узора, в модулях.
#
# ⚠ Подобран по настоящим фотографиям, а не из соображений: живая оптика
# размывает края, и узкий допуск отвергает честные узоры, которые синтетика
# пропускает без потерь.
_RUN_SLACK = 0.67
_CORE_SLACK = 2.0

# Кандидат засчитывается с двух строк-попаданий.
_QUORUM = 2

# ⚠ Число кандидатов — вход от врага. Перебор троек растёт КУБОМ: шестьдесят
# кандидатов дают тридцать пять тысяч троек, шестьсот уже тридцать пять
# миллионов. Сверх свободного числа кандидаты пугают кубически.
_CANDIDATES_FREE = 60

# Доля лучей из центра, на которых узор колец обязан сойтись. Половина, а не
# больше: у искателей со скруглёнными углами внешнее кольцо срезано на
# диагоналях, и там лучи честно не сходятся.
_RING_AGREEMENT = 0.5


def _pattern_unit(lengths):
    """Module width implied by five runs if they read as 1:1:3:1:1, else None."""
    total = sum(lengths)
    if total < 7:
        return None
    unit = total / 7.0
    for got, want in zip(lengths, (1, 1, 3, 1, 1)):
        slack = _CORE_SLACK if want == 3 else _RUN_SLACK
        if abs(got - want * unit) > slack * unit:
            return None
    return unit


def _row_runs(data, start, count, stride):
    """Runs along a line of the mask: list of (dark, first, length)."""
    runs = []
    first = 0
    value = data[start]
    for k in range(1, count):
        v = data[start + k * stride]
        if v != value:
            runs.append((value, first, k - first))
            first = k
            value = v
    runs.append((value, first, count - first))
    return runs


def _core_through(mask, x, y, vertical):
    """The 1:1:3:1:1 pattern along a row or column through (x, y).

    Returns (centre, unit) in edge coordinates along that line, where the dark
    run under (x, y) is the middle element, or None.
    """
    width, height, data = mask.width, mask.height, mask.data
    if vertical:
        if not (0 <= x < width):
            return None
        runs = _row_runs(data, x, height, width)
        at = y
    else:
        if not (0 <= y < height):
            return None
        runs = _row_runs(data, y * width, width, 1)
        at = x
    for index, (dark, first, length) in enumerate(runs):
        if first <= at < first + length:
            break
    else:
        return None
    if not dark or index < 2 or index + 2 >= len(runs):
        return None
    lengths = [runs[index + k][2] for k in range(-2, 3)]
    if not runs[index - 2][0] or not runs[index + 2][0]:
        return None
    unit = _pattern_unit(lengths)
    if unit is None:
        return None
    first, length = runs[index][1], runs[index][2]
    return first + length / 2.0, unit


def _rings_agree(mask, cx, cy, unit):
    """Do the rays out of (cx, cy) cross core, light ring and dark ring?

    From the centre of a finder every ray changes colour three times: leaving
    the 3x3 core, leaving the light ring, leaving the dark ring. Along a ray at
    angle phi to the nearest side of the square those three distances are
    1.5, 2.5 and 3.5 modules divided by cos(phi) -- so their RATIOS do not
    depend on the angle at all. Eight rays are walked; a finder at any
    rotation answers 1.5 : 2.5 : 3.5 on most of them (all but the diagonals
    when its corners are rounded); text and lattices rarely do.
    """
    width, height, data = mask.width, mask.height, mask.data
    reach = 3.5 * unit * 1.5 + 2.0
    good = 0
    for k in range(8):
        dx = _COS_EIGHT[k]
        dy = _SIN_EIGHT[k]
        crossings = []
        previous = 1
        t = 0.0
        while t <= reach and len(crossings) < 3:
            px = int(cx + dx * t)
            py = int(cy + dy * t)
            if not (0 <= px < width and 0 <= py < height):
                value = 0
            else:
                value = 1 if data[py * width + px] else 0
            if value != previous:
                crossings.append(t)
                previous = value
            t += 0.5
        if len(crossings) < 3 or crossings[0] <= 0:
            continue
        first = crossings[0]
        if (abs(crossings[1] / first - 2.5 / 1.5) < 0.6
                and abs(crossings[2] / first - 3.5 / 1.5) < 0.8):
            good += 1
    return good >= _RING_AGREEMENT * 8


_COS_EIGHT = (1.0, 0.7071067811865476, 0.0, -0.7071067811865476,
              -1.0, -0.7071067811865476, 0.0, 0.7071067811865476)
_SIN_EIGHT = (0.0, 0.7071067811865476, 1.0, 0.7071067811865476,
              0.0, -0.7071067811865476, -1.0, -0.7071067811865476)


class _Cluster(object):
    """Row hits that belong to one finder."""

    __slots__ = ("rows", "middles", "units", "last_row")

    def __init__(self, row, middle, unit):
        self.rows = [row]
        self.middles = [middle]
        self.units = [unit]
        self.last_row = row

    def middle(self):
        return sum(self.middles) / len(self.middles)

    def unit(self):
        return sum(self.units) / len(self.units)

    def takes(self, row, middle, unit, gap):
        u = self.unit()
        return (row - self.last_row <= gap
                and abs(middle - self.middle()) <= 1.5 * max(u, unit)
                and max(u, unit) <= 1.5 * min(u, unit))

    def add(self, row, middle, unit):
        self.rows.append(row)
        self.middles.append(middle)
        self.units.append(unit)
        self.last_row = row


class FinderSearch(Stage):
    """Mask -> Features. Row hits grouped into finders, then confirmed."""

    accepts = Mask
    produces = Features
    name = "finder"

    def __init__(self, skip=3):
        self.skip = skip

    def run(self, mask, fear):
        width, height, data = mask.width, mask.height, mask.data
        open_clusters = []
        closed = []
        for y in range(0, height, self.skip):
            fear.batch(width)
            runs = _row_runs(data, y * width, width, 1)
            for i in range(len(runs) - 4):
                if not runs[i][0]:
                    continue
                unit = _pattern_unit([runs[i + k][2] for k in range(5)])
                if unit is None:
                    continue
                core_first, core_length = runs[i + 2][1], runs[i + 2][2]
                middle = core_first + core_length / 2.0
                gap = self.skip * 2 + int(unit)
                for cluster in open_clusters:
                    if cluster.takes(y, middle, unit, gap):
                        cluster.add(y, middle, unit)
                        break
                else:
                    open_clusters.append(_Cluster(y, middle, unit))
            # Скопления, которые давно не пополнялись, закрываются: их строки
            # прошли, и сравнивать с ними новые попадания незачем.
            still = []
            for cluster in open_clusters:
                if y - cluster.last_row > self.skip * 2 + 3 * cluster.unit():
                    closed.append(cluster)
                else:
                    still.append(cluster)
            open_clusters = still
        closed.extend(open_clusters)

        # Подтверждение стоит проход по строке и столбцу на скопление.
        fear.batch(len(closed) * (width + height))
        spots = []
        for cluster in closed:
            spot = self._confirm(mask, cluster)
            if spot is not None:
                spots.append(spot)
        confirmed = [s for s in spots if s.count >= _QUORUM]
        chosen = confirmed or spots

        # ⚠ Цена кандидатов: зубы ДО перебора троек, а не по ходу.
        count = len(chosen)
        fear.tick()
        fear.stress(count // 8 + 1)
        fear.stress(max(count - _CANDIDATES_FREE, 0) ** 3)
        return Features(chosen, mask.scale)

    @staticmethod
    def _confirm(mask, cluster):
        """Column through the hits, then the row again, then the rings."""
        x = int(cluster.middle())
        y = int((cluster.rows[0] + cluster.rows[-1] + 1) / 2.0)
        column = _core_through(mask, x, y, vertical=True)
        if column is None:
            return None
        cy, unit_y = column
        row = _core_through(mask, x, int(cy), vertical=False)
        if row is None:
            return None
        cx, unit_x = row
        if max(unit_x, unit_y) > 1.6 * min(unit_x, unit_y):
            return None
        unit = (unit_x + unit_y) / 2.0
        if not _rings_agree(mask, cx, cy, unit):
            return None
        return Spot(cx, cy, unit, len(cluster.rows))


# ═══════════════════════════════════════════════════════════════════════════
#  ГЕОМЕТРИЯ
# ═══════════════════════════════════════════════════════════════════════════

def _distance(a, b):
    dx = a.x - b.x
    dy = a.y - b.y
    return (dx * dx + dy * dy) ** 0.5


def _corner_cosine(corner, one, two):
    """|cos| of the angle at `corner` between the directions to the others."""
    ax, ay = one.x - corner.x, one.y - corner.y
    bx, by = two.x - corner.x, two.y - corner.y
    la = (ax * ax + ay * ay) ** 0.5
    lb = (bx * bx + by * by) ** 0.5
    if la == 0 or lb == 0:
        return 1.0
    return abs(ax * bx + ay * by) / (la * lb)


def order_corners(spots, fear=None):
    """Which spot is top-left, and which way round are the other two?

    ⚠ Rotation needs no separate step. The top-left finder is the one where
    the other two meet at a right angle, and which of them is top-right comes
    from the turning direction: going from the top-right towards the
    bottom-left around the top-left is clockwise in picture coordinates (y
    grows downwards). Both are properties of the shape, not of its angle.
    """
    if fear is not None:
        fear.tick()
    a, b, c = spots
    choices = ((a, b, c), (b, a, c), (c, a, b))
    corner, first, second = min(
        choices, key=lambda t: _corner_cosine(t[0], t[1], t[2]))
    turn = ((first.x - corner.x) * (second.y - corner.y)
            - (first.y - corner.y) * (second.x - corner.x))
    if turn < 0:
        first, second = second, first
    return corner, first, second


def _axis_module(mask, start, toward):
    """Module width along the code's own axis, from one finder centre.

    ⚠ Measured ALONG THE AXIS between two finder centres, not along a row of
    the picture: a horizontal cut through a rotated finder is longer than the
    pattern by 1/cos(angle), fifteen percent at thirty degrees.

    From the centre outwards a finder changes colour three times: at 1.5
    modules (core to light ring), 2.5 (to the dark ring) and 3.5 (to the
    quiet side). The three crossing distances are fitted by least squares to
    a single module width. Returns None when the three are not all seen.
    """
    dx = toward.x - start.x
    dy = toward.y - start.y
    length = (dx * dx + dy * dy) ** 0.5
    if length == 0:
        return None
    ux, uy = dx / length, dy / length
    step = 0.25
    reach = min(length / 2.0, 5.0 * max(start.module, 1.0))
    width, data = mask.width, mask.data
    crossings = []
    previous = None
    t = 0.0
    while t <= reach and len(crossings) < 3:
        px = int(start.x + ux * t)
        py = int(start.y + uy * t)
        if not (0 <= px < width and 0 <= py < mask.height):
            break
        value = 1 if data[py * width + px] else 0
        if previous is not None and value != previous:
            crossings.append(t - step / 2.0)
        previous = value
        t += step
    if len(crossings) < 3 or previous is None:
        return None
    expected = (1.5, 2.5, 3.5)
    module = (sum(c * e for c, e in zip(crossings, expected))
              / sum(e * e for e in expected))
    # Самопроверка: каждая точка смены обязана лечь у своего ожидания.
    for c, e in zip(crossings, expected):
        if abs(c - e * module) > 0.6 * module:
            return None
    return module


def _module_between(mask, one, two):
    """Module width along the axis joining two finders, both ends averaged."""
    found = [m for m in (_axis_module(mask, one, two), _axis_module(mask, two, one))
             if m is not None and m >= 1.0]
    if not found:
        return None
    return sum(found) / len(found)


class Transform(object):
    """Perspective map from grid coordinates into the picture.

    ⚠ One formulation for every case: the map is SOLVED from point
    correspondences. Four points are the special case with an exact solution;
    six, twenty or a hundred anchors are the same code with an overdetermined
    system and least squares.
    """

    __slots__ = ("a",)

    def __init__(self, values):
        self.a = tuple(values)

    @staticmethod
    def from_pairs(pairs):
        """Build from grid->pixel correspondences. Four or more."""
        return _solve_homography(pairs)

    @staticmethod
    def quad_to_quad(src, dst):
        """Four points to four points. A special case of `from_pairs`."""
        pairs = [((src[i], src[i + 1]), (dst[i], dst[i + 1]))
                 for i in range(0, 8, 2)]
        built = _solve_homography(pairs)
        if built is None:
            raise CorrectionFailed("the four corners are degenerate")
        return built

    @staticmethod
    def affine(corner, right, bottom, dimension):
        """The affine map that puts the three finder centres where they are.

        Finder centres sit at module (3.5, 3.5), (dimension-3.5, 3.5) and
        (3.5, dimension-3.5). Exact for a code seen straight on; a first guess
        under perspective, good enough to say where to look next.
        """
        span = float(dimension - 7)
        ax = (right.x - corner.x) / span
        ay = (right.y - corner.y) / span
        bx = (bottom.x - corner.x) / span
        by = (bottom.y - corner.y) / span
        return Transform((ax, bx, corner.x - 3.5 * (ax + bx),
                          ay, by, corner.y - 3.5 * (ay + by),
                          0.0, 0.0, 1.0))

    def apply(self, x, y):
        a = self.a
        denominator = a[6] * x + a[7] * y + a[8]
        if denominator == 0.0:
            raise CorrectionFailed("the transform folded onto itself")
        return ((a[0] * x + a[1] * y + a[2]) / denominator,
                (a[3] * x + a[4] * y + a[5]) / denominator)


# ── выравнивающий узор: сличение с шаблоном 5x5 ───────────────────────────
#
# ⚠ Ищется не серия 1:1:1 по строке картинки, а ВЕСЬ узор 5x5 в пространстве
# модулей: тёмная рамка, светлое кольцо, тёмный центр. Одиночный тёмный модуль
# данных между двумя светлыми выглядит по строке точно как центр узора, и
# таких троек в зоне данных десятки; целый узор 5x5 случайно складывается
# редко. Сличение идёт по осям самого кода, поэтому поворот и наклон ему не
# мешают.

# Доля совпавших модулей шаблона, ниже которой находка отвергается.
_ALIGNMENT_AGREEMENT = 0.88


def _alignment_score(mask, cx, cy, ex, ey):
    """Share of the 25 template modules that match, centred at (cx, cy)."""
    width, height, data = mask.width, mask.height, mask.data
    good = 0
    for a in range(-2, 3):
        for b in range(-2, 3):
            px = int(cx + a * ex[0] + b * ey[0])
            py = int(cy + a * ex[1] + b * ey[1])
            want = max(abs(a), abs(b)) != 1
            if 0 <= px < width and 0 <= py < height:
                if bool(data[py * width + px]) == want:
                    good += 1
    return good / 25.0


def _core_extent(mask, cx, cy, axis, module):
    """Middle of the dark centre module along a unit `axis`, as a pixel offset.

    The dark centre is one module wide inside a light ring, so the search goes
    no further than one module either way.
    """
    width, height, data = mask.width, mask.height, mask.data

    def dark(t):
        px = int(cx + axis[0] * t)
        py = int(cy + axis[1] * t)
        return 0 <= px < width and 0 <= py < height and data[py * width + px]

    if not dark(0.0):
        return 0.0
    step = 0.25
    low = 0.0
    while low > -module and dark(low - step):
        low -= step
    high = 0.0
    while high < module and dark(high + step):
        high += step
    return (low + high) / 2.0


def _locate_alignment(mask, transform, u, v, reach, fear):
    """Find the alignment pattern whose centre should be at module (u, v).

    `reach` is the search radius in modules. Returns a Spot or None.
    """
    try:
        cx, cy = transform.apply(u, v)
        rx, ry = transform.apply(u + 1.0, v)
        dx, dy = transform.apply(u, v + 1.0)
    except CorrectionFailed:
        return None
    ex = (rx - cx, ry - cy)
    ey = (dx - cx, dy - cy)
    module = ((ex[0] ** 2 + ex[1] ** 2) ** 0.5 + (ey[0] ** 2 + ey[1] ** 2) ** 0.5) / 2.0
    if module < 1.0:
        return None
    # Грубо — шагом в полмодуля по квадрату радиусом `reach`, затем точно —
    # шагом в десятую вокруг лучшего.
    best = None
    best_score = 0.0
    steps = int(reach * 2)
    fear.batch((2 * steps + 1) ** 2 * 25)
    for i in range(-steps, steps + 1):
        for j in range(-steps, steps + 1):
            px = cx + (i * ex[0] + j * ey[0]) / 2.0
            py = cy + (i * ex[1] + j * ey[1]) / 2.0
            score = _alignment_score(mask, px, py, ex, ey)
            if score > best_score:
                best_score = score
                best = (px, py)
    if best is None or best_score < _ALIGNMENT_AGREEMENT:
        return None
    # ⚠ Оценка ступенчатая: при сдвиге в пределах доли модуля она не
    # меняется, и лучших точек целое плато. Берётся его СЕРЕДИНА, а не первая
    # попавшаяся: первая сидит на краю плато и смещает узор на полмодуля.
    fear.batch(11 * 11 * 25)
    centre = best
    plateau = []
    for i in range(-5, 6):
        for j in range(-5, 6):
            px = centre[0] + (i * ex[0] + j * ey[0]) / 10.0
            py = centre[1] + (i * ex[1] + j * ey[1]) / 10.0
            score = _alignment_score(mask, px, py, ex, ey)
            if score > best_score:
                best_score = score
                plateau = [(px, py)]
            elif score == best_score:
                plateau.append((px, py))
    if plateau:
        best = (sum(p[0] for p in plateau) / len(plateau),
                sum(p[1] for p in plateau) / len(plateau))
    # Уточнение до долей пикселя: середина тёмного центра вдоль обеих осей.
    lx = (ex[0] / module, ex[1] / module)
    ly = (ey[0] / module, ey[1] / module)
    sx = _core_extent(mask, best[0], best[1], lx, module)
    sy = _core_extent(mask, best[0], best[1], ly, module)
    x = best[0] + lx[0] * sx + ly[0] * sy
    y = best[1] + lx[1] * sx + ly[1] * sy
    return Spot(x, y, module)


def _solve_homography(pairs):
    """Least-squares homography from >=4 grid->pixel correspondences.

    ⚠ A model from FOUR points -- three corners and one alignment pattern,
    all near the edges -- has no interior anchors and extrapolates the middle
    of the code instead of measuring it. For a version 25 grid (117 modules)
    not to drift by half a module, the relative pitch error must stay under
    about 0.44%, which a seven-module finder cannot deliver. So the anchors
    must lie INSIDE the symbol: every alignment pattern and the timing lines.

    Normalised direct linear transform: points are centred and scaled, the
    homogeneous system is solved through the eigenvector of A^T A with the
    smallest eigenvalue, and the normalisation is undone.
    """
    if len(pairs) < 4:
        return None
    n = len(pairs)
    su = sv = sx = sy = 0.0
    for (u, v), (x, y) in pairs:
        su += u; sv += v; sx += x; sy += y
    su /= n; sv /= n; sx /= n; sy /= n
    du = dv = dx = dy = 0.0
    for (u, v), (x, y) in pairs:
        du += abs(u - su); dv += abs(v - sv)
        dx += abs(x - sx); dy += abs(y - sy)
    scale_grid = n / (du + dv) if du + dv > 0 else 1.0
    scale_pix = n / (dx + dy) if dx + dy > 0 else 1.0

    rows = []
    for (u, v), (x, y) in pairs:
        a = (u - su) * scale_grid
        b = (v - sv) * scale_grid
        c = (x - sx) * scale_pix
        d = (y - sy) * scale_pix
        rows.append([-a, -b, -1.0, 0.0, 0.0, 0.0, c * a, c * b, c])
        rows.append([0.0, 0.0, 0.0, -a, -b, -1.0, d * a, d * b, d])

    # A^T A, симметричная 9x9
    normal = [[0.0] * 9 for _ in range(9)]
    for row in rows:
        for i in range(9):
            ri = row[i]
            if ri:
                target = normal[i]
                for j in range(9):
                    target[j] += ri * row[j]
    vector = _smallest_eigenvector(normal)
    if vector is None:
        return None

    # снять нормализацию: H = T_pix^-1 * Hn * T_grid
    h = [vector[0:3], vector[3:6], vector[6:9]]
    tg = [[scale_grid, 0.0, -scale_grid * su],
          [0.0, scale_grid, -scale_grid * sv],
          [0.0, 0.0, 1.0]]
    tp_inv = [[1.0 / scale_pix, 0.0, sx],
              [0.0, 1.0 / scale_pix, sy],
              [0.0, 0.0, 1.0]]
    step = [[sum(h[i][k] * tg[k][j] for k in range(3)) for j in range(3)]
            for i in range(3)]
    full = [[sum(tp_inv[i][k] * step[k][j] for k in range(3)) for j in range(3)]
            for i in range(3)]
    if abs(full[2][2]) < 1e-12:
        return None
    flat = tuple(full[i][j] / full[2][2] for i in range(3) for j in range(3))
    return Transform(flat)


def _smallest_eigenvector(matrix, rounds=64):
    """Eigenvector of the smallest eigenvalue, by inverse iteration.

    The matrix is 9x9 and symmetric, so Gaussian elimination with a small
    shift and a few iterations suffice: the accuracy needed here is a
    hundredth of a module.
    """
    size = 9
    work = [row[:] for row in matrix]
    for i in range(size):
        work[i][i] += 1e-9
    vector = [1.0] * size
    for _ in range(rounds):
        solved = _solve_linear(work, vector)
        if solved is None:
            return None
        norm = sum(value * value for value in solved) ** 0.5
        if norm < 1e-30:
            return None
        nxt = [value / norm for value in solved]
        if max(abs(a - b) for a, b in zip(nxt, vector)) < 1e-12:
            vector = nxt
            break
        vector = nxt
    return vector


def _solve_linear(matrix, right):
    """Gaussian elimination with partial pivoting. Returns None if singular."""
    size = len(matrix)
    rows = [row[:] + [right[i]] for i, row in enumerate(matrix)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda r: abs(rows[r][column]))
        if abs(rows[pivot][column]) < 1e-14:
            return None
        rows[column], rows[pivot] = rows[pivot], rows[column]
        base = rows[column]
        inverse = 1.0 / base[column]
        for r in range(column + 1, size):
            factor = rows[r][column] * inverse
            if factor:
                for c in range(column, size + 1):
                    rows[r][c] -= factor * base[c]
    out = [0.0] * size
    for column in range(size - 1, -1, -1):
        total = rows[column][size]
        for c in range(column + 1, size):
            total -= rows[column][c] * out[c]
        out[column] = total / rows[column][column]
    return out


class LayoutSolver(Stage):
    """Features -> Layout. Order, size, version, and the map into the picture."""

    accepts = Features
    produces = Layout
    name = "layout"

    def __init__(self, mask, max_version=20, nudge=0, completed=False):
        self.mask = mask
        self.max_version = max_version
        self.completed = completed
        # ⚠ Сдвиг размера сетки на несколько модулей. При мелком модуле
        # оценка модуля ошибается на проценты, и на сотне клеток это уводит
        # размер. Выбирать «какая из двух оценок лучше» — гадание; дешевле
        # перебрать соседние размеры и взять тот, что ДЕКОДИРУЕТСЯ.
        # Правильность проверяет Рид-Соломон.
        self.nudge = nudge

    def run(self, features, fear):
        # ⚠ Слой списывает САМ, не полагаясь на вызванный метод. Иначе
        # наблюдатель на голодном организме не заметит, если списание внутри
        # `candidates` однажды пропадёт.
        fear.tick()
        layouts = self.candidates(features, fear, 1)
        return layouts[0] if layouts else None

    @staticmethod
    def _completed(spots, mask, fear):
        """Rebuild a missing third corner from two good ones.

        ⚠ Derived from the geometry of the code, not searched for: the three
        finders always form a RIGHT ISOSCELES triangle. So from two reliable
        corners the third is COMPUTED, in each of the possible positions.

        Why: a frequent failure on real photographs is two real corners with
        the same module and one false fragment half their size. The trio
        forms, but the wrong one. A computed corner beats a found piece of
        rubbish.

        The positions are filtered by content: under a real corner lies a
        dark pattern, under an empty one the background.
        """
        strong = [s for s in spots if s.module > 0]
        if len(strong) < 2:
            return []
        strong.sort(key=lambda s: -s.count)
        made = []
        for i in range(min(len(strong), 4)):
            for j in range(i + 1, min(len(strong), 4)):
                first, second = strong[i], strong[j]
                ratio = max(first.module, second.module) / min(first.module,
                                                               second.module)
                if ratio > 1.2:
                    continue
                fear.tick()
                module = (first.module + second.module) / 2.0
                span = _distance(first, second)
                if span < module * 8:
                    continue
                # ⚠ ДВА РАЗНЫХ СЛУЧАЯ. Два известных угла — это либо концы
                # ГИПОТЕНУЗЫ (верхний правый и нижний левый), либо КАТЕТ
                # (верхний левый и один из соседних). Третий угол в этих
                # случаях стоит в совершенно разных местах, и рассматривать
                # надо оба: какой из них верен, заранее неизвестно.
                dx = second.x - first.x
                dy = second.y - first.y

                # Случай гипотенузы: вершина прямого угла на половине
                # диагонали перпендикулярно ей.
                mid_x = (first.x + second.x) / 2.0
                mid_y = (first.y + second.y) / 2.0
                places = [(mid_x + dy / 2.0, mid_y - dx / 2.0),
                          (mid_x - dy / 2.0, mid_y + dx / 2.0)]

                # Случай катета: третий угол на таком же удалении от каждого
                # из известных, перпендикулярно их линии.
                places += [(first.x + dy, first.y - dx),
                           (first.x - dy, first.y + dx),
                           (second.x + dy, second.y - dx),
                           (second.x - dy, second.y + dx)]

                for cx, cy in places:
                    if not (0 <= cx < mask.width and 0 <= cy < mask.height):
                        continue
                    # Под настоящим углом обязано быть темно.
                    if not mask.data[int(cy) * mask.width + int(cx)]:
                        continue
                    made.append(Spot(cx, cy, module, 1))
        return made

    def candidates(self, features, fear, limit=4):
        """Up to `limit` layouts, best-shaped trio first.

        ⚠ One trio is not enough. Where a picture has more than three
        candidate corners -- and a real photograph usually does, from text,
        tiles, window frames -- the best-shaped trio is not always the right
        one. Trying several and letting Reed-Solomon say
        which was right is the same move as trying neighbouring grid sizes:
        correctness is decided by the check, not by our scoring.
        """
        spots = list(features.spots)
        # ⚠ Достроенные углы идут ВТОРОЙ ОЧЕРЕДЬЮ, а не в общий котёл: в
        # общем котле они теснят настоящие в отборе троек, и выигрыш на одних
        # снимках съедается потерями на других. Настоящее измерение лучше
        # вычисленного; вычисленное нужно только там, где измерения нет.
        if self.completed:
            spots = spots + self._completed(spots, self.mask, fear)
        if len(spots) < 3:
            return []
        # ⚠ Перебор троек растёт кубом. Цена уже списана в FinderSearch,
        # здесь берём лучшие по числу подтверждений и режем список.
        ranked = sorted(spots, key=lambda s: -s.count)[:12]
        scored = []
        for i in range(len(ranked)):
            for j in range(i + 1, len(ranked)):
                for k in range(j + 1, len(ranked)):
                    fear.tick()
                    trio = (ranked[i], ranked[j], ranked[k])
                    score = self._score(trio)
                    if score is not None:
                        scored.append((score, trio))
        scored.sort(key=lambda pair: pair[0])
        out = []
        for _score, trio in scored[:limit]:
            corner, right, bottom = order_corners(list(trio), fear)
            layout = self._solve(corner, right, bottom, fear)
            if layout is not None:
                out.append(layout)
        return out

    @staticmethod
    def _score(trio):
        """How far from a right angle with equal legs; lower is better.

        The three finder centres of a QR code form a right isosceles triangle
        (ISO/IEC 18004:2015, 6.3.3) and share one module size. The score adds
        the cosine of the angle at the corner, the relative difference of the
        two legs and the spread of the three module sizes.
        """
        modules = [s.module for s in trio]
        # ⚠ Допуск на разброс модулей — два раза. Под наклоном и на изогнутой
        # поверхности дальний угол честно даёт модуль вдвое мельче ближнего.
        if min(modules) <= 0 or max(modules) / min(modules) > 2.0:
            return None
        corner, one, two = order_corners(list(trio))
        legs = (_distance(corner, one), _distance(corner, two))
        module = sum(modules) / 3.0
        # Центры искателей разнесены минимум на 14 модулей (версия 1); с
        # запасом на перспективу — десять.
        if min(legs) < 10.0 * module:
            return None
        # Третье слагаемое — разброс размеров модуля у трёх искателей: у
        # настоящей тройки они близки, у случайной — как попало.
        return (_corner_cosine(corner, one, two)
                + abs(1.0 - min(legs) / max(legs))
                + 0.5 * (max(modules) / min(modules) - 1.0))

    def _solve(self, corner, right, bottom, fear):
        mask = self.mask
        # Вдоль осей кода — устойчиво к повороту; размер по самим искателям —
        # запасной, он точен только на прямом снимке.
        along = [m for m in (_module_between(mask, corner, right),
                             _module_between(mask, corner, bottom))
                 if m is not None]
        if along:
            module = sum(along) / len(along)
        else:
            module = (corner.module + right.module + bottom.module) / 3.0
        if module != module or module < 1.0:
            return None
        legs = (_distance(corner, right) + _distance(corner, bottom)) / 2.0
        # Между центрами искателей dimension - 7 модулей (ISO/IEC 18004:2015,
        # 6.3.3); сторона символа — 17 + 4 * version (6.3.1).
        estimate = legs / module + 7.0 + self.nudge
        version = int(round((estimate - 17.0) / 4.0))
        if version < 1 or version > self.max_version:
            return None
        dimension = 4 * version + 17

        # Четвёртая точка: выравнивающий узор в правом нижнем углу, если он
        # есть и нашёлся. Его центр по таблице E.1 стоит в модуле dimension-7.
        rough = Transform.affine(corner, right, bottom, dimension)
        source = None
        target = None
        if version >= 2:
            centre = dimension - 6.5
            found = _locate_alignment(mask, rough, centre, centre, 6.0, fear)
            if found is not None:
                source = (centre, centre)
                target = (found.x, found.y)
        if source is None:
            # ⚠ Без выравнивающего узора четвёртая точка достраивается по
            # параллелограмму, и преобразование вырождается в аффинное. На
            # ровном снимке это работает, под углом — хуже. Ухудшение
            # ОБЪЯВЛЕННОЕ, не тихое: дальше его чинит подгонка четвёртой точки.
            source = (dimension - 3.5, dimension - 3.5)
            target = rough.apply(*source)

        transform = Transform.quad_to_quad(
            (3.5, 3.5, dimension - 3.5, 3.5, source[0], source[1],
             3.5, dimension - 3.5),
            (corner.x, corner.y, right.x, right.y, target[0], target[1],
             bottom.x, bottom.y))
        return Layout(corner, right, bottom, dimension, version, module,
                      transform)


def _interior_anchors(layout, mask, fear):
    """Every anchor INSIDE the symbol: all alignment patterns, both timing lines.

    ⚠ The standard (ISO/IEC 18004:2015, 3.1 and 6.3) gives alignment
    patterns the role of anchors that resynchronise the module mapping under
    moderate distortion, and the timing lines the role of the module
    coordinate scale. One homography from the corners only extrapolates the
    middle of the code.
    """
    dimension = layout.dimension
    version = layout.version
    pairs = []
    positions = _alignment_positions(version)
    count = len(positions)
    for i in range(count):
        for j in range(count):
            if (i, j) in ((0, 0), (0, count - 1), (count - 1, 0)):
                continue
            u = positions[i] + 0.5
            v = positions[j] + 0.5
            fear.tick()
            found = _locate_alignment(mask, layout.transform, u, v, 2.0, fear)
            if found is not None:
                pairs.append(((u, v), (found.x, found.y)))

    pairs.extend(_timing_anchors(layout, mask, fear))
    return pairs


def _timing_anchors(layout, mask, fear):
    """Where the timing lines actually CHANGE COLOUR, as grid correspondences.

    ⚠ The transition is looked for IN THE PICTURE. A predicted point recorded
    as a "measurement" would only add confirmations of the model to itself
    and dilute the real anchors.

    The real measurement walks along the line and finds where the colour
    flips between two neighbouring modules. That point must lie exactly on
    the cell boundary, i.e. at an integer grid coordinate.
    """
    dimension = layout.dimension
    out = []
    width, height, data = mask.width, mask.height, mask.data

    for horizontal in (True, False):
        fear.tick()
        for index in range(8, dimension - 8):
            # Граница между модулями index-1 и index на линии времени.
            before = (index - 0.5, 6.5) if horizontal else (6.5, index - 0.5)
            after = (index + 0.5, 6.5) if horizontal else (6.5, index + 0.5)
            try:
                bx, by = layout.transform.apply(*before)
                ax, ay = layout.transform.apply(*after)
            except CorrectionFailed:
                return out
            bxi, byi, axi, ayi = int(bx), int(by), int(ax), int(ay)
            if not (0 <= bxi < width and 0 <= byi < height
                    and 0 <= axi < width and 0 <= ayi < height):
                continue
            first = bool(data[byi * width + bxi])
            second = bool(data[ayi * width + axi])
            if first == second:
                # Соседние модули одного цвета — перехода тут нет, а он обязан
                # быть: линия времени чередуется. Молчим, не выдумываем опору.
                continue
            # Двоичный поиск точки смены вдоль отрезка между центрами.
            low, high = 0.0, 1.0
            for _ in range(8):
                mid = (low + high) / 2.0
                mx = bx + (ax - bx) * mid
                my = by + (ay - by) * mid
                mxi, myi = int(mx), int(my)
                if not (0 <= mxi < width and 0 <= myi < height):
                    break
                if bool(data[myi * width + mxi]) == first:
                    low = mid
                else:
                    high = mid
            share = (low + high) / 2.0
            px = bx + (ax - bx) * share
            py = by + (ay - by) * share
            grid = (float(index), 6.5) if horizontal else (6.5, float(index))
            out.append((grid, (px, py)))
    return out


def _refit_layout(layout, mask, fear):
    """Rebuild the transform over corners plus every interior anchor.

    ⚠ Drop the worst anchor and fit again. A wrongly found pattern pulls the
    whole model towards itself, and its residual gives it away: hundredths of
    a module for a real anchor, whole modules for a false one.
    """
    dimension = layout.dimension
    corners = [((3.5, 3.5), (layout.top_left.x, layout.top_left.y)),
               ((dimension - 3.5, 3.5), (layout.top_right.x, layout.top_right.y)),
               ((3.5, dimension - 3.5),
                (layout.bottom_left.x, layout.bottom_left.y))]
    anchors = _interior_anchors(layout, mask, fear)
    if len(anchors) < 1:
        return layout
    pairs = corners + anchors
    for _round in range(2):
        fitted = _solve_homography(pairs)
        if fitted is None:
            return layout
        worst = None
        worst_gap = 0.0
        for pair in pairs[3:]:
            (u, v), (x, y) = pair
            try:
                px, py = fitted.apply(u, v)
            except CorrectionFailed:
                continue
            gap = ((px - x) ** 2 + (py - y) ** 2) ** 0.5
            if gap > worst_gap:
                worst_gap = gap
                worst = pair
        if worst is None or worst_gap < layout.module * 0.4 or len(pairs) <= 5:
            return Layout(layout.top_left, layout.top_right, layout.bottom_left,
                          dimension, layout.version, layout.module, fitted)
        pairs = [pair for pair in pairs if pair is not worst]
    return layout


def _timing_score(transform, dimension, mask):
    """How well a transform agrees with the two timing lines.

    ⚠ The timing lines are NOT searched for: they are read at the predicted
    points and compared with the known answer, so the measure is not
    circular. A false match would need random data modules to alternate over
    two hundred cells in a row.

    It is also SHARPER than agreement over all known modules, because the
    finders are left out: they are blocky and blind to a shift of up to a
    quarter module, while the timing lines alternate every module.
    """
    width, height, data = mask.width, mask.height, mask.data
    good = 0
    total = 0
    for index in range(8, dimension - 8):
        expected = index % 2 == 0
        for u, v in ((index + 0.5, 6.5), (6.5, index + 0.5)):
            try:
                x, y = transform.apply(u, v)
            except CorrectionFailed:
                return 0.0
            xi, yi = int(x), int(y)
            if not (0 <= xi < width and 0 <= yi < height):
                continue
            total += 1
            if bool(data[yi * width + xi]) == expected:
                good += 1
    return good / total if total else 0.0


# ⚠ Ниже этого согласия с линиями времени раскладка заведомо не та. Порог
# щедрый: линии времени лежат у верхнего левого угла и слабо чувствуют дальний,
# поэтому даже заметно перекошенная сетка даёт около 0.7.
_TIMING_FLOOR = 0.55


def _fit_fourth_point(corner, right, bottom, dimension, module, mask, fear):
    """Search for the fourth corner that best agrees with the timing lines.

    ⚠ Nothing measures the fourth corner: a QR code has no pattern there.
    Completing the parallelogram is right only for a flat, straight-on shot;
    under tilt it is wrong exactly at the point that sets the perspective
    terms of the map.

    Here it is FITTED to an objective: the point at which the timing lines
    read best. First coarsely over a square of three modules, then finely
    around the best.
    """
    start_x = right.x + bottom.x - corner.x
    start_y = right.y + bottom.y - corner.y
    source = (3.5, 3.5, dimension - 3.5, 3.5,
              dimension - 3.5, dimension - 3.5, 3.5, dimension - 3.5)

    def build(px, py):
        try:
            return Transform.quad_to_quad(
                source, (corner.x, corner.y, right.x, right.y, px, py,
                         bottom.x, bottom.y))
        except CorrectionFailed:
            return None

    best = build(start_x, start_y)
    if best is None:
        return None, 0.0
    best_score = _timing_score(best, dimension, mask)
    best_point = (start_x, start_y)

    # ⚠ Второй проход ищет ВОКРУГ НАЙДЕННОГО грубым, а не вокруг старта:
    # иначе точный проход осматривает то же место, что и грубый.
    for span, step in ((3.0, 0.5), (0.6, 0.1)):
        reach = int(span / step)
        fear.batch((2 * reach + 1) ** 2 * dimension)
        centre = best_point
        for iy in range(-reach, reach + 1):
            for ix in range(-reach, reach + 1):
                px = centre[0] + ix * step * module
                py = centre[1] + iy * step * module
                candidate = build(px, py)
                if candidate is None:
                    continue
                score = _timing_score(candidate, dimension, mask)
                if score > best_score:
                    best_score = score
                    best = candidate
                    best_point = (px, py)
    return best, best_score


# Полуширина окна локального порога, в модулях: окно 7x7.
_MODULE_WINDOW = 3

# Ниже этого размаха в окне нет двух цветов — берём общий порог.
_MODULE_CONTRAST = 40


class GridSampler(Stage):
    """Layout -> Modules. Reads module centres out of the sharp original.

    ⚠ Takes TWO inputs -- the geometry and the full-resolution luminance. The
    hunt ran on a reduced copy; sampling must not. This is why the model allows
    a stage more than one input at all.
    """

    accepts = Layout
    produces = Modules
    name = "sample"

    def __init__(self, gray, scale=1, margin=0):
        self.gray = gray
        self.scale = scale
        self.margin = margin

    def run(self, layout, fear):
        dimension = layout.dimension
        gray = self.gray
        fear.batch(dimension * dimension)
        # Порог берём по яркости самих модулей: локальные пороги уже сделали
        # своё дело при поиске, а здесь важна резкость оригинала.
        values = []
        for row in range(dimension):
            line = []
            for column in range(dimension):
                x, y = layout.transform.apply(column + 0.5, row + 0.5)
                # ⚠ Отступ виртуальной рамки снимается ЗДЕСЬ и только здесь.
                # Поиск и геометрия живут в системе с рамкой; полное
                # разрешение о ней не знает. Сдвигать точки раньше — значит
                # смешать две системы координат.
                px = int((x - self.margin) * self.scale)
                py = int((y - self.margin) * self.scale)
                if px < 0:
                    px = 0
                elif px >= gray.width:
                    px = gray.width - 1
                if py < 0:
                    py = 0
                elif py >= gray.height:
                    py = gray.height - 1
                line.append(gray.data[py * gray.width + px])
            values.append(line)
        flat = [v for line in values for v in line]
        low = min(flat)
        high = max(flat)
        if high - low < 16:
            return None
        # ⚠ Порог по Оцу, а не середина между минимумом и максимумом. Середина
        # верна только при симметричном распределении; у кода тёмных модулей
        # примерно половина, но одинокий пересвеченный блик или тёмный угол
        # утаскивает max или min и уводит порог на десятки уровней. Оцу смотрит
        # на всё распределение и стоит один проход по dim^2 значений.
        # ⚠ Порог берётся ЛОКАЛЬНО, в пространстве модулей.
        #
        # Один порог на всю сетку — та же ошибка, что глобальный порог на всю
        # картинку, только этажом ниже. Под бликом окно содержит насыщенные
        # 254, а тёмные модули рядом читаются как 100-130.
        #
        # ⚠ И берётся СЕРЕДИНА МЕЖДУ КРАЙНИМИ, а не среднее. Среднее под
        # бликом даёт около 200 и объявляет тёмными светлые модули на 190 у
        # края блика; середина между 254 и 100 даёт 177 и режет верно.
        # На настоящих снимках середина между крайними даёт прочтения там,
        # где среднее по окну не даёт ни одного.
        global_threshold = _otsu(flat)
        grid = []
        for row in range(dimension):
            line = []
            top = max(0, row - _MODULE_WINDOW)
            bottom = min(dimension - 1, row + _MODULE_WINDOW)
            for column in range(dimension):
                left = max(0, column - _MODULE_WINDOW)
                right = min(dimension - 1, column + _MODULE_WINDOW)
                lowest = 255
                highest = 0
                for wr in range(top, bottom + 1):
                    window_row = values[wr]
                    for wc in range(left, right + 1):
                        value = window_row[wc]
                        if value < lowest:
                            lowest = value
                        if value > highest:
                            highest = value
                if highest - lowest > _MODULE_CONTRAST:
                    threshold = (lowest + highest) // 2
                else:
                    threshold = global_threshold
                line.append(values[row][column] <= threshold)
            grid.append(line)
        return Modules(grid)


# ═══════════════════════════════════════════════════════════════════════════
#  ПУБЛИЧНЫЙ ВХОД
# ═══════════════════════════════════════════════════════════════════════════

# Ступени по порядку, чтобы отчитываться о САМОЙ ДАЛЬНЕЙ достигнутой.
_STAGE_ORDER = ("finder", "layout", "sample", "decode")


def _further(before, now):
    """Keep whichever failure got further along the pipeline.

    ⚠ Not "the last" but "the furthest". With several binarisation attempts
    the last is often poorer than the first -- one reached the layout, the
    next did not find three corners -- and "the last" would hide where the
    reading really stopped.
    """
    if before is None:
        return now
    if now is None:
        return before
    rank = {name: index for index, name in enumerate(_STAGE_ORDER)}
    return now if rank.get(now.stage, -1) > rank.get(before.stage, -1) else before


def _known_modules(dimension):
    """Modules whose value is known before decoding anything.

    Three finder patterns with their separators, and both timing lines. On a
    version 24 symbol that is over three hundred modules spread across the
    whole area -- an independent yardstick that needs no ground truth.
    """
    ideal = [[None] * dimension for _ in range(dimension)]
    for left, top in ((0, 0), (dimension - 7, 0), (0, dimension - 7)):
        for row in range(top - 1, top + 8):
            for col in range(left - 1, left + 8):
                if not (0 <= row < dimension and 0 <= col < dimension):
                    continue
                r, c = row - top, col - left
                if 0 <= r <= 6 and 0 <= c <= 6:
                    ideal[row][col] = min(r, c, 6 - r, 6 - c) != 1
                else:
                    ideal[row][col] = False         # разделитель
    for i in range(dimension):
        if ideal[6][i] is None:
            ideal[6][i] = i % 2 == 0
        if ideal[i][6] is None:
            ideal[i][6] = i % 2 == 0
    return ideal


def _grid_agreement(grid, fear):
    """How much of the sampled grid matches what is known in advance.

    ⚠ An independent measure of grid quality. The three corner 7x7 blocks
    are not enough on their own: they are blocky, and a shift of up to a
    quarter module does not spoil them. The timing lines alternate EVERY
    module, are far more sensitive, and together with the corners cover the
    whole symbol.

    With the right geometry the agreement is about 0.99; with a drifted grid
    about 0.5, i.e. chance. The gap is wide enough to set a threshold in.
    """
    dimension = len(grid)
    ideal = _known_modules(dimension)
    fear.batch(dimension * dimension)
    good = 0
    total = 0
    for row in range(dimension):
        line = ideal[row]
        got = grid[row]
        for column in range(dimension):
            want = line[column]
            if want is None:
                continue
            total += 1
            if got[column] == want:
                good += 1
    return good / total if total else 0.0


# ⚠ Порог выведен ЗАМЕРОМ распределения на семидесяти пяти фотографиях, а не
# назначен. Провалы легли двумя ясными группами: около 0.5 — сетка не та,
# значения случайны; от 0.80 и выше — сетка верна или почти. Между 0.65 и 0.80
# нет НИЧЕГО, и порог ставится в этот разрыв. Порог выше (например, 0.80)
# отсекает случаи, где сетка почти верна и попытка декодирования оправдана:
# коррекция ошибок затем и нужна.
_AGREEMENT_FLOOR = 0.65


def _place(found, layout, scale, margin, full):
    """Record where the code is, in pixels of the caller's picture.

    The layout maps grid coordinates into the search plane, which is the
    reduced picture with a light border of `margin` added. Taking the border
    off and multiplying by the reduction gives the caller's pixels. The
    outer corners of the symbol are grid points (0, 0), (n, 0), (n, n),
    (0, n).
    """
    n = float(layout.dimension)
    points = []
    for u, v in ((0.0, 0.0), (n, 0.0), (n, n), (0.0, n)):
        try:
            x, y = layout.transform.apply(u, v)
        except CorrectionFailed:
            return
        points.append(((x - margin) * scale, (y - margin) * scale))
    if found.mirrored:
        # Зеркальный код читался по транспонированной сетке: его собственные
        # верхний правый и нижний левый углы поменялись местами.
        points[1], points[3] = points[3], points[1]
    found.corners = tuple(points)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    left = max(0, int(min(xs)))
    top = max(0, int(min(ys)))
    # Вверх до целого, с допуском на шум плавающей точки.
    right = min(full.width, -int(-(max(xs) - 1e-6) // 1))
    bottom = min(full.height, -int(-(max(ys) - 1e-6) // 1))
    found.box = (left, top, max(0, right - left), max(0, bottom - top))


def _inside(polygon, x, y):
    """Is (x, y) inside a convex quadrilateral given in order?"""
    sign = 0
    for i in range(4):
        ax, ay = polygon[i]
        bx, by = polygon[(i + 1) % 4]
        cross = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        if cross != 0:
            current = 1 if cross > 0 else -1
            if sign == 0:
                sign = current
            elif current != sign:
                return False
    return True


def _try_layouts(spots, mask, full, scale, max_version, fear, last, margin=0):
    """Corner trios by grid size, letting the check decide. Returns (found, last)."""
    if len(spots) < 3:
        return None, _further(last, Failure(
            "finder", "fewer than three corner patterns found",
            candidates=len(spots)))
    features = Features(spots, scale)
    # ⚠ Размер сетки выбирается ПО СОГЛАСИЮ С ЛИНИЯМИ ВРЕМЕНИ, а не только по
    # оценке модуля.
    #
    # На плотных кодах оценка модуля по искателям врёт грубо: внешнее кольцо
    # искателя сливается с соседними тёмными модулями данных, модуль выходит
    # завышенным, а сторона — заниженной, бывает и в два с половиной раза.
    # Перебор соседних размеров туда не дотягивается.
    #
    # Согласие с линиями синхронизации стоит две сотни обращений к маске и
    # растёт вместе с приближением к верному размеру — значит оно и есть
    # указатель. Перебираем далёкие размеры и ранжируем по нему.
    # ⚠ Порядок: сначала основная лестница, потом далёкие размеры по согласию
    # с линиями синхронизации — в ХВОСТ, а не вместо: вместо лестницы
    # ранжирование отнимает у второй очереди (с достроенными углами) ход.
    # ⚠ И считается ЛЕНИВО, только когда лестница не справилась: обычное
    # чтение удаётся с первой попытки и не должно платить за дорогой поиск.
    # Ступень: (достраивать ли углы, сдвиг размера, сколько лучших троек
    # пропустить).
    order = [(False, 0, 0), (False, 4, 0), (False, -4, 0), (False, 8, 0),
             (False, -8, 0), (True, 0, 0), (True, 4, 0), (True, -4, 0)]
    base_steps = len(order)

    def extras():
        ranked = []
        for nudge in range(-40, 80, 4):
            if nudge in (0, 4, -4, 8, -8):
                continue
            for layout in LayoutSolver(mask, max_version, nudge).candidates(
                    features, fear, 1):
                ranked.append((-_timing_score(layout.transform,
                                              layout.dimension, mask), nudge))
        ranked.sort()
        # ⚠ Последней — тройки похуже формой: с пятой по двенадцатую. Оценка
        # тройки не зависит от масштаба, и на снимке с несколькими кодами
        # мелкий настоящий код уступает первые места крупным случайным
        # тройкам. Ступень платится только теми снимками, где всё прежнее не
        # сработало.
        return [(False, n, 0) for _s, n in ranked[:4]] + [(False, 0, 4)]

    position = 0
    while position < len(order):
        completed, nudge, skipped = order[position]
        position += 1
        if position == len(order) and len(order) == base_steps:
            order = order + extras()
        fear.at("layout")
        layouts = LayoutSolver(mask, max_version, nudge, completed).candidates(
            features, fear, 4 + skipped * 2)[skipped:]
        if not layouts:
            last = _further(last, Failure(
                "layout", "the corner patterns do not form a code",
                candidates=len(spots)))
            continue
        for base_layout in layouts:
            # ⚠ Сначала как есть, потом с уточнённой геометрией. Решает
            # проверка: какой из двух вариантов сойдётся по Риду-Соломону.
            # ⚠ Отсечка ДО дорогого перебора. Если базовое преобразование не
            # согласуется с линиями синхронизации даже приблизительно,
            # подбирать четвёртый угол вокруг него бессмысленно: перебор в
            # тысячу с лишним оценок уйдёт впустую. На провальных снимках это
            # и есть основная трата времени.
            rough = _timing_score(base_layout.transform, base_layout.dimension,
                                  mask)
            if rough < _TIMING_FLOOR:
                last = _further(last, Failure(
                    "layout", "the grid does not follow the timing lines",
                    version=base_layout.version, timing=round(rough, 2)))
                continue
            fitted, score = _fit_fourth_point(
                base_layout.top_left, base_layout.top_right,
                base_layout.bottom_left, base_layout.dimension,
                base_layout.module, mask, fear)
            tuned = base_layout
            if fitted is not None and score > 0.0:
                tuned = Layout(base_layout.top_left, base_layout.top_right,
                               base_layout.bottom_left, base_layout.dimension,
                               base_layout.version, base_layout.module, fitted)
            variants = (base_layout, tuned,
                        _refit_layout(base_layout, mask, fear))
            for layout in variants:
                fear.at("sample")
                # ⚠ Свёрнутое преобразование — обычный исход на плохой
                # геометрии, а не авария: его отказ перехватывается здесь,
                # чтобы штатное «не прочитал» не стало падением у вызывающего.
                #
                # Сэмплируется одна точка в центре модуля: провалы на ступени
                # декода происходят не от шума в отдельной точке, а от
                # систематического смещения сетки, и усреднение по окрестности
                # их не лечит.
                try:
                    modules = GridSampler(full, scale, margin).run(layout, fear)
                except CorrectionFailed:
                    modules = None
                if modules is None:
                    last = _further(last, Failure(
                        "sample", "the grid could not be read off",
                        version=layout.version))
                    continue

                # ⚠ Независимая проверка сетки ДО декодирования, по модулям,
                # значение которых известно заранее: три finder-паттерна с
                # разделителями и обе линии времени. На версии 24 это больше
                # трёхсот модулей по всей площади.
                #
                # Она РАЗДЕЛЯЕТ два отказа: «сетка не та» и «сетка та, но
                # данные испорчены сверх коррекции». Без этого различения любая
                # гипотеза о причине провала проверяется вслепую.
                agreement = _grid_agreement(modules.grid, fear)
                if agreement < _AGREEMENT_FLOOR:
                    last = _further(last, Failure(
                        "sample", "the grid does not line up with the code",
                        version=layout.version, agreement=round(agreement, 2)))
                    continue
                fear.at("decode")
                found = read_matrix(modules.grid, fear)
                if found is not None:
                    _place(found, layout, scale, margin, full)
                    return found, last
                last = _further(last, Failure(
                    "decode", "the grid lines up but the data is too damaged",
                    version=layout.version, agreement=round(agreement, 2)))
    return None, last


def _accept_pixels(fear, data, width, height, fmt):
    """Take the caller's bytes. Everything is checked before any work."""
    fear.at("input")
    fear.tick()
    if not isinstance(fmt, str) or fmt not in _BYTES_PER_POINT:
        raise ImageError("the pixel format must be one of %s"
                         % ", ".join(PIXEL_FORMATS))
    width = _gate_side(fear, width, "width")
    height = _gate_side(fear, height, "height")
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ImageError("the pixels must be bytes")
    step = _BYTES_PER_POINT[fmt]
    expected = width * height * step
    if len(data) != expected:
        raise ImageError(
            "the pixels do not match the size given: %d bytes for %d by %d "
            "in %s needs %d" % (len(data), width, height, fmt, expected))
    # ⚠ Честная цена площади, атом ≪ 1 (см. заметку у _BASE_SEROTONIN).
    fear.stress(width * height // _AREA_DIVISOR)
    if fmt == "bgra8":
        # ⚠ Альфа отпиливается сразу: дальше вся либа знает только bgr8.
        fear.batch(width * height)
        trimmed = bytearray(width * height * 3)
        source = bytes(data)
        for i in range(width * height):
            trimmed[i * 3] = source[i * 4]
            trimmed[i * 3 + 1] = source[i * 4 + 1]
            trimmed[i * 3 + 2] = source[i * 4 + 2]
        data = bytes(trimmed)
    return Pixels(bytes(data), width, height, "bgr8")


def read(data, width, height, fmt="bgra8", max_version=20, multiplier=1.0,
         homeostasis=None):
    """Find and read a QR code in a picture.

    `data` is raw pixels, `fmt` is 'bgra8' or 'bgr8'. Returns a `Found` on
    success and a `Failure` otherwise -- both are objects, and `Failure` is
    falsy, so `if read(...)` reads naturally.

    ⚠ A picture without a code is an ordinary outcome, not an error. Exceptions
    are kept for malformed input and for the vegetative limits.
    """
    # ⚠ Потолок версии — тоже публичное число. Проверяется до всего.
    if isinstance(max_version, bool) or not isinstance(max_version, int):
        raise ImageError("max_version must be an integer")
    if max_version < 1 or max_version > 40:
        raise ImageError("max_version must be between 1 and 40")
    fear = _Fear(homeostasis, multiplier)
    try:
        return _read_inside(fear, data, width, height, fmt, max_version)
    finally:
        # ⚠ Net-zero: всё, что заряжено за проход, отпускается на выходе — и
        # на успехе, и на исключении. Кортизол меряет ПИК; заряд, который не
        # отпустили, превращает его во второй, монотонный серотонин.
        fear.release_all()


def _prepare(fear, data, width, height, fmt):
    """Pixels -> (full-resolution luminance, ladder of (label, binariser, plane))."""
    pixels = _accept_pixels(fear, data, width, height, fmt)

    fear.at("luminance")
    full = Luminance().run(pixels, fear)

    small = Downscale().run(full, fear)
    # ⚠ Рамка добавляется ДО бинаризации и поиска, а координаты потом
    # возвращаются в исходную систему вычитанием отступа: иначе сэмплирование
    # из полного разрешения промахнётся ровно на рамку.
    small = QuietZone(_MARGIN).run(small, fear)
    # ⚠ Вторая, менее уменьшенная копия — для МАЛЕНЬКИХ кодов в большом кадре.
    # Код, снятый почти с ребра, может занимать в двенадцатимегапиксельном
    # снимке пару сотен пикселей; после уменьшения до шестисот сорока его
    # модуль становится двухпиксельным и исчезает вместе с узорами.
    fine = QuietZone(_MARGIN).run(Downscale(1400).run(full, fear), fear)

    # ⚠ Порядок попыток — часть поведения, а не деталь. Он фиксирован, иначе
    # "иногда читает, иногда нет" станет невоспроизводимым.
    # ⚠ Кандидаты от разных бинаризаций НЕ складываются, и это проверено
    # замером: объединение дало на снимок хуже. Причина в связке — размер
    # модуля и поиск alignment меряются ПО ТОЙ ЖЕ маске, на которой найден
    # угол. Точка с одной маски, измеренная по другой, даёт неверный модуль, и
    # выигрыш от лишних кандидатов съедается испорченной геометрией.
    # ⚠ Схемы бинаризации отличаются не качеством, а СЛЕПЫМИ ЗОНАМИ: замерено,
    # что поодиночке каждая берёт меньше снимков, чем любые две вместе.
    # ⚠ Радиус окна привязан к САМОМУ КРУПНОМУ модулю, который хотим читать.
    #
    # Замерено: когда код занимает почти весь кадр, ядро finder-паттерна
    # достигает шестидесяти-девяноста пикселей. Окно радиусом двенадцать
    # МЕНЬШЕ ядра — и середина ядра оказывается светлее собственного
    # окружения, узор становится полым, а соотношение 1:1:3:1:1 рассыпается.
    # На четырёх снимках крупного плана: при радиусе 12 находилось от нуля до
    # двух углов, при 60 — от трёх до пяти.
    ladder = [("local mean", LocalMean(12, 8), small),
              ("sauvola", Sauvola(), small),
              ("local wide", LocalMean(28, 14), small),
              ("local huge", LocalMean(70, 16), small)]
    if fine.width != small.width:
        # ⚠ В ХВОСТ, а не вместо: полное разрешение поодиночке давало 35
        # снимков против 40 у уменьшенного. Мелкая копия быстрее и берёт
        # большинство; крупная нужна там, где код мал.
        ladder.append(("fine", LocalMean(24, 8), fine))
        ladder.append(("fine wide", LocalMean(60, 14), fine))
    return full, ladder


# Ширина светлой рамки вокруг уменьшенной копии, в её пикселях.
_MARGIN = 6


def _read_inside(fear, data, width, height, fmt, max_version):
    full, ladder = _prepare(fear, data, width, height, fmt)
    last = None
    for label, binarizer, source in ladder:
        fear.at(label)
        mask = binarizer.run(source, fear)
        fear.at("finder")
        features = FinderSearch().run(mask, fear)
        found, last = _try_layouts(features.spots, mask, full, mask.scale,
                                   max_version, fear, last, _MARGIN)
        if found is not None:
            return found
    # ⚠ Не `last or ...`: Failure ЛОЖЕН по построению, и `or` выбросил бы
    # настоящую причину, подставив заглушку.
    return last if last is not None else Failure("finder", "no code found here")


def read_all(data, width, height, fmt="bgra8", max_version=20, multiplier=1.0,
             homeostasis=None):
    """Find and read every QR code in a picture. Returns a list of `Found`.

    Same arguments as `read`. The list is empty when nothing is read; each
    code appears once, with its `corners` and `box`.

    Works like `read`, but does not stop at the first code: once a code is
    read, the finder candidates inside it are set aside and the search goes on
    over the rest, through every step of the binarisation ladder. Each further
    code costs a further search, and a picture full of codes is refused the
    same way as any other too-heavy picture.
    """
    if isinstance(max_version, bool) or not isinstance(max_version, int):
        raise ImageError("max_version must be an integer")
    if max_version < 1 or max_version > 40:
        raise ImageError("max_version must be between 1 and 40")
    fear = _Fear(homeostasis, multiplier)
    try:
        full, ladder = _prepare(fear, data, width, height, fmt)
        results = []
        for label, binarizer, source in ladder:
            fear.at(label)
            mask = binarizer.run(source, fear)
            fear.at("finder")
            spots = list(FinderSearch().run(mask, fear).spots)
            scale = mask.scale
            while True:
                fear.tick()
                # Кандидаты внутри уже прочитанных кодов отложены: это их
                # собственные искатели, второй раз читать незачем.
                spots = [s for s in spots
                         if not any(_inside(f.corners, (s.x - _MARGIN) * scale,
                                            (s.y - _MARGIN) * scale)
                                    for f in results if f.corners)]
                found, _last = _try_layouts(spots, mask, full, scale,
                                            max_version, fear, None, _MARGIN)
                if found is None or found.corners is None:
                    break
                cx = sum(p[0] for p in found.corners) / 4.0
                cy = sum(p[1] for p in found.corners) / 4.0
                if any(_inside(f.corners, cx, cy) for f in results if f.corners):
                    # Тот же код, найденный по другой тройке. Его искатели
                    # уже отложены, а этот круг ничего не убрал бы снова.
                    break
                results.append(found)
        return results
    finally:
        fear.release_all()
