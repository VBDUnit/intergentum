# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microbarcode -- QR codes and barcodes rendered as SVG strings.

Standard library only. Pure ``data -> str``: nothing is rasterised, no files
are opened, no network is touched. The SVG that comes out is handed to
whatever renderer the caller likes.

    from microbarcode import qr, ean13, code128
    svg = qr("https://example.com", ecc="H", module_px=8)
    svg = ean13("400638133393")
    svg = code128("PKG-000417")

Symbologies: QR (versions 1-40, levels L/M/Q/H, numeric/alphanumeric/byte),
Code 128 (sets A/B/C with automatic switching), EAN-13, EAN-8, UPC-A.

Resource safety
---------------
Every public operation is guarded against hostile or runaway input. A request
that is too heavy is refused with ``Exhausted`` (too much work) or
``Overload`` (too much memory at once); both derive from ``VegetativeError``
and from the library root ``MicrobarcodeError``. There are no fixed size caps:
the larger and stranger the request, the sooner it is refused.

Two knobs belong to the host:

    multiplier=1.0     0..1000; scales the tolerance for heavy honest work
    homeostasis=None   an external organism to account against instead of
                       the built-in one (see ``Organism`` for its four calls)

A ``Session`` shares one organism across many codes, so a runaway loop of
calls is refused as a whole.
"""

import math
import re
from types import MappingProxyType

__all__ = [
    # ошибки
    "MicrobarcodeError", "CodeError", "VegetativeError", "Exhausted", "Overload",
    # организм
    "Organism", "BuiltinOrganism",
    # сессия
    "Session", "session",
    # уровни коррекции
    "ERROR_CORRECT_L", "ERROR_CORRECT_M", "ERROR_CORRECT_Q", "ERROR_CORRECT_H",
    # оформление
    "Style",
    # типы кодов
    "Code", "QRCode", "Barcode1D", "Code128", "EAN13", "EAN8", "UPCA",
    "SHAPES", "EYE_SHAPES", "FRAME_SHAPES", "GRADIENTS",
    "ROLE_DATA", "ROLE_FINDER", "ROLE_SEPARATOR", "ROLE_TIMING",
    "ROLE_ALIGNMENT", "ROLE_FORMAT", "ROLE_VERSION", "ROLES_UNTOUCHABLE",
    # реестр
    "SYMBOLOGIES", "get",
    # прямые вызовы
    "qr", "code128", "ean13", "ean8", "upca",
    # сырой доступ
    "qr_matrix", "pattern",
]

__version__ = "1.0.0"


# ═══════════════════════════════════════════════════════════════════════════
#  ОШИБКИ
#
#  Всё, что либа бросает наружу, — подклассы MicrobarcodeError. Три
#  различимых сигнала: битый вход — вина вызывающего; выгорание — слишком
#  много работы; перегрузка — слишком много памяти разом.
#
#  ⚠ Если организм пришёл СНАРУЖИ и отказывает своим типом — его исключение
#  не заворачивается: это остановка снаружи, и говорить о ней надо на языке
#  того, кто остановил.
# ═══════════════════════════════════════════════════════════════════════════

class MicrobarcodeError(Exception):
    """Root of every exception this library raises."""


class CodeError(MicrobarcodeError, ValueError):
    """Input is malformed, or does not fit the symbology. The caller's fault."""


class VegetativeError(MicrobarcodeError):
    """Base for the refusals of the built-in organism.

    ⚠ **The message is read by whoever called the library, and that may be an
    untrusted agent.** So the text says only what is blocked and what to use
    instead. It never names the machinery behind the refusal. The diagnosis
    lives in ``operation`` and ``hormone``, where only the caller's own code
    reads it. A test walks every ``raise`` in this file to keep it so.
    """

    def __init__(self, message, operation=None, hormone=None):
        MicrobarcodeError.__init__(self, message)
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

    ⚠ Substituting this class as-is switches accounting off silently. Use
    ``BuiltinOrganism`` (the default) or supply a real one.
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
# ⚠ Запас ПЛОСКИЙ и НЕ выводится из размера входа. Холста у нас нет: честная
# работа масштабируется числом модулей, а модули дёшевы. Запас, растущий с
# размером входа, отключал бы защиту ровно там, где она нужнее.
#
# Величина выбрана того же порядка, что у внешнего организма хозяина, чтобы
# вызов вёл себя одинаково со встроенным организмом и с внешним.
_BASE_SEROTONIN = 200_000_000

# Терпимость к пиковой памяти — не «сколько в машине физически есть», а сколько
# разумно занять под строку с кодом. Полгигабайта под SVG уже дичь.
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
        # Множитель поднимает ОБА гормона — и запас серотонина, и терпимость
        # кортизола.
        self.serotonin = int(_BASE_SEROTONIN * m)
        self.ceiling = int(_BASE_CORTISOL_CEILING * m)
        self.cortisol = 0
        self.cortisol_peak = 0
        self._where = "?"

    # где мы сейчас — чтобы отказ называл операцию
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
                "%s is blocked here: the request is too large to process. Use "
                "a smaller module_px, a smaller quiet_zone, or fewer codes in "
                "one run." % self._where,
                operation=self._where, hormone="serotonin")

    def stress_magnitude(self, value, bits):
        # Разрядность считается через bit_length — он почти бесплатен, длина
        # хранится в объекте. Никакой арифметики над самим значением здесь нет:
        # именно этот метод и защищает последующую арифметику.
        try:
            width = int(value).bit_length()
        except (TypeError, ValueError, OverflowError):
            raise CodeError("expected an integer, got %r" % (value,))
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
            over = self.cortisol
            self.cortisol -= n
            raise Overload(
                "%s is blocked here: the result would be too large to build. "
                "Use a smaller module_px or a smaller quiet_zone."
                % self._where,
                operation=self._where, hormone="cortisol")

    def release(self, nbytes):
        # Кортизол ходит в ОБЕ стороны — он про пик, а не про интеграл. Ниже
        # нуля не опускается.
        n = int(nbytes)
        if n < 0:
            n = 0
        self.cortisol -= n
        if self.cortisol < 0:
            self.cortisol = 0


def _check_multiplier(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CodeError("multiplier must be a number between 0 and 1000")
    # Гейт по разрядности до перевода в float: огромное целое иначе бросило бы
    # OverflowError, а наружу уходят только исключения либы.
    if isinstance(value, int) and value.bit_length() > 64:
        raise CodeError("multiplier must be between 0 and %d" % int(_MULTIPLIER_MAX))
    m = float(value)
    if not (m == m) or m in (float("inf"), float("-inf")):
        raise CodeError("multiplier must be a finite number")
    if m < 0.0 or m > _MULTIPLIER_MAX:
        raise CodeError("multiplier must be between 0 and %d" % int(_MULTIPLIER_MAX))
    return m


# ═══════════════════════════════════════════════════════════════════════════
#  СТРАХ: наши числа. Организм — только слушатель.
#
#  ⚠ Цены написаны здесь один раз и НЕ зависят от того, чей организм слушает:
#  внешний или встроенный. Второго учёта для одного из случаев нет и быть не
#  должно.
#
#  Каждый вызов stress() — отдельное списание и отдельная проверка (проверка
#  живёт внутри организма). Компоненты не складываются в одно число заранее:
#  списал — проверил — списал — проверил.
# ═══════════════════════════════════════════════════════════════════════════

# ── упорство ───────────────────────────────────────────────────────────────
#
# Единица упорства — ОДИН КОД, не модуль и не кодовое слово: экспонента на
# атом убила бы честную работу мгновенно.
#
# Ориентиры: типично 1-10 кодов за прогон; тяжело, но честно — лист этикеток
# или партия, 10 000; точка смерти (×10) — 100 000.
#
# Порог = 10 000: честная партия не чувствует надбавку вовсе. Основание
# выведено: накопленная сумма от порога должна съесть запас около точки
# смерти. sum(b^k, k=0..m) = (b^m - 1)/(b-1) = 2e8 при m ≈ 1e5 даёт
# ln(b) ≈ 1e-4, то есть b ≈ 1.0001.
_SENSITIZE_THRESHOLD = 10_000
_SENSITIZE_BASE = 1.0001

# Заведомо смертельная сумма. Не потолок, а страж бесконечности: при
# правильной настройке до него не доходит.
_LETHAL = 1 << 62

# Атом данных стоит намного меньше единицы. Зубы живут в числе крупных
# операций и в упорстве, а не в модулях. Делитель грубый и намеренно круглый.
_ATOM_DIVISOR = 64

# Площадь заявленного холста. Мы не рендерим, но заявленный размер обязан
# пугать: даже безопасная поверхность должна отбить абсурдный запрос, который
# ей спустили сверху.
_AREA_DIVISOR = 4096

# Экспонента на сторону холста. Точки: типично 200-600 px; тяжело-честно
# ~6500 px (метровый плакат при 150 dpi); точка ~20 000 px.
# 2^(6500/2000) = 9 — даром. 2^(20000/2000) = 1024 — кусается.
# 2^(100000/2000) = 2^50 — насмерть.
_SIDE_EXP_DIVISOR = 2000.0

# Экспонента на числовой параметр. Точки для module_px: типично 4-20;
# тяжело-честно 100 (плакат); точка ~1000.
# 2^(100/10000) ≈ 1 — даром. 2^(100000/10000) = 1024. 2^(1e6/1e4) = 2^100 — смерть.
_PARAM_EXP_DIVISOR = 10000.0

# Свободная разрядность числового параметра до битового гейта. 12 бит = 4096,
# заведомо больше любого честного module_px / quiet_zone / height.
_PARAM_FREE_BITS = 12

# Свободная длина числа, пришедшего строкой, до перевода в int. Число длиннее
# двадцати цифр в наших параметрах — уже странность.
_STR_FREE_CHARS = 20

# Стена CPython на разбор длинных чисел — бэкстоп, не основная защита.
_STR_HARD_WALL = 4300

# Длина данных Code128. Типично 10-30 символов; тяжело-честно 200; точка ~2000.
_C128_FREE_CHARS = 200

# ⚠ У QR стена стоит в САМОМ ФОРМАТЕ: данные, не влезающие в версию 40, не
# кодируются физически, и это законный CodeError, а не вегетативная паника.
# Поэтому свободная длина здесь — абсолютный потолок формата (7089 цифр в
# числовом режиме на v40-L), а не потолок какого-то одного режима: честный
# максимальный числовой QR обязан проходить даром.
_QR_FREE_CHARS = 7089


def _exp2_guarded(value, divisor):
    """2 ** (value / divisor), computed safely on float with an infinity guard.

    ⚠ The exponent itself must not become the bomb: no arbitrary precision
    here, float is hardware 64-bit and O(1). The width of `value` must already
    have been paid for before this is called.
    """
    if value.bit_length() > 64:
        # Сюда доходить не должно: битовый гейт отказывает раньше. Страж стоит
        # на случай внешнего организма с пустым stress_magnitude.
        return _LETHAL
    e = float(value) / divisor
    if e > 200.0:
        return _LETHAL
    if e < 0.0:
        return 0
    return int(2.0 ** e)


def _sensitize(n):
    """Persistence surcharge for the n-th code in this process."""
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

    One instance per process: a single call, or a whole session. It is never
    attached to a long-lived object.
    """

    __slots__ = ("org", "codes", "_builtin")

    def __init__(self, organism=None, multiplier=1.0):
        if organism is None:
            self._builtin = True
            self.org = BuiltinOrganism(multiplier)
        else:
            # ⚠ Организм пришёл снаружи — тратим на НЁМ. Заплатить в свой
            # встроенный вместо переданного значит молча обойти учёт хозяина.
            self._builtin = False
            self.org = organism
            _check_multiplier(multiplier)
        self.codes = 0

    # ── где мы (чтобы отказ называл операцию) ─────────────────────────────
    def at(self, where):
        if self._builtin:
            self.org._at(where)

    # ── серотонин ─────────────────────────────────────────────────────────
    def tick(self):
        """Floor of one: being asked at all is never free."""
        self.org.stress(1)

    def stress(self, amount):
        """One fright, one check. Never negative.

        The estimate is coarse and errs high; nothing is ever given back.
        """
        if amount is None:
            return
        if amount < 0:
            amount = 0
        self.org.stress(int(amount))

    def magnitude(self, value, bits):
        self.org.stress_magnitude(value, bits)

    def new_code(self):
        """A whole code is the unit of persistence."""
        self.codes += 1
        self.org.stress(1)
        self.org.stress(_sensitize(self.codes))

    def batch(self, atoms):
        """Coarse charge for a predictable run of atomic work.

        Charged whole, ahead of the loop, so the hot loop itself runs without
        checks. The atom costs far less than one.
        """
        self.org.stress(1)
        self.org.stress(int(atoms) // _ATOM_DIVISOR)

    # ── кортизол ──────────────────────────────────────────────────────────
    def charge(self, nbytes):
        self.org.charge(nbytes)

    def release(self, nbytes):
        self.org.release(nbytes)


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


# ── лестницы на числовые параметры ────────────────────────────────────────
#
# ⚠ Порядок ступеней не косметический. Дешёвые структурные гейты идут первыми
# и ДЕЛАЮТ ЗАКОННОЙ последующую точную арифметику. `module_px = 10**100000`
# отказывает на битовом гейте, не дойдя ни до умножения, ни до float().

def _gate_int(fear, value, name, free_bits=_PARAM_FREE_BITS,
              exp_divisor=_PARAM_EXP_DIVISOR, minimum=0, allow_none=False):
    """Charge for, validate and return an integer parameter from the caller.

    This is where an attack by sheer magnitude lands: long numbers arrive
    through the public parameters, not through fixed-width fields.
    """
    if value is None and allow_none:
        fear.tick()
        return None

    fear.tick()                                   # попросили — уже не даром

    if isinstance(value, str):
        # ⚠ int("огромная строка цифр") сам по себе квадратичен — разбор уже
        # бомба, ДО всякого bit_length. Гейтим по длине текста.
        n = len(value)
        fear.stress(max(n - _STR_FREE_CHARS, 0) ** 5)
        if n > _STR_HARD_WALL:
            raise CodeError("%s: number is absurdly long" % name)
        try:
            value = int(value, 10)
        except ValueError:
            raise CodeError("%s must be an integer, got %r" % (name, value))

    if isinstance(value, bool) or not isinstance(value, int):
        raise CodeError("%s must be an integer, got %r" % (name, type(value).__name__))

    # Гейт по разрядности через организм.
    fear.magnitude(value, free_bits)
    # И свой, поверх: внешний организм вправе сделать stress_magnitude пустым,
    # и тогда наш остаётся единственным. Перекрытие страховок, а не ошибка.
    fear.stress(max(value.bit_length() - free_bits, 0) ** 2)

    if value < minimum:
        raise CodeError("%s must be >= %d, got %d" % (name, minimum, value))

    # Только теперь, когда разрядность оплачена, float безопасен.
    fear.stress(_exp2_guarded(value, exp_divisor))
    return value


def _gate_text(fear, value, name, free_chars):
    """Charge for and validate a text payload."""
    fear.tick()
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            raise CodeError("%s: bytes are not valid UTF-8" % name)
    if not isinstance(value, str):
        raise CodeError("%s must be str or bytes, got %s" % (name, type(value).__name__))
    n = len(value)
    # Линейная честная цена символа — грубо, батчем.
    fear.stress(n // _ATOM_DIVISOR + 1)
    # И зубы за длину сверх нормы самой операции.
    fear.stress(max(n - free_chars, 0) ** 3)
    return value


# ═══════════════════════════════════════════════════════════════════════════
#  ЦВЕТ И КОНТРАСТ
#
#  ⚠ Сканер читает ЯРКОСТЬ, а не цвет: изображение сначала бинаризуется, и
#  только потом ищутся узоры. Поэтому красивый низкоконтрастный код не
#  «читается хуже» — он не читается вовсе. Контраст здесь такой же инвариант,
#  как целые координаты.
#
#  Именованные цвета берутся по таблице, а неизвестное имя отвергается: у
#  цвета, который мы не умеем разобрать, контраст проверить нельзя, а пускать
#  непроверенный в код нельзя тем более.
# ═══════════════════════════════════════════════════════════════════════════

_COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|[a-zA-Z]{3,20})$")

_NAMED_COLORS = MappingProxyType({
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "lime": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "cyan": (0, 255, 255), "aqua": (0, 255, 255), "magenta": (255, 0, 255),
    "fuchsia": (255, 0, 255), "silver": (192, 192, 192), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "maroon": (128, 0, 0), "olive": (128, 128, 0),
    "green": (0, 128, 0), "purple": (128, 0, 128), "teal": (0, 128, 128),
    "navy": (0, 0, 128), "orange": (255, 165, 0), "pink": (255, 192, 203),
    "brown": (165, 42, 42), "gold": (255, 215, 0), "indigo": (75, 0, 130),
    "violet": (238, 130, 238), "crimson": (220, 20, 60), "salmon": (250, 128, 114),
    "coral": (255, 127, 80), "tomato": (255, 99, 71), "orchid": (218, 112, 214),
    "khaki": (240, 230, 140), "beige": (245, 245, 220), "ivory": (255, 255, 240),
    "lavender": (230, 230, 250), "turquoise": (64, 224, 208),
    "darkblue": (0, 0, 139), "darkred": (139, 0, 0), "darkgreen": (0, 100, 0),
    "darkcyan": (0, 139, 139), "darkorange": (255, 140, 0),
    "darkviolet": (148, 0, 211), "darkslategray": (47, 79, 79),
    "midnightblue": (25, 25, 112), "steelblue": (70, 130, 180),
    "royalblue": (65, 105, 225), "seagreen": (46, 139, 87),
    "forestgreen": (34, 139, 34), "whitesmoke": (245, 245, 245),
    "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
    "dimgray": (105, 105, 105), "dimgrey": (105, 105, 105),
})

# Контраст по формуле WCAG 2.x: минимум 4:1, цель 4.5:1.
#
# ⚠ 4:1 — не предел декодирования: в идеальном цифровом рендере код читается
# и при 1.23:1. Это запас примерно в 3.3 раза на печать, блики, дешёвую камеру
# и износ. Запас намеренный: пересолить здесь дёшево, недосолить — нет.
_CONTRAST_MIN = 4.0


def _parse_color(value, name):
    """Colour string -> (r, g, b). Anything unparseable is refused."""
    v = value.strip()
    if not _COLOR_RE.match(v):
        raise CodeError(
            "%s must be #rgb, #rrggbb or a known colour name, got %r" % (name, value))
    if v.startswith("#"):
        h = v[1:]
        if len(h) == 3:
            h = h[0] * 2 + h[1] * 2 + h[2] * 2
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    rgb = _NAMED_COLORS.get(v.lower())
    if rgb is None:
        raise CodeError(
            "%s: colour name %r is not in the known table, so its contrast "
            "cannot be checked. Give it as #rrggbb instead." % (name, value))
    return rgb


def _relative_luminance(rgb):
    """WCAG relative luminance of an sRGB triple."""
    out = []
    for c in rgb:
        c = c / 255.0
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def _contrast_ratio(a, b):
    la, lb = _relative_luminance(a), _relative_luminance(b)
    if la < lb:
        la, lb = lb, la
    return (la + 0.05) / (lb + 0.05)


def _require_contrast(dark, light, what, allow_inverted=False):
    """Refuse a colour pair a scanner would not be able to binarise."""
    dl, ll = _relative_luminance(dark), _relative_luminance(light)
    if dl >= ll and not allow_inverted:
        raise CodeError(
            "%s: the code must be darker than its background. A scanner "
            "binarises the image before it looks for anything, and light-on-dark "
            "is not read by a large part of the device fleet. Pass "
            "inverted=True if you accept that." % what)
    ratio = _contrast_ratio(dark, light)
    if ratio < _CONTRAST_MIN:
        raise CodeError(
            "%s: contrast is %.1f:1, below the %.0f:1 minimum. Below it the code "
            "does not scan worse -- it does not scan at all."
            % (what, ratio, _CONTRAST_MIN))
    return ratio


def _refuse_laser_invisible(rgb, what):
    """A red bar is invisible to a red-laser scanner. Linear codes only."""
    r, g, b = rgb
    if r > 110 and r > g * 2 and r > b * 2:
        raise CodeError(
            "%s: red bars are invisible to red-laser scanners, which is most "
            "retail hardware. Use a dark neutral or a blue-green." % what)


def _gate_color(fear, value, name):
    fear.tick()
    if not isinstance(value, str):
        raise CodeError("%s must be a colour string" % name)
    v = value.strip()
    fear.stress(max(len(v) - 24, 0) ** 3)
    _parse_color(v, name)
    return v


# ═══════════════════════════════════════════════════════════════════════════
#  GF(256) И РИД-СОЛОМОН
#
#  По ISO/IEC 18004:2015, 7.5.2: арифметика в поле GF(2^8) по модулю
#  x^8 + x^4 + x^3 + x^2 + 1, примитивный элемент a = 2. Порождающий многочлен
#  блока из n кодовых слов коррекции: g(x) = (x - a^0)(x - a^1)...(x - a^(n-1)).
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


def _rs_generator(degree):
    """g(x) of the given degree, coefficients highest power first, monic."""
    poly = [1]
    for k in range(degree):
        root = _GF_EXP[k]
        grown = poly + [0]                     # poly * x
        for i, c in enumerate(poly):
            grown[i + 1] ^= _gf_mul(c, root)   # минус в GF(2^8) — тот же xor
        poly = grown
    return tuple(poly)


def _rs_ecc(data, generator):
    """Error-correction codewords: remainder of data(x) * x^n divided by g(x)."""
    n = len(generator) - 1
    work = list(data) + [0] * n
    for i in range(len(data)):
        lead = work[i]
        if not lead:
            continue
        shift = _GF_LOG[lead]
        for j in range(1, n + 1):
            g = generator[j]
            if g:
                work[i + j] ^= _GF_EXP[shift + _GF_LOG[g]]
    return work[len(data):]


# ═══════════════════════════════════════════════════════════════════════════
#  ТАБЛИЦЫ QR
# ═══════════════════════════════════════════════════════════════════════════

ERROR_CORRECT_L = "L"
ERROR_CORRECT_M = "M"
ERROR_CORRECT_Q = "Q"
ERROR_CORRECT_H = "H"

_ECC_LEVELS = ("L", "M", "Q", "H")

# Индикатор уровня в слове формата: ISO/IEC 18004:2015, таблица 12.
_ECC_FORMAT_BITS = MappingProxyType({"L": 1, "M": 0, "Q": 3, "H": 2})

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
_ALNUM_INDEX = MappingProxyType({c: i for i, c in enumerate(_ALNUM_CHARSET)})

_MODE_NUMERIC = "numeric"
_MODE_ALNUM = "alphanumeric"
_MODE_BYTE = "byte"

# Индикаторы режима и длины счётчика символов: ISO/IEC 18004:2015,
# таблицы 2 и 3. Счётчик зависит от группы версий 1-9, 10-26, 27-40.
_MODE_INDICATOR = MappingProxyType({_MODE_NUMERIC: 1, _MODE_ALNUM: 2, _MODE_BYTE: 4})
_MODE_COUNT_BITS = MappingProxyType({
    _MODE_NUMERIC: (10, 12, 14),
    _MODE_ALNUM: (9, 11, 13),
    _MODE_BYTE: (8, 16, 16),
})


def _ec_structure(version, ecc):
    """(error-correction codewords per block, number of blocks)."""
    return _EC_STRUCTURE[version][_ECC_LEVELS.index(ecc)]


def _ec_codewords(version, ecc):
    per_block, blocks = _ec_structure(version, ecc)
    return per_block * blocks


def _count_bits(mode, version):
    if version <= 9:
        group = 0
    elif version <= 26:
        group = 1
    else:
        group = 2
    return _MODE_COUNT_BITS[mode][group]


def _qr_size(version):
    return 4 * version + 17


def _qr_data_modules(version):
    """Modules left for codewords once every function pattern is placed.

    Counted from the layout of the symbol (ISO/IEC 18004:2015, 6.3): three
    finders with their separators take 8x8 each; the timing lines run between
    the separators; each alignment pattern takes 5x5, except that those whose
    centre lies on row or column 6 share five modules with a timing line;
    format information takes 2x15 plus the dark module; version information,
    from version 7, takes 2x18.
    """
    size = _qr_size(version)
    centres = _ALIGNMENT_CENTRES[version]
    k = len(centres)
    alignments = k * k - 3 if k else 0
    on_timing = 2 * (k - 2) if k > 2 else 0
    taken = 3 * 64
    taken += 2 * (size - 16)
    taken += 25 * alignments - 5 * on_timing
    taken += 2 * 15 + 1
    if version >= 7:
        taken += 2 * 18
    return size * size - taken


def _qr_total_codewords(version):
    return _qr_data_modules(version) // 8


def _qr_data_codewords(version, ecc):
    return _qr_total_codewords(version) - _ec_codewords(version, ecc)


# Порождающие многочлены строятся один раз при импорте и дальше только
# читаются: изменяемого общего состояния у модуля нет.
_RS_GENERATORS = MappingProxyType({
    n: _rs_generator(n)
    for n in sorted({row[i][0] for row in _EC_STRUCTURE.values() for i in range(4)})
})


# ═══════════════════════════════════════════════════════════════════════════
#  БИТОВЫЙ БУФЕР
# ═══════════════════════════════════════════════════════════════════════════

class _Bits(object):
    __slots__ = ("bits",)

    def __init__(self):
        self.bits = []

    def append(self, value, width):
        b = self.bits
        for i in range(width - 1, -1, -1):
            b.append((value >> i) & 1)

    def __len__(self):
        return len(self.bits)

    def to_bytes(self):
        out = bytearray()
        b = self.bits
        for start in range(0, len(b), 8):
            byte = 0
            for bit in b[start:start + 8]:
                byte = (byte << 1) | bit
            byte <<= 8 - len(b[start:start + 8])
            out.append(byte)
        return out


# ═══════════════════════════════════════════════════════════════════════════
#  КОДЕК QR
# ═══════════════════════════════════════════════════════════════════════════

def _qr_pick_mode(text):
    """The cheapest mode that can carry this text."""
    if text.isdigit() and text.isascii():
        return _MODE_NUMERIC
    for ch in text:
        if ch not in _ALNUM_INDEX:
            return _MODE_BYTE
    return _MODE_ALNUM


class QRSegments:
    """Ordered QR data chunks, with python-qrcode's per-add_data split threshold."""
    def __init__(self, chunks, *, homeostasis=None):
        fear = _Fear(homeostasis)
        segments = []
        for raw, minimum in chunks:
            if not isinstance(raw, (str, bytes)):
                raise CodeError("QR chunk must be text or bytes")
            minimum = _gate_int(fear, minimum, "optimize", minimum=0)
            fear.stress(len(raw) + 1)
            data = raw.encode("utf-8") if isinstance(raw, str) else raw
            if not minimum or len(data) <= minimum:
                mode = _qr_pick_mode(data.decode("latin1"))
                segments.append((data if mode == _MODE_BYTE else data.decode("ascii"), mode))
                continue
            offset = 0
            for match in re.finditer(rb"[0-9]+", data):
                if match.end() - match.start() < minimum:
                    continue
                self._alphanumeric(segments, data[offset:match.start()], minimum)
                segments.append((match.group().decode("ascii"), _MODE_NUMERIC))
                offset = match.end()
            self._alphanumeric(segments, data[offset:], minimum)
        self.parts = tuple(segments)

    @staticmethod
    def _alphanumeric(segments, data, minimum):
        offset = 0
        for match in re.finditer(rb"[0-9A-Z $%*+./:\-]+", data):
            if match.end() - match.start() < minimum:
                continue
            if offset < match.start():
                segments.append((data[offset:match.start()], _MODE_BYTE))
            segments.append((match.group().decode("ascii"), _MODE_ALNUM))
            offset = match.end()
        if offset < len(data):
            segments.append((data[offset:], _MODE_BYTE))

    def __len__(self):
        return sum(len(payload) for payload, _ in self.parts)


def _qr_payload_bits(data, mode, version):
    """Bit count of the payload in this mode at this version group.

    Segment lengths by ISO/IEC 18004:2015, 7.4.3-7.4.5: digits go in groups of
    three (10 bits; a tail of two takes 7, of one 4), alphanumeric characters
    in pairs (11 bits; a lone tail 6), bytes 8 each.
    """
    if isinstance(data, QRSegments):
        return sum(_qr_payload_bits(part, kind, version) for part, kind in data.parts)
    n = len(data)
    header = 4 + _count_bits(mode, version)
    if mode == _MODE_NUMERIC:
        return header + 10 * (n // 3) + (0, 4, 7)[n % 3]
    if mode == _MODE_ALNUM:
        return header + 11 * (n // 2) + 6 * (n % 2)
    return header + 8 * n                       # в байтовом режиме data уже bytes


def _qr_encode_payload(bits, data, mode, version):
    bits.append(_MODE_INDICATOR[mode], 4)
    bits.append(len(data), _count_bits(mode, version))
    if mode == _MODE_BYTE:
        for b in data:
            bits.append(b, 8)
    elif mode == _MODE_NUMERIC:
        for start in range(0, len(data), 3):
            group = data[start:start + 3]
            bits.append(int(group), (0, 4, 7, 10)[len(group)])
    else:
        for start in range(0, len(data), 2):
            pair = data[start:start + 2]
            if len(pair) == 2:
                bits.append(_ALNUM_INDEX[pair[0]] * 45 + _ALNUM_INDEX[pair[1]], 11)
            else:
                bits.append(_ALNUM_INDEX[pair], 6)


def _qr_choose_version(payload, mode, ecc, wanted):
    if wanted is not None:
        capacity = _qr_data_codewords(wanted, ecc) * 8
        if _qr_payload_bits(payload, mode, wanted) > capacity:
            raise CodeError(
                "data does not fit QR version %d at level %s: needs %d bits, "
                "capacity is %d" % (wanted, ecc,
                                    _qr_payload_bits(payload, mode, wanted), capacity))
        return wanted
    for v in range(1, 41):
        if _qr_payload_bits(payload, mode, v) <= _qr_data_codewords(v, ecc) * 8:
            return v
    raise CodeError(
        "data is too long for any QR version at level %s (%d units of payload). "
        "Use a lower error-correction level or split the data." % (ecc, len(payload)))


# Заполняющие кодовые слова: ISO/IEC 18004:2015, 7.4.10, чередуются.
_PAD_CODEWORDS = (0b11101100, 0b00010001)


def _qr_make_codewords(payload, mode, version, ecc, fear):
    """The final codeword sequence: data, split into blocks, interleaved."""
    capacity = _qr_data_codewords(version, ecc) * 8
    bits = _Bits()
    segments = payload.parts if isinstance(payload, QRSegments) else ((payload, mode),)
    for part, kind in segments:
        _qr_encode_payload(bits, part, kind, version)

    bits.append(0, min(4, capacity - len(bits)))       # терминатор
    bits.append(0, (8 - len(bits) % 8) % 8)            # до границы байта
    turn = 0
    while len(bits) < capacity:
        bits.append(_PAD_CODEWORDS[turn % 2], 8)
        turn += 1
    data = bits.to_bytes()

    per_block, nblocks = _ec_structure(version, ecc)
    # Блоки двух длин (ISO/IEC 18004:2015, 7.5.2): короткие идут первыми,
    # длинные на одно слово данных больше.
    short_len = len(data) // nblocks
    long_count = len(data) % nblocks
    short_count = nblocks - long_count

    fear.batch(nblocks * per_block * short_len)        # Рид-Соломон, батчем

    generator = _RS_GENERATORS[per_block]
    data_blocks = []
    ecc_blocks = []
    pos = 0
    for index in range(nblocks):
        length = short_len + (1 if index >= short_count else 0)
        block = data[pos:pos + length]
        pos += length
        data_blocks.append(block)
        ecc_blocks.append(_rs_ecc(block, generator))

    # Чередование (ISO/IEC 18004:2015, 7.6): по слову из каждого блока по
    # очереди, сначала данные, затем коррекция.
    out = bytearray()
    for i in range(short_len + 1):
        for block in data_blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(per_block):
        for block in ecc_blocks:
            out.append(block[i])
    if len(out) != _qr_total_codewords(version):
        raise CodeError("internal error: codeword count mismatch")
    return bytes(out)


# ── раскладка матрицы ──────────────────────────────────────────────────────

def _qr_place_finder(modules, functions, roles, size, left, top):
    """A finder (7x7: dark ring, light ring, dark 3x3 core) with its separator.

    ISO/IEC 18004:2015, 6.3.3 and 6.3.4. The separator is the one-module light
    band around the finder, clipped where the finder touches the symbol edge.
    """
    for row in range(top - 1, top + 8):
        for col in range(left - 1, left + 8):
            if not (0 <= row < size and 0 <= col < size):
                continue
            functions[row][col] = True
            r, c = row - top, col - left
            if 0 <= r <= 6 and 0 <= c <= 6:
                depth = min(r, c, 6 - r, 6 - c)      # 0 — внешнее кольцо
                modules[row][col] = depth != 1
                roles[row][col] = ROLE_FINDER
            else:
                modules[row][col] = False
                roles[row][col] = ROLE_SEPARATOR


def _qr_place_alignment(modules, functions, roles, centre_row, centre_col):
    """An alignment pattern (5x5: dark ring, light ring, dark centre), 6.3.6."""
    for row in range(centre_row - 2, centre_row + 3):
        for col in range(centre_col - 2, centre_col + 3):
            ring = max(abs(row - centre_row), abs(col - centre_col))
            functions[row][col] = True
            modules[row][col] = ring in (0, 2)
            roles[row][col] = ROLE_ALIGNMENT


# ═══════════════════════════════════════════════════════════════════════════
#  КАРТА РОЛЕЙ
#
#  ⚠ Кодек отдаёт ДВЕ сетки: цвета модулей и их роли. Без ролей нельзя ни
#  стилизовать глаза, ни защитить служебные узоры от окна под логотип,
#  а накрытый искатель убивает код независимо от запаса коррекции: сканер
#  просто не находит символ.
# ═══════════════════════════════════════════════════════════════════════════

ROLE_DATA = 0
ROLE_FINDER = 1
ROLE_SEPARATOR = 2
ROLE_TIMING = 3
ROLE_ALIGNMENT = 4
ROLE_FORMAT = 5
ROLE_VERSION = 6

# Роли, которые не смеет тронуть ни одна красивость.
ROLES_UNTOUCHABLE = frozenset((ROLE_FINDER, ROLE_SEPARATOR, ROLE_TIMING,
                               ROLE_ALIGNMENT, ROLE_FORMAT, ROLE_VERSION))


def _qr_format_cells(size):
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


def _qr_version_cells(size):
    """The thirty-six version cells as (col, row, bit), both copies.

    ISO/IEC 18004:2015, 7.10, figure 27. A 6x3 block above the bottom-left
    finder and its transpose left of the top-right finder; bit 0 is the least
    significant and runs across the short side first.
    """
    cells = []
    for along in range(6):
        for across in range(3):
            bit = along * 3 + across
            cells.append((along, size - 11 + across, bit))     # нижний левый
            cells.append((size - 11 + across, along, bit))     # верхний правый
    return cells


def _bch_word(data, data_bits, generator):
    """data followed by its BCH remainder over GF(2), as one integer."""
    degree = generator.bit_length() - 1
    remainder = data << degree
    for shift in range(data_bits - 1, -1, -1):
        if (remainder >> (shift + degree)) & 1:
            remainder ^= generator << shift
    return (data << degree) | remainder


# Слово формата: BCH(15,5), G(x) = x^10+x^8+x^5+x^4+x^2+x+1, затем XOR с
# маской 101010000010010 — ISO/IEC 18004:2015, 7.9.1 и приложение C.
_FORMAT_GENERATOR = 0b10100110111
_FORMAT_XOR = 0b101010000010010

# Слово версии: BCH(18,6), G(x) = x^12+x^11+x^10+x^9+x^8+x^5+x^2+1 —
# ISO/IEC 18004:2015, 7.10 и приложение D.
_VERSION_GENERATOR = 0b1111100100101


def _qr_format_word(ecc, mask):
    return _bch_word(_ECC_FORMAT_BITS[ecc] << 3 | mask, 5,
                     _FORMAT_GENERATOR) ^ _FORMAT_XOR


def _qr_version_word(version):
    return _bch_word(version, 6, _VERSION_GENERATOR)


def _qr_reserve_format(modules, functions, size):
    """Mark the format area as function modules, leaving it light.

    ⚠ The format information must NOT be present while the masks are being
    scored -- ISO/IEC 18004:2015, 7.8.3. Drawing it early quietly shifts every
    penalty and the chosen mask stops matching the standard's procedure.
    """
    for col, row, _ in _qr_format_cells(size):
        functions[row][col] = True
        modules[row][col] = False
    # Тёмный модуль ставится вместе с форматом, то есть после скоринга.
    functions[size - 8][8] = True
    modules[size - 8][8] = False


def _qr_draw_format(modules, functions, size, ecc, mask):
    word = _qr_format_word(ecc, mask)
    for col, row, bit in _qr_format_cells(size):
        functions[row][col] = True
        modules[row][col] = (word >> bit) & 1 == 1
    functions[size - 8][8] = True
    modules[size - 8][8] = True                 # тёмный модуль, 6.9


def _qr_reserve_version(modules, functions, size, version):
    """Reserve the version area, light. Same reason as the format area."""
    if version < 7:
        return
    for col, row, _ in _qr_version_cells(size):
        functions[row][col] = True
        modules[row][col] = False


def _qr_draw_version(modules, functions, size, version):
    if version < 7:
        return
    word = _qr_version_word(version)
    for col, row, bit in _qr_version_cells(size):
        functions[row][col] = True
        modules[row][col] = (word >> bit) & 1 == 1


def _qr_build_function_patterns(modules, functions, size, version, ecc, roles=None):
    if roles is None:
        roles = [[ROLE_DATA] * size for _ in range(size)]
    # Линии синхронизации: строка 6 и столбец 6, тёмные на чётных позициях.
    for k in range(size):
        for row, col in ((6, k), (k, 6)):
            functions[row][col] = True
            modules[row][col] = k % 2 == 0
            roles[row][col] = ROLE_TIMING

    _qr_place_finder(modules, functions, roles, size, 0, 0)
    _qr_place_finder(modules, functions, roles, size, size - 7, 0)
    _qr_place_finder(modules, functions, roles, size, 0, size - 7)

    centres = _ALIGNMENT_CENTRES[version]
    last = len(centres) - 1
    for i, row in enumerate(centres):
        for j, col in enumerate(centres):
            if (i, j) in ((0, 0), (0, last), (last, 0)):
                continue                        # там стоят искатели
            _qr_place_alignment(modules, functions, roles, row, col)

    _qr_reserve_format(modules, functions, size)
    _qr_reserve_version(modules, functions, size, version)
    for col, row, _ in _qr_format_cells(size):
        roles[row][col] = ROLE_FORMAT
    roles[size - 8][8] = ROLE_FORMAT
    if version >= 7:
        for col, row, _ in _qr_version_cells(size):
            roles[row][col] = ROLE_VERSION
    return roles


def _qr_draw_codewords(modules, functions, size, data):
    """Place the codeword bits, ISO/IEC 18004:2015, 7.7.3.

    Two-module-wide columns from the right edge, alternately upwards and
    downwards; inside a column the right module comes before the left one.
    Column 6 is the vertical timing line and is skipped as a whole. Function
    modules are stepped over; cells left at the end are remainder bits, light.
    """
    total = len(data) * 8
    k = 0
    right = size - 1
    upward = True
    while right > 0:
        if right == 6:
            right = 5
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for col in (right, right - 1):
                if functions[row][col] or k >= total:
                    continue
                modules[row][col] = (data[k // 8] >> (7 - k % 8)) & 1 == 1
                k += 1
        upward = not upward
        right -= 2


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


def _qr_apply_mask(modules, functions, size, mask):
    """XOR the mask over every non-function module. Applying twice undoes it."""
    for i in range(size):
        row = modules[i]
        frow = functions[i]
        for j in range(size):
            if not frow[j] and _mask_hits(mask, i, j):
                row[j] = not row[j]


# Веса штрафов при выборе маски: ISO/IEC 18004:2015, 7.8.3, таблица 11.
_N1, _N2, _N3, _N4 = 3, 3, 40, 10

# Узор 1:1:3:1:1 (тёмный:светлый:тёмный:светлый:тёмный) — семь модулей.
_N3_PATTERN = bytes((1, 0, 1, 1, 1, 0, 1))


def _n3_occurrences(seq):
    """Rule N3 (penalty 40 per hit), ISO/IEC 18004 7.8.3 Table 11 row 4.

    Find every occurrence of the 1:1:3:1:1 dark-light pattern in a linear
    sequence (one row or one column). An occurrence scores if at least four
    consecutive light modules flank it on either side.

    ⚠ Modules past the end of the symbol are light by definition -- the quiet
    zone is white -- so a pattern touching the edge satisfies the flanking
    condition for free. A window search that demands all eleven modules inside
    the matrix misses those, and the chosen mask then departs from the standard's
    procedure.
    """
    total = 0
    start = 0
    while True:
        pos = seq.find(_N3_PATTERN, start)
        if pos < 0:
            break
        # Левое поле: до четырёх модулей перед узором. В первых четырёх
        # позициях недостающее слева лежит ЗА символом, то есть светлое.
        left = seq[max(0, pos - 4):pos]
        # Правое поле: до четырёх модулей после узора шириной семь.
        right = seq[pos + 7:pos + 11]
        if not any(left) or not any(right):
            total += _N3
            start = pos + 7
        else:
            # ⚠ Шаг на единицу, а не на длину узора: сам с собой этот узор
            # накладывается начиная со сдвига 4, так что перескок на 7 мог бы
            # проглотить вхождение. Проверено перебором сдвигов.
            start = pos + 1
    return total


def _qr_penalty(modules, size):
    """The four penalty rules of ISO/IEC 18004, 7.8.3 Table 11."""
    score_n1 = 0
    score_n2 = 0
    score_n3 = 0
    dark = 0
    last_row = None
    column = bytearray(size)
    rng = range(size)

    for i in rng:
        row = bytearray(1 if v else 0 for v in modules[i])
        row_prev = -1
        col_prev = -1
        run_row = 0
        run_col = 0
        for j in rng:
            rb = row[j]
            cb = 1 if modules[j][i] else 0
            column[j] = cb
            dark += rb
            # N1 по строке
            if rb == row_prev:
                run_row += 1
            else:
                if run_row >= 5:
                    score_n1 += run_row - 2
                run_row = 1
            # N1 по столбцу
            if cb == col_prev:
                run_col += 1
            else:
                if run_col >= 5:
                    score_n1 += run_col - 2
                run_col = 1
            # N2: блок 2x2
            if last_row is not None and j and \
                    rb == row_prev == last_row[j] == last_row[j - 1]:
                score_n2 += _N2
            row_prev = rb
            col_prev = cb
        if run_row >= 5:
            score_n1 += run_row - 2
        if run_col >= 5:
            score_n1 += run_col - 2
        score_n3 += _n3_occurrences(bytes(row))
        score_n3 += _n3_occurrences(bytes(column))
        last_row = row

    percent = dark * 100.0 / (size * size)
    score_n4 = _N4 * int(abs(percent - 50) / 5)
    return score_n1 + score_n2 + score_n3 + score_n4


def _qr_roles_for(version, ecc, fear):
    """The role map alone, without encoding anything. Used to vet a logo."""
    size = version * 4 + 17
    fear.batch(size * size)
    modules = [[False] * size for _ in range(size)]
    functions = [[False] * size for _ in range(size)]
    return _qr_build_function_patterns(modules, functions, size, version, ecc)


def _qr_build_matrix(payload, mode, version, ecc, mask, fear):
    size = version * 4 + 17
    modules = [[False] * size for _ in range(size)]
    functions = [[False] * size for _ in range(size)]
    roles = [[ROLE_DATA] * size for _ in range(size)]

    fear.batch(size * size)                        # раскладка функциональных узоров
    _qr_build_function_patterns(modules, functions, size, version, ecc, roles)

    codewords = _qr_make_codewords(payload, mode, version, ecc, fear)

    fear.batch(size * size)                        # зигзаг
    _qr_draw_codewords(modules, functions, size, codewords)

    if mask is None:
        best = None
        best_penalty = None
        for m in range(8):
            # ⚠ Восемь масок со скорингом — самая тяжёлая часть QR. Заряд
            # батчем ПЕРЕД проходом, внутри прохода проверок нет.
            fear.batch(size * size * 2)
            _qr_apply_mask(modules, functions, size, m)
            p = _qr_penalty(modules, size)
            if best_penalty is None or p < best_penalty:
                best_penalty = p
                best = m
            _qr_apply_mask(modules, functions, size, m)   # маска обратима
        mask = best
    else:
        fear.batch(size * size)

    _qr_apply_mask(modules, functions, size, mask)
    _qr_draw_format(modules, functions, size, ecc, mask)
    _qr_draw_version(modules, functions, size, version)
    return modules, mask, roles


# ═══════════════════════════════════════════════════════════════════════════
#  ТАБЛИЦЫ ОДНОМЕРНЫХ КОДОВ
# ═══════════════════════════════════════════════════════════════════════════

# Code 128: ширины полос и пробелов (в модулях, начиная с полосы) для значений
# 0..106 — ISO/IEC 15417:2007, таблица 1. Последний — STOP, семь элементов.
_C128_PATTERNS = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213",
    "122312", "132212", "221213", "221312", "231212", "112232", "122132",
    "122231", "113222", "123122", "123221", "223211", "221132", "221231",
    "213212", "223112", "312131", "311222", "321122", "321221", "312212",
    "322112", "322211", "212123", "212321", "232121", "111323", "131123",
    "131321", "112313", "132113", "132311", "211313", "231113", "231311",
    "112133", "112331", "132131", "113123", "113321", "133121", "313121",
    "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111",
    "111224", "111422", "121124", "121421", "141122", "141221", "112214",
    "112412", "122114", "122411", "142112", "142211", "241211", "221114",
    "413111", "241112", "134111", "111242", "121142", "121241", "114212",
    "124112", "124211", "411212", "421112", "421211", "212141", "214121",
    "412121", "111143", "111341", "131141", "114113", "114311", "411113",
    "411311", "113141", "114131", "311141", "411131", "211412", "211214",
    "211232", "2331112",
)

# Служебные значения Code 128: ISO/IEC 15417:2007, таблица 1 и раздел 4.3.
_C128_START_A = 103
_C128_START_B = 104
_C128_START_C = 105
_C128_STOP = 106
_C128_CODE_A_FROM_B = 101
_C128_CODE_A_FROM_C = 101
_C128_CODE_B_FROM_A = 100
_C128_CODE_B_FROM_C = 100
_C128_CODE_C = 99

# Наборы знаков EAN/UPC (L, G, R) и чётность первой цифры EAN-13:
# ISO/IEC 15420:2009, таблицы 1 и 2. Каждая цифра — семь модулей.
_EAN_L = ("0001101", "0011001", "0010011", "0111101", "0100011",
          "0110001", "0101111", "0111011", "0110111", "0001011")
_EAN_G = ("0100111", "0110011", "0011011", "0100001", "0011101",
          "0111001", "0000101", "0010001", "0001001", "0010111")
_EAN_R = ("1110010", "1100110", "1101100", "1000010", "1011100",
          "1001110", "1010000", "1000100", "1001000", "1110100")

_EAN13_PARITY = ("LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
                 "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL")

_EAN8_PARITY = "LLLL"


def _ean_checksum(digits):
    """Modulo-10 check digit for EAN/UPC (ISO/IEC 15420:2009, annex B)."""
    total = 0
    # Веса чередуются 3,1,3,1... справа налево от последней цифры данных.
    for i, ch in enumerate(reversed(digits)):
        total += int(ch) * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10


def _c128_checksum(values):
    """Modulo-103 symbol check character, ISO/IEC 15417:2007, 4.7.2."""
    total = values[0]
    for i, v in enumerate(values[1:], start=1):
        total += i * v
    return total % 103


def _c128_values(text):
    """Encode text into Code 128 code values with automatic set switching."""
    n = len(text)
    for ch in text:
        if ord(ch) > 127:
            raise CodeError(
                "Code 128 carries ASCII only; %r is outside it" % ch)

    def digits_from(i):
        k = 0
        while i + k < n and text[i + k].isdigit():
            k += 1
        return k

    def needs_a(i):
        return ord(text[i]) < 32

    values = []
    # выбор стартового набора
    run = digits_from(0)
    if run >= 4 and (run % 2 == 0 or run > 4):
        mode = "C"
        values.append(_C128_START_C)
    elif n and needs_a(0):
        mode = "A"
        values.append(_C128_START_A)
    else:
        mode = "B"
        values.append(_C128_START_B)

    i = 0
    while i < n:
        if mode == "C":
            run = digits_from(i)
            if run >= 2:
                values.append(int(text[i:i + 2]))
                i += 2
                continue
            # выходим из C
            if i < n and needs_a(i):
                mode = "A"
                values.append(_C128_CODE_A_FROM_C)
            else:
                mode = "B"
                values.append(_C128_CODE_B_FROM_C)
            continue

        run = digits_from(i)
        # переключаемся в C только на достаточно длинном чётном прогоне
        if run >= 6 or (run >= 4 and i + run == n and run % 2 == 0):
            # При нечётном прогоне первая цифра уходит текущему набору, и в C
            # переключаемся на следующем шаге, когда остаток станет чётным.
            if run % 2 == 0:
                mode = "C"
                values.append(_C128_CODE_C)
                continue

        ch = text[i]
        code = ord(ch)
        if mode == "B":
            if code < 32:
                mode = "A"
                values.append(_C128_CODE_A_FROM_B)
                continue
            values.append(code - 32)
        else:                                    # набор A
            if code >= 96:
                mode = "B"
                values.append(_C128_CODE_B_FROM_A)
                continue
            values.append(code - 32 if code >= 32 else code + 64)
        i += 1

    values.append(_c128_checksum(values))
    values.append(_C128_STOP)
    return values


def _c128_modules(values):
    """Bar/space widths in modules for a sequence of Code 128 values."""
    widths = []
    for v in values:
        widths.extend(int(c) for c in _C128_PATTERNS[v])
    return widths


def _widths_to_bits(widths):
    """Alternating bar/space widths -> a flat list of booleans, bars first."""
    out = []
    dark = True
    for w in widths:
        out.extend([dark] * w)
        dark = not dark
    return out


# ═══════════════════════════════════════════════════════════════════════════
#  ОФОРМЛЕНИЕ
# ═══════════════════════════════════════════════════════════════════════════

class Style(object):
    """How a code is drawn, as opposed to what it encodes.

    Kept apart from the encoding parameters on purpose: the two never mix, and
    everything decorative that arrives later plugs in here.
    """

    __slots__ = ("module_px", "quiet_zone", "dark", "light", "height",
                 "show_text", "font_px", "shape", "eye_shape", "eye_color",
                 "eye_ball_color", "gradient")

    def __init__(self, module_px=8, quiet_zone=4, dark="#000000",
                 light="#ffffff", height=None, show_text=True, font_px=None,
                 shape="square", eye_shape=None, eye_color=None,
                 eye_ball_color=None, gradient=None):
        self.module_px = module_px
        self.quiet_zone = quiet_zone
        self.dark = dark
        self.light = light
        self.height = height
        self.show_text = show_text
        self.font_px = font_px
        self.shape = shape
        self.eye_shape = eye_shape
        self.eye_color = eye_color
        self.eye_ball_color = eye_ball_color
        self.gradient = gradient


# ── формы модулей ─────────────────────────────────────────────────────────
#
# ⚠ Форма почти бесплатна для чтения: сканер сэмплирует ЦЕНТР ячейки, а не её
# силуэт. Дорого стоит другое — контраст, тихая зона и служебные узоры.
#
# ⚠ Пороги перехода на более грубую форму ниже — не результат замера. В
# идеальном цифровом рендере все четыре формы читаются на любом module_px от 1
# до 12. Переход нужен ради физики печати: на мелком модуле точки слипаются от
# растекания краски либо не пропечатываются вовсе, а растеризатор этого не
# воспроизводит. Числа взяты из практики отрасли.
SHAPES = ("square", "rounded", "dot", "connected")
EYE_SHAPES = ("square", "rounded", "circle")

# ⚠ Рамка — единственный безопасный способ дать коду нестандартный силуэт.
# Круглые и фигурные КОДЫ делают маской по внешним модулям, и это разрушает
# данные: у QR нет «неважных» модулей на краю, там лежит та же коррекция.
# Круглой делается ОПРАВА, а сам символ остаётся квадратным.
FRAME_SHAPES = ("square", "rounded", "circle")

_MIN_PX_FOR_DOT = 4
_MIN_PX_FOR_ROUNDED = 3

# Заливка модуля не меньше трёх четвертей ячейки: радиус ограничен третью
# стороны, кроме точки, где он ровно половина.
_ROUND_DIVISOR = 3


def _effective_shape(shape, module_px):
    """Fall back to a coarser shape when the module is too small to print."""
    if shape == "dot" and module_px < _MIN_PX_FOR_DOT:
        shape = "rounded"
    if shape in ("rounded", "connected") and module_px < _MIN_PX_FOR_ROUNDED:
        shape = "square"
    return shape


def _corner_path(x, y, w, h, r, corners):
    """One axis-aligned box with selected corners rounded. Integer radius."""
    tl, tr, br, bl = corners
    rtl, rtr, rbr, rbl = (r if c else 0 for c in (tl, tr, br, bl))
    # ⚠ Дуги строго АБСОЛЮТНЫЕ (`A`): относительные строчные команды в
    # подтверждённом подмножестве рендера не заявлены, а молча проигнорированная
    # команда пути превратила бы модуль в кашу.
    out = ["M%d %d" % (x + rtl, y)]
    out.append("H%d" % (x + w - rtr))
    if rtr:
        out.append("A%d %d 0 0 1 %d %d" % (rtr, rtr, x + w, y + rtr))
    out.append("V%d" % (y + h - rbr))
    if rbr:
        out.append("A%d %d 0 0 1 %d %d" % (rbr, rbr, x + w - rbr, y + h))
    out.append("H%d" % (x + rbl))
    if rbl:
        out.append("A%d %d 0 0 1 %d %d" % (rbl, rbl, x, y + h - rbl))
    out.append("V%d" % (y + rtl))
    if rtl:
        out.append("A%d %d 0 0 1 %d %d" % (rtl, rtl, x + rtl, y))
    out.append("z")
    return "".join(out)


def _shaped_path(matrix, module_px, offset_x, offset_y, shape, skip=None):
    """Draw every dark module with the chosen shape. One merged path."""
    m = module_px
    # ⚠ Скругление зависит от соседей НАМЕРЕННО.
    #
    # Если скруглять все четыре угла каждого модуля независимо от соседей,
    # соседние модули касаются перемычкой шириной в треть модуля. Под камерой
    # такая перемычка размывается и схлопывается, сплошной ряд рвётся на
    # цепочку с перетяжками, длины пробегов плывут, и сетка модулей строится
    # неверно: код с экрана не читается, хотя в идеальном рендере читается.
    #
    # Устойчивы только крайние случаи: `dot` не соприкасается вовсе,
    # `connected` и `rounded` соприкасаются полностью. Частичной перемычки нет.
    if shape == "dot":
        r = m // 2
    elif shape == "connected":
        r = max(1, m // 2)
    else:                                        # rounded — то же, но скромнее
        r = max(1, m // _ROUND_DIVISOR)
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0
    parts = []
    for ry in range(rows):
        row = matrix[ry]
        for rx in range(cols):
            if not row[rx]:
                continue
            if skip is not None and skip[ry][rx]:
                continue
            x = offset_x + rx * m
            y = offset_y + ry * m
            if shape != "dot":
                # Угол скругляется, только если ОБА прилегающих соседа
                # отсутствуют. Там, где модули примыкают, они сливаются
                # полностью — никаких перетяжек.
                up = ry > 0 and matrix[ry - 1][rx]
                down = ry < rows - 1 and matrix[ry + 1][rx]
                left = rx > 0 and row[rx - 1]
                right = rx < cols - 1 and row[rx + 1]
                corners = (not up and not left, not up and not right,
                           not down and not right, not down and not left)
            else:
                corners = (True, True, True, True)
            parts.append(_corner_path(x, y, m, m, r, corners))
    return "".join(parts)


def _eye_paths(size, module_px, offset_x, offset_y, eye_shape, light):
    """The three finder patterns, drawn as frame + knockout + ball, 7:5:3.

    ⚠ The concentric 7:5:3 proportion must survive: the scanner finds the
    symbol by the 1:1:3:1:1 dark-light ratio across these patterns, and a
    finder it cannot recognise means no decode at all, whatever the error
    correction level says.
    """
    m = module_px
    frames, knockouts, balls = [], [], []
    for cx, cy in ((0, 0), (size - 7, 0), (0, size - 7)):
        x, y = offset_x + cx * m, offset_y + cy * m
        if eye_shape == "square":
            r7 = r5 = r3 = 0
        elif eye_shape == "circle":
            r7, r5, r3 = (7 * m) // 2, (5 * m) // 2, (3 * m) // 2
        else:                                   # rounded
            r7, r5, r3 = 2 * m, max(1, (3 * m) // 2), m
        full = (True, True, True, True)
        frames.append(_corner_path(x, y, 7 * m, 7 * m, r7, full))
        knockouts.append(_corner_path(x + m, y + m, 5 * m, 5 * m, r5, full))
        balls.append(_corner_path(x + 2 * m, y + 2 * m, 3 * m, 3 * m, r3, full))
    return "".join(frames), "".join(knockouts), "".join(balls)


# ═══════════════════════════════════════════════════════════════════════════
#  ГОТОВЫЕ ГРАДИЕНТЫ
#
#  Собраны по колористике, а не наугад: аналоговые пары (соседи на круге)
#  ложатся спокойно, комплементарные звучат резче. Все построены так, чтобы
#  ОБЕ точки держали контраст с белым фоном с запасом — валидатор всё равно
#  проверит, но набор подобран так, чтобы ни один не отвергался.
# ═══════════════════════════════════════════════════════════════════════════

GRADIENTS = MappingProxyType({
    # аналоговые: соседние тона, самый безопасный и самый спокойный ход
    "midnight": ("linear", 135, ((0.0, "#0b1e3d"), (1.0, "#1d3a63"))),
    "ocean": ("linear", 135, ((0.0, "#042b4a"), (1.0, "#0a5757"))),
    "forest": ("linear", 135, ((0.0, "#123d1b"), (1.0, "#31501a"))),
    "plum": ("linear", 135, ((0.0, "#3a0f47"), (1.0, "#6b1240"))),
    "copper": ("linear", 135, ((0.0, "#4a2410"), (1.0, "#6f3f14"))),
    "wine": ("linear", 90, ((0.0, "#4a0d1c"), (1.0, "#6b1633"))),
    # монохром: один тон, разная светлота — тише всего
    "graphite": ("linear", 135, ((0.0, "#141414"), (1.0, "#3d3d3d"))),
    "slate": ("radial", 0, ((0.0, "#1c2733"), (1.0, "#33475c"))),
    # комплементарные: противоположные тона, самый громкий ход
    "amberblue": ("linear", 90, ((0.0, "#102a6b"), (1.0, "#6d3d05"))),
    "tealrust": ("linear", 45, ((0.0, "#0a4a4a"), (1.0, "#5e2a11"))),
    # трёхточечные: переход через средний тон, мягче двухточечного
    "aurora": ("linear", 135, ((0.0, "#0b2f4a"), (0.5, "#134a3c"), (1.0, "#2a4d16"))),
    "dusk": ("linear", 135, ((0.0, "#2b0f3f"), (0.5, "#4a1338"), (1.0, "#5e2020"))),
})


# ═══════════════════════════════════════════════════════════════════════════
#  ОКНО ПОД ЛОГОТИП
#
#  ⚠ «У уровня H можно закрыть 30%» — миф. Тридцать процентов это ЁМКОСТЬ
#  ВОССТАНОВЛЕНИЯ кодовых слов, а не разрешение закрасить треть картинки.
#  Истратив её целиком, не остаётся ничего на смазанную печать, блики и износ.
#  А декодирование БИНАРНОЕ: до предела читается, за пределом отказывает
#  целиком, промежуточного «читается хуже» не бывает.
#
#  ⚠ И второе, что легко понять неверно: доля исправимых кодовых слов почти не
#  зависит от версии (32.4% на v10-H, 32.8% на v40-H по таблице 9). Значит поднять
#  ВЕРСИЮ логотипу не поможет вообще — помогает только УРОВЕНЬ.
# ═══════════════════════════════════════════════════════════════════════════

# Прямоугольное окно рвёт не только целиком накрытые кодовые слова, но и
# частично задетые по краю. Надбавка грубая и в сторону опасности.
_LOGO_BOUNDARY_INFLATION = 1.3

# Оставшаяся доля бюджета — на реальную печать, а не на логотип.
_LOGO_SAFETY = 0.75

# Потолок сверху, независимо от арифметики (практика отрасли).
_LOGO_HARD_CAP = 0.25

# Светлое поле вокруг логотипа, в модулях.
_LOGO_PADDING = 1


def _correctable_fraction(version, ecc):
    """Share of codewords Reed-Solomon can actually restore at this level."""
    total = _qr_total_codewords(version)
    ecc_words = _ec_codewords(version, ecc)
    return (ecc_words // 2) / float(total)


def _logo_area_cap(version, ecc):
    """The largest share of the symbol a logo may cover at this level."""
    cap = _correctable_fraction(version, ecc) * _LOGO_SAFETY / _LOGO_BOUNDARY_INFLATION
    return min(cap, _LOGO_HARD_CAP)


def _logo_fits_correction(roles, window, version, ecc):
    """Does what the window destroys stay inside what Reed-Solomon restores?

    ⚠ Named for the correction, not for a "budget". The word is right in QR
    terminology and wrong next to the vegetative code: a reader would take it
    for the organism's reserve. Where two meanings share a word, the one that
    can be confused with accounting loses it.


    ⚠ Counted over the DATA REGION, not over the whole symbol. Comparing the
    window to the total area under-counts badly on small versions, where the
    service patterns take up a third of the modules and the window's share of
    the payload is far larger than its share of the picture. Measured: a window
    at 9.6% of the total area killed a v3-M code that the area test had passed.
    """
    x0, y0, x1, y1 = window
    covered = 0
    for y in range(max(0, y0), min(len(roles), y1)):
        row = roles[y]
        for x in range(max(0, x0), min(len(row), x1)):
            if row[x] == ROLE_DATA:
                covered += 1
    damaged = ((covered + 7) // 8) * _LOGO_BOUNDARY_INFLATION
    ecc_words = _ec_codewords(version, ecc)
    return damaged <= (ecc_words // 2) * _LOGO_SAFETY


def _logo_window(size, fraction):
    """The CLEARED window in module coordinates: (x0, y0, x1, y1), end-exclusive.

    ⚠ The light padding around the logo is part of this rectangle, because it
    is switched off just like the logo itself. Sizing the damage from the logo
    alone and then clearing a padded window around it under-counts it and
    produces a code that does not scan.
    """
    side = int(size * fraction) + 2 * _LOGO_PADDING
    if side < 1:
        side = 1
    if (size - side) % 2:
        side += 1                        # чтобы окно село ровно по центру
    x0 = (size - side) // 2
    return x0, x0, x0 + side, x0 + side


def _logo_blocked(roles, window):
    """What the window would destroy that error correction cannot restore."""
    x0, y0, x1, y1 = window
    forbidden = set()
    alignment_hits = set()
    for y in range(max(0, y0), min(len(roles), y1)):
        for x in range(max(0, x0), min(len(roles), x1)):
            r = roles[y][x]
            if r == ROLE_ALIGNMENT:
                alignment_hits.add((x // 7, y // 7))
            elif r in ROLES_UNTOUCHABLE:
                forbidden.add(r)
    return forbidden, len(alignment_hits)


_ROLE_NAMES = MappingProxyType({ROLE_FINDER: "finder", ROLE_SEPARATOR: "separator",
               ROLE_TIMING: "timing", ROLE_ALIGNMENT: "alignment",
               ROLE_FORMAT: "format", ROLE_VERSION: "version"})


def _gradient_defs(gradient, ident):
    """A single whole-code gradient in <defs>. Deterministic id."""
    kind, angle, stops = gradient
    body = []
    if kind == "radial":
        body.append('<radialGradient id="%s">' % ident)
    else:
        rad = angle * math.pi / 180.0
        x1 = 0.5 - 0.5 * math.cos(rad)
        y1 = 0.5 - 0.5 * math.sin(rad)
        body.append('<linearGradient id="%s" x1="%.4f" y1="%.4f" x2="%.4f" '
                    'y2="%.4f">' % (ident, x1, y1, 1.0 - x1, 1.0 - y1))
    for offset, colour in stops:
        body.append('<stop offset="%.4f" stop-color="%s"/>' % (offset, colour))
    body.append("</radialGradient>" if kind == "radial" else "</linearGradient>")
    return "<defs>%s</defs>" % "".join(body)


def _stable_id(prefix, text):
    """A deterministic id derived from the parameters. FNV-1a, no imports.

    ⚠ A constant id is not enough even with one gradient per document: once
    several codes are inlined into one page, the last <defs> wins and every
    code takes its colours.

    Python's own hash() is salted per process and would break byte-for-byte
    reproducibility, so the digest is computed here.
    """
    h = 0x811C9DC5
    for ch in text:
        h = ((h ^ ord(ch)) * 0x01000193) & 0xFFFFFFFF
    return "%s%08x" % (prefix, h)

_XML_ESCAPE = MappingProxyType({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"})


def _xml_escape(text):
    return "".join(_XML_ESCAPE.get(c, c) for c in text)


# ═══════════════════════════════════════════════════════════════════════════
#  ЭМИТ SVG
#
#  Один эмиттер на все символогии: штрихкод — это матрица высотой в один
#  модуль, растянутая по вертикали. Значит и все будущие красивости пишутся
#  один раз и достаются каждому коду даром.
#
#  Чёткость: модуль — целое число пикселей на целых координатах, viewBox не
#  используется. Координаты SVG = пиксели вывода 1:1, иначе сглаживание
#  размоет край и код не прочитается.
# ═══════════════════════════════════════════════════════════════════════════

def _runs_to_path(matrix, module_px, offset_x, offset_y, row_height_px):
    """Merge dark runs of each row into a single path. Integer coordinates."""
    parts = []
    for r, row in enumerate(matrix):
        y = offset_y + r * row_height_px
        x = 0
        width = len(row)
        while x < width:
            if not row[x]:
                x += 1
                continue
            start = x
            while x < width and row[x]:
                x += 1
            px = offset_x + start * module_px
            pw = (x - start) * module_px
            parts.append("M%d %dh%dv%dh-%dz" % (px, y, pw, row_height_px, pw))
    return "".join(parts)


def _emit_svg(fear, matrix, style, text_below=None, guard_extend=0,
              text_groups=None, guard_ranges=(), roles=None,
              logo_window=None, logo_href=None, frame=None,
              frame_shape="square", caption=None, text_gap=0):
    """Turn a grid of dark modules into a self-contained SVG document."""
    m = style.module_px
    qz = style.quiet_zone
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0

    if rows == 1:
        row_height_px = style.height
        body_h = row_height_px
        # У линейных кодов тихая зона по спеке ГОРИЗОНТАЛЬНАЯ; по вертикали
        # хватает небольшого поля, иначе этикетка вырастает вдвое ни за чем.
        pad_y = 2 * m
    else:
        row_height_px = m
        body_h = rows * m
        pad_y = qz * m

    text_h = 0
    font_px = style.font_px
    if text_below:
        if font_px is None:
            font_px = max(8, m * 5)
        text_h = text_gap + int(font_px * 1.35)

    width = (cols + 2 * qz) * m
    height = body_h + 2 * pad_y + text_h + guard_extend

    # ⚠ Рамка и подпись живут СНАРУЖИ тихой зоны: четыре модуля вокруг символа
    # неприкосновенны, иначе сканер не изолирует finder-паттерны и не найдёт код
    # ещё до того, как начнёт его читать.
    frame_px = 0
    caption_px = 0
    caption_font = 0
    if frame:
        frame_px = max(2, m)
    if caption:
        caption_font = max(10, m * 2)
        caption_px = int(caption_font * 1.8)
    outer_w = width + 2 * frame_px
    outer_h = height + 2 * frame_px + caption_px
    shift = frame_px
    shift_y = frame_px
    if frame and frame_shape == "circle":
        # Оправа описана вокруг символа: диаметр по диагонали плюс полоса.
        diameter = int(math.hypot(width, height)) + 2 * frame_px + caption_px
        shift = (diameter - width) // 2
        shift_y = (diameter - height - caption_px) // 2
        outer_w = outer_h = diameter

    shape = _effective_shape(style.shape, m)
    styled_eyes = rows > 1 and (style.eye_shape is not None
                                or style.eye_color is not None
                                or style.eye_ball_color is not None)

    # ⚠ Кортизол: строка SVG и есть настоящая память, которую мы занимаем.
    # Прикидка ДО сборки, грубая и с запасом.
    #
    # ⚠ И она ЗАВИСИТ ОТ ФОРМЫ. Квадраты склеиваются в горизонтальные пробеги —
    # сотни подпутей на весь код. Любая другая форма склейку убивает: каждый
    # модуль становится своим подпутём, и выход растёт примерно в полсотни раз.
    # Оставить прикидку от пробегов значило бы занизить заряд ровно во столько же.
    dark_runs = 0
    dark_cells = 0
    for row in matrix:
        prev = False
        for cell in row:
            if cell:
                dark_cells += 1
                if not prev:
                    dark_runs += 1
            prev = cell
    if shape == "square":
        estimate = 512 + dark_runs * 32
    else:
        estimate = 512 + dark_cells * 96
    if styled_eyes:
        estimate += 9 * 96
    if style.gradient:
        estimate += 256 + len(style.gradient[2]) * 64
    if logo_href:
        estimate += len(logo_href) + 256
    if caption:
        estimate += len(caption) * 4 + 256
    if text_below:
        estimate += len(text_below) * 4

    with _Held(fear, estimate):
        fear.batch(rows * cols)                  # цена эмита, батчем

        body = []
        body.append(
            '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d">'
            % (outer_w, outer_h))
        if frame:
            if frame_shape == "circle":
                r = outer_w // 2
                body.append('<circle cx="%d" cy="%d" r="%d" fill="%s"/>'
                            % (r, r, r, frame))
            elif frame_shape == "rounded":
                body.append('<path d="%s" fill="%s"/>'
                            % (_corner_path(0, 0, outer_w, outer_h, 2 * m,
                                            (True, True, True, True)), frame))
            else:
                body.append('<rect x="0" y="0" width="%d" height="%d" fill="%s"/>'
                            % (outer_w, outer_h, frame))
        if frame and frame_shape == "circle":
            # Светлое поле тоже круглое, иначе внутри оправы висит квадрат.
            r = outer_w // 2
            body.append('<circle cx="%d" cy="%d" r="%d" fill="%s"/>'
                        % (r, r, r - frame_px, style.light))
        else:
            body.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>'
                        % (shift, shift_y, width, height, style.light))

        fill = style.dark
        if style.gradient:
            ident = _stable_id("mbg", repr(style.gradient))
            body.append(_gradient_defs(style.gradient, ident))
            fill = "url(#%s)" % ident

        # ⚠ Служебные узоры рисуются СПЛОШНЫМИ всегда, какой бы формы ни были
        # модули данных. Это не вкусовщина: у «точек» finder-паттерн распадается
        # на кружки, соотношение 1:1:3:1:1 исчезает, и сканер не находит символ
        # вовсе — проверено, такой код не читается ни одним декодером. Ровно для
        # этого и заводилась карта ролей.
        fancy = shape != "square" and rows > 1
        if fancy:
            skip_fancy = [[r in ROLES_UNTOUCHABLE for r in row] for row in roles]
        else:
            skip_fancy = None

        eye_skip = None
        if styled_eyes:
            eye_skip = [[r in (ROLE_FINDER, ROLE_SEPARATOR) for r in row]
                        for row in roles]

        if not fancy:
            grid = matrix
            if eye_skip is not None:
                grid = [[c and not eye_skip[y][x] for x, c in enumerate(row)]
                        for y, row in enumerate(matrix)]
            path = _runs_to_path(grid, m, qz * m + shift, pad_y + shift_y, row_height_px)
            if guard_extend and guard_ranges and rows == 1:
                path += _guard_path(matrix[0], m, qz * m + shift, pad_y + shift_y, row_height_px,
                                    guard_extend, guard_ranges)
            if path:
                body.append('<path d="%s" fill="%s"/>' % (path, fill))
        else:
            fear.batch(rows * cols)          # форма дороже склейки — платим ещё раз
            # служебное — сплошными квадратами, склейкой пробегов
            plain = [[c and skip_fancy[y][x] and not (eye_skip and eye_skip[y][x])
                      for x, c in enumerate(row)] for y, row in enumerate(matrix)]
            plain_path = _runs_to_path(plain, m, qz * m + shift, pad_y + shift_y, row_height_px)
            # данные — выбранной формой
            data_skip = [[skip_fancy[y][x] or (eye_skip[y][x] if eye_skip else False)
                          for x in range(cols)] for y in range(rows)]
            shaped = _shaped_path(matrix, m, qz * m + shift, pad_y + shift_y, shape, data_skip)
            if plain_path:
                body.append('<path d="%s" fill="%s"/>' % (plain_path, fill))
            if shaped:
                body.append('<path d="%s" fill="%s"/>' % (shaped, fill))

        if styled_eyes:
            frames, knockouts, balls = _eye_paths(
                rows, m, qz * m + shift, pad_y + shift_y, style.eye_shape or "square", style.light)
            eye_fill = style.eye_color or fill
            ball_fill = style.eye_ball_color or eye_fill
            body.append('<path d="%s" fill="%s"/>' % (frames, eye_fill))
            body.append('<path d="%s" fill="%s"/>' % (knockouts, style.light))
            body.append('<path d="%s" fill="%s"/>' % (balls, ball_fill))

        if text_below:
            baseline = pad_y + shift_y + body_h + guard_extend + text_gap + font_px
            if text_groups:
                for group_text, centre_module in text_groups:
                    cx = qz * m + shift + int(centre_module * m)
                    body.append(
                        '<text x="%d" y="%d" font-size="%d" text-anchor="middle" '
                        'fill="%s">%s</text>'
                        % (cx, baseline, font_px, style.dark,
                           _xml_escape(group_text)))
            else:
                body.append(
                    '<text x="%d" y="%d" font-size="%d" text-anchor="middle" '
                    'fill="%s">%s</text>'
                    % (width // 2, baseline, font_px, style.dark,
                       _xml_escape(text_below)))
        if logo_window is not None:
            x0, y0, x1, y1 = logo_window
            px = qz * m + shift + x0 * m
            py = pad_y + shift_y + y0 * m
            side = (x1 - x0) * m
            body.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>'
                        % (px, py, side, side, style.light))
            if logo_href:
                inner = (x1 - x0 - 2 * _LOGO_PADDING) * m
                body.append('<image x="%d" y="%d" width="%d" height="%d" '
                            'href="%s"/>'
                            % (px + _LOGO_PADDING * m, py + _LOGO_PADDING * m,
                               inner, inner, logo_href))

        if caption:
            if frame and frame_shape == "circle":
                # Внутри круглой оправы подпись садится на светлое поле, а не
                # на самый низ холста — иначе её срезает краем круга.
                caption_y = outer_h // 2 + (outer_h // 2 - frame_px) - caption_px // 3
            else:
                caption_y = outer_h - caption_px // 3
            body.append(
                '<text x="%d" y="%d" font-size="%d" text-anchor="middle" '
                'fill="%s">%s</text>'
                % (outer_w // 2, caption_y, caption_font,
                   frame if (frame and frame_shape == "circle") else
                   (style.light if frame else style.dark),
                   _xml_escape(caption)))

        body.append("</svg>")
        return "".join(body)


def _guard_path(row, module_px, offset_x, offset_y, body_h, extra_h, ranges):
    """Extend the guard bars below the body, the way EAN and UPC are drawn."""
    parts = []
    y = offset_y + body_h
    for start, stop in ranges:
        x = start
        while x < stop:
            if not row[x]:
                x += 1
                continue
            run_start = x
            while x < stop and row[x]:
                x += 1
            px = offset_x + run_start * module_px
            pw = (x - run_start) * module_px
            parts.append("M%d %dh%dv%dh-%dz" % (px, y, pw, extra_h, pw))
    return "".join(parts)


# ═══════════════════════════════════════════════════════════════════════════
#  БАЗОВЫЙ ТИП КОДА
# ═══════════════════════════════════════════════════════════════════════════

class Code(object):
    """Base of every symbology: parameters, gates, organism, emission.

    A subclass supplies only ``_grid()`` -- the grid of dark modules -- and
    declares whatever extra parameters it needs. Everything downstream of the
    grid is shared.
    """

    name = "code"
    default_quiet_zone = 4
    default_module_px = 8
    default_height = None
    one_dimensional = False

    def __init__(self, data, *, module_px=None, quiet_zone=None,
                 dark="#000000", light="#ffffff", height=None,
                 show_text=True, font_px=None,
                 shape="square", eye_shape=None, eye_color=None,
                 eye_ball_color=None, gradient=None,
                 logo=None, logo_href=None, frame=None, frame_shape="square",
                 caption=None, inverted=False,
                 multiplier=1.0, homeostasis=None, _fear=None):
        self._fear = _fear if _fear is not None else _Fear(homeostasis, multiplier)
        fear = self._fear
        fear.at(self.name)

        # ⚠ Один код — единица упорства. Счётчик живёт у процесса: у
        # отдельного вызова он равен единице, у сессии копится через все коды.
        fear.new_code()

        m = self.default_module_px if module_px is None else module_px
        q = self.default_quiet_zone if quiet_zone is None else quiet_zone
        h = self.default_height if height is None else height

        self.module_px = _gate_int(fear, m, "module_px", minimum=1)
        self.quiet_zone = _gate_int(fear, q, "quiet_zone", minimum=0)
        self.height = _gate_int(fear, h, "height", minimum=1, allow_none=True)
        self.font_px = _gate_int(fear, font_px, "font_px", minimum=1,
                                 allow_none=True)
        self.dark = _gate_color(fear, dark, "dark")
        self.light = _gate_color(fear, light, "light")
        self.show_text = bool(show_text)

        # ⚠ Инверсия — единственная красивость, которую мы пускаем ЗНАЯ, что
        # она хуже. Сканеры читают яркость: светлое-на-тёмном декодируется
        # библиотеками, но заметная часть телефонных камер его не берёт.
        # Поэтому не запрет и не молчаливое разрешение, а явное подтверждение.
        self.inverted = bool(inverted)
        if self.inverted and self.one_dimensional:
            raise CodeError(
                "inversion is not allowed on linear symbologies: laser scanners "
                "read reflectance and simply do not see an inverted bar pattern")

        # ⚠ Контраст проверяется ВСЕГДА, а не только при красивостях: он такой
        # же инвариант, как целые координаты. Ниже порога код не «читается
        # хуже» — он не читается.
        _require_contrast(_parse_color(self.dark, "dark"),
                          _parse_color(self.light, "light"), "dark/light",
                          allow_inverted=self.inverted)
        if self.one_dimensional:
            _refuse_laser_invisible(_parse_color(self.dark, "dark"), "dark")

        self.shape = self._accept_shape(fear, shape)
        self.eye_shape = self._accept_eye_shape(fear, eye_shape)
        self.eye_color = self._accept_accent(fear, eye_color, "eye_color")
        self.eye_ball_color = self._accept_accent(fear, eye_ball_color,
                                                  "eye_ball_color")
        self.gradient = self._accept_gradient(fear, gradient)
        self.logo = self._accept_logo(fear, logo)
        self.logo_href = self._accept_href(fear, logo_href)
        self.frame_shape = self._accept_frame_shape(fear, frame_shape)
        # ⚠ Подпись принимается ДО рамки: от того, есть ли подпись, зависит,
        # обязана ли рамка быть тёмной. См. _accept_frame.
        self.caption = self._accept_caption(fear, caption)
        self.frame = self._accept_frame(fear, frame)
        self.logo_window = None

        self._matrix = None
        self._text = None
        self._groups = None
        self._guard = 0
        self._guard_ranges = ()
        self._roles = None
        # ⚠ _accept может выставить _text / _groups, поэтому зовётся ПОСЛЕ
        # инициализации полей, а не до неё.
        self.data = self._accept(data)

    # ── оформление ────────────────────────────────────────────────────────
    def _accept_shape(self, fear, shape):
        fear.tick()
        if shape not in SHAPES:
            raise CodeError("shape must be one of %s, got %r"
                            % (", ".join(SHAPES), shape))
        if shape != "square" and self.one_dimensional:
            raise CodeError(
                "module shapes are not allowed on linear symbologies: their bar "
                "geometry is graded to a tighter print standard than QR")
        return shape

    def _accept_eye_shape(self, fear, eye_shape):
        fear.tick()
        if eye_shape is None:
            return None
        if self.one_dimensional:
            raise CodeError("eye shapes are not allowed on linear symbologies")
        if eye_shape not in EYE_SHAPES:
            raise CodeError("eye_shape must be one of %s, got %r"
                            % (", ".join(EYE_SHAPES), eye_shape))
        return eye_shape

    def _accept_accent(self, fear, colour, name):
        if colour is None:
            fear.tick()
            return None
        if self.one_dimensional:
            raise CodeError("%s is not allowed on linear symbologies" % name)
        value = _gate_color(fear, colour, name)
        _require_contrast(_parse_color(value, name),
                          _parse_color(self.light, "light"), name)
        return value

    def _accept_gradient(self, fear, gradient):
        fear.tick()
        if gradient is None:
            return None
        if isinstance(gradient, str):
            preset = GRADIENTS.get(gradient.strip().lower())
            if preset is None:
                raise CodeError(
                    "unknown gradient %r; known: %s"
                    % (gradient, ", ".join(sorted(GRADIENTS))))
            gradient = preset
        if self.one_dimensional:
            raise CodeError(
                "gradients are not allowed on linear symbologies: a bar that "
                "fades stops being a bar to a laser scanner")
        if (not isinstance(gradient, (tuple, list))) or len(gradient) != 3:
            raise CodeError(
                "gradient must be (kind, angle, stops), e.g. "
                '("linear", 45, [(0.0, "#000080"), (1.0, "#004000")])')
        kind, angle, stops = gradient
        if kind not in ("linear", "radial"):
            raise CodeError("gradient kind must be 'linear' or 'radial'")
        angle = _gate_int(fear, angle, "gradient angle", free_bits=12, minimum=0)
        if angle > 360:
            raise CodeError("gradient angle must be 0..360")
        if not isinstance(stops, (tuple, list)) or len(stops) < 2:
            raise CodeError("a gradient needs at least two stops")
        fear.tick()
        # Точки градиента: типично 2, тяжело-честно 8, точка ~80.
        fear.stress(max(len(stops) - 8, 0) ** 3)
        light_rgb = _parse_color(self.light, "light")
        clean = []
        for i, item in enumerate(stops):
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise CodeError("gradient stop %d must be (offset, colour)" % i)
            offset, colour = item
            if isinstance(offset, bool) or not isinstance(offset, (int, float)):
                raise CodeError("gradient stop %d: offset must be 0..1" % i)
            offset = float(offset)
            if not 0.0 <= offset <= 1.0:
                raise CodeError("gradient stop %d: offset must be 0..1" % i)
            value = _gate_color(fear, colour, "gradient stop %d" % i)
            # ⚠ Проверяется КАЖДАЯ точка. Градиент не ломает бинаризацию сам по
            # себе — ломает его конец, ушедший в светлое.
            _require_contrast(_parse_color(value, "gradient stop"), light_rgb,
                              "gradient stop %d" % i)
            clean.append((offset, value))
        clean.sort(key=lambda pair: pair[0])
        return (kind, angle, tuple(clean))

    def _accept_frame(self, fear, frame):
        """The border colour. Its contrast is about the CAPTION, not the scan.

        ⚠ Not the same check as the code's own colours. The border sits
        outside the quiet zone and cannot affect decoding at all, and
        ``inverted`` flips the modules, which does nothing for a border. A
        refusal that blamed scanning here would teach the caller something
        false.

        What is true: the caption is drawn on the border in the background
        colour, so a light border leaves it unreadable. That is the only
        constraint, and it only applies when there is a caption.
        """
        fear.tick()
        if frame is None:
            return None
        if isinstance(frame, bool):
            raise CodeError(
                "frame is the colour of the border, not a flag: give it as "
                "'#rrggbb' or a colour name such as 'navy'")
        value = _gate_color(fear, frame, "frame")
        if self.caption is not None:
            light = _parse_color(self.light, "light")
            if _contrast_ratio(_parse_color(value, "frame"), light) < _CONTRAST_MIN:
                raise CodeError(
                    "frame: the caption is drawn on the border in the "
                    "background colour, so a light border leaves it "
                    "unreadable. Use a dark border colour, or drop the caption.")
        return value

    def _accept_logo(self, fear, logo):
        fear.tick()
        if logo is None:
            return None
        if self.one_dimensional:
            raise CodeError("a logo window is not allowed on linear symbologies")
        if isinstance(logo, bool) or not isinstance(logo, (int, float)):
            raise CodeError(
                "logo must be the window's side as a fraction of the code's "
                "side, e.g. 0.2")
        f = float(logo)
        if not 0.0 < f < 1.0:
            raise CodeError("logo must be between 0 and 1, got %r" % (logo,))
        return f

    def _accept_href(self, fear, href):
        fear.tick()
        if href is None:
            return None
        if not isinstance(href, str):
            raise CodeError("logo_href must be a data: URI string")
        # ⚠ Гейт по длине ДО любой работы со строкой: она приходит снаружи и
        # целиком уезжает в выход. Типично 2-20 КБ, тяжело-честно 200 КБ,
        # точка ~2 МБ.
        n = len(href)
        fear.stress(n // _ATOM_DIVISOR + 1)
        fear.stress(max(n - 200_000, 0) ** 2)
        if not href.startswith("data:"):
            raise CodeError(
                "logo_href must be a self-contained data: URI -- this library "
                "never reaches outside for a resource")
        if '"' in href or "<" in href or ">" in href:
            raise CodeError("logo_href contains characters that would break the SVG")
        return href

    def _accept_frame_shape(self, fear, frame_shape):
        fear.tick()
        if frame_shape not in FRAME_SHAPES:
            raise CodeError("frame_shape must be one of %s, got %r"
                            % (", ".join(FRAME_SHAPES), frame_shape))
        if frame_shape != "square" and self.one_dimensional:
            raise CodeError("frame shapes are not allowed on linear symbologies")
        return frame_shape

    def _accept_caption(self, fear, caption):
        fear.tick()
        if caption is None:
            return None
        text = _gate_text(fear, caption, "caption", 64)
        if not text.strip():
            raise CodeError("caption is empty")
        return text

    # ── переопределяют наследники ─────────────────────────────────────────
    def _accept(self, data):
        raise NotImplementedError

    def _grid(self):
        raise NotImplementedError

    # ── общее ─────────────────────────────────────────────────────────────
    def matrix(self):
        """The grid of dark modules: a list of rows of booleans."""
        if self._matrix is None:
            self._fear.at(self.name)
            self._matrix = self._grid()
        return self._matrix

    def roles(self):
        """The grid of module roles, parallel to ``matrix()``.

        Tells apart finder, separator, timing, alignment, format and version
        modules from payload. Anything decorative must consult this before it
        touches a module: a covered finder means no decode at all, whatever the
        error correction level allows.
        """
        matrix = self.matrix()
        if self._roles is None:
            self._roles = [[ROLE_DATA] * len(row) for row in matrix]
        return self._roles

    def _declared_side(self, cols, rows):
        return (max(cols, rows) + 2 * self.quiet_zone) * self.module_px

    def _fear_of_the_canvas(self, cols, rows):
        """Charge for the canvas we declare but never draw.

        ⚠ We do not rasterise, so the canvas costs us nothing directly. We are
        frightened of it anyway: a declared size must add fright, never buy
        tolerance, and even a safe processing surface must be able to repel an
        absurd request handed down to it from a layer above.
        """
        fear = self._fear
        width = (cols + 2 * self.quiet_zone) * self.module_px
        if self.one_dimensional:
            height = (self.height or 0) + 2 * self.quiet_zone * self.module_px
        else:
            height = (rows + 2 * self.quiet_zone) * self.module_px
        fear.stress(width * height // _AREA_DIVISOR)
        fear.stress(_exp2_guarded(max(width, height), _SIDE_EXP_DIVISOR))

    def to_svg(self, text=None, text_gap=0):
        """The finished SVG, optionally replacing the human-readable label."""
        fear = self._fear
        fear.at(self.name)
        matrix = self.matrix()
        rows = len(matrix)
        cols = len(matrix[0]) if rows else 0
        self._fear_of_the_canvas(cols, rows)

        style = Style(module_px=self.module_px, quiet_zone=self.quiet_zone,
                      dark=self.dark, light=self.light,
                      height=self.height, show_text=self.show_text,
                      font_px=self.font_px, shape=self.shape,
                      eye_shape=self.eye_shape, eye_color=self.eye_color,
                      eye_ball_color=self.eye_ball_color,
                      gradient=self.gradient)
        text_gap = _gate_int(fear, text_gap, "text_gap", minimum=0)
        groups = self._groups
        if text is not None:
            text = _gate_text(fear, text, "text", _QR_FREE_CHARS)
            groups = None
        else:
            text = self._text
        text = text if self.show_text else None
        return _emit_svg(fear, matrix, style, text_below=text,
                         guard_extend=self._guard, text_groups=groups, text_gap=text_gap,
                         guard_ranges=self._guard_ranges, roles=self.roles(),
                         logo_window=self.logo_window,
                         logo_href=self.logo_href, frame=self.frame,
                         frame_shape=self.frame_shape, caption=self.caption)

    def __str__(self):
        return self.to_svg()


# ═══════════════════════════════════════════════════════════════════════════
#  QR
# ═══════════════════════════════════════════════════════════════════════════

class QRCode(Code):
    """A QR code, versions 1-40, levels L/M/Q/H."""

    name = "qr"
    default_quiet_zone = 4
    default_module_px = 8

    def __init__(self, data, *, ecc="M", version=None, mode=None, mask=None,
                 homeostasis=None, multiplier=1.0, **kwargs):
        # ⚠ Организм объявлен ЯВНО и здесь тоже. Он прекрасно прошёл бы через
        # **kwargs, но тогда его не видно в сигнатуре — а тот, кто его
        # подставляет, читает именно сигнатуру. См. заметку у qr().
        kwargs["homeostasis"] = homeostasis
        kwargs["multiplier"] = multiplier
        self.ecc = self._accept_ecc(ecc)
        self._wanted_version = version
        self._wanted_mode = mode
        self._wanted_mask = mask
        self.version = None
        self.mask = None
        Code.__init__(self, data, **kwargs)

    @staticmethod
    def _accept_ecc(ecc):
        if not isinstance(ecc, str):
            raise CodeError("ecc must be one of L, M, Q, H")
        e = ecc.strip().upper()
        if e not in _ECC_LEVELS:
            raise CodeError("ecc must be one of L, M, Q, H, got %r" % (ecc,))
        return e

    def _accept(self, data):
        fear = self._fear
        if isinstance(data, QRSegments):
            fear.stress(len(data) + len(data.parts) + 1)
            self.mode = "segmented"
            payload = data
        elif isinstance(data, bytes):
            fear.tick()
            fear.stress(len(data) // _ATOM_DIVISOR + 1)
            self.mode = _MODE_BYTE
            payload = data
        else:
            # ⚠ Предел здесь объявлен самим форматом: данные, не влезающие в
            # версию 40, физически не кодируются. Это законный CodeError, а не
            # вегетативная паника — редкий случай, когда точку считать не надо.
            text = _gate_text(fear, data, "data", _QR_FREE_CHARS)
            mode = self._wanted_mode
            if mode is None:
                mode = _qr_pick_mode(text)
            elif mode not in _MODE_INDICATOR:
                raise CodeError("mode must be numeric, alphanumeric or byte")
            if mode == _MODE_BYTE:
                payload = text.encode("utf-8")
            else:
                if mode == _MODE_NUMERIC and not (text.isdigit() and text.isascii()):
                    raise CodeError("numeric mode carries digits only")
                if mode == _MODE_ALNUM:
                    for ch in text:
                        if ch not in _ALNUM_INDEX:
                            raise CodeError(
                                "alphanumeric mode does not carry %r" % ch)
                payload = text
            self.mode = mode

        self._wanted_version = _gate_int(
            self._fear, self._wanted_version, "version", minimum=1,
            allow_none=True)
        if self._wanted_version is not None and self._wanted_version > 40:
            raise CodeError("QR versions run from 1 to 40")
        if self._wanted_mask is not None:
            self._wanted_mask = _gate_int(self._fear, self._wanted_mask, "mask",
                                          minimum=0)
            if self._wanted_mask > 7:
                raise CodeError("mask must be 0..7")
        self.version = _qr_choose_version(payload, self.mode, self.ecc,
                                          self._wanted_version)
        if self.logo is not None:
            self._fit_logo(payload)
        return payload

    def _largest_logo(self, payload):
        """The biggest window that would actually be accepted, or None.

        ⚠ Searched by trying, not estimated. A figure computed from area alone
        would be looser than acceptance, which checks the data region with the
        light padding counted in, and a refusal quoting a figure that does not
        work leaves the caller searching by hand.
        """
        wanted = self.logo
        low, high = 0.05, wanted
        best = None
        for _ in range(12):                      # достаточно для трёх знаков
            mid = (low + high) / 2.0
            self.logo = mid
            try:
                self._fit_logo(payload, _searching=True)
            except CodeError:
                high = mid
            else:
                best = mid
                low = mid
            self.logo_window = None
        self.logo = wanted
        if best is None:
            return None
        # ⚠ Названное значение обязано быть ПРОВЕРЕНО в том виде, в каком оно
        # напечатано: округление предела двоичного поиска вверх даёт число,
        # которое само не проходит. Отказ, называющий неработающую замену,
        # хуже отказа без замены: он выглядит как ответ.
        candidate = int(best * 100) / 100.0
        for _ in range(4):
            if candidate < 0.05:
                return None
            self.logo = candidate
            try:
                self._fit_logo(payload, _searching=True)
            except CodeError:
                candidate = int((candidate - 0.01) * 100) / 100.0
            else:
                self.logo = wanted
                self.logo_window = None
                return candidate
            self.logo_window = None
        self.logo = wanted
        return None

    def _fit_logo(self, payload, _searching=False):
        """Raise the correction level until the window fits, or refuse.

        Two different things are being satisfied, and they answer to different
        levers -- this is the part that is easy to get wrong:

        ⚠ The BUDGET answers only to the LEVEL. The correctable share of
        codewords is nearly constant across versions (32.4% at v10-H, 32.8% at
        v40-H), so growing the symbol buys no extra recovery at all.

        ⚠ The GEOMETRY answers only to the VERSION. Format, timing and version
        patterns sit at fixed offsets from the edges, so on a small symbol a
        centred window runs straight into them; on a larger one the same
        fraction clears them. Growing the symbol buys room, not budget.

        So the search walks both, level outermost.
        """
        fear = self._fear
        order = ("L", "M", "Q", "H")
        start = order.index(self.ecc) if self._wanted_version is None else 0
        wanted_area = self.logo * self.logo
        blocked_by = None
        for level in order[start:]:
            fear.tick()
            try:
                smallest = _qr_choose_version(payload, self.mode, level,
                                              self._wanted_version)
            except CodeError:
                continue                       # уровень съел ёмкость — следующий
            last = smallest if self._wanted_version is not None else min(40, smallest + 10)
            for version in range(smallest, last + 1):
                fear.tick()
                size = version * 4 + 17
                window = _logo_window(size, self.logo)
                area = ((window[2] - window[0]) ** 2) / float(size * size)
                if area > _LOGO_HARD_CAP:
                    break
                roles = _qr_roles_for(version, level, self._fear)
                if not _logo_fits_correction(roles, window, version, level):
                    continue                   # тесно по бюджету — версию больше
                # ⚠ Вторая страховка: на достижимых входах проверка ёмкости
                # выше уже отбила окно, и сюда дело не доходит. Перекрытие
                # страховок дешевле рассуждения «сюда всё равно не дойдут».
                forbidden, alignments = _logo_blocked(roles, window)
                if forbidden:
                    blocked_by = forbidden
                    continue                   # тесно — пробуем версию побольше
                if alignments > 1:
                    blocked_by = {ROLE_ALIGNMENT}
                    continue
                self.ecc = level
                self.version = version
                self.logo_window = window
                return
        cap = _logo_area_cap(self.version, "H")
        if blocked_by:
            names = ", ".join(sorted(_ROLE_NAMES[r] for r in blocked_by))
            raise CodeError(
                "a logo of %.0f%% keeps covering the %s pattern at every size "
                "tried. Error correction cannot restore those: the scanner "
                "needs them to find and align the symbol before decoding "
                "starts at all." % (self.logo * 100, names))
        if not _searching:
            largest = self._largest_logo(payload)
            if largest is not None:
                raise CodeError(
                    "a logo of %.0f%% does not fit: at level H this code "
                    "carries at most %.2f, which is what to use here. The "
                    "often-quoted 30%% is the codeword recovery capacity, not "
                    "a licence to cover a third of the picture."
                    % (self.logo * 100, largest))
        raise CodeError(
            "a logo covering %.0f%% of the area does not fit even at level H, "
            "where at most %.0f%% may be covered (side %.0f%% of the code's). "
            "The often-quoted 30%% is the codeword recovery capacity, not a "
            "licence to cover a third of the picture."
            % (wanted_area * 100, cap * 100, cap ** 0.5 * 100))

    def _grid(self):
        matrix, mask, roles = _qr_build_matrix(self.data, self.mode, self.version,
                                               self.ecc, self._wanted_mask,
                                               self._fear)
        self.mask = mask
        self._roles = roles
        return matrix


# ═══════════════════════════════════════════════════════════════════════════
#  ОДНОМЕРНЫЕ КОДЫ
# ═══════════════════════════════════════════════════════════════════════════

class Barcode1D(Code):
    """Common ancestor of the linear symbologies.

    The grid is a single row; the emitter stretches it vertically. Everything
    else -- gates, organism, emission, decoration -- is shared with QR.
    """

    name = "barcode"
    default_quiet_zone = 10
    default_module_px = 2
    default_height = 80
    one_dimensional = True

    def _bits(self):
        raise NotImplementedError

    def _grid(self):
        bits = self._bits()
        self._fear.batch(len(bits))
        return [bits]


class Code128(Barcode1D):
    """Code 128, sets A/B/C with automatic switching."""

    name = "code128"
    default_quiet_zone = 10

    def _accept(self, data):
        text = _gate_text(self._fear, data, "data", _C128_FREE_CHARS)
        if not text:
            raise CodeError("Code 128 needs at least one character")
        self._text = text
        return text

    def _bits(self):
        values = _c128_values(self.data)
        self.checksum = values[-2]
        return _widths_to_bits(_c128_modules(values))


class EAN13(Barcode1D):
    """EAN-13. A 12-digit body plus a check digit, or all 13 with the digit."""

    name = "ean13"
    default_quiet_zone = 11
    body_digits = 12
    _parity = _EAN13_PARITY
    _left_count = 6

    def _accept(self, data):
        digits = _accept_digits(self._fear, data, self.body_digits, self.name)
        self._text = digits
        return digits

    def _bits(self):
        d = [int(c) for c in self.data]
        left_parity = self._parity[d[0]]
        left = d[1:1 + self._left_count]
        right = d[1 + self._left_count:]
        parts = ["101"]
        for i, digit in enumerate(left):
            parts.append(_EAN_L[digit] if left_parity[i] == "L" else _EAN_G[digit])
        parts.append("01010")
        for digit in right:
            parts.append(_EAN_R[digit])
        parts.append("101")
        joined = "".join(parts)
        self._groups = self._make_groups()
        self._guard = 5 * self.module_px
        self._guard_ranges = ((0, 3), (45, 50), (92, 95))
        return [c == "1" for c in joined]

    def _make_groups(self):
        # первая цифра слева от кода, затем две группы по шесть
        return [
            (self.data[0], -3.5),
            (self.data[1:7], 3 + 21.5),
            (self.data[7:], 3 + 42 + 5 + 21.5),
        ]


class UPCA(EAN13):
    """UPC-A: an EAN-13 whose leading digit is zero."""

    name = "upca"
    body_digits = 11

    def _accept(self, data):
        digits = _accept_digits(self._fear, data, self.body_digits, self.name)
        self._text = digits
        return "0" + digits

    def _make_groups(self):
        d = self.data
        return [
            (d[1], -3.5),
            (d[2:7], 3 + 7 + 17.5),
            (d[7:12], 3 + 42 + 5 + 17.5),
            (d[12], 95 + 3.5),
        ]


class EAN8(Barcode1D):
    """EAN-8: a 7-digit body plus a check digit."""

    name = "ean8"
    default_quiet_zone = 7
    body_digits = 7

    def _accept(self, data):
        digits = _accept_digits(self._fear, data, self.body_digits, self.name)
        self._text = digits
        return digits

    def _bits(self):
        d = [int(c) for c in self.data]
        parts = ["101"]
        for digit in d[:4]:
            parts.append(_EAN_L[digit])
        parts.append("01010")
        for digit in d[4:]:
            parts.append(_EAN_R[digit])
        parts.append("101")
        self._groups = [
            (self.data[:4], 3 + 13.5),
            (self.data[4:], 3 + 28 + 5 + 13.5),
        ]
        self._guard = 5 * self.module_px
        self._guard_ranges = ((0, 3), (31, 36), (64, 67))
        return [c == "1" for c in "".join(parts)]


def _accept_digits(fear, data, body, name):
    """Normalise digit input, appending or verifying the check digit."""
    if isinstance(data, int) and not isinstance(data, bool):
        fear.tick()
        fear.magnitude(data, 64)
        data = str(data)
    text = _gate_text(fear, data, "data", 32)
    text = text.strip().replace(" ", "").replace("-", "")
    if not text.isdigit() or not text.isascii():
        raise CodeError("%s carries digits only, got %r" % (name, data))
    if len(text) == body:
        return text + str(_ean_checksum(text))
    if len(text) == body + 1:
        expected = _ean_checksum(text[:body])
        if int(text[body]) != expected:
            raise CodeError(
                "%s check digit is wrong: %s given, %d expected"
                % (name, text[body], expected))
        return text
    raise CodeError("%s needs %d or %d digits, got %d"
                    % (name, body, body + 1, len(text)))


# ═══════════════════════════════════════════════════════════════════════════
#  РЕЕСТР
# ═══════════════════════════════════════════════════════════════════════════

# Реестр собран один раз и дальше только читается: общего изменяемого
# состояния у модуля нет. Привычные синонимы — рядом с основными именами.
SYMBOLOGIES = MappingProxyType({
    "qr": QRCode, "qrcode": QRCode,
    "code128": Code128, "code-128": Code128,
    "ean13": EAN13, "ean-13": EAN13, "ean": EAN13,
    "ean8": EAN8, "ean-8": EAN8,
    "upca": UPCA, "upc-a": UPCA, "upc": UPCA,
})


def get(symbology, data, *, homeostasis=None, multiplier=1.0, **kwargs):
    """Build a code by symbology name. See ``SYMBOLOGIES`` for the names."""
    kwargs["homeostasis"] = homeostasis
    kwargs["multiplier"] = multiplier
    if not isinstance(symbology, str):
        raise CodeError("symbology must be a name; see SYMBOLOGIES")
    key = symbology.strip().lower()
    cls = SYMBOLOGIES.get(key)
    if cls is None:
        raise CodeError(
            "unknown symbology %r; known: %s"
            % (symbology, ", ".join(sorted(SYMBOLOGIES))))
    return cls(data, **kwargs)


# ═══════════════════════════════════════════════════════════════════════════
#  СЕССИЯ
#
#  Пачка кодов — это ПРОЦЕСС, и открывает его вызывающий. У объекта своего
#  организма нет; чтобы флуд топился упорством, нужна явная форма сессии.
#  Вне сессии каждый вызов — свой процесс со своим свежим организмом.
# ═══════════════════════════════════════════════════════════════════════════

class Session(object):
    """A batch of codes under one organism.

    Inside a session the persistence surcharge accumulates across codes, so a
    runaway loop sinks itself. Outside, each call is its own process.

        with microbarcode.session() as s:
            for row in rows:
                svgs.append(s.qr(row.url))
    """

    __slots__ = ("_fear", "_closed")

    def __init__(self, homeostasis=None, multiplier=1.0):
        self._fear = _Fear(homeostasis, multiplier)
        self._closed = False

    @property
    def organism(self):
        """The organism this session reports to."""
        return self._fear.org

    @property
    def codes(self):
        """How many codes have been built in this session."""
        return self._fear.codes

    def _check(self):
        if self._closed:
            raise CodeError("this session is closed")

    def get(self, symbology, data, **kwargs):
        self._check()
        kwargs["_fear"] = self._fear
        return get(symbology, data, **kwargs)

    def qr(self, data, **kwargs):
        self._check()
        kwargs["_fear"] = self._fear
        return QRCode(data, **kwargs).to_svg()

    def code128(self, data, **kwargs):
        self._check()
        kwargs["_fear"] = self._fear
        return Code128(data, **kwargs).to_svg()

    def ean13(self, data, **kwargs):
        self._check()
        kwargs["_fear"] = self._fear
        return EAN13(data, **kwargs).to_svg()

    def ean8(self, data, **kwargs):
        self._check()
        kwargs["_fear"] = self._fear
        return EAN8(data, **kwargs).to_svg()

    def upca(self, data, **kwargs):
        self._check()
        kwargs["_fear"] = self._fear
        return UPCA(data, **kwargs).to_svg()

    def close(self):
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def session(homeostasis=None, multiplier=1.0):
    """Open a batch session; see ``Session``."""
    return Session(homeostasis=homeostasis, multiplier=multiplier)


# ═══════════════════════════════════════════════════════════════════════════
#  ПРЯМЫЕ ВЫЗОВЫ
# ═══════════════════════════════════════════════════════════════════════════

# ⚠ `homeostasis` и `multiplier` объявлены ЯВНО, а не приняты через **kwargs.
#
# Через **kwargs они прошли бы точно так же, и разницы в поведении нет никакой.
# Разница в том, что видно снаружи: вызывающий, который подставляет организм,
# смотрит настоящую сигнатуру, а не догадывается. Приняв их в **kwargs, мы
# лишили бы его единственного надёжного способа проверить, что организм вообще
# принимается, — и он подставил бы его молча мимо цели.

def qr(data, *, homeostasis=None, multiplier=1.0, **kwargs):
    """Encode data as a QR code and return the SVG document.

    ``ecc`` is L/M/Q/H, ``version`` 1-40 or None to pick the smallest that
    fits, ``mode`` numeric/alphanumeric/byte or None to pick the cheapest.
    """
    return QRCode(data, homeostasis=homeostasis, multiplier=multiplier,
                  **kwargs).to_svg()


def code128(data, *, homeostasis=None, multiplier=1.0, **kwargs):
    """Encode text as Code 128 and return the SVG document."""
    return Code128(data, homeostasis=homeostasis, multiplier=multiplier,
                   **kwargs).to_svg()


def ean13(digits, *, homeostasis=None, multiplier=1.0, **kwargs):
    """Encode 12 digits (or 13 with the check digit) as EAN-13."""
    return EAN13(digits, homeostasis=homeostasis, multiplier=multiplier,
                 **kwargs).to_svg()


def ean8(digits, *, homeostasis=None, multiplier=1.0, **kwargs):
    """Encode 7 digits (or 8 with the check digit) as EAN-8."""
    return EAN8(digits, homeostasis=homeostasis, multiplier=multiplier,
                **kwargs).to_svg()


def upca(digits, *, homeostasis=None, multiplier=1.0, **kwargs):
    """Encode 11 digits (or 12 with the check digit) as UPC-A."""
    return UPCA(digits, homeostasis=homeostasis, multiplier=multiplier,
                **kwargs).to_svg()


def qr_matrix(data, *, ecc="M", version=None, mode=None, mask=None,
              multiplier=1.0, homeostasis=None):
    """The QR grid itself, as a list of rows of booleans. No SVG involved."""
    code = QRCode(data, ecc=ecc, version=version, mode=mode, mask=mask,
                  multiplier=multiplier, homeostasis=homeostasis)
    return code.matrix()


def pattern(symbology, data, *, multiplier=1.0, homeostasis=None, **kwargs):
    """Bar and space widths in modules, for a linear symbology."""
    code = get(symbology, data, multiplier=multiplier, homeostasis=homeostasis,
               **kwargs)
    if not isinstance(code, Barcode1D):
        raise CodeError("%s is not a linear symbology" % symbology)
    row = code.matrix()[0]
    widths = []
    run = 1
    for i in range(1, len(row)):
        if row[i] == row[i - 1]:
            run += 1
        else:
            widths.append(run)
            run = 1
    widths.append(run)
    return widths
