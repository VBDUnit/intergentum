# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microooxml — богатый экспорт PPTX, XLSX и DOCX. Чистый stdlib.

Одна либа на три формата Office. Псевдо-HTML -> готовый .pptx/.xlsx/.docx с
детерминированными байтами. БЕЗ встраивания шрифтов (Office берёт системные),
поэтому лёгкая; для PDF со шрифтами есть отдельный micropdf.

Общий фундамент трёх форматов: упаковка (детерминированный ZIP + отношения),
тема (палитра из 12 слотов + шрифты), DrawingML (фигуры, градиенты, тени,
повороты, прозрачность, группы, картинки, таблицы). Отличаются лишь обёртки:
PresentationML (слайды, макеты, заметки), SpreadsheetML (листы, формулы,
sharedStrings), WordprocessingML (абзацы, фигуры, колонтитулы, секции).

Вход = псевдо-HTML (синтаксис примитивов, не эмуляция браузера):
  <presentation><slide><h1>..</h1><ul><li>..</li></ul></slide></presentation>
  <workbook><sheet name=".."><md at="A1">| .. |</md></sheet></workbook>
  <document><header/><h1>..</h1><shape .../><section/></document>

Умеет: три макета слайдов и заметки докладчика; таблицы Excel с формулами
(=SUM(..)), типами ячеек, слияниями (^/<), sharedStrings; оформление листа
через CSS-селекторы-ДИАПАЗОНЫ (A1, B:B, 4:4, *) с каскадом по специфичности;
фигуры и колонтитулы Word; картинки через <blob> (base85/base64/SVG/data:).

Враждебная поверхность: вход публичный, от мусора до бомб. Структура САМА жжёт
серотонин (§канон): диапазон A1:XFD1048576 не разворачивается в 17 млрд ячеек,
а оценивается одним умножением; бездонная вложенность групп/списков гибнет
эмерджентно. Гормоны — целые (int fixed-point), геометрия — float. Нигде нет
`if размер > X`.

Несёт КОПИИ ядра гомеостаза и HTML-IR внутри — самодостаточна, ноль внешних
зависимостей.

Публично: export (единая точка, fmt='pptx'|'xlsx'|'docx' или автоопределение),
export_pptx, export_xlsx, export_docx, sniff_format, Theme + ядро.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from itertools import groupby
import array
import base64
import binascii
import bisect
import hashlib
import io
import math
import math as _math
import posixpath
import re
import struct
import struct as _struct
import struct as _wml_struct
import types
import zipfile
import zipfile as _zipfile
import zlib
import zlib as _zlib

from .host import HostMethods, set_host, get_host, host_or_default, host_library, host_warn, locked, HostLock, FONTS_LOCK, fonts_locked

# ---- core_errors ----
class MicroError(Exception):
    """Корень всех ошибок семейства."""


class MalformedError(MicroError):
    """Структура входа битая или не соответствует формату."""


class UnsupportedError(MicroError):
    """Формат валиден, но подвид сознательно не реализован."""


class LimitExceededError(MicroError):
    """Исчерпан кортизол/серотонин — ожидаемый исход на враждебном входе."""


class ExtractionError(MicroError):
    """Прочий сбой."""


class ImageError(MicroError):
    """Маркер домена картинок: второй родитель картиночных ошибок."""


class ImageMalformedError(ImageError, MalformedError):
    """Картинка (или путь SVG) битая: и битый вход, и ошибка картинки."""


class ImageUnsupportedError(ImageError, UnsupportedError):
    """Подвид картинки / формат пикселей не реализован."""


class ImageLimitExceededError(ImageError, LimitExceededError):
    """Предел на картинке (размер, память, работа) превышен."""


#: Ошибки ВХОДА: всё, чем битый документ может обернуться в разборе и
#: раскладке, — для мест «битое пропустить и записать, но не упасть».
#: Ошибок ПРОГРАММИСТА (TypeError, AttributeError, NameError) здесь нет
#: намеренно: широкий `except Exception` глотал и их и прятал забытое
#: существо (вызов без него -> TypeError -> «битая таблица» без следа).
#: Истощения (LimitExceededError) нет тоже: паника различима (§28).
INPUT_ERRORS = (MalformedError, UnsupportedError, ExtractionError,
                ValueError, LookupError, ArithmeticError, EOFError, OSError,
                _struct.error, _zlib.error)


#: Всё, чем zipfile отвечает на битый архив (найдено порчей входа: кроме
#: BadZipFile — ValueError «negative seek» от мусорного смещения заголовка,
#: struct.error, NotImplementedError «compression/version», RuntimeError у
#: зашифрованного члена, OverflowError) — ОДИН список на семейство: каждый
#: такой ответ превращается в MalformedError.
ZIP_ERRORS = (_zipfile.BadZipFile, _zipfile.LargeZipFile, _zlib.error,
              _struct.error, EOFError, OSError, ValueError,
              NotImplementedError, RuntimeError, OverflowError)


def own_error(exc):
    """Ошибка СОСЕДНЕЙ либы семейства -> такая же ошибка ЭТОЙ либы.

    У каждой либы свои классы (объекты между либами не ходят), поэтому
    исключение, пришедшее через границу (microooxml зовёт microdocx за
    профилем ГОСТ), не ловится `except <эта либа>.MicroError`. Иерархия у
    семейства одна — перевод по ИМЕНИ класса в цепочке наследования; вид
    паники сохраняется (§28: истощение остаётся истощением). Источник —
    в `__cause__` (вызывающий пишет `raise own_error(e) from e`)."""
    names = {c.__name__ for c in type(exc).__mro__}
    for cls in (LimitExceededError, MalformedError, UnsupportedError):
        if cls.__name__ in names:
            return cls(str(exc))
    return ExtractionError(str(exc))

# ---- core_limits ----
@dataclass(frozen=True)
class Limits:
    # --- кортизол: максимум пиковой одновременно живой памяти, байт ---
    max_memory: int = 512 * 1024 * 1024

    # --- серотонин: стартовый бюджет работы ---
    # ПЛОСКАЯ база, НЕ зависит от размера входа. У документа нет «холста» (не
    # обязаны тронуть каждый байт): честная работа масштабируется числом
    # структурных операций, а они дёшевы и десятки миллионов их влезают в плоскую
    # базу. Большой честный документ проходит из дешевизны операции, НЕ из
    # раздутого под размер запаса. Честный гигант -> публичный множитель.
    # Вывод базы: честный элемент ~7 тиков; честно-тяжёлое ~10М элементов ~70М
    # тиков; база = 70М x ~3.6 запас. 10x (700М) -> смерть -> множитель. Плоский
    # флуд дохнет на полу-в-1 на ~36М элементов НЕЗАВИСИМО от размера входа.
    serotonin_base: int = 256_000_000
    # множитель запаса (рычаг честного гиганта; публичный параметр API).
    serotonin_mult: float = 1.0

    # упорство (сенсибилизация по номеру операции) - страховка под раздутый
    # множителем бюджет; на дефолте пол топит флуд раньше. До гейта - ноль (гейт
    # держит горячий путь дешёвым). За гейтом - (N/гейт)^степень, лавиной.
    # Точка смерти под любым множителем ~ единицы x10^8 операций (доминирует степень).
    persist_gate: int = 100_000_000
    persist_pow: int = 4

    # штраф за вложенность: НИЖЕ порога nest_floor штраф не растёт (честная
    # глубина 5-15, честная глубокая 30-50 не должна платить); ВЫШЕ - растёт как
    # (nest_num/nest_den)^(depth-floor). При 1.11 база 256М выжигает к ~180 уровню
    # (кольцо/бездна гибнут эмерджентно задолго до питоновской стены стека ~1000).
    # Считается в целых (fixed-point), без накопления float-погрешности.
    nest_floor: int = 24
    nest_num: int = 111
    nest_den: int = 100


DEFAULT = Limits()

# ---- core_warn ----
class Warn(object):
    """Одно предупреждение: код, где (часть пакета, место) и что."""

    __slots__ = ("code", "part", "ref", "message", "count")

    def __init__(self, code, part=None, ref=None, message=""):
        self.code = code          # см. коды ниже
        self.part = part          # часть пакета / формат
        self.ref = ref            # ячейка, фигура, элемент
        self.message = message
        self.count = 1            # сколько раз встретилось (объединение)

    def __str__(self):
        loc = " ".join(x for x in (self.part, self.ref) if x)
        text = "[%s] %s%s" % (self.code, (loc + ": ") if loc else "",
                              self.message)
        if self.count > 1:
            text += " (повторяется %d раз)" % self.count
        return text

    def __repr__(self):
        return "Warn(%s)" % self


# Коды — перечисление, а не свободный текст: по ним проверяют, что множество
# предупреждений документа не выросло, и по ним вызывающий решает, что делать.
MALFORMED = "MALFORMED"              # фрагмент не разобран / исправлен на ходу
UNSUPPORTED = "UNSUPPORTED"          # возможность не реализована
IGNORED = "IGNORED"                  # указанное во входе не подействовало
                                     # (свойство не выражается в формате)
APPROXIMATED = "APPROXIMATED"        # сделано приближённо (осознанно)
FONT_SUBSTITUTED = "FONT_SUBSTITUTED"
NO_CACHED_VALUE = "NO_CACHED_VALUE"  # формула без сохранённого значения
BUDGET = "BUDGET"                    # не доделано из-за лимита
MISSING_PART = "MISSING_PART"        # часть пакета не найдена
MISSING_LIBRARY = "MISSING_LIBRARY"  # нужна опциональная либа, её нет

#: Режимы объединения ОДИНАКОВЫХ предупреждений (одинаковое = совпадают
#: код, часть, ссылка и текст; повтор -> счётчик «повторяется N раз»):
#:   "none"      — не объединять вообще;
#:   "adjacent"  — объединять одинаковое, идущее ПОДРЯД;
#:   "unordered" — как adjacent + одинаковое по ВСЕМУ отчёту, если порядок
#:                 не важен (код из ORDER_FREE_CODES);
#:   "always"    — одинаковое по всему отчёту всегда.
MERGE_MODES = ("none", "adjacent", "unordered", "always")
#: По умолчанию — "unordered": свойства документа (замена шрифта, нет
#: библиотеки, неподдерживаемое, приближённое, не подействовавшее)
#: сворачиваются по всему документу, а предупреждения С МЕСТОМ (битый
#: фрагмент, пропавшая часть) остаются на своих местах и склеиваются лишь
#: подряд — иначе пропадает, где именно беда.
MERGE_DEFAULT = "unordered"
#: Коды, у которых порядок в отчёте не важен: это свойства документа, а не
#: конкретного места.
ORDER_FREE_CODES = frozenset((FONT_SUBSTITUTED, MISSING_LIBRARY, UNSUPPORTED,
                              APPROXIMATED, IGNORED))
#: Грубая пугливая оценка живой памяти одной записи сверх её текста (§4).
_WARN_BYTES = 256


class Warnings(object):
    """Сборщик предупреждений.

    НИЧЕГО не отбрасывается: повторы объединяются по режиму merge
    (MERGE_MODES) со счётчиком. Каждое add — операция существа (пол);
    каждая НОВАЯ запись — кортизол за свой размер: потоп предупреждений —
    стена гормонов (различимая паника), не тихая обрезка. parent — сборщик
    выше (канал документа): каждая запись уходит и туда.
    """

    __slots__ = ("items", "merge", "parent", "_org", "_index")

    #: Чтение уже оплаченных записей (каждая оплачена в add).
    _VEG_EXEMPT = {"as_strings": "выдача записей, оплаченных в add",
                   "codes": "выдача кодов записей, оплаченных в add"}

    def __init__(self, org, merge=None, parent=None):
        if merge is None:
            merge = MERGE_DEFAULT
        if merge not in MERGE_MODES:
            raise ValueError("warnings merge: %r (expected one of %s)"
                             % (merge, ", ".join(MERGE_MODES)))
        self.items = []
        self.merge = merge
        self.parent = parent
        self._org = org
        self._index = {}                  # ключ -> запись (для глобальных)

    def add(self, code, part=None, ref=None, message=""):
        org = self._org
        org.stress(1)
        if self.parent is not None:
            self.parent.add(code, part, ref, message)
        key = (code, part, ref, message)
        mode = self.merge
        glob = mode == "always" or (mode == "unordered"
                                    and code in ORDER_FREE_CODES)
        if glob:
            hit = self._index.get(key)
            if hit is not None:
                hit.count += 1
                return
        elif mode != "none" and self.items:
            last = self.items[-1]
            if (last.code, last.part, last.ref, last.message) == key:
                last.count += 1
                return
        # Новая запись — кортизол за её размер ДО создания (§16).
        org.charge(_WARN_BYTES + len(message or "") + len(str(ref or ""))
                   + len(str(part or "")))
        entry = Warn(code, part, ref, message)
        self.items.append(entry)
        if glob:
            self._index[key] = entry

    def failed(self, exc, part=None, ref=None, what=""):
        """Записать пойманное исключение вместо молчаливого пропуска."""
        self.add(MALFORMED, part, ref,
                 "%s: %s: %s" % (what or "разбор", type(exc).__name__, exc))

    def codes(self):
        return sorted({w.code for w in self.items})

    def __len__(self):
        return len(self.items)

    def __iter__(self):
        return iter(self.items)

    def as_strings(self):
        return [str(w) for w in self.items]


def warnings_of(org):
    """Канал документа по существу: Budget или обёртка с `.budget`
    (RenderOrg, существо microimg). Одно место, где канал находится."""
    budget = getattr(org, "budget", org)
    budget.stress(1)
    return budget.warnings

# ---- core_budget ----
_PEN_SCALE = 1000          # масштаб fixed-point для штрафа вложенности
_PEN_CAP = 10 ** 15        # потолок штрафа, чтобы целое не разрослось


class DescendScope:
    """`with DescendScope(budget):` — уровень вложенности существа вокруг
    участка: descend на входе (глубина платится ДО раскрытия, канон §15),
    ascend на выходе — и при ошибке. ОДНА абстракция для всех рекурсивных
    обходов семейства (ссылки PDF, функции, пространства цвета, выражения
    слоёв, subr шрифтов; RenderOrg.descend() отдаёт её же)."""

    _VEG_MACHINERY = True                # сам механизм оплаты (канон §20)
    __slots__ = ("_budget",)

    def __init__(self, budget):
        self._budget = budget

    def __enter__(self):
        self._budget.descend()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._budget.ascend()
        return False


def nested(budget, fn, *args):
    """fn(*args) уровнем глубже (DescendScope): шаг рекурсивного обхода —
    вложенная функция, пространство цвета, подвыражение, ссылка-родитель."""
    with DescendScope(budget):
        return fn(*args)


def _as_cost(x):
    """Цена из формулы -> целое (канон §2: гормоны — int). Дробь — вверх
    (в сторону опасности), inf/nan/насыщение — 10^18 (страж §14), не число
    — ошибка программиста, громко (TypeError)."""
    if isinstance(x, bool):
        return int(x)
    x = float(x)
    if x != x or x > 1e18:
        return 10 ** 18
    return int(_math.ceil(x)) if x > 0 else 0


class Budget:
    """Единый объект бюджета, тащится насквозь. Без потоков, без глобалок."""

    __slots__ = ("_ticks", "_ceil", "_live", "_peak",
                 "_num", "_den", "_pstack", "_nfloor",
                 "_opcount", "_pgate", "_ppow", "_pden", "_warnings")

    def __init__(self, limits, serotonin_mult=None):
        # серотонин: ПЛОСКАЯ база x множитель. От размера входа НЕ зависит -
        # эмерджентная защита (канон вегетативки), а не калька холста.
        mult = limits.serotonin_mult if serotonin_mult is None else serotonin_mult
        mult = float(mult)
        if mult < 0.0:
            mult = 0.0
        self._ticks = int(int(limits.serotonin_base) * mult)
        # кортизол. Потолок — терпимость зверя: задаётся ЗДЕСЬ, при рождении,
        # и больше НЕ ДВИГАЕТСЯ — ни ужатием «под ожидаемое», ни возвратом
        # (канон §27; урок expect_decode из microimg: подвижный потолок —
        # это скрытый кап). Множитель поднимает ОБА гормона: честный гигант
        # с множителем получает и серотонин, и память (канон §17, §27).
        self._ceil = int(int(limits.max_memory) * mult)
        self._live = 0
        self._peak = 0
        # штраф вложенности
        self._num = int(limits.nest_num)
        self._den = int(limits.nest_den)
        self._nfloor = int(limits.nest_floor)
        self._pstack = [_PEN_SCALE]   # стек штрафов; вершина - текущий
        # упорство: глобальный счётчик операций + параметры сенсибилизации
        self._opcount = 0
        self._pgate = int(limits.persist_gate)
        self._ppow = int(limits.persist_pow)
        self._pden = self._pgate ** self._ppow   # (N/гейт)^p = N^p // гейт^p
        self._warnings = None

    @property
    def warnings(self):
        """Канал предупреждений документа (core_warn): одно существо — один
        документ — один канал на все операции с ним. Рождается при первой
        записи или чтении."""
        if self._warnings is None:
            self._warnings = Warnings(self)
        return self._warnings

    # -------------------- серотонин --------------------
    def stress(self, n):
        """Списать стресс ДО операции. Два раздельных списания со своими чеками
        (правило 3 канона: списал-чек-списал-чек, не суммировать).

        Списание 1 - собственный вес операции со штрафом вложенности, пол не ниже
        n и не ниже 1 (правило 1: даже пустая операция стоит >=1).
        Списание 2 - упорство: сенсибилизация по номеру операции, до гейта ноль.
        """
        self._opcount += 1
        if n.__class__ is not int:              # дробь/inf/nan из формулы — в целое
            n = _as_cost(n)
        # §14: величина больше всего запаса — смерть ДО умножения на штраф
        # (гигантское целое из чужого числа не перемножается вовсе)
        if n > self._ticks:
            self._ticks = -1
            raise LimitExceededError("serotonin exhausted: work/suspicion budget")
        # --- списание 1: собственный вес ---
        pen = self._pstack[-1]
        cost = (n * pen) // _PEN_SCALE
        if cost < n:           # на глубине 0 pen=SCALE -> cost=n; ниже не опускаемся
            cost = n
        if cost < 1:           # пол-в-единицу: ни одна операция не бесплатна
            cost = 1
        self._ticks -= cost
        if self._ticks < 0:
            raise LimitExceededError("serotonin exhausted: work/suspicion budget")
        # --- списание 2: упорство (страховка; гейт держит горячий путь дешёвым) ---
        nop = self._opcount
        if nop > self._pgate:
            extra = (nop ** self._ppow) // self._pden
            if extra:
                self._ticks -= extra
                if self._ticks < 0:
                    raise LimitExceededError(
                        "serotonin exhausted: persistence (operation flood)")

    def stress_field(self, raw_len):
        """Зарядить серотонин ПО ДЛИНЕ поля ДО разбора его значения.

        Для полей под контролем атакующего (гигантский числовой литерал, поле
        длины): сначала платим за длину (видно дёшево), и лишь если бюджет
        пережил - парсим само значение. Литерал на миллион цифр отлетит до того,
        как мы попробуем собрать из него длинное целое.
        """
        self.stress(raw_len)

    # -------------------- вложенность --------------------
    def descend(self):
        """Войти на уровень глубже. Глубже = подозрительнее = дороже, но только
        ВЫШЕ порога nest_floor (честная умеренная вложенность - даром)."""
        self.stress(2)                      # сам факт углубления чего-то стоит
        depth = len(self._pstack) - 1       # глубина, на которой стоим сейчас
        if depth >= self._nfloor:
            nxt = (self._pstack[-1] * self._num) // self._den
            if nxt > _PEN_CAP:
                nxt = _PEN_CAP
            if nxt < self._pstack[-1]:
                nxt = self._pstack[-1]
            self._pstack.append(nxt)
        else:
            self._pstack.append(self._pstack[-1])   # ниже порога штраф не растёт

    def ascend(self):
        """Выйти на уровень выше. Точное восстановление прошлого штрафа (стек)."""
        if len(self._pstack) > 1:
            self._pstack.pop()

    # -------------------- кортизол --------------------
    @property
    def ceiling(self):
        """Потолок кортизола (терпимость зверя, неподвижна с рождения) —
        только чтение: кешам, которые соразмеряют себя с существом."""
        return self._ceil

    def charge(self, n):
        """Зарезервировать n живых байт ДО выделения. Превышение -> LimitExceededError."""
        if n.__class__ is not int:
            n = _as_cost(n)
        if n < 0:
            raise MalformedError("negative allocation size")
        new_live = self._live + n
        if new_live > self._ceil:
            raise LimitExceededError(
                "cortisol exceeded: live memory budget "
                "({0} > {1})".format(new_live, self._ceil))
        self._live = new_live
        if new_live > self._peak:
            self._peak = new_live

    def release(self, n):
        """Освободить n живых байт (парный к charge)."""
        self._live -= n
        if self._live < 0:
            self._live = 0

    def settle(self, baseline, keep=0):
        """Свести живую память к baseline + keep (транзакционное освобождение).
        Операция-транзакция (export/...) в конце вызывает settle, чтобы отпустить
        внутренние буферы разом (после возврата результата они мертвы). Пик НЕ
        трогается. Только уменьшает live, никогда не увеличивает."""
        target = baseline + keep
        if self._live > target:
            self._live = target if target >= 0 else 0

    # `tighten_to_relative` (сужение потолка кортизола «под ожидаемый размер»)
    # УДАЛЁН: подвижный потолок — скрытый кап, запрещён каноном по букве и по
    # духу. Защита от бомбы — аванс по заявленному размеру ДО выделения
    # (канон §25), а не поджатие потолка.

    # -------------------- отчётность --------------------
    @property
    def memory_peak(self):
        return self._peak

    @property
    def memory_ceiling(self):
        """Потолок кортизола — только ЧТЕНИЕ; задан при рождении и статичен."""
        return self._ceil

    @property
    def memory_live(self):
        return self._live

    @property
    def ticks_left(self):
        return self._ticks


def budget_or_new(budget, serotonin_mult=None):
    """Существо публичного входа: переданное вызывающим или НОВОЕ (канон §8:
    процесс без существа не бывает; ТЗ §4.2: рождают только публичные
    входы). Внутри семейства существо передаётся всегда — здесь только
    граница библиотеки (microcrypto, png_image создания PDF)."""
    if budget is not None:
        return budget
    return Budget(DEFAULT, serotonin_mult)

# ---- core_buffer ----
class ChargedBuffer:
    """Растущий байтовый буфер под кортизолом - ЕДИНСТВЕННЫЙ санкционированный
    способ растить большой буфер. extend() заряжает кортизол ПЕРЕД ростом."""

    __slots__ = ("_b", "_buf", "_charged")

    def __init__(self, budget):
        self._b = budget
        self._buf = bytearray()
        self._charged = 0

    def extend(self, chunk):
        n = len(chunk)
        self._b.charge(n)
        self._charged += n
        self._buf.extend(chunk)

    def __len__(self):
        return len(self._buf)

    def take_charged(self):
        """Вернуть содержимое как bytes, ЗАРЯЖЕННЫЕ под кортизол; внутренний
        буфер при этом освобождается. Итог: результат заряжен ровно на свою
        длину, владелец обязан его потом release-нуть (или передать в блок).

        В момент копирования живут и буфер, и копия - заряжаем копию ДО неё,
        так пик отражает реальные 2x (честно, без под-заряда)."""
        n = len(self._buf)
        self._b.charge(n)            # резерв под копию ДО её создания
        result = bytes(self._buf)    # теперь живут буфер(charged) + копия(charged)
        # освобождаем буфер
        self._b.release(self._charged)
        self._charged = 0
        self._buf = bytearray()
        return result                # заряжен на n; владелец отвечает за release(n)

# ---- core_helpers ----
def _small_int(s, default=0, maxlen=9):
    """Ограниченный парс числа из недоверенного атрибута БЕЗ бюджета (§14):
    короткое десятичное -> int, иначе default. Не зовём int() на длинной строке
    (квадратичный парс на Python<3.11; ValueError-лимит на 3.11+). Уже-int -> как есть."""
    if isinstance(s, int):
        return s
    if not isinstance(s, str):
        return default
    t = s.strip()
    neg = t[:1] == "-"
    digits = t[1:] if neg else t
    if digits and len(digits) <= maxlen and digits.isdigit():
        return int(t)
    return default


def _int(s):
    try:
        if len(s) > 18:        # настоящий EMU/индекс короткий; длинное - мусор,
            return 0           # int() на нём не зовём (квадратичный парс)
        return int(s)
    except (TypeError, ValueError):
        return 0


def _gated_int(budget, s, smell, base=10):
    """Раздел 14 канона: гейт по длине ДО int() атакуемой строки. До smell
    символов - даром (int короткой строки дёшев); выше - КВАДРАТИЧНЫЙ заряд
    (зеркалит квадратичность int()), длинный литерал гаснет на гейте раньше
    парса. Не полагаемся на стену CPython sys.set_int_max_str_digits (4300).
    smell - длина «нормального» числа для этого поля из его СМЫСЛА."""
    over = len(s) - smell
    if over > 0:
        budget.stress(over * over)
    return int(s, base)


_EXC_BASE = 1.0003          # основание лавины (float, §19-D)
_EXC_CAP = 10 ** 15         # насыщение: выше не заряжаем (страж бесконечности §14)


def _excess_stress(budget, n, soft):
    """Лавинный серотонин за превышение мягкого порога soft: (1.0003)^(n-soft).
    Считается СТРОГО на float (§19-D: аппаратный O(1); Decimal/bignum ЗАПРЕЩЁН -
    показатель-гигант разнёс бы произвольную точность в бомбу). Показатель гейтится
    по битам ДО возведения (§14). Вызывается по маргиналу - сумма растёт экспоненциально
    по размеру, миллиард вершин гаснет задолго до линейного исчерпания."""
    if n <= soft:
        return
    over = n - soft
    if over.bit_length() > 40:            # §14: over > ~10^12 -> заведомо за гранью,
        budget.stress(_EXC_CAP)           # сразу максимум, БЕЗ float(гигант)/возведения
        return
    try:
        val = _EXC_BASE ** float(over)    # аппаратный float, строго O(1)
    except OverflowError:
        val = float("inf")
    if not val < _EXC_CAP:                # inf/nan/насыщение -> потолок (§14 страж)
        val = _EXC_CAP
    budget.stress(int(val) if val >= 1.0 else 1)


def xml_escape(text):
    """Экранировать спецсимволы XML в текстовом содержимом.

    Живёт в ЯДРЕ, а не в ooxml: ею пользуются слои ниже ooxml (HTML-IR в
    micropdf и microdocx). Когда она лежала в ooxml_xml, а ir_md брал её
    оттуда, сборка micropdf/microdocx (IR без ooxml) падала NameError.

    Одно место вместо пяти одинаковых копий `_esc` в разных модулях: при
    склейке в одно пространство имён они перекрывали друг друга, и правка
    одной копии не влияла на остальные.
    """
    return (str(text).replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def xml_attr(text):
    """Экранировать ЗНАЧЕНИЕ АТРИБУТА XML: как xml_escape + обе кавычки.

    xml_escape — для текста: кавычки там допустимы, а в значении атрибута
    ломают документ. Имена шрифтов, ссылки и прочее из пользовательского
    ввода в атрибуты — только через эту функцию."""
    return (xml_escape(text).replace('"', "&quot;").replace("'", "&apos;"))


_XML_SPACE = " \t\r\n"


def tag_attr(attrs, name):
    """Значение атрибута `name` в тексте тега (или его атрибутов) -> str или
    None. Кавычки любые (XML 1.0 §2.3), пробелы у «=» допустимы (§3.1);
    перед именем — не буква, цифра или «_» (как \\b: «a:val» находит «val»,
    «lastval» — нет). Без регекса: имя не попадает в шаблон."""
    n = len(name)
    at = attrs.find(name) if n else -1
    while at >= 0:
        prev = attrs[at - 1] if at else " "
        if not (prev.isalnum() or prev == "_"):
            k = at + n
            while k < len(attrs) and attrs[k] in _XML_SPACE:
                k += 1
            if attrs[k:k + 1] == "=":
                k += 1
                while k < len(attrs) and attrs[k] in _XML_SPACE:
                    k += 1
                quote = attrs[k:k + 1]
                if quote in ('"', "'"):
                    end = attrs.find(quote, k + 1)
                    if end >= 0:
                        return attrs[k + 1:end]
        at = attrs.find(name, at + 1)
    return None


_HEX_BYTES = frozenset(b"0123456789abcdefABCDEF")      # коды байтов


def percent_decode(text):
    """Проценты URI (RFC 3986 §2.1) -> str: «%» и две шестнадцатеричные
    цифры — байт, прочее как есть, «+» — не пробел; итог — из UTF-8 (битое —
    U+FFFD). Семантика urllib.parse.unquote без urllib: модуль сети либе
    импортировать нельзя (правило системы)."""
    raw = text.encode("utf-8")
    if b"%" not in raw:
        return text
    parts = raw.split(b"%")
    out = bytearray(parts[0])
    for part in parts[1:]:
        if len(part) >= 2 and part[0] in _HEX_BYTES and part[1] in _HEX_BYTES:
            out.append(int(part[:2], 16))
            out += part[2:]
        else:
            out += b"%" + part
    return out.decode("utf-8", "replace")


def wml_linked_runs(runs, relationship):
    """Пары (узел ссылки, XML прогона) -> строчное содержимое абзаца."""
    out = []
    active = None
    rid = None
    for link, fragment in runs:
        if link is not active:
            if rid is not None:
                out.append("</w:hyperlink>")
            active = link
            rid = relationship(link) if link is not None else None
            if rid is not None:
                out.append('<w:hyperlink r:id="%s">' % xml_attr(rid))
        out.append(fragment)
    if rid is not None:
        out.append("</w:hyperlink>")
    return "".join(out)


def wml_field_markers(instruction, rpr="", *, flags=()):
    """Открывающие прогоны и конец составного поля WordprocessingML."""
    begin_flags = "".join(' w:%s="%s"' % (key, xml_attr(value))
                          for key, value in flags if value is not None)
    payloads = (
        '<w:fldChar w:fldCharType="begin"%s/>' % begin_flags,
        '<w:instrText xml:space="preserve">%s</w:instrText>' % xml_escape(instruction),
        '<w:fldChar w:fldCharType="separate"/>',
        '<w:fldChar w:fldCharType="end"/>',
    )
    return tuple("<w:r>%s%s</w:r>" % (rpr, payload) for payload in payloads)


def wml_page_field(cached="1", rpr=""):
    """Поле номера страницы WordprocessingML (§17.16.18) — прогоны абзаца:
    begin, инструкция PAGE, separate, ЗАПАСЁННОЕ значение, end. Без
    separate и значения Word показывает код поля «{ PAGE }», пока его не
    обновят; запасённое значение — то, что Word видит до пересчёта (свой
    номер он ставит сам на каждой странице, отрисовка — тоже). Одно
    представление на семейство: microooxml и microdocx."""
    *opening, end = wml_field_markers(" PAGE ", rpr)
    result = "<w:r>%s<w:t>%s</w:t></w:r>" % (rpr, xml_escape(cached))
    return "".join((*opening, result, end))


def short_int(raw, maxlen=20):
    """`int(str(raw).strip())` с проверкой ШИРИНЫ ПОЛЯ по схеме (канон §25).

    Замена на месте для числовых атрибутов разметки: бросает ValueError так
    же, как `int()`, поэтому окружающие `try/except ValueError` не меняются.

    Это НЕ кеп на работу, а валидация фиксированной ширины поля (§25: «поля
    фиксированной ширины ограничены самой шириной»). Числовые атрибуты OOXML
    типизированы схемой — ST_TwipsMeasure, ST_Coordinate (EMU),
    ST_DecimalNumber и т.п. — это целые до 64 бит: не длиннее 20 знаков со
    знаком. Строка длиннее — нарушение схемы, битый вход, как «12abc»:
    ValueError без вызова int() (парс длинной строки сам квадратичен, §14).
    Работа при этом не ограничивается ничем — ограничено лишь, что считать
    числом этого поля.

    Прежде по умолчанию стояло 12 знаков — на глаз, а не по схеме: законные
    EMU до 14+ цифр отвергались. Это и был кеп; ширина — 20.
    """
    if isinstance(raw, int):
        return raw
    text = str(raw).strip()
    if len(text) > maxlen:
        raise ValueError("numeric attribute too long: %d chars" % len(text))
    return int(text)


def finite_float(raw, maxlen=32):
    """`float(raw)` с гейтом по длине и без бесконечностей (канон §14).

    ValueError, как у `float()`: для строки длиннее `maxlen` и для
    inf/nan («1e999» -> inf ушла бы в координаты и int() растеризатора).
    """
    text = str(raw).strip()
    if len(text) > maxlen:
        raise ValueError("numeric attribute too long: %d chars" % len(text))
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("non-finite numeric attribute")
    return value


def implied_start_point(commands):
    """Начальная точка пути, который НЕ начинается с `moveto`.

    Живёт в ЯДРЕ: ею пользуются и разборщик путей ooxml (ooxml_svgrender), и
    растеризатор путей (render_draw). Когда она лежала в ooxml_svgrender, а
    render_draw брал её оттуда, сборка micropdf (render без ooxml) падала
    NameError при рендере ЛЮБОГО PDF — рендер PDF не работал вовсе.

    По спецификации SVG путь обязан начинаться с moveto, но генераторы это
    нарушают: движок формул выдаёт точку многоточия путём из одних `C` и
    `Z`. Тогда текущая точка не определена, и начало координат даёт длинный
    шип из левого верхнего угла к первому сегменту.

    У ЗАМКНУТОГО пути начало совпадает с концом последнего сегмента —
    именно туда его возвращает `Z`. У незамкнутого берём конец первого:
    точнее взять неоткуда.

    `commands` — список кортежей вида `(буква, числа…)` в абсолютных
    координатах. Возвращает (x, y).
    """
    if not commands or commands[0][0] in ("M", "m"):
        return None
    closed = any(c[0] in ("Z", "z") for c in commands)
    source = None
    for command in (reversed(commands) if closed else commands):
        if command[0] in ("Z", "z"):
            continue
        source = command
        break
    if source is None:
        return None
    base = source[0].upper()
    if base == "C" and len(source) >= 7:
        return (source[5], source[6])
    if base in ("S", "Q") and len(source) >= 5:
        return (source[3], source[4])
    if base in ("L", "T", "M") and len(source) >= 3:
        return (source[1], source[2])
    if base == "A" and len(source) >= 8:
        return (source[6], source[7])
    if base == "H" and len(source) >= 2:
        return (source[1], 0.0)
    if base == "V" and len(source) >= 2:
        return (0.0, source[1])
    return None


def markdown_literal(value, *, cell=False):
    """Quote data before adding Markdown structure. Decode entities only after tokenization."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for i, char in enumerate(value):
        if char == "\n":
            out.append("<br>" if cell else "\n")
        elif char == "|" and cell:
            out.append("\\|")
        elif (char in "&<>\\`*_[]" or (cell and
              ((i == 0 and char in "='^") or (char.isspace() and i in (0, len(value)-1))))):
            out.append("&#%d;" % ord(char))
        else:
            out.append(char)
    return "".join(out)

# ---- core_opc ----
from xml.parsers import expat as opc_expat


OPC_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
OPC_RELATIONS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
_OPC_MAIN_TYPES = {
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml': "docx",
    'application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml': "docx",
    'application/vnd.ms-word.document.macroenabled.main+xml': "docx",
    'application/vnd.ms-word.template.macroenabledtemplate.main+xml': "docx",
    'application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml': "pptx",
    'application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml': "pptx",
    'application/vnd.openxmlformats-officedocument.presentationml.template.main+xml': "pptx",
    'application/vnd.ms-powerpoint.presentation.macroenabled.main+xml': "pptx",
    'application/vnd.ms-powerpoint.slideshow.macroenabled.main+xml': "pptx",
    'application/vnd.ms-powerpoint.template.macroenabled.main+xml': "pptx",
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml': "xlsx",
    'application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml': "xlsx",
    'application/vnd.ms-excel.sheet.macroenabled.main+xml': "xlsx",
    'application/vnd.ms-excel.template.macroenabled.main+xml': "xlsx",
}


def opc_rels_path(owner):
    """Путь к файлу отношений владельца. "" -> корень пакета."""
    if not owner:
        return "_rels/.rels"
    if "/" in owner:
        head, tail = owner.rsplit("/", 1)
        return "%s/_rels/%s.rels" % (head, tail)
    return "_rels/%s.rels" % owner


def part_target(owner, part):
    """Ссылка на часть относительно каталога владельца отношения."""
    return posixpath.relpath(part, posixpath.dirname(owner) or ".")


def resolve_part_target(owner, target):
    """Внутренний Target из отношения OPC -> имя части в пакете."""
    if target.startswith("/"):
        return target.lstrip("/")
    path = posixpath.normpath(posixpath.join(posixpath.dirname(owner), target))
    return path if path != ".." and not path.startswith("../") else ""


def opc_records(raw, namespace, root_name, budget):
    """Read direct OPC entries. Extension elements can contain their own vocabulary."""
    budget.stress(1)
    budget.stress(len(raw) // 128)
    parser = opc_expat.ParserCreate(namespace_separator=" ")
    depth = 0
    records = []

    def start(tag, attrs):
        nonlocal depth
        depth += 1
        budget.stress(1)
        if depth == 1 and tag != namespace + " " + root_name:
            raise MalformedError("unexpected OPC root: %s" % tag)
        if depth == 2:
            uri, _, local = tag.rpartition(" ")
            if uri == namespace:
                records.append((local, attrs))

    def end(tag):
        nonlocal depth
        depth -= 1

    def reject_dtd(*args):
        raise MalformedError("a document type declaration is invalid in an OPC part")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = reject_dtd
    try:
        parser.Parse(raw, True)
    except opc_expat.ExpatError as exc:
        raise MalformedError("cannot read OPC %s: %s" % (root_name, exc)) from exc
    return records


def opc_types(raw, budget):
    budget.stress(1)
    defaults, overrides = {}, {}
    for kind, attrs in opc_records(raw, OPC_TYPES, "Types", budget):
        if kind == "Default":
            mapping, key = defaults, attrs.get("Extension", "").casefold()
        elif kind == "Override":
            mapping, key = overrides, attrs.get("PartName", "").lstrip("/")
        else:
            continue
        if not key or not attrs.get("ContentType") or key in mapping:
            raise MalformedError("invalid or duplicate content type declaration: %s" % key)
        mapping[key] = attrs["ContentType"]
    return defaults, overrides


def opc_relations(raw, budget):
    budget.stress(1)
    result, ids = [], set()
    for kind, attrs in opc_records(raw, OPC_RELATIONS, "Relationships", budget):
        if kind != "Relationship":
            continue
        rid, typ, target = attrs.get("Id"), attrs.get("Type"), attrs.get("Target")
        if not rid or not typ or not target or rid in ids:
            raise MalformedError("invalid or duplicate package relationship: %s" % rid)
        ids.add(rid)
        result.append((rid, typ, target, attrs.get("TargetMode")))
    return result


def opc_main_part(links):
    main = None
    for _, typ, target, mode in links:
        if typ == _OFFICE_REL and mode != "External":
            part = resolve_part_target("", target)
            if main is not None or part in ("", ".", "..") or part.startswith("../"):
                raise MalformedError("ambiguous or invalid officeDocument relationship")
            main = part
    return main


def opc_main_format(content_type):
    return _OPC_MAIN_TYPES.get((content_type or "").casefold())


def opc_zip_main(archive, budget):
    """Resolve the two metadata members with the same rules as the open editor."""
    budget.stress(1)

    def metadata(name, parse_part):
        size = archive.getinfo(name).file_size
        budget.charge(size)
        try:
            return parse_part(archive.read(name), budget)
        finally:
            budget.release(size)

    main = opc_main_part(metadata("_rels/.rels", opc_relations))
    if not main:
        return None, None
    archive.getinfo(main)
    defaults, overrides = metadata("[Content_Types].xml", opc_types)
    mime = overrides.get(main) or defaults.get(main.rpartition(".")[2].casefold())
    return main, opc_main_format(mime)

# ---- core_sfnt ----
#: Точки (канон §10: типично -> тяжело-честно -> ×10).
SOFT_FACES = 1000           # граней в коллекции: 2–20 / ~100
SOFT_TABLES = 600           # таблиц: 10–30 / ~60
SOFT_NAMES = 20000          # записей name: 20–300 / ~2000 (много языков)
#: Наибольшая таблица имён/OS2/post/head, которую стоит читать для сведений.
_INFO_TABLE_MAX = 1 << 20

_SFNT_TAGS = (b"\x00\x01\x00\x00", b"true", b"OTTO")
_NAME_IDS = (1, 2, 4, 6, 16, 17, 21, 22)


def _sfnt_u16(d, o):
    return struct.unpack_from(">H", d, o)[0]


def _sfnt_u32(d, o):
    return struct.unpack_from(">I", d, o)[0]


class SfntProbe(object):
    """Каталог одной грани SFNT/TTC/WOFF. tables: {тег: (смещение, длина,
    сжатая_длина)} — у SFNT сжатая = длина."""

    _VEG_EXEMPT = {"outlines": "вид контуров по уже разобранному каталогу — атом",
                   "release": "отпуск кортизола — сам механизм учёта"}

    def __init__(self, read, size, budget, index=0):
        budget.stress(1)
        self.read = read
        self.size = size
        self.b = budget
        self.index = index
        self.face_count = 1
        self.is_woff = False
        head = self._get(0, 12)
        tag = head[:4]
        base = 0
        if tag == b"wOFF":
            self._woff_dir()
            return
        if tag == b"ttcf":
            n = _sfnt_u32(head, 8)
            budget.stress(1)
            self._fits(12, 4 * n)           # таблица смещений — в файле
            budget.stress(min(n, 1 << 20))
            _excess_stress(budget, n, SOFT_FACES)
            self.face_count = n
            if not 0 <= index < n:
                raise MalformedError("face %d is outside the collection" % index)
            base = _sfnt_u32(self._get(12 + 4 * index, 4), 0)
            tag = self._get(base, 4)
        elif index != 0:
            raise MalformedError("face %d requested from a single-face font" % index)
        if tag not in _SFNT_TAGS:
            raise MalformedError("not an SFNT font: %r" % tag)
        num = _sfnt_u16(self._get(base + 4, 2), 0)
        self._fits(base + 12, 16 * num)     # каталог — в файле
        budget.stress(num)
        _excess_stress(budget, num, SOFT_TABLES)
        raw = self._get(base + 12, 16 * num)
        self.tables = {}
        for i in range(num):
            t, _, off, ln = struct.unpack_from(">4sIII", raw, 16 * i)
            if off + ln <= size:
                self.tables[t.decode("latin-1")] = (off, ln, ln)

    def _fits(self, off, n):
        """Заявленная структура лежит в файле (OpenType: каталог и
        таблица смещений коллекции — внутри файла). Проверка геометрии ДО
        начисления работы по заявленному числу: каталог за концом файла —
        битый вход, а не повод для лавины."""
        self.b.stress(1)
        if off < 0 or n < 0 or off + n > self.size:
            raise MalformedError("SFNT: table directory beyond end of file")

    def _get(self, off, n):
        self.b.stress(1)
        if off < 0 or n < 0 or off + n > self.size:
            raise MalformedError("SFNT: read beyond end of file")
        data = self.read(off, n)
        if len(data) != n:
            raise MalformedError("SFNT: file shorter than declared")
        return data

    def _woff_dir(self):
        """WOFF 1.0: заголовок 44 байта, записи каталога по 20 байт."""
        self.b.stress(1)
        self.is_woff = True
        h = self._get(0, 44)
        self.flavor = h[4:8]
        num = _sfnt_u16(h, 12)
        self.total_sfnt = _sfnt_u32(h, 16)
        self._fits(44, 20 * num)            # каталог WOFF — в файле
        self.b.stress(num)
        _excess_stress(self.b, num, SOFT_TABLES)
        raw = self._get(44, 20 * num)
        self.tables = {}
        for i in range(num):
            t, off, comp, orig, _ = struct.unpack_from(">4sIIII", raw, 20 * i)
            if off + comp <= self.size and comp <= orig:
                self.tables[t.decode("latin-1")] = (off, orig, comp)

    def outlines(self):
        if "CFF " in self.tables:
            return "cff"
        if "glyf" in self.tables and "loca" in self.tables:
            return "glyf"
        return None

    def table(self, tag, limit=_INFO_TABLE_MAX):
        """Байты таблицы (WOFF — распакованные) или None. Кортизол на длину
        заряжен; вызывающий отпускает: `probe.release(data)`."""
        self.b.stress(1)
        ent = self.tables.get(tag)
        if ent is None:
            return None
        off, orig, comp = ent
        if orig > limit:
            return None
        self.b.charge(orig)                     # заявленное — ДО чтения (§25)
        done = False
        try:
            raw = self._get(off, comp)
            if comp != orig:
                self.b.stress(comp >> 10)
                raw = zlib.decompressobj().decompress(raw, orig + 1)
                if len(raw) != orig:
                    raise MalformedError("WOFF: table %r has a wrong length" % tag)
            done = True
            return raw
        finally:
            if not done:                        # сбой — заряд не держим
                self.b.release(orig)

    def release(self, data):
        if data is not None:
            self.b.release(len(data))


def sfnt_describe(probe, budget):
    """Сведения о грани для подбора: имена (семейство, начертание — все
    языки), вес, ширина, курсив, PANOSE, моноширинность, вид контуров."""
    budget.stress(1)
    out = {"families": [], "styles": [], "full": "", "postscript": "",
           "weight": 400, "width": 5, "italic": False, "oblique": False,
           "bold_bit": False, "panose": "", "mono": False,
           "fixed_pitch": None, "outlines": probe.outlines()}
    data = probe.table("name")
    try:
        if data is not None:
            _sfnt_names(data, out, budget)
    finally:
        probe.release(data)
    data = probe.table("OS/2")
    try:
        if data is not None and len(data) >= 64:
            out["weight"] = _sfnt_u16(data, 4)
            out["width"] = _sfnt_u16(data, 6)
            panose = data[32:42]
            out["panose"] = panose.hex()
            sel = _sfnt_u16(data, 62)
            out["italic"] = bool(sel & 0x01)
            out["bold_bit"] = bool(sel & 0x20)
            out["oblique"] = bool(sel & 0x200)
            if panose[0] == 2 and panose[3] == 9:
                out["mono"] = True
    finally:
        probe.release(data)
    data = probe.table("head")
    try:
        if data is not None and len(data) >= 46:
            mac = _sfnt_u16(data, 44)
            out["italic"] = out["italic"] or bool(mac & 0x02)
            out["bold_bit"] = out["bold_bit"] or bool(mac & 0x01)
    finally:
        probe.release(data)
    data = probe.table("post")
    try:
        if data is not None and len(data) >= 16:
            out["fixed_pitch"] = bool(_sfnt_u32(data, 12))
            out["mono"] = out["mono"] or out["fixed_pitch"]
    finally:
        probe.release(data)
    return out


def _sfnt_names(data, out, budget):
    """Таблица name: записи 1/16/21 — семейство, 2/17/22 — начертание, 4 —
    полное имя, 6 — PostScript. Платформы 0 и 3 — UTF-16BE, 1 (Mac,
    кодировка 0) — Mac Roman; прочие кодировки — мимо."""
    budget.stress(1)
    if len(data) < 6:
        return
    cnt, so = _sfnt_u16(data, 2), _sfnt_u16(data, 4)
    budget.stress(cnt >> 4)
    _excess_stress(budget, cnt, SOFT_NAMES)
    fams, styles = [], []
    for i in range(cnt):
        q = 6 + 12 * i
        if q + 12 > len(data):
            break
        pid, eid, lid, nid, ln, o = struct.unpack_from(">HHHHHH", data, q)
        if nid not in _NAME_IDS:
            continue
        raw = data[so + o:so + o + ln]
        if pid in (0, 3):
            text = raw.decode("utf-16-be", "replace")
        elif pid == 1 and eid == 0:
            text = raw.decode("mac_roman", "replace")
        else:
            continue
        text = text.strip("\x00 ").strip()
        if not text:
            continue
        # предпочтение платформе 3 (Windows): ставим её записи первыми
        rank = 0 if pid == 3 else 1
        if nid in (1, 16, 21):
            fams.append((rank, nid != 1, text))
        elif nid in (2, 17, 22):
            styles.append((rank, nid != 2, text))
        elif nid == 4 and not out["full"]:
            out["full"] = text
        elif nid == 6 and not out["postscript"]:
            out["postscript"] = text
    for key, items in (("families", fams), ("styles", styles)):
        seen = []
        for _, _, text in sorted(items, key=lambda r: (r[0], r[1])):
            if text not in seen:
                seen.append(text)
        out[key] = seen


def bytes_reader(data):
    """`read(смещение, длина)` для байтов в памяти."""
    return lambda off, n: data[off:off + n]


def sfnt_identity(data, budget):
    """Программа шрифта TrueType / OpenType -> {name, serif, bold, italic,
    mono} — только то, что в ней ЯВНО записано (спецификация OpenType):
      name  — семейство (nameID 1), предпочтительно платформы 3;
      serif — PANOSE: тип 2 (текстовый), засечки 2..10 — да, 11..15 — нет;
      bold / italic — OS/2 fsSelection (бит 5 / бит 0), вес >= 600;
      mono  — post isFixedPitch или PANOSE пропорции 9.
    Битая программа (чужой файл) — пустой результат, не исключение."""
    budget.stress(1)
    if len(data) < 12 or bytes(data[:4]) not in _SFNT_TAGS:
        return {}
    try:
        info = sfnt_describe(SfntProbe(bytes_reader(data), len(data), budget),
                             budget)
    except (MalformedError, struct.error, IndexError, ValueError):
        return {}
    out = {}
    if info["families"]:
        out["name"] = info["families"][0]
    if info["panose"]:
        pan = bytes.fromhex(info["panose"])
        out["bold"] = info["bold_bit"] or info["weight"] >= 600
        out["italic"] = info["italic"]
        if pan[0] == 2:
            if 2 <= pan[1] <= 10:
                out["serif"] = True
            elif 11 <= pan[1] <= 15:
                out["serif"] = False
    if info["mono"]:
        out["mono"] = True
    elif info["fixed_pitch"] is not None:
        out["mono"] = False                     # post есть и говорит «нет»
    return out


def woff_to_sfnt(data, budget):
    """WOFF 1.0 -> байты SFNT (для загрузки грани). Кортизол — по
    ЗАЯВЛЕННОМУ totalSfntSize до сборки; фактическое больше — битый вход."""
    budget.stress(1)
    probe = SfntProbe(bytes_reader(data), len(data), budget)
    if not probe.is_woff:
        raise MalformedError("not a WOFF file")
    tags = sorted(probe.tables)
    n = len(tags)
    total = probe.total_sfnt
    budget.charge(total)
    try:
        body = []
        off = 12 + 16 * n
        recs = []
        for t in tags:
            tbl = probe.table(t, limit=total)
            if tbl is None:
                raise MalformedError("WOFF: table %r exceeds the file" % t)
            try:
                recs.append(struct.pack(">4sIII", t.encode("latin-1"), 0, off,
                                        len(tbl)))
                pad = b"\0" * (-len(tbl) % 4)
                body.append(bytes(tbl) + pad)
                off += len(tbl) + len(pad)
            finally:
                probe.release(tbl)
            if off > total + 16 * n + 12 + 4 * n:
                raise MalformedError("WOFF: tables exceed the declared size")
        sel = 1
        while sel * 2 <= n:
            sel *= 2
        es = sel.bit_length() - 1
        head = struct.pack(">4sHHHH", probe.flavor, n, sel * 16, es,
                           n * 16 - sel * 16)
        return head + b"".join(recs) + b"".join(body)
    finally:
        budget.release(total)

# ---- core_png ----
_SIG = b"\x89PNG\r\n\x1a\n"


def _png_header(data, org):
    """(w, h, ch, idat) по чанкам или None (не PNG / не RGB(A) 8 бит)."""
    org.stress(1)
    if data[:8] != _SIG:
        return None
    i = 8
    w = h = ct = bd = 0
    idat = bytearray()
    while i + 8 <= len(data):
        org.stress(1)                            # чанк — операция (ярус A)
        ln = struct.unpack(">I", data[i:i + 4])[0]
        typ = data[i + 4:i + 8]
        if typ == b"IHDR":
            if i + 18 > len(data):
                return None
            w, h, bd, ct = struct.unpack(">IIBB", data[i + 8:i + 18])
        elif typ == b"IDAT":
            idat += data[i + 8:i + 8 + ln]
        elif typ == b"IEND":
            break
        i += 12 + ln
    if bd != 8 or ct not in (2, 6) or w == 0 or h == 0:
        return None
    return w, h, (3 if ct == 2 else 4), idat


def _unfilter(raw, w, h, ch):
    """Снятие фильтров (PNG §9) -> строки пикселей подряд (RGB или RGBA).
    Атом: работа оплачена вызывающим пачкой."""
    stride = w * ch
    out = bytearray()
    prev = bytearray(stride)
    p = 0
    for _ in range(h):
        f = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        for x in range(stride):
            a = line[x - ch] if x >= ch else 0
            b = prev[x]
            c = prev[x - ch] if x >= ch else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                line[x] = (line[x] + (a if (pa <= pb and pa <= pc)
                                      else (b if pb <= pc else c))) & 255
        out += line
        prev = line
    return out


def _decode(data, org, out_ch):
    """Общий путь: заголовок -> аванс по заявленному -> распаковка не больше
    заявленного -> фильтры -> (w, h, src_ch, pixels) или None."""
    head = _png_header(data, org)
    if head is None:
        return None
    w, h, ch, idat = head
    raw_bytes = h * (1 + w * ch)                 # поля по 4 байта: §14 безопасно
    out_bytes = w * h * out_ch
    org.charge(raw_bytes)                        # аванс ДО распаковки (§25)
    try:
        org.charge(2 * out_bytes)                # строки без фильтров + выдача
        try:
            org.stress(raw_bytes // 64)          # попиксельные циклы — пачкой
            inflater = zlib.decompressobj()
            try:
                raw = inflater.decompress(bytes(idat), raw_bytes)
            except zlib.error:
                return None
            if inflater.unconsumed_tail or len(raw) < raw_bytes:
                return None                      # больше/меньше заявленного
            return w, h, ch, _unfilter(raw, w, h, ch)
        finally:
            org.release(2 * out_bytes)
    finally:
        org.release(raw_bytes)


def png_decode_rgb(data, org):
    """PNG -> (w, h, rgb_bytes) или None. Альфа отбрасывается."""
    org.stress(1)
    got = _decode(data, org, 3)
    if got is None:
        return None
    w, h, ch, px = got
    if ch == 3:
        return (w, h, bytes(px))
    out = bytearray(w * h * 3)
    out[0::3], out[1::3], out[2::3] = px[0::4], px[1::4], px[2::4]
    return (w, h, bytes(out))


def png_decode_bgra(data, org):
    """PNG -> (w, h, bgra_bytes) или None (для композиции растра)."""
    org.stress(1)
    got = _decode(data, org, 4)
    if got is None:
        return None
    w, h, ch, px = got
    out = bytearray(w * h * 4)
    if ch == 4:
        out[0::4], out[1::4], out[2::4], out[3::4] = \
            px[2::4], px[1::4], px[0::4], px[3::4]
    else:
        out[0::4], out[1::4], out[2::4] = px[2::3], px[1::3], px[0::3]
        out[3::4] = b"\xff" * (w * h)
    return (w, h, bytes(out))

# ---- core_jpeg ----
_SOF = frozenset((0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                  0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF))
_NO_LENGTH = frozenset([0x01, 0xD8, 0xD9] + list(range(0xD0, 0xD8)))


def is_jpeg(data):
    """Начинается ли с SOI и маркера (FF D8 FF)."""
    return bytes(data[:3]) == b"\xff\xd8\xff"


def jpeg_info(data, budget):
    """JPEG -> (ширина, высота, компонент, точность) или None (не JPEG,
    нет кадра, обрыв). Каждый сегмент — операция (пол-в-единицу); число
    сегментов не больше len/4 — работа ограничена входом."""
    budget.stress(1)
    if not is_jpeg(data):
        return None
    n = len(data)
    pos = 2
    while pos + 1 < n:
        budget.stress(1)
        if data[pos] != 0xFF:
            return None                       # мусор вместо маркера
        marker = data[pos + 1]
        if marker == 0xFF:                    # заполнитель
            pos += 1
            continue
        pos += 2
        if marker in _NO_LENGTH:
            if marker == 0xD9:                # EOI до кадра
                return None
            continue
        if pos + 2 > n:
            return None
        length = (data[pos] << 8) | data[pos + 1]
        if length < 2 or pos + length > n:
            return None
        if marker in _SOF:
            if length < 8:
                return None
            precision = data[pos + 2]
            height = (data[pos + 3] << 8) | data[pos + 4]
            width = (data[pos + 5] << 8) | data[pos + 6]
            comps = data[pos + 7]
            if width == 0 or height == 0 or comps == 0:
                return None                   # высота 0 (DNL) не поддержана
            return width, height, comps, precision
        if marker == 0xDA:                    # SOS до кадра — битый
            return None
        pos += length
    return None

# ---- core_microimg ----
class MicroimgOrganism(object):
    """Бюджет нашего существа в интерфейсе организма microimg."""

    _VEG_MACHINERY = True                # сам механизм оплаты (канон §20)

    #: Худший случай байт на пиксель — округление в сторону опасности (§4).
    _WORST_BPP = 8
    #: Грубая оценка ячейки списка чисел (alloc_intlist).
    _INT_COST = 32

    def __init__(self, budget, mi, note=None):
        self._budget = budget
        self._mi = mi
        self._note = note
        self._refusal = None
        self._op_num = 0
        self._totals = {}

    def __getattr__(self, name):
        if name.startswith("__") or name in ("_budget", "_mi", "_note"):
            raise AttributeError(name)
        home = getattr(self._mi, "Homeostasis", None)
        if home is None:
            raise AttributeError(name)
        attr = getattr(home, name)             # AttributeError — как есть
        if isinstance(attr, types.MemberDescriptorType):
            raise AttributeError(name)
        if callable(attr) and not isinstance(attr, type):
            return types.MethodType(attr, self)
        return attr

    # --- серотонин -----------------------------------------------------
    def _request(self, operation, *args):
        # A decoder may translate an arbitrary Exception to an image error,
        # or recover from it. Neither changes a refusal by the caller.
        if self._refusal is not None:
            raise self._refusal
        try:
            return operation(*args)
        except Exception as refusal:
            self._refusal = refusal
            raise

    def stress(self, n=1):
        self._request(self._budget.stress, n)

    spend = stress

    def bit_gate(self, x, keep=24):
        extra = int(x).bit_length() - keep
        if extra > 0:
            self.stress(extra * extra)

    @contextmanager
    def descend(self):
        self._request(self._budget.descend)
        try:
            yield self
        finally:
            self._budget.ascend()

    def note_repair(self, reason):
        if self._note is not None:
            self._request(self._note, reason)

    # --- кортизол -------------------------------------------------------
    def charge(self, n):
        self._request(self._budget.charge, n)

    def release(self, n):
        self._budget.release(n)

    @contextmanager
    def scope(self):
        mark = self._budget.memory_live
        try:
            yield self
        finally:
            self._budget.settle(mark)

    def alloc_bytes(self, n):
        self.charge(n)
        return bytearray(n)

    def alloc_ints32(self, n):
        self.charge(n * 4)
        return array.array("i", bytes(4 * n))

    def alloc_uint16(self, n):
        self.charge(n * 2)
        return array.array("H", bytes(2 * n))

    def alloc_intlist(self, n, fill=0):
        self.charge(n * self._INT_COST)
        return [fill] * n

    # --- ворота фазы ------------------------------------------------------
    def require_geometry(self, width, height, fmt):
        self.stress(1)
        if width <= 0 or height <= 0:
            raise getattr(self._mi, "MalformedError", ValueError)(
                "non-positive dimensions %dx%d" % (width, height))
        self.bit_gate(width, 16)
        self.bit_gate(height, 16)
        pixels = width * height
        need = pixels * self._WORST_BPP
        # Пробный заряд: упрётся в потолок кортизола ДО выделения (§25).
        self.charge(need)
        self._budget.release(need)
        return pixels

    def expect_decode(self, *args, **kwargs):
        # НИЧЕГО: серотонин только списывается, потолок статичен.
        self.stress(1)

    # --- только чтение ----------------------------------------------------
    @property
    def serotonin(self):
        return self._budget.ticks_left

    @property
    def _cort_cap(self):
        # Нативное ядро получает одновременно живую память и абсолютный потолок.
        return self._budget.memory_ceiling

    @property
    def cortisol(self):
        return self._budget.memory_live

    @property
    def cortisol_peak(self):
        return self._budget.memory_peak

    @cortisol_peak.setter
    def cortisol_peak(self, value):
        # Эту память ядро уже освободило. Учесть пик через тот же бюджет,
        # сохраняя текущий объём и проверку потолка.
        if value > self._budget.memory_peak:
            extra = value - self._budget.memory_live
            self.charge(extra)
            self._budget.release(extra)

    max_pixels = None


def microimg_call(budget, mi, fn, *args, **kwargs):
    """Вызов её функции на нашем существе: под нашим scope (net-zero
    гарантирует наша сторона), с различимой паникой (канон §28).

    Её вегетативный отказ -> наш LimitExceededError; наше истощение, которое
    она завернула в свою ошибку («unexpected LimitExceededError»), ищется в
    цепочке причин и пробрасывается; её «битый вход» -> None. Шаг по
    цепочке причин оплачен (не кеп).
    """
    budget.stress(1)
    mi_limit = getattr(mi, "LimitExceededError", ())
    mi_image = getattr(mi, "ImageError", ())
    bridge = kwargs.get("homeostasis")
    mark = budget.memory_live
    try:
        return fn(*args, **kwargs)
    except LimitExceededError:
        raise
    except mi_limit as exc:
        raise LimitExceededError(str(exc)) from exc
    except mi_image as exc:
        cause = exc
        while cause is not None:
            budget.stress(1)
            if isinstance(cause, LimitExceededError):
                raise cause
            cause = cause.__cause__ or cause.__context__
        return None
    finally:
        budget.settle(mark)
        if isinstance(bridge, MicroimgOrganism) and bridge._refusal is not None:
            refusal, bridge._refusal = bridge._refusal, None
            raise refusal from None

# ---- core_svgsize ----
_SVGSIZE_ROOT = re.compile(r"<svg\b[^>]*", re.I)
_SVGSIZE_ATTR = re.compile(r"""\b(width|height|viewBox)\s*=\s*["']([^"']*)["']""")
_SVG_VIEWPORT_ROOT = re.compile(r"<svg\b[^>]*>", re.I)
_SVG_VIEWPORT_SIZE = re.compile(r"""\s(width|height)\s*=\s*("[^"]*"|'[^']*')""", re.I)
_SVGSIZE_LENGTH = re.compile(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)(px|pt|pc|mm|cm|in)?",
                             re.I)
_SVGSIZE_PX = {"px": 1, "pt": 96 / 72, "pc": 16,
               "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96}
SVG_RASTER_DPI = 200

#: Размер по умолчанию, если SVG о нём ничего не сказал.
_SVGSIZE_DEFAULT = (300, 200)


def _svgsize_positive(text, length=False):
    """Конечное положительное число, для размеров — в пикселях."""
    match = _SVGSIZE_LENGTH.fullmatch((text or "").strip())
    if not match or (not length and match.group(2) is not None):
        return None
    value = float(match.group(1)) * _SVGSIZE_PX[(match.group(2) or "px").lower()]
    return value if math.isfinite(value) and value > 0 else None


def svg_pixel_size(svg):
    """Натуральный размер SVG в пикселях: width/height корня, иначе viewBox,
    иначе 300x200. Вход — str или bytes."""
    if isinstance(svg, (bytes, bytearray)):
        svg = bytes(svg).decode("utf-8", "replace")
    m = _SVGSIZE_ROOT.search(svg or "")
    attrs = dict(_SVGSIZE_ATTR.findall(m.group(0))) if m else {}
    w = _svgsize_positive(attrs.get("width"), length=True)
    h = _svgsize_positive(attrs.get("height"), length=True)
    if w and h:
        return (max(1, int(math.ceil(w))), max(1, int(math.ceil(h))))
    parts = [_svgsize_positive(p) for p in
             (attrs.get("viewBox") or "").replace(",", " ").split()]
    if len(parts) == 4 and parts[2] and parts[3]:
        return (max(1, int(math.ceil(parts[2]))),
                max(1, int(math.ceil(parts[3]))))
    return _SVGSIZE_DEFAULT


def svg_fit_viewport(svg, target, budget):
    """Пиксельные размеры корня для целевой рамки при прежнем viewBox."""
    budget.stress(1)
    if target is None:
        return svg
    budget.stress(len(svg) // 4096)
    root = _SVG_VIEWPORT_ROOT.search(svg)
    if root is None:
        return svg
    w, h = (max(1, int(round(side))) for side in target)
    head = _SVG_VIEWPORT_SIZE.sub("", root.group(0))
    if not re.search(r"\sviewBox\s*=", head, re.I):
        nw, nh = svg_pixel_size(svg)
        head = head[:4] + ' viewBox="0 0 %g %g"' % (nw, nh) + head[4:]
    head = head[:4] + ' width="%d" height="%d"' % (w, h) + head[4:]
    return svg[:root.start()] + head + svg[root.end():]

# ---- core_units ----
#: ECMA-376 §20.1.2.1 (ST_Coordinate): 1 pt = 12 700 EMU — целое, точное.
#: Деление в Python 3 даёт дробь и с целым, поэтому int подходит всем.
EMU_PER_PT = 12700

# ---- core_symbolfont ----
#: Adobe Symbol: код шрифта -> Юникод (189 знаков).
SYMBOL = {
    0x20: 0x0020, 0x21: 0x0021, 0x22: 0x2200, 0x23: 0x0023, 0x24: 0x2203,
    0x25: 0x0025, 0x26: 0x0026, 0x27: 0x220B, 0x28: 0x0028, 0x29: 0x0029,
    0x2A: 0x2217, 0x2B: 0x002B, 0x2C: 0x002C, 0x2D: 0x2212, 0x2E: 0x002E,
    0x2F: 0x002F, 0x30: 0x0030, 0x31: 0x0031, 0x32: 0x0032, 0x33: 0x0033,
    0x34: 0x0034, 0x35: 0x0035, 0x36: 0x0036, 0x37: 0x0037, 0x38: 0x0038,
    0x39: 0x0039, 0x3A: 0x003A, 0x3B: 0x003B, 0x3C: 0x003C, 0x3D: 0x003D,
    0x3E: 0x003E, 0x3F: 0x003F, 0x40: 0x2245, 0x41: 0x0391, 0x42: 0x0392,
    0x43: 0x03A7, 0x44: 0x0394, 0x45: 0x0395, 0x46: 0x03A6, 0x47: 0x0393,
    0x48: 0x0397, 0x49: 0x0399, 0x4A: 0x03D1, 0x4B: 0x039A, 0x4C: 0x039B,
    0x4D: 0x039C, 0x4E: 0x039D, 0x4F: 0x039F, 0x50: 0x03A0, 0x51: 0x0398,
    0x52: 0x03A1, 0x53: 0x03A3, 0x54: 0x03A4, 0x55: 0x03A5, 0x56: 0x03C2,
    0x57: 0x03A9, 0x58: 0x039E, 0x59: 0x03A8, 0x5A: 0x0396, 0x5B: 0x005B,
    0x5C: 0x2234, 0x5D: 0x005D, 0x5E: 0x22A5, 0x5F: 0x005F, 0x60: 0xF8E5,
    0x61: 0x03B1, 0x62: 0x03B2, 0x63: 0x03C7, 0x64: 0x03B4, 0x65: 0x03B5,
    0x66: 0x03C6, 0x67: 0x03B3, 0x68: 0x03B7, 0x69: 0x03B9, 0x6A: 0x03D5,
    0x6B: 0x03BA, 0x6C: 0x03BB, 0x6D: 0x00B5, 0x6E: 0x03BD, 0x6F: 0x03BF,
    0x70: 0x03C0, 0x71: 0x03B8, 0x72: 0x03C1, 0x73: 0x03C3, 0x74: 0x03C4,
    0x75: 0x03C5, 0x76: 0x03D6, 0x77: 0x03C9, 0x78: 0x03BE, 0x79: 0x03C8,
    0x7A: 0x03B6, 0x7B: 0x007B, 0x7C: 0x007C, 0x7D: 0x007D, 0x7E: 0x223C,
    0xA0: 0x20AC, 0xA1: 0x03D2, 0xA2: 0x2032, 0xA3: 0x2264, 0xA4: 0x2044,
    0xA5: 0x221E, 0xA6: 0x0192, 0xA7: 0x2663, 0xA8: 0x2666, 0xA9: 0x2665,
    0xAA: 0x2660, 0xAB: 0x2194, 0xAC: 0x2190, 0xAD: 0x2191, 0xAE: 0x2192,
    0xAF: 0x2193, 0xB0: 0x00B0, 0xB1: 0x00B1, 0xB2: 0x2033, 0xB3: 0x2265,
    0xB4: 0x00D7, 0xB5: 0x221D, 0xB6: 0x2202, 0xB7: 0x2022, 0xB8: 0x00F7,
    0xB9: 0x2260, 0xBA: 0x2261, 0xBB: 0x2248, 0xBC: 0x2026, 0xBD: 0xF8E6,
    0xBE: 0xF8E7, 0xBF: 0x21B5, 0xC0: 0x2135, 0xC1: 0x2111, 0xC2: 0x211C,
    0xC3: 0x2118, 0xC4: 0x2297, 0xC5: 0x2295, 0xC6: 0x2205, 0xC7: 0x2229,
    0xC8: 0x222A, 0xC9: 0x2283, 0xCA: 0x2287, 0xCB: 0x2284, 0xCC: 0x2282,
    0xCD: 0x2286, 0xCE: 0x2208, 0xCF: 0x2209, 0xD0: 0x2220, 0xD1: 0x2207,
    0xD2: 0xF6DA, 0xD3: 0xF6D9, 0xD4: 0xF6DB, 0xD5: 0x220F, 0xD6: 0x221A,
    0xD7: 0x22C5, 0xD8: 0x00AC, 0xD9: 0x2227, 0xDA: 0x2228, 0xDB: 0x21D4,
    0xDC: 0x21D0, 0xDD: 0x21D1, 0xDE: 0x21D2, 0xDF: 0x21D3, 0xE0: 0x25CA,
    0xE1: 0x2329, 0xE2: 0xF8E8, 0xE3: 0xF8E9, 0xE4: 0xF8EA, 0xE5: 0x2211,
    0xE6: 0xF8EB, 0xE7: 0xF8EC, 0xE8: 0xF8ED, 0xE9: 0xF8EE, 0xEA: 0xF8EF,
    0xEB: 0xF8F0, 0xEC: 0xF8F1, 0xED: 0xF8F2, 0xEE: 0xF8F3, 0xEF: 0xF8F4,
    0xF1: 0x232A, 0xF2: 0x222B, 0xF3: 0x2320, 0xF4: 0xF8F5, 0xF5: 0x2321,
    0xF6: 0xF8F6, 0xF7: 0xF8F7, 0xF8: 0xF8F8, 0xF9: 0xF8F9, 0xFA: 0xF8FA,
    0xFB: 0xF8FB, 0xFC: 0xF8FC, 0xFD: 0xF8FD, 0xFE: 0xF8FE
}

#: Wingdings и Wingdings 3 — ПОЛНЫЕ таблицы по документу ISO/IEC JTC 1/SC 2/
#: WG 2 N4384 (раздел 6), СГЕНЕРИРОВАНЫ tools/gen_symbolfonts.py из
#: data/wingdings_iso_n4384.txt. (Прежде — 7 маркеров Word «по библиотеке»;
#: по документу 0xD8 — U+2B9A «⮚», а не «➢», 0x6C — U+26AB.) Wingdings 2 и
#: Webdings — таблицы нет (из документа однозначно не извлекаются).
WINGDINGS = {
    0x21: 0x1F589, 0x22: 0x2702, 0x23: 0x2701, 0x24: 0x1F453,
    0x25: 0x1F56D, 0x26: 0x1F56E, 0x27: 0x1F56F, 0x28: 0x1F57F,
    0x29: 0x2706, 0x2A: 0x1F582, 0x2B: 0x1F583, 0x2C: 0x1F4EA,
    0x2D: 0x1F4EB, 0x2E: 0x1F4EC, 0x2F: 0x1F4ED, 0x30: 0x1F5C0,
    0x31: 0x1F5C1, 0x32: 0x1F5CE, 0x33: 0x1F5CF, 0x34: 0x1F5D0,
    0x35: 0x1F5C4, 0x36: 0x23F3, 0x37: 0x1F5AE, 0x38: 0x1F5B0,
    0x39: 0x1F5B2, 0x3A: 0x1F5B3, 0x3B: 0x1F5B4, 0x3C: 0x1F5AB,
    0x3D: 0x1F5AC, 0x3E: 0x2707, 0x3F: 0x270D, 0x40: 0x1F58E,
    0x41: 0x270C, 0x42: 0x1F58F, 0x43: 0x1F44D, 0x44: 0x1F44E,
    0x45: 0x261C, 0x46: 0x261E, 0x47: 0x261D, 0x48: 0x1F597,
    0x49: 0x1F590, 0x4A: 0x263A, 0x4B: 0x1F610, 0x4C: 0x2639,
    0x4D: 0x1F4A3, 0x4E: 0x1F571, 0x4F: 0x1F3F3, 0x50: 0x1F3F1,
    0x51: 0x2708, 0x52: 0x263C, 0x53: 0x1F322, 0x54: 0x2744,
    0x55: 0x1F546, 0x56: 0x271E, 0x57: 0x1F548, 0x58: 0x2720,
    0x59: 0x2721, 0x5A: 0x262A, 0x5B: 0x262F, 0x5C: 0x1F549,
    0x5D: 0x2638, 0x5E: 0x2648, 0x5F: 0x2649, 0x60: 0x264A,
    0x61: 0x264B, 0x62: 0x264C, 0x63: 0x264D, 0x64: 0x264E,
    0x66: 0x2650, 0x67: 0x2651, 0x68: 0x2652, 0x69: 0x2653,
    0x6A: 0x1F670, 0x6B: 0x1F675, 0x6C: 0x26AB, 0x6D: 0x1F53E,
    0x6E: 0x25FC, 0x6F: 0x1F78F, 0x70: 0x1F790, 0x71: 0x2751,
    0x72: 0x2752, 0x73: 0x1F79F, 0x74: 0x29EB, 0x75: 0x25C6,
    0x76: 0x2756, 0x77: 0x1F799, 0x78: 0x2327, 0x79: 0x2BB9,
    0x7A: 0x2318, 0x7B: 0x1F3F5, 0x7C: 0x1F3F6, 0x7D: 0x1F676,
    0x7E: 0x1F677, 0x80: 0x1F10B, 0x81: 0x2780, 0x82: 0x2781,
    0x83: 0x2782, 0x84: 0x2783, 0x85: 0x2784, 0x86: 0x2785,
    0x87: 0x2786, 0x88: 0x2787, 0x89: 0x2788, 0x8A: 0x2789,
    0x8B: 0x1F10C, 0x8C: 0x278A, 0x8D: 0x278B, 0x8E: 0x278C,
    0x8F: 0x278D, 0x90: 0x278E, 0x91: 0x278F, 0x92: 0x2790,
    0x93: 0x2791, 0x94: 0x2792, 0x95: 0x2793, 0x96: 0x1F662,
    0x97: 0x1F660, 0x98: 0x1F661, 0x99: 0x1F663, 0x9A: 0x1F65E,
    0x9B: 0x1F65C, 0x9C: 0x1F65D, 0x9D: 0x1F65F, 0x9E: 0x2219,
    0x9F: 0x2022, 0xA0: 0x2B1D, 0xA1: 0x2B58, 0xA2: 0x1F786,
    0xA3: 0x1F788, 0xA4: 0x1F78A, 0xA5: 0x1F78B, 0xA6: 0x1F53F,
    0xA7: 0x25AA, 0xA8: 0x1F78E, 0xA9: 0x1F7C1, 0xAA: 0x1F7C5,
    0xAB: 0x2605, 0xAC: 0x1F7CB, 0xAD: 0x1F7CF, 0xAE: 0x1F7D3,
    0xAF: 0x1F7D1, 0xB0: 0x2BD0, 0xB1: 0x2316, 0xB2: 0x2BCE,
    0xB3: 0x2BCF, 0xB4: 0x2BD1, 0xB5: 0x272A, 0xB6: 0x2730,
    0xB7: 0x1F550, 0xB8: 0x1F551, 0xB9: 0x1F552, 0xBA: 0x1F553,
    0xBB: 0x1F554, 0xBC: 0x1F555, 0xBD: 0x1F556, 0xBE: 0x1F557,
    0xBF: 0x1F558, 0xC0: 0x1F559, 0xC1: 0x1F55A, 0xC2: 0x1F55B,
    0xC3: 0x2BB0, 0xC4: 0x2BB1, 0xC5: 0x2BB2, 0xC6: 0x2BB3,
    0xC7: 0x2BB4, 0xC8: 0x2BB5, 0xC9: 0x2BB6, 0xCA: 0x2BB7,
    0xCB: 0x1F66A, 0xCC: 0x1F66B, 0xCD: 0x1F655, 0xCE: 0x1F654,
    0xCF: 0x1F657, 0xD0: 0x1F656, 0xD1: 0x1F650, 0xD2: 0x1F651,
    0xD3: 0x1F652, 0xD4: 0x1F653, 0xD5: 0x232B, 0xD6: 0x2326,
    0xD7: 0x2B98, 0xD8: 0x2B9A, 0xD9: 0x2B99, 0xDA: 0x2B9B,
    0xDB: 0x2B88, 0xDC: 0x2B8A, 0xDD: 0x2B89, 0xDE: 0x2B8B,
    0xDF: 0x1F868, 0xE0: 0x1F86A, 0xE1: 0x1F869, 0xE2: 0x1F86B,
    0xE3: 0x1F86C, 0xE4: 0x1F86D, 0xE5: 0x1F86F, 0xE6: 0x1F86E,
    0xE7: 0x1F878, 0xE8: 0x1F87A, 0xE9: 0x1F879, 0xEA: 0x1F87B,
    0xEB: 0x1F87C, 0xEC: 0x1F87D, 0xED: 0x1F87F, 0xEE: 0x1F87E,
    0xEF: 0x21E6, 0xF0: 0x21E8, 0xF1: 0x21E7, 0xF2: 0x21E9,
    0xF3: 0x2B04, 0xF4: 0x21F3, 0xF5: 0x2B01, 0xF6: 0x2B00,
    0xF7: 0x2B03, 0xF8: 0x2B02, 0xF9: 0x1F8AC, 0xFA: 0x1F8AD,
    0xFB: 0x1F5F6, 0xFC: 0x2713, 0xFD: 0x1F5F7, 0xFE: 0x1F5F9,
}
WINGDINGS3 = {
    0x21: 0x2B60, 0x22: 0x2B62, 0x23: 0x2B61, 0x24: 0x2B63,
    0x25: 0x2B66, 0x26: 0x2B67, 0x27: 0x2B69, 0x28: 0x2B68,
    0x29: 0x2B70, 0x2A: 0x2B72, 0x2B: 0x2B71, 0x2C: 0x2B73,
    0x2D: 0x2B76, 0x2E: 0x2B78, 0x2F: 0x2B7B, 0x30: 0x2B7D,
    0x31: 0x2B64, 0x32: 0x2B65, 0x33: 0x2B6A, 0x34: 0x2B6C,
    0x35: 0x2B6B, 0x36: 0x2B6D, 0x37: 0x2B4D, 0x38: 0x2BA0,
    0x39: 0x2BA1, 0x3A: 0x2BA2, 0x3B: 0x2BA3, 0x3C: 0x2BA4,
    0x3D: 0x2BA5, 0x3E: 0x2BA6, 0x3F: 0x2BA7, 0x40: 0x2B90,
    0x41: 0x2B91, 0x42: 0x2B92, 0x43: 0x2B93, 0x44: 0x2B80,
    0x45: 0x2B83, 0x46: 0x2B7E, 0x47: 0x2B7F, 0x48: 0x2B84,
    0x49: 0x2B86, 0x4A: 0x2B85, 0x4B: 0x2B87, 0x4C: 0x2B8F,
    0x4D: 0x2B8D, 0x4E: 0x2B8E, 0x4F: 0x2B8C, 0x50: 0x2B6E,
    0x51: 0x2B6F, 0x52: 0x238B, 0x53: 0x2324, 0x54: 0x2303,
    0x55: 0x2325, 0x56: 0x2423, 0x57: 0x237D, 0x58: 0x21EA,
    0x59: 0x2BB8, 0x5A: 0x1F8A0, 0x5B: 0x1F8A1, 0x5C: 0x1F8A2,
    0x5D: 0x1F8A3, 0x5E: 0x1F8A4, 0x5F: 0x1F8A5, 0x60: 0x1F8A6,
    0x61: 0x1F8A7, 0x62: 0x1F8A8, 0x63: 0x1F8A9, 0x64: 0x1F8AA,
    0x65: 0x1F8AB, 0x66: 0x1F850, 0x67: 0x1F852, 0x68: 0x1F851,
    0x69: 0x1F853, 0x6A: 0x1F854, 0x6B: 0x1F855, 0x6C: 0x1F857,
    0x6D: 0x1F856, 0x6E: 0x1F858, 0x6F: 0x1F859, 0x70: 0x25B2,
    0x71: 0x25BC, 0x72: 0x25B3, 0x73: 0x25BD, 0x74: 0x25C0,
    0x75: 0x25B6, 0x76: 0x25C1, 0x77: 0x25B7, 0x78: 0x25E3,
    0x79: 0x25E2, 0x7A: 0x25E4, 0x7B: 0x25E5, 0x7C: 0x1F780,
    0x7D: 0x1F782, 0x7E: 0x1F781, 0x80: 0x1F783, 0x81: 0x2BC5,
    0x82: 0x2BC6, 0x83: 0x2BC7, 0x84: 0x2BC8, 0x85: 0x2B9C,
    0x86: 0x2B9E, 0x87: 0x2B9D, 0x88: 0x2B9F, 0x89: 0x1F810,
    0x8A: 0x1F812, 0x8B: 0x1F811, 0x8C: 0x1F813, 0x8D: 0x1F814,
    0x8E: 0x1F816, 0x8F: 0x1F815, 0x90: 0x1F817, 0x91: 0x1F818,
    0x92: 0x1F81A, 0x93: 0x1F819, 0x94: 0x1F81B, 0x95: 0x1F81C,
    0x96: 0x1F81E, 0x97: 0x1F81D, 0x98: 0x1F81F, 0x99: 0x1F800,
    0x9A: 0x1F802, 0x9B: 0x1F801, 0x9C: 0x1F803, 0x9D: 0x1F804,
    0x9E: 0x1F806, 0x9F: 0x1F805, 0xA0: 0x1F807, 0xA1: 0x1F808,
    0xA2: 0x1F80A, 0xA3: 0x1F809, 0xA4: 0x1F80B, 0xA5: 0x1F820,
    0xA6: 0x1F822, 0xA7: 0x1F824, 0xA8: 0x1F826, 0xA9: 0x1F828,
    0xAA: 0x1F82A, 0xAB: 0x1F82C, 0xAC: 0x1F89C, 0xAD: 0x1F89D,
    0xAE: 0x1F89E, 0xAF: 0x1F89F, 0xB0: 0x1F82E, 0xB1: 0x1F830,
    0xB2: 0x1F832, 0xB3: 0x1F834, 0xB4: 0x1F836, 0xB5: 0x1F838,
    0xB6: 0x1F83A, 0xB7: 0x1F839, 0xB8: 0x1F83B, 0xB9: 0x1F898,
    0xBA: 0x1F89A, 0xBB: 0x1F899, 0xBC: 0x1F89B, 0xBD: 0x1F83C,
    0xBE: 0x1F83E, 0xBF: 0x1F83D, 0xC0: 0x1F83F, 0xC1: 0x1F840,
    0xC2: 0x1F842, 0xC3: 0x1F841, 0xC4: 0x1F843, 0xC5: 0x1F844,
    0xC6: 0x1F846, 0xC7: 0x1F845, 0xC8: 0x1F847, 0xC9: 0x2BA8,
    0xCA: 0x2BA9, 0xCB: 0x2BAA, 0xCC: 0x2BAB, 0xCD: 0x2BAC,
    0xCE: 0x2BAD, 0xCF: 0x2BAE, 0xD0: 0x2BAF, 0xD1: 0x1F860,
    0xD2: 0x1F862, 0xD3: 0x1F861, 0xD4: 0x1F863, 0xD5: 0x1F864,
    0xD6: 0x1F865, 0xD7: 0x1F867, 0xD8: 0x1F866, 0xD9: 0x1F870,
    0xDA: 0x1F872, 0xDB: 0x1F871, 0xDC: 0x1F873, 0xDD: 0x1F874,
    0xDE: 0x1F875, 0xDF: 0x1F877, 0xE0: 0x1F876, 0xE1: 0x1F880,
    0xE2: 0x1F882, 0xE3: 0x1F881, 0xE4: 0x1F883, 0xE5: 0x1F884,
    0xE6: 0x1F885, 0xE7: 0x1F887, 0xE8: 0x1F886, 0xE9: 0x1F890,
    0xEA: 0x1F892, 0xEB: 0x1F891, 0xEC: 0x1F893, 0xED: 0x1F894,
    0xEE: 0x1F896, 0xEF: 0x1F895, 0xF0: 0x1F897,
}

_TABLES = {"symbol": SYMBOL, "wingdings": WINGDINGS,
           "wingdings 3": WINGDINGS3}


def symbol_table(font_name):
    """Таблица символьного шрифта по имени гарнитуры | None."""
    return _TABLES.get((font_name or "").strip().lower())


def symbol_char(ch, font_name):
    """Знак символьного шрифта -> знак Юникода | None (не символьный шрифт
    или кода нет в таблице). Код берётся и как F000+код, и как есть."""
    table = symbol_table(font_name)
    if table is None:
        return None
    code = ord(ch)
    if 0xF000 <= code <= 0xF0FF:
        code -= 0xF000
    u = table.get(code)
    return chr(u) if u is not None else None


def map_symbol_text(text, font_name):
    """Строка в символьном шрифте -> Юникод (знак за знак: длина та же —
    позиции и шаги знаков не сдвигаются). Не символьный шрифт — как есть."""
    if not text or symbol_table(font_name) is None:
        return text
    return "".join(symbol_char(c, font_name) or c for c in text)

# ---- core_themefont ----
_THEME_FONT_KEYS = {
    "+mn-lt": ("minor", "latin"), "+mj-lt": ("major", "latin"),
    "+mn-ea": ("minor", "ea"), "+mj-ea": ("major", "ea"),
    "+mn-cs": ("minor", "cs"), "+mj-cs": ("major", "cs"),
    "minorhansi": ("minor", "latin"), "majorhansi": ("major", "latin"),
    "minorbidi": ("minor", "cs"), "majorbidi": ("major", "cs"),
    "minoreastasia": ("minor", "ea"), "majoreastasia": ("major", "ea"),
}


def resolve_theme_font(name, font_scheme):
    """Темное имя (+mn-lt / minorHAnsi / ...) -> реальное имя шрифта из
    fontScheme темы. font_scheme: {("minor","latin"):"Calibri", ...}. Если имя
    не темное — вернуть как есть."""
    if not name:
        return name
    key = _THEME_FONT_KEYS.get(name.strip().lower())
    if key and font_scheme:
        return font_scheme.get(key, name)
    return name

# ---- core_document ----
#: Форматы семейства (документ). Строки — чтобы их было видно в ошибках.
FORMATS = ("pdf", "docx", "pptx", "xlsx")


# ---------------------------------------------------------------------------
# Поставщики: узкие интерфейсы (частное реализуют либы)
# ---------------------------------------------------------------------------
class Provider(object):
    """База поставщика. `library` — чья реализация (для текста ошибок)."""

    library = "?"


#: Ключи словаря профиля, которые НЕ поправки оформления, а отдельные
#: возможности создания: свой шрифт (PDF), основная надпись ЕСКД, свои
#: правила автоформата markdown.
PROFILE_EXTRAS = ("fonts", "stamp", "autoformat")


def split_profile(profile):
    """profile (None | имя | словарь) -> (имя, поправки, особые).

    Словарь: {"base": "gost-7.32", <поправки оформления>…, "fonts": …,
    "stamp": …, "autoformat": …}. ОДИН разбор для всех писателей: каждый
    берёт то, что понимает, остальное — refuse_extras (понятная ошибка)."""
    if profile is None:
        return None, {}, {}
    if isinstance(profile, str):
        return profile, {}, {}
    if isinstance(profile, dict):
        rest = dict(profile)
        name = rest.pop("base", None)
        extras = {k: rest.pop(k) for k in PROFILE_EXTRAS if k in rest}
        return name, rest, extras
    raise MalformedError("profile: имя или словарь, не %s"
                         % type(profile).__name__)


class Writer(Provider):
    """Создаёт документ формата из псевдо-HTML.

    images — программные картинки {ref: blob} для <img src="ref">;
    objects — программные объекты {ref: объект} (диаграммы для
    <chart ref="…"/>). Формат, который объекты не понимает, получив их,
    обязан сказать об этом ошибкой, а не молча пропустить."""

    def write(self, html, profile, images, objects, organism):
        raise NotImplementedError

    def write_complete(self, html, profile, images, objects, organism, **options):
        """Как write, с отказом при отсутствии запрошенной части документа."""
        data = self.write(html, profile, images, objects, organism, **options)
        for warning in organism.warnings:
            organism.stress(1)
            if warning.code == MISSING_PART:
                raise UnsupportedError(str(warning))
        return data

    def refuse_objects(self, objects, fmt):
        """Общее для писателей, не понимающих objects: ошибка, не пропуск."""
        if objects:
            raise UnsupportedError("программные объекты (objects=) для %s "
                                   "не поддерживаются" % fmt)

    def refuse_extras(self, extras, understood, fmt):
        """Особые ключи профиля, которые писатель не понимает, — ошибка, а
        не молчаливый пропуск (прежде microdocx принимал stamp/fonts и
        молча их игнорировал)."""
        unknown = sorted(k for k in extras if k not in understood)
        if unknown:
            raise UnsupportedError("профиль: %s для %s не поддерживаются"
                                   % (", ".join(unknown), fmt))


class MarkupConverter(Provider):
    """Разметка -> псевдо-HTML (markdown). Один путь для ВСЕХ форматов.

    Профиль нужен УЖЕ здесь: правила автоформата профиля (ГОСТ)
    применяются на этапе markdown (ir_md.md_to_html(md, profile, …))."""

    def to_html(self, text, profile, organism):
        raise NotImplementedError


class ContentProvider(Provider):
    """Грань «содержимое»: блоки документа (текст, таблицы, картинки…)."""

    def blocks(self, document):
        raise NotImplementedError

    def markdown(self, document):
        raise NotImplementedError

    def html(self, document):
        return document.registry.need("markup", "markdown").to_html(
            self.markdown(document), None, document.organism)

    def iter_blocks(self, document):
        """Блоки ПОТОКОМ. Общее по умолчанию — из списка; поставщик, умеющий
        настоящий поток (пик памяти не зависит от объёма), переопределяет."""
        return iter(self.blocks(document))

    def info(self, document):
        """Дешёвые сведения без полного извлечения; по умолчанию — нет."""
        return None

    def source_unit_count(self, document):
        """Число единиц, заданных контейнером, если у формата они есть."""
        return None

    def sheet_number(self, document, name):
        """Исходный номер листа книги по точному имени."""
        return None

    # html поставщику не нужен: HTML документа = его markdown через ТОТ ЖЕ
    # единственный конвертер разметки реестра (Document.html).


class ViewProvider(Provider):
    """Грань «вид»: страницы, растр, SVG, сцена."""

    def page_count(self, document):
        raise NotImplementedError

    def page_size(self, document, index):
        raise NotImplementedError

    def render(self, document, index, dpi):
        raise NotImplementedError

    def svg(self, document, index, glyphs=None):
        """glyphs: None — умолчание формата; "text" — текст остаётся текстом
        (ищется, копируется); "curves" — буквы кривыми (вид не зависит от
        шрифтов у зрителя)."""
        raise NotImplementedError

    def scene(self, document, index):
        raise NotImplementedError


class EditProvider(Provider):
    """Грань «правка»: объект команд правки с save() -> bytes."""

    def editor(self, document):
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Реестр
# ---------------------------------------------------------------------------
#: Грань -> человеческое имя (для ошибок) и ожидаемая либа по умолчанию.
_FACETS = {
    "writers": ("создание", {"pdf": "micropdf", "docx": "microooxml",
                             "pptx": "microooxml", "xlsx": "microooxml"}),
    "content": ("содержимое", {}),
    "view": ("вид", {"pdf": "micropdf", "docx": "microviz",
                     "pptx": "microviz", "xlsx": "microviz"}),
    "edit": ("правка", {"docx": "microooxml", "pptx": "microooxml",
                        "xlsx": "microooxml"}),
    "markup": ("разметка", {"markdown": "любая либа со слоем IR (micropdf, "
                                        "microdocx, microooxml, microviz)"}),
}


class Registry(object):
    """Поставщики ЭТОЙ сборки: грань -> {формат: поставщик}."""

    def __init__(self):
        self.writers = {}
        self.content = {}
        self.view = {}
        self.edit = {}
        self.markup = {}
        self.sniffers = [sniff_document]
        #: Расшифровщики КОНТЕЙНЕРОВ — ступень ДО распознавания формата:
        #: (байты, пароль, существо) -> открытые байты | None («не мой
        #: контейнер»). Зашифрованный Office (OLE) внутри — обычный
        #: docx/xlsx/pptx: после расшифровки документ получает НАСТОЯЩИЙ
        #: формат и ВСЕ грани (вид, правка), а не только содержимое.
        self.decryptors = []

    def register(self, facet, fmt, provider):
        """facet: writers | content | view | edit | markup."""
        getattr(self, facet)[fmt] = provider

    def merge(self, other):
        """Добавить поставщиков другой сборки (фасад семейства)."""
        for facet in ("writers", "content", "view", "edit", "markup"):
            for fmt, provider in getattr(other, facet).items():
                getattr(self, facet).setdefault(fmt, provider)
        for sniffer in other.sniffers:
            if sniffer not in self.sniffers:
                self.sniffers.append(sniffer)
        for decryptor in other.decryptors:
            if decryptor not in self.decryptors:
                self.decryptors.append(decryptor)

    def need(self, facet, fmt):
        """Поставщик грани для формата или UnsupportedError с подсказкой."""
        provider = getattr(self, facet).get(fmt)
        if provider is not None:
            return provider
        title, libs = _FACETS.get(facet, (facet, {}))
        hint = libs.get(fmt) or ("microread" if facet == "content" else None)
        raise UnsupportedError("%s: для %s нет поставщика%s"
                               % (title, fmt,
                                  " — нужна %s" % hint if hint else ""))


# ---------------------------------------------------------------------------
# Распознавание формата
# ---------------------------------------------------------------------------
#: Исключения чтения центрального каталога ZIP на враждебном входе: явные
#: raise zipfile + распаковка заголовков struct + чтение. Распознавание НЕ
#: бросает (найдено фаззингом: NotImplementedError «zip file version»).
_ZIP_SNIFF_ERRORS = ZIP_ERRORS + (KeyError, IndexError, MalformedError)


def sniff_document(data, organism=None):
    """Формат документа по его БАЙТАМ (не по имени файла) или None.

    Не бросает на враждебном входе. Центральный каталог ZIP zipfile читает
    ЦЕЛИКОМ ещё в конструкторе — до того, как можно заплатить; поэтому
    платим АВАНСОМ по заявленному размеру (запись каталога >= 46 байт):
    архив-бомба с миллионами записей умирает от гормона, а не жуётся даром.

    (Не sniff_format: так в microooxml называется распознавание по корню
    псевдо-HTML — другое действие; сборщик поймал столкновение.)"""
    head = bytes(data[:1024])
    if head.lstrip().startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        if organism is not None:
            organism.stress(1)
            organism.stress(len(data) // 46)   # аванс: макс. число записей
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                return opc_zip_main(archive, organism if organism is not None else Budget(DEFAULT))[1]
        except _ZIP_SNIFF_ERRORS:
            return None
    return None


#: Реестр этой сборки: либы регистрируют сюда своих поставщиков при импорте.
#: Создаётся ПОСЛЕ sniff_document — реестр кладёт её в свои распознаватели.
REGISTRY = Registry()


# ---------------------------------------------------------------------------
# Документ, страница, растр
# ---------------------------------------------------------------------------
class Raster(object):
    """Растр страницы: BGRA8. Кодеры (PNG/BMP) даёт поставщик вида.

    Не Image: «картинка» двусмысленна (у сцены Image — элемент-картинка),
    а это — отрисованная страница; сборщик поймал столкновение."""

    __slots__ = ("width", "height", "bgra", "dpi", "_encoders")

    def __init__(self, width, height, bgra, dpi, encoders=None):
        self.width = width
        self.height = height
        self.bgra = bgra
        self.dpi = dpi
        self._encoders = encoders or {}

    def png(self):
        return self._encode("png")

    def bmp(self):
        return self._encode("bmp")

    def _encode(self, kind):
        encoder = self._encoders.get(kind)
        if encoder is None:
            raise UnsupportedError("кодер %s не предоставлен" % kind)
        return encoder(self.bgra, self.width, self.height)


class Page(object):
    """Страница документа: индекс + документ; вид — через грань view."""

    __slots__ = ("document", "index")

    def __init__(self, document, index):
        self.document = document
        self.index = index

    @property
    def size(self):
        """(ширина, высота) в pt."""
        return self.document._view().page_size(self.document, self.index)

    def render(self, dpi=144):
        return self.document._view().render(self.document, self.index, dpi)

    def svg(self, glyphs=None):
        """SVG страницы. glyphs: None — умолчание формата (PDF — текст,
        сцена docx/pptx/xlsx — кривые); "text" | "curves" — явно (формат, не
        умеющий режим, отвечает понятной ошибкой)."""
        if glyphs not in (None, "text", "curves"):
            raise MalformedError("svg: glyphs — 'text' или 'curves', не %r"
                                 % (glyphs,))
        return self.document._view().svg(self.document, self.index, glyphs)

    def scene(self):
        return self.document._view().scene(self.document, self.index)


class Pages(object):
    """Страницы документа: len(), индекс, перебор."""

    __slots__ = ("document",)

    def __init__(self, document):
        self.document = document

    def __len__(self):
        return self.document._view().page_count(self.document)

    def __getitem__(self, index):
        count = len(self)
        if index < 0:
            index += count
        if not 0 <= index < count:
            raise IndexError("страница %d вне 0..%d" % (index, count - 1))
        return Page(self.document, index)

    def __iter__(self):
        for index in range(len(self)):
            yield Page(self.document, index)


class Document(object):
    """Документ семейства. Грани — ЛЕНИВО, через реестр.

    Поставщики хранят своё состояние на документе в `cache` (разобранную
    сцену, блоки…), чтобы повторные обращения не повторяли работу.
    """

    #: Вегетативка: каждое обращение к грани платит пол существом документа
    #: (дальше платит поставщик); выбор поставщика по реестру — словарь.
    _VEG_EXEMPT = {"_content": "поставщик содержимого из реестра — словарь",
                   "_view": "поставщик вида из реестра — словарь"}

    def __init__(self, data, fmt, organism, registry=None, source_html=None,
                 limits=None):
        self.bytes = bytes(data)
        self.format = fmt
        self.organism = organism
        #: Настройки, с которыми документ открыт/создан: из них и существо, и
        #: параметры поставщиков (у microread Limits несёт ещё настройки
        #: извлечения — block_mode, пороги xlsx, находки). None — умолчания.
        self.limits = limits
        self.registry = registry or REGISTRY
        self.source_html = source_html       # для созданных: из чего
        self.cache = {}
        self._edit = None
        self.encrypted = False       # был ли в зашифрованном контейнере

    # --- сведения ---
    @property
    def capabilities(self):
        """Какие грани доступны для этого документа здесь."""
        have = set()
        for facet, name in (("content", "content"), ("view", "view"),
                            ("edit", "edit")):
            if self.format in getattr(self.registry, facet):
                have.add(name)
        return frozenset(have)

    # --- содержимое ---
    def _content(self):
        return self.registry.need("content", self.format)

    @property
    def blocks(self):
        return self._content().blocks(self)

    def iter_blocks(self):
        """Блоки потоком (у microread — пик памяти не зависит от объёма)."""
        self.organism.stress(1)
        return self._content().iter_blocks(self)

    def source_unit_count(self):
        """Физические страницы PDF, слайды или листы в порядке файла."""
        self.organism.stress(1)
        return self._content().source_unit_count(self)

    def sheet_number(self, name):
        self.organism.stress(1)
        return self._content().sheet_number(self, name)

    @property
    def warnings(self):
        """Предупреждения документа (core_warn.Warnings: итерация по Warn с
        полями code, part, ref, message, count; str(w) — «[КОД] где: что»).
        ОДИН канал на все операции с документом и все форматы: создание
        (свойство, не выразимое в формате, — IGNORED), отрисовка (замена
        шрифта, нет microimg, битый фрагмент), правка. Пополняется по мере
        работы с документом: страница, которую ещё не рисовали, о себе
        ещё не сообщила."""
        return self.organism.warnings

    @property
    def info(self):
        """Дешёвые сведения о документе без полного извлечения (формат,
        примерный объём, есть ли медиа) — если поставщик содержимого умеет."""
        provider = self.registry.content.get(self.format)
        return provider.info(self) if provider is not None else None

    def text(self):
        self.organism.stress(1)
        blocks = self.blocks
        self.organism.stress(len(blocks) // 8)      # склейка — пачкой (§22)
        return "\n\n".join(t for t in (getattr(b, "markdown", None) or
                                       getattr(b, "text", "") or ""
                                       for b in blocks) if t)

    def markdown(self):
        self.organism.stress(1)
        return self._content().markdown(self)

    def html(self):
        """Logical HTML from the source-format reader."""
        self.organism.stress(1)
        return self._content().html(self)

    @property
    def images(self):
        return [b for b in self.blocks if type(b).__name__ == "ImageBlock"]

    # --- вид ---
    def _view(self):
        return self.registry.need("view", self.format)

    @property
    def pages(self):
        return Pages(self)

    # --- правка ---
    @property
    def edit(self):
        """Объект команд правки (свой у формата)."""
        if self._edit is None:
            self._edit = self.registry.need("edit", self.format).editor(self)
        return self._edit

    def save(self):
        """Байты после правки."""
        self.organism.stress(1)
        return self.edit.save()

    def __repr__(self):
        return "Document(%s, %d байт)" % (self.format, len(self.bytes))


# ---------------------------------------------------------------------------
# Глаголы
# ---------------------------------------------------------------------------
def _organism(limits):
    return Budget(limits if limits is not None else DEFAULT, None)


def create(to, html=None, markdown=None, profile=None, images=None,
           objects=None, limits=None, registry=None, *, require_complete=False, formulas=None):
    """Создать документ формата `to` из псевдо-HTML или markdown.

    profile — оформление: имя ("gost-7.32") или словарь поправок;
    images — {ref: blob} (строятся jpeg_image / png_image / svg_image…);
    objects — {ref: объект} (диаграммы Chart для <chart ref="…"/>);
    require_complete — отказ при предупреждении MISSING_PART от писателя."""
    registry = registry or REGISTRY
    if (html is None) == (markdown is None):
        raise MalformedError("create: нужен ровно один источник — html= "
                             "или markdown=")
    source = html if html is not None else markdown
    if not isinstance(source, str):
        # иначе нестроковый источник падал бы в глубине посторонней ошибкой
        raise MalformedError("create: источник — строка, не %s"
                             % type(source).__name__)
    if to not in FORMATS:
        raise UnsupportedError("create: неизвестный формат %r (есть: %s)"
                               % (to, ", ".join(FORMATS)))
    organism = _organism(limits)
    # Пошлина публичного входа за объём (как у всех прежних входов export*:
    # stress(1 + len >> 8)): без неё голодное существо на большом тексте не
    # выгорало (поймал тест вегетативки microdocx).
    organism.stress(1)
    organism.stress(len(source) >> 8)
    if markdown is not None:
        html = registry.need("markup", "markdown").to_html(markdown, profile,
                                                           organism)
    writer = registry.need("writers", to)
    write = writer.write_complete if require_complete else writer.write
    options = {}
    if formulas is not None:
        if to != "xlsx":
            raise UnsupportedError("formulas requires XLSX output")
        options["formula_mode"] = xlsx_formula_mode(formulas)
    data = write(html, profile, images, objects, organism, **options)
    return Document(data, to, organism, registry, source_html=html,
                    limits=limits)


def open(data, password=None, limits=None, registry=None):
    """Открыть документ (формат — по содержимому)."""
    registry = registry or REGISTRY
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise MalformedError("open: нужны байты документа")
    # Существо — ДО распознавания: распознавание платит его запасом (аванс за
    # каталог ZIP) — одно существо на всё, что делается с документом.
    organism = _organism(limits)
    # Ступень КОНТЕЙНЕРА: зашифрованное — расшифровать тем же существом;
    # дальше документ живёт открытыми байтами с настоящим форматом.
    encrypted = False
    for decryptor in registry.decryptors:
        plain = decryptor(data, password, organism)
        if plain is not None:
            data, encrypted = plain, True
            break
    fmt = None
    for sniffer in registry.sniffers:
        fmt = sniffer(data, organism)
        if fmt:
            break
    if fmt is None:
        raise UnsupportedError("open: формат не распознан")
    doc = Document(data, fmt, organism, registry, limits=limits)
    #: Документ был в зашифрованном контейнере. save() пишет ОТКРЫТЫЕ байты
    #: (повторное шифрование не поддержано) — это видно по флагу.
    doc.encrypted = encrypted
    doc.cache["password"] = password
    return doc

# ---- ir_node ----
class Node:
    """Узел IR. kind='element' -> tag/attrs/children; kind='text' -> text.

    Намеренно один класс на оба вида (а не иерархия подклассов на каждый тег):
    расширение = дописать поведение в таблицах семантики/бэкендах, не трогая узел.
    """

    __slots__ = ("kind", "tag", "attrs", "children", "text")

    def __init__(self, kind, tag=None, attrs=None, children=None, text=None):
        self.kind = kind
        self.tag = tag                       # нормализованное имя тега (строчными)
        self.attrs = attrs if attrs is not None else {}
        self.children = children if children is not None else []
        self.text = text                     # только для kind='text'

    # --- фабрики (читаемее, чем конструктор с kind) ---
    @staticmethod
    def element(tag, attrs=None, children=None):
        return Node("element", tag=tag, attrs=attrs, children=children)

    @staticmethod
    def text_node(text):
        return Node("text", text=text)

    # --- предикаты ---
    def is_element(self):
        return self.kind == "element"

    def is_text(self):
        return self.kind == "text"

    # --- удобство обхода ---
    def iter_children(self):
        return iter(self.children)

    def __repr__(self):
        if self.kind == "text":
            t = self.text if len(self.text) <= 20 else self.text[:17] + "..."
            return "Text(%r)" % t
        a = "".join(" %s=%r" % (k, v) for k, v in self.attrs.items())
        return "<%s%s>[%d]" % (self.tag, a, len(self.children))

# ---- ir_units ----
# абсолютные множители к пункту (pt). float — сразу и навсегда 64 бита.
_IN = 72.0
_ABS = {
    "pt": 1.0,
    "in": _IN,
    "mm": _IN / 25.4,
    "cm": _IN / 2.54,
    "px": _IN / 96.0,        # договорные 96 px/дюйм (НЕ экранные пиксели юзера)
    "pc": 12.0,              # пика = 12 pt
}
# относительные — не абсолютны, сводятся в to_pt по контексту.
# ch — ширина глифа «0»; в Excel это единица ширины колонки. Физического pt у
# неё нет (зависит от шрифта), поэтому она относительная и сводится бэкендом
# xlsx в атрибут width, а не в пункты. См. §5.2 плана (честно: приблизительно).
_REL = frozenset(("%", "em", "ch"))

# «нормальная» длина числа для гейта (канон §14): координата/размер до ~8 знаков
# (99999999 pt заведомо абсурд). Длиннее — квадратичный заряд по длине.
_LEN_SMELL = 8


class Length:
    """Значение с единицей. Абсолютное -> known pt; относительное -> ленивое."""

    __slots__ = ("value", "unit", "_pt")

    def __init__(self, value, unit):
        self.value = float(value)
        self.unit = unit
        # предсчитанный pt для абсолютных; None — относительное (ленивое)
        self._pt = self.value * _ABS[unit] if unit in _ABS else None

    def is_relative(self):
        return self._pt is None

    def to_pt(self, context=None):
        """Свести к pt. context: dict с 'ref' (опорный размер для %) и 'em'
        (текущий кегль для em), оба в pt. Для абсолютных context не нужен."""
        if self._pt is not None:
            return self._pt
        if self.unit == "%":
            ref = 0.0 if context is None else float(context.get("ref", 0.0))
            return self.value * 0.01 * ref
        if self.unit == "em":
            em = 0.0 if context is None else float(context.get("em", 0.0))
            return self.value * em
        if self.unit == "ch":
            # ch физического pt не имеет: это ширина колонки Excel. Если контекст
            # даёт ширину глифа '0' в pt — сведём; иначе ошибка (в pt её нельзя).
            ch = None if context is None else context.get("ch")
            if ch is None:
                raise MalformedError("'ch' has no pt equivalent without context")
            return self.value * float(ch)
        raise MalformedError("cannot resolve unit: %r" % self.unit)

    def ch_value(self):
        """Число ch, если единица ch (для ширины колонки xlsx). Иначе None."""
        return self.value if self.unit == "ch" else None

    def __repr__(self):
        return "Length(%g%s)" % (self.value, self.unit)


def parse_length(s, budget):
    """Строка вида '12mm' / '14pt' / '1.5em' / '50%' / '10' -> Length.

    Голое число без единицы трактуем как pt (удобный дефолт для документа).
    Гейт по ДЛИНЕ до float() (канон §14): длинный числовой литерал (атака)
    гаснет на заряде раньше, чем дойдёт до разбора.
    """
    budget.stress(1)
    if isinstance(s, (int, float)):
        return Length(float(s), "pt")
    if not isinstance(s, str):
        raise MalformedError("length must be str/number")
    t = s.strip()
    if not t:
        raise MalformedError("empty length")
    # заряд по длине ДО парса (канон §14): не зовём float() на длинной строке
    over = len(t) - _LEN_SMELL
    if over > 0:
        budget.stress(over * over)       # квадратично, зеркалит стоимость
    # отделить хвост-единицу от числовой части
    unit = "pt"
    num = t
    if t.endswith("%"):
        unit, num = "%", t[:-1]
    else:
        for u in ("mm", "cm", "px", "pc", "pt", "in", "em", "ch"):
            if t.endswith(u):
                unit, num = u, t[:-len(u)]
                break
    num = num.strip()
    if not num:
        raise MalformedError("length without number: %r" % s)
    try:
        val = float(num)
    except ValueError:
        raise MalformedError("bad length number: %r" % s)
    if unit not in _ABS and unit not in _REL:
        raise MalformedError("unknown unit: %r" % unit)
    return Length(val, unit)

# ---- ir_tokenizer ----
# токены — лёгкие кортежи, чтобы не плодить объекты в горячем цикле:
#   ("open", name, attrs_dict)
#   ("close", name, None)
#   ("selfclose", name, attrs_dict)
#   ("text", text_str, None)
#   ("comment", text_str, None)   -- по умолчанию отбрасывается парсером дерева

_NAME_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_NAME_CHAR = _NAME_START | set("0123456789-.")
_HTML_WS = set(" \t\r\n\f")

# порция текста, за которую списываем разом (батч §22): не на каждый символ.
_TEXT_BATCH = 4096

# именованные сущности минимального набора (наш диалект). Числовые — отдельно.
_ENTITIES = {
    "amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'",
    "nbsp": "\u00A0", "laquo": "\u00AB", "raquo": "\u00BB",
    "mdash": "\u2014", "ndash": "\u2013", "hellip": "\u2026",
    "copy": "\u00A9", "reg": "\u00AE", "deg": "\u00B0", "times": "\u00D7",
}


def _decode_entities(s, budget):
    """Раскодировать сущности &name; &#num; &#xHEX; в тексте/значении атрибута.
    Неизвестная сущность -> MalformedError (строгость: не глотаем молча).
    Заряд идёт на уровне вызывающего (за токен); здесь дешёвая посимвольная
    работа только при наличии '&', редкая на честном входе."""
    budget.stress(1)
    if "&" not in s:
        return s
    out = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c != "&":
            out.append(c)
            i += 1
            continue
        j = s.find(";", i + 1)
        if j == -1 or j - i > 32:
            raise MalformedError("unterminated entity")
        body = s[i + 1:j]
        if body[:1] == "#":
            # числовая сущность: гейт по длине уже неявно (j-i>32 отсечёт длинное)
            try:
                if body[1:2] in ("x", "X"):
                    cp = int(body[2:], 16)
                else:
                    cp = int(body[1:], 10)
            except ValueError:
                raise MalformedError("bad numeric entity")
            if cp < 0 or cp > 0x10FFFF:
                raise MalformedError("numeric entity out of range")
            out.append(chr(cp))
        else:
            rep = _ENTITIES.get(body)
            if rep is None:
                raise MalformedError("unknown entity: &%s;" % body)
            out.append(rep)
        i = j + 1
    return "".join(out)


def _charge_text(budget, length):
    """Зарядить серотонин за текст ПОРЦИЯМИ (батч §22), не на каждый символ и не
    одним куском в конце: длинный текстовый узел гаснет по ходу."""
    budget.stress(1)
    remaining = length
    while remaining > 0:
        budget.stress(1)                     # порция = один батч, >=1
        remaining -= _TEXT_BATCH


def tokenize(src, budget):
    """Строка нашего HTML -> генератор токенов. budget тянется снаружи (одно
    существо на весь конвейер, канон §8)."""
    budget.stress(1)
    if not isinstance(src, str):
        raise MalformedError("html source must be str")
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "<":
            # комментарий?
            if src.startswith("<!--", i):
                end = src.find("-->", i + 4)
                if end == -1:
                    raise MalformedError("unterminated comment")
                budget.stress(1)
                yield ("comment", src[i + 4:end], None)
                i = end + 3
                continue
            i, tok = _read_tag(src, i, n, budget)
            yield tok
            # RAW-TEXT ЭЛЕМЕНТЫ (blob, md): внутри теги НЕ парсятся. Причина —
            # в base85 есть '<', '>', '&', а в SVG вложенные теги; обычный разбор
            # порвался бы. Забираем всё до парного закрывающего тега как ОДИН
            # текстовый токен и сами выдаём close.
            if tok[0] == "open" and tok[1] in _RAWTEXT_TAGS:
                i = yield from _read_rawtext(src, i, n, tok[1], budget)
        else:
            # текст до следующего '<'
            j = src.find("<", i)
            if j == -1:
                j = n
            raw = src[i:j]
            i = j
            if raw.strip() == "":
                # Текст из одних пробелов СОХРАНЯЕТСЯ (схлопнут в один пробел):
                # значим ли он, решает тот, кто знает КОНТЕКСТ — внутри строки
                # («<b>жирный</b> <i>курсив</i>») это пробел между словами,
                # между блоками — пропуск (раскладка и писатели его отсеивают).
                # Прежде лексер выбрасывал его ВСЕГДА — слова с разным
                # оформлением слипались («жирныйкурсив») в PDF, docx, pptx.
                _charge_text(budget, len(raw))
                yield ("text", " ", None)
                continue
            _charge_text(budget, len(raw))
            yield ("text", _decode_entities(raw, budget), None)


# Элементы, содержимое которых — сырой текст (как <script>/<style> в HTML).
_RAWTEXT_TAGS = frozenset(("blob", "md", "script", "style"))


def _read_rawtext(src, i, n, tag, budget):
    """Прочитать сырое содержимое raw-text элемента до его закрывающего тега.

    Выдаёт ("text", содержимое, None) и ("close", tag, None); возвращает позицию
    после закрывающего тега. Содержимое НЕ декодируется (никаких &amp;) и не
    трактуется как разметка — это забота потребителя (base85/base64/SVG как есть).

    Вложенность своего же тега учитывается: <md> внутри <md> потребовал бы
    парный </md> глубже. Для <blob> это защищает от <blob> в данных; для <md>
    позволяет вложенные конструкции. Счётчик глубины эмерджентно оплачивается.
    """
    budget.stress(1)
    close = "</%s" % tag
    open_pat = "<%s" % tag
    start = i
    depth = 1
    pos = i
    while pos < n:
        nxt = src.find("<", pos)
        if nxt == -1:
            raise MalformedError("unterminated <%s>" % tag)
        # закрывающий нашего тега?
        if src.startswith(close, nxt):
            after = nxt + len(close)
            # это именно </tag>, а не </tagx>: дальше пробелы и '>'
            k = after
            while k < n and src[k] in _HTML_WS:
                k += 1
            if k < n and src[k] == ">":
                depth -= 1
                if depth == 0:
                    content = src[start:nxt]
                    budget.stress(1)
                    _charge_text(budget, len(content))
                    yield ("text", content, None)
                    yield ("close", tag, None)
                    return k + 1
                pos = k + 1
                continue
        # открывающий такого же тега (вложенность)?
        if src.startswith(open_pat, nxt):
            after = nxt + len(open_pat)
            # <tag> или <tag ...> или <tag/> — но не <tagx>
            if after >= n or src[after] in _HTML_WS or src[after] in (">", "/"):
                budget.stress(1)
                depth += 1
                pos = after
                continue
        pos = nxt + 1
    raise MalformedError("unterminated <%s>" % tag)


def _read_tag(src, i, n, budget):
    """Разобрать один тег начиная с '<' в позиции i. Возвращает (новый_i, токен).
    Строгий разбор: имя, атрибуты в кавычках, '>' или '/>'."""
    budget.stress(1)                         # сам факт тега >=1
    i += 1                                    # съели '<'
    closing = False
    if i < n and src[i] == "/":
        closing = True
        i += 1
    # имя тега
    start = i
    if i >= n or src[i] not in _NAME_START:
        raise MalformedError("expected tag name")
    while i < n and src[i] in _NAME_CHAR:
        i += 1
    name = src[start:i].lower()
    if closing:
        # закрывающий: пробелы, затем '>'
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n or src[i] != ">":
            raise MalformedError("bad closing tag: %r" % name)
        return i + 1, ("close", name, None)
    # открывающий/самозакрывающийся: читаем атрибуты
    attrs = {}
    while True:
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n:
            raise MalformedError("unterminated tag: %r" % name)
        c = src[i]
        if c == ">":
            return i + 1, ("open", name, attrs)
        if c == "/":
            if i + 1 < n and src[i + 1] == ">":
                return i + 2, ("selfclose", name, attrs)
            raise MalformedError("bad self-close in tag: %r" % name)
        # атрибут: имя = "значение"
        budget.stress(1)                     # каждый атрибут >=1 (частота §7)
        astart = i
        if src[i] not in _NAME_START:
            raise MalformedError("bad attribute name in <%s>" % name)
        while i < n and src[i] in _NAME_CHAR:
            i += 1
        aname = src[astart:i].lower()
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n or src[i] != "=":
            raise MalformedError("attribute %r must have quoted value" % aname)
        i += 1
        while i < n and src[i] in _HTML_WS:
            i += 1
        if i >= n or src[i] not in ("'", '"'):
            raise MalformedError("attribute %r value must be quoted" % aname)
        quote = src[i]
        i += 1
        vstart = i
        while i < n and src[i] != quote:
            i += 1
        if i >= n:
            raise MalformedError("unterminated attribute value for %r" % aname)
        aval = _decode_entities(src[vstart:i], budget)
        i += 1                               # съели закрывающую кавычку
        attrs[aname] = aval

# ---- ir_tree ----
# структурная таблица: теги без закрывающего. Это НЕ полная семантика (та —
# отдельный слой), только то, что нужно построителю, чтобы не ждать </br>.
VOID_TAGS = frozenset(("br", "hr", "img"))

# теги, у которых закрывающий необязателен и содержимое до след. такого же —
# в нашем СТРОГОМ диалекте таких нет: всё закрывается явно. (Оставлено пустым
# намеренно; браузерную «терпимость» не эмулируем — spec §8.2.)


def parse_tree(src, budget, void_tags=VOID_TAGS, keep_comments=False):
    """Строка нашего HTML -> корневой Node('#document') с верхнеуровневыми детьми.

    void_tags — расширяемо (можно добавить свои самозакрывающиеся). keep_comments
    — по умолчанию комментарии отбрасываются (не печатаются, spec §2.2).
    """
    budget.stress(1)
    root = Node.element("#document")
    stack = [root]                            # вершина — текущий родитель

    try:
        for kind, name, attrs in tokenize(src, budget):
            parent = stack[-1]
            if kind == "text":
                parent.children.append(Node.text_node(name))  # name здесь = текст
            elif kind == "comment":
                if keep_comments:
                    node = Node("comment", text=name)
                    parent.children.append(node)
            elif kind == "open":
                if name in void_tags:
                    # void, записанный как <img ...> без '/>': детей не ждём
                    parent.children.append(Node.element(name, attrs))
                    continue
                node = Node.element(name, attrs)
                parent.children.append(node)
                budget.descend()                  # глубже = дороже (экспонента §15)
                stack.append(node)
            elif kind == "selfclose":
                # <tag/> — самозакрытый, детей нет, в стек не кладём, не descend
                parent.children.append(Node.element(name, attrs))
            elif kind == "close":
                if name in void_tags:
                    raise MalformedError("void tag <%s> must not be closed" % name)
                if len(stack) <= 1:
                    raise MalformedError("unexpected closing tag </%s>" % name)
                top = stack[-1]
                if top.tag != name:
                    raise MalformedError(
                        "mismatched tag: <%s> closed by </%s>" % (top.tag, name))
                stack.pop()
                budget.ascend()                   # вышли на уровень выше
            else:
                raise MalformedError("unknown token kind: %r" % kind)

        if len(stack) != 1:
            unclosed = ", ".join("<%s>" % s.tag for s in stack[1:])
            raise MalformedError("unclosed tags at end: %s" % unclosed)
    finally:
        for _ in range(len(stack) - 1):
            budget.ascend()
    return root

# ---- ir_style ----
# ------------------------------------------------------------------ свойства
# Таблица свойств: имя -> (наследуемое?, тип). Тип определяет парсер значения.
# Расширение = дописать строку сюда + обработку в бэкенде.
_INHERIT = True
_BLOCK = False

# типы значений
_T_LEN = "length"        # Length (единицы -> pt)
_T_NUM = "number"        # float (напр. line-height как множитель)
_T_KW = "keyword"        # одно из набора
_T_STR = "string"        # произвольная строка (font-family)
_T_COLOR = "color"       # #RGB / #RRGGBB
_T_RAW = "raw"           # сырая строка: разбирает бэкенд (тени, transform)

_KEYWORDS = {
    "font-weight": ("normal", "bold"),
    "font-style": ("normal", "italic"),
    "text-decoration": ("none", "underline", "line-through"),
    "text-align": ("left", "right", "center", "justify"),
    "position": ("static", "absolute"),
    "page-break-before": ("auto", "always"),
    "page-break-after": ("auto", "always"),
    "vertical-align": ("top", "middle", "bottom"),
    "border-style": ("none", "solid", "dashed", "dotted", "dashdot"),
    "display": ("block", "inline", "none"),
    "white-space": ("normal", "nowrap", "pre"),
    "-x-shrink-to-fit": ("true", "false"),
    "-x-locked": ("true", "false"),
    "-x-hidden": ("true", "false"),
}

PROPS = {
    # текстовые/инлайновые — НАСЛЕДУЕМЫЕ
    "font-family":      (_INHERIT, _T_STR),
    "font-size":        (_INHERIT, _T_LEN),
    "font-weight":      (_INHERIT, _T_KW),
    "font-style":       (_INHERIT, _T_KW),
    "text-decoration":  (_INHERIT, _T_KW),
    "text-align":       (_INHERIT, _T_KW),
    "line-height":      (_INHERIT, _T_NUM),
    "letter-spacing":   (_INHERIT, _T_LEN),
    "color":            (_INHERIT, _T_COLOR),
    # блочные/боксовые — НЕ наследуемые
    "margin-top":       (_BLOCK, _T_LEN),
    "margin-right":     (_BLOCK, _T_LEN),
    "margin-bottom":    (_BLOCK, _T_LEN),
    "margin-left":      (_BLOCK, _T_LEN),
    "padding-top":      (_BLOCK, _T_LEN),
    "padding-right":    (_BLOCK, _T_LEN),
    "padding-bottom":   (_BLOCK, _T_LEN),
    "padding-left":     (_BLOCK, _T_LEN),
    "border-width":     (_BLOCK, _T_LEN),
    "border-color":     (_BLOCK, _T_COLOR),
    "width":            (_BLOCK, _T_LEN),
    "height":           (_BLOCK, _T_LEN),
    "background":       (_BLOCK, _T_COLOR),
    "text-indent":      (_INHERIT, _T_LEN),     # CSS 2.1 §16.1: наследуется
    "position":         (_BLOCK, _T_KW),
    "top":              (_BLOCK, _T_LEN),
    "left":             (_BLOCK, _T_LEN),
    "page-break-before": (_BLOCK, _T_KW),
    "page-break-after":  (_BLOCK, _T_KW),
    "vertical-align":   (_BLOCK, _T_KW),
    # --- оформление фигур и ячеек (OOXML). PDF/DOCX-бэкенды их не читают.
    "background-color": (_BLOCK, _T_COLOR),
    "border-radius":    (_BLOCK, _T_LEN),
    "border-style":     (_BLOCK, _T_KW),
    "border":           (_BLOCK, _T_RAW),    # "1.5pt dashed #2A9D8F"
    "border-top":       (_BLOCK, _T_RAW),
    "border-right":     (_BLOCK, _T_RAW),
    "border-bottom":    (_BLOCK, _T_RAW),
    "border-left":      (_BLOCK, _T_RAW),
    "box-shadow":       (_BLOCK, _T_RAW),    # "3pt 3pt 5pt #00000066"
    "transform":        (_BLOCK, _T_RAW),    # "rotate(15deg)"
    "opacity":          (_BLOCK, _T_NUM),
    "display":          (_BLOCK, _T_KW),
    "white-space":      (_INHERIT, _T_KW),      # CSS 2.1 §16.6: наследуется
    # --- только xlsx (-x-): тип ячейки, формат, узор, диагональ, защита.
    # Значения — сырьё, интерпретирует xlsx-бэкенд (этап 7).
    "-x-type":            (_BLOCK, _T_RAW),   # text|number|date|bool
    "-x-number-format":   (_BLOCK, _T_RAW),   # "#,##0.00"
    "-x-fill-pattern":    (_BLOCK, _T_RAW),
    "-x-fill-pattern-color": (_BLOCK, _T_COLOR),
    "-x-border-diagonal": (_BLOCK, _T_RAW),   # up|down|both
    "-x-text-rotation":   (_BLOCK, _T_RAW),   # 45deg
    "-x-shrink-to-fit":   (_BLOCK, _T_KW),
    "-x-indent":          (_BLOCK, _T_NUM),
    "-x-locked":          (_BLOCK, _T_KW),
    "-x-hidden":          (_BLOCK, _T_KW),
}

# шорткаты, разворачиваемые в компоненты (margin: X -> все четыре)
_SHORTHAND = {
    "margin": ("margin-top", "margin-right", "margin-bottom", "margin-left"),
    "padding": ("padding-top", "padding-right", "padding-bottom", "padding-left"),
}


def _parse_color(s):
    t = s.strip()
    low = t.lower()
    # прозрачный фон: none/transparent -> синоним отсутствия (бэкенд не рисует)
    if low in ("none", "transparent"):
        return "none"
    # rgb()/rgba() — альфа отбрасывается (модель здесь RGB)
    if low.startswith("rgb(") or low.startswith("rgba("):
        import re as _re
        from itertools import islice
        # нужны три числа: потоком, без списка всех чисел строки (длинная
        # запись «rgb(1,1,1,…)» дала бы список на миллионы строк мимо учёта)
        nums = [m.group() for m in islice(_re.finditer(r"[\d.]+", t), 3)]
        if len(nums) >= 3:
            try:
                # зажим ДО int(): длинная запись числа -> inf (int(inf) падал)
                vals = [int(max(0.0, min(255.0, float(nums[i]))))
                        for i in range(3)]
                return (vals[0], vals[1], vals[2])
            except ValueError:
                raise MalformedError("bad color: %r" % s)
    if t.startswith("#") and len(t) in (4, 5, 7, 9):
        hexpart = t[1:]
        # #RGBA / #RRGGBBAA — альфа отбрасывается
        if len(hexpart) == 4:
            hexpart = hexpart[:3]
        elif len(hexpart) == 8:
            hexpart = hexpart[:6]
        # только знаки hex: int(…, 16) пропускал «_» и знак («#1_2»), и
        # разбор по парам падал ValueError мимо MalformedError
        if any(c not in "0123456789abcdefABCDEF" for c in hexpart):
            raise MalformedError("bad color: %r" % s)
        if len(hexpart) == 3:
            r, g, b = (int(c * 2, 16) for c in hexpart)
        else:
            r, g, b = (int(hexpart[k:k + 2], 16) for k in (0, 2, 4))
        return (r, g, b)
    named = {"black": (0, 0, 0), "white": (255, 255, 255),
             "red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255),
             "yellow": (255, 255, 0), "cyan": (0, 255, 255),
             "magenta": (255, 0, 255), "gray": (128, 128, 128),
             "grey": (128, 128, 128), "silver": (192, 192, 192),
             "maroon": (128, 0, 0), "olive": (128, 128, 0),
             "lime": (0, 255, 0), "aqua": (0, 255, 255),
             "teal": (0, 128, 128), "navy": (0, 0, 128),
             "fuchsia": (255, 0, 255), "purple": (128, 0, 128),
             "orange": (255, 165, 0)}
    if t.lower() in named:
        return named[t.lower()]
    raise MalformedError("unsupported color: %r" % s)


def _parse_value(prop, raw, budget):
    """Разобрать значение свойства по его типу из таблицы PROPS."""
    budget.stress(1)
    inh, typ = PROPS[prop]
    v = raw.strip()
    if typ == _T_LEN:
        return parse_length(v, budget)
    if typ == _T_NUM:
        try:
            return float(v)
        except ValueError:
            raise MalformedError("bad number for %s: %r" % (prop, raw))
    if typ == _T_KW:
        allowed = _KEYWORDS.get(prop, ())
        if v not in allowed:
            raise MalformedError("bad %s: %r (allowed %s)" % (prop, raw, allowed))
        return v
    if typ == _T_COLOR:
        # градиент — не цвет: отдаём сырую строку, разберёт бэкенд (a:gradFill)
        if v.startswith("linear-gradient("):
            return v
        return _parse_color(v)
    return v      # _T_STR / _T_RAW


#: Общие семейства CSS — не имена шрифтов: в документ не пишутся (остаётся
#: шрифт темы/профиля).
_GENERIC_FAMILIES = frozenset(("serif", "sans-serif", "monospace", "cursive",
                               "fantasy", "system-ui"))


def font_family_name(value):
    """CSS font-family -> ИМЯ шрифта для документа: первое из списка, без
    кавычек; общее семейство (serif, sans-serif…) -> None.

    ОДНО правило для всех писателей (docx, xlsx, pptx): ЛЮБОЕ имя
    сохраняется как есть — шрифт не вшивается (Office подставит свой, наш
    рендер — свой Serif/Sans). В атрибут XML — только через xml_attr."""
    if not value:
        return None
    first = str(value).split(",")[0].strip().strip("'\"").strip()
    if not first or first.lower() in _GENERIC_FAMILIES:
        return None
    return first


_WHITE_SPACE = re.compile(r"\s+")


def collapse_white_space(pieces):
    """CSS white-space: normal по цепочке строчных кусков ОДНОЙ строки
    (абзаца, ячейки, текста фигуры): пробельные последовательности -> один
    пробел; на стыке кусков двойной пробел не возникает; края строки
    обрезаются. pieces: список str | None (None — нестроковый строчный объект,
    например картинка: пробелы вокруг него сохраняются). Возвращает список
    той же длины (пустая строка — кусок исчез).

    ОДНО правило для всех писателей: прежде пробел между «</b> <i>»
    выбрасывал лексер, а писатели ooxml отбрасывали пробельный текст сами —
    слова с разным оформлением слипались."""
    out = []
    after_space = True                   # начало строки — как после пробела
    for piece in pieces:
        if piece is None:
            out.append(None)
            after_space = False
            continue
        text = _WHITE_SPACE.sub(" ", piece)
        if after_space and text.startswith(" "):
            text = text[1:]
        if text:
            after_space = text.endswith(" ")
        out.append(text)
    # хвост строки: убрать завершающий пробел (он мог оказаться в отдельном
    # пробельном куске — идём назад до первого непустого)
    for k in range(len(out) - 1, -1, -1):
        if out[k] is None:
            break
        if out[k]:
            out[k] = out[k].rstrip(" ")
            if out[k]:
                break
    return out


def parse_declarations(text, budget, strict=True, rejected=None):
    """'prop: value; prop: value' -> dict свойство->разобранное значение.
    Общий разбор для инлайнового style="" и тела правила в <style>.

    strict=True (умолчание, как исторически): неизвестное свойство -> паника.
    strict=False: неизвестное молча игнорируется — щадящий режим OOXML-бэкендов
    для ввода от ЛЛМ (см. §5.5 плана).
    rejected — список: объявление, которое не разобралось (неизвестное
    свойство, неверное значение, нет «:»), не роняет разбор и не теряется
    молча, а попадает сюда парой (свойство, причина) — как в CSS, где
    неверное объявление пропускается (CSS 2.1 §4.2), но вызывающий о нём
    сообщает (канал предупреждений)."""
    budget.stress(1)
    out = {}
    if not text:
        return out
    for chunk in text.split(";"):
        budget.stress(1)                 # каждая декларация >=1 (частота §7)
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" not in chunk:
            if rejected is not None:
                rejected.append((chunk[:40], "not a declaration"))
                continue
            raise MalformedError("bad declaration: %r" % chunk)
        name, _, val = chunk.partition(":")
        name = name.strip().lower()
        val = val.strip()
        targets = _SHORTHAND.get(name, (name,))
        for t in targets:
            if t not in PROPS:
                if rejected is not None:
                    rejected.append((name, "unknown property"))
                    break
                if strict:
                    raise UnsupportedError("unknown style property: %r" % name)
                continue
            if rejected is None:
                out[t] = _parse_value(t, val, budget)
                continue
            try:
                out[t] = _parse_value(t, val, budget)
            except (MalformedError, UnsupportedError) as e:
                rejected.append((name, "bad value: %s" % e))
                break
    return out


def parse_style_sheet(text, budget, report=None):
    """Тело <style>: последовательность 'селектор { декларации }'. Плоско.
    Возвращает (by_tag, by_class) — два словаря: имя->{prop:value}.
    Селектор — только имя тега или .класс (spec §5.5). Дубликаты сливаются
    пер-свойство (позже перекрывает). При report(селектор, свойство,
    причина) неверная декларация пропускается, как и в style=""."""
    budget.stress(1)
    by_tag = {}
    by_class = {}
    i, n = 0, len(text)
    # убрать комментарии /* ... */ дёшево
    if "/*" in text:
        out = []
        j = 0
        while True:
            k = text.find("/*", j)
            if k == -1:
                out.append(text[j:]); break
            out.append(text[j:k])
            e = text.find("*/", k + 2)
            if e == -1:
                raise MalformedError("unterminated comment in <style>")
            j = e + 2
        text = "".join(out)
        n = len(text)
    while i < n:
        # селектор до '{'
        br = text.find("{", i)
        if br == -1:
            rest = text[i:].strip()
            if rest:
                raise MalformedError("style: selector without body: %r" % rest)
            break
        selector = text[i:br].strip()
        end = text.find("}", br + 1)
        if end == -1:
            raise MalformedError("style: unterminated rule for %r" % selector)
        body = text[br + 1:end]
        i = end + 1
        budget.stress(1)                 # каждое правило >=1
        rejected = [] if report is not None else None
        decls = parse_declarations(body, budget, rejected=rejected)
        for prop, why in rejected or ():
            report(selector, prop, why)
        for sel in selector.split(","):
            sel = sel.strip()
            if not sel:
                continue
            if sel.startswith("."):
                cls = sel[1:]
                if not cls:
                    raise MalformedError("empty class selector")
                by_class.setdefault(cls, {}).update(decls)
            elif all(c.isalnum() or c in "-_" for c in sel):
                by_tag.setdefault(sel.lower(), {}).update(decls)
            else:
                raise UnsupportedError("unsupported selector: %r" % sel)
    return by_tag, by_class


class StyleOrigin(object):
    """Узел, к которому применилось объявление или умолчание тега."""

    __slots__ = ("node", "kind")

    def __init__(self, node, kind):
        self.node = node
        self.kind = kind


class ResolvedStyle(dict):
    """Значения CSS и источники выигравших свойств.

    Отсутствие записи в origins означает базовое значение формата.
    При наследовании сохраняется узел, на котором свойство получило
    значение. Так видны и его исходный источник, и факт наследования."""

    __slots__ = ("origins",)

    def __init__(self, values=(), origins=()):
        dict.__init__(self, values)
        self.origins = dict(origins)

    def overlay(self, values, node, kind):
        if values:
            self.update(values)
            self.origins.update(dict.fromkeys(values, StyleOrigin(node, kind)))

    def source_node(self, prop, fallback=None):
        origin = self.origins.get(prop)
        return origin.node if origin is not None else fallback


def inherited_subset(computed):
    """Из вычисленного стиля выделить только наследуемые свойства (для передачи
    детям)."""
    values = {k: v for k, v in computed.items()
              if k in PROPS and PROPS[k][0] is _INHERIT}
    origins = getattr(computed, "origins", {})
    return ResolvedStyle(values, {k: origins[k] for k in values if k in origins})


def resolve_node_style(node, parent_inherited, sheet, tag_defaults, budget,
                       rejected=None):
    """Вычислить стиль одного элемента по порядку перекрытия (spec §5.2):
    наследованное_от_родителя < дефолт-тега < правило-по-тегу <
    правило-по-классу < инлайновый style. Возвращает ResolvedStyle.

    Значения — ВЫЧИСЛЕННЫЕ (CSS 2.1 §6.1.2): font-size в em/% — от кегля
    родителя, прочие длины в em — от своего кегля; наследник получает
    абсолютное значение (прежде вниз шло «2em» и пересчитывалось у каждого
    потомка заново). rejected — см. parse_declarations."""
    budget.stress(1)
    by_tag, by_class = sheet
    computed = ResolvedStyle(parent_inherited,
                             getattr(parent_inherited, "origins", ()))
    # 1) дефолт тега (в т.ч. b->bold, i->italic, h1->крупный)
    computed.overlay(tag_defaults.get(node.tag), node, "tag-default")
    # 2) правило по тегу из <style>
    computed.overlay(by_tag.get(node.tag), node, "tag-rule")
    # 3) правила по классам (в порядке появления в атрибуте class)
    cls = node.attrs.get("class")
    if cls:
        for name in cls.split():
            budget.stress(1)
            computed.overlay(by_class.get(name), node, "class-rule")
    # 4) инлайновый style=""
    inline = node.attrs.get("style")
    if inline:
        computed.overlay(parse_declarations(inline, budget, rejected=rejected),
                         node, "inline")
    _absolute_lengths(computed, parent_inherited.get("font-size"))
    return computed


#: Длины, которые в em считаются от СВОЕГО кегля (CSS 2.1 §4.3.2).
_EM_OWN = ("margin-top", "margin-right", "margin-bottom", "margin-left",
           "padding-top", "padding-right", "padding-bottom", "padding-left",
           "text-indent", "letter-spacing")


def _absolute_lengths(computed, parent_size):
    """em и % -> pt в вычисленном стиле (на месте). Кегль родителя нет —
    относительный кегль остаётся как есть (опоры нет)."""
    size = computed.get("font-size")
    if size is not None and size.is_relative() and size.unit in ("em", "%"):
        if parent_size is None or parent_size.is_relative():
            return
        base = parent_size.to_pt()
        computed["font-size"] = Length(
            size.value * base * (0.01 if size.unit == "%" else 1.0), "pt")
        size = computed["font-size"]
    if size is None or size.is_relative():
        return
    em = size.to_pt()
    for key in _EM_OWN:
        v = computed.get(key)
        if v is not None and getattr(v, "unit", None) == "em":
            computed[key] = Length(v.value * em, "pt")


def resolve_tree(root, sheet, tag_defaults, budget, root_inherited=None,
                 report=None):
    """Обойти дерево, проставить каждому element .computed. Наследуемые свойства
    текут вниз; блочные — нет (сбрасываются к дефолту тега на каждом узле).
    Пишет computed в атрибут узла через словарь styles: {id(node): computed}.

    report(node, свойство, причина) — объявление style="", которое не
    разобралось: при report разбор мягкий (как CSS), иначе — строгий."""
    budget.stress(1)
    styles = {}
    base = dict(root_inherited or {})

    def walk(node, parent_inherited):
        if node.is_text():
            return
        budget.stress(1)
        bad = [] if report is not None else None
        computed = resolve_node_style(node, parent_inherited, sheet,
                                      tag_defaults, budget, bad)
        for name, why in bad or ():
            report(node, name, why)
        styles[id(node)] = computed
        # Копирование ссылок на источники идёт тем же проходом, что
        # наследование значений. Ячейки и прогоны держат уже готовый стиль.
        budget.stress(len(computed.origins))
        child_inherited = inherited_subset(computed)
        for ch in node.children:
            walk(ch, child_inherited)

    for ch in root.children:
        walk(ch, base)
    return styles

# ---- ir_table ----
#: §4.9.12: «If colspan is greater than 1000, let it be 1000 instead.»
COLSPAN_MAX = 1000
#: §4.9.12: «If rowspan is greater than 65534, let it be 65534 instead.»
ROWSPAN_MAX = 65534
#: Кортизол: место сетки — ссылка в списке строки (с запасом, канон §3).
SLOT_BYTES = 16
#: Кортизол: объект ячейки (TableCell / ячейка писателя) — с запасом.
CELL_BYTES = 256

_GROUPS = ("thead", "tbody", "tfoot")
_CELL_TAGS = ("td", "th")


class TableCell:
    """Ячейка сетки: элемент <td>/<th>, якорь (row, col), размеры, группа.

    tr — родительская строка (для наследования её свойств ячейкой),
    group — "thead" | "tbody" | "tfoot" | None (прямой <tr> таблицы)."""

    __slots__ = ("element", "tr", "group", "row", "col", "rowspan",
                 "colspan", "header")

    def __init__(self, element, tr, group, row, col, rowspan, colspan):
        self.element = element
        self.tr = tr
        self.group = group
        self.row = row
        self.col = col
        self.rowspan = rowspan
        self.colspan = colspan
        self.header = element.tag == "th"

    def is_anchor(self, row, col):
        return self.row == row and self.col == col


class TableGrid:
    """Сетка таблицы: slots[y][x] -> TableCell (покрывающая место) | None.

    charged — байты кортизола, которые держит сетка; владелец сетки
    отпускает их, когда она умирает (`budget.release(grid.charged)`)."""

    __slots__ = ("slots", "width", "height", "charged", "row_nodes")

    def __init__(self, keep_rows=False):
        self.row_nodes = {} if keep_rows else None
        self.slots = []
        self.width = 0
        self.height = 0
        self.charged = 0

    def anchor_rows(self):
        """Якорные ячейки построчно: [[TableCell…] для y в 0..height)."""
        out = []
        for y, row in enumerate(self.slots):
            out.append([c for x, c in enumerate(row)
                        if c is not None and c.is_anchor(y, x)])
        return out


def _span(raw, limit, zero_ok):
    """Значение colspan/rowspan по §4.9.12 (см. заголовок модуля)."""
    if raw is None:
        return 1
    try:
        v = short_int(raw)
    except ValueError:
        return 1
    if v < 0 or (v == 0 and not zero_ok):
        return 1
    return min(v, limit)


class _Former:
    """Состояние алгоритма: текущая строка, растущие вниз ячейки."""

    __slots__ = ("g", "b", "ycur", "growing")

    def __init__(self, grid, budget):
        self.g = grid
        self.b = budget
        self.ycur = 0
        self.growing = []

    # --- рост сетки: площадь оплачена ДО выделения ---------------------
    def _add_rows(self, n):
        self.b.stress(1)
        self.b.stress(n)
        self.b.stress(n * self.g.width)
        nbytes = n * (self.g.width + 1) * SLOT_BYTES
        self.b.charge(nbytes)
        self.g.charged += nbytes
        w = self.g.width
        for _ in range(n):
            self.g.slots.append([None] * w)
        self.g.height += n

    def _add_cols(self, n):
        self.b.stress(1)
        self.b.stress(n)
        self.b.stress(n * self.g.height)
        nbytes = n * self.g.height * SLOT_BYTES
        self.b.charge(nbytes)
        self.g.charged += nbytes
        pad = [None] * n
        for row in self.g.slots:
            row.extend(pad)
        self.g.width += n

    # --- алгоритмы стандарта ---------------------------------------------
    def _grow_downward(self):
        """«growing downward-growing cells»: продлить на строку ycur."""
        self.b.stress(1)
        row = self.g.slots[self.ycur]
        for cell, cx, w in self.growing:
            self.b.stress(1)
            self.b.stress(w)
            for x in range(cx, cx + w):
                if row[x] is not None and row[x] is not cell:
                    raise MalformedError("table cells overlap at row %d, "
                                         "column %d" % (self.ycur + 1, x + 1))
                row[x] = cell
            if self.ycur >= cell.row + cell.rowspan:
                cell.rowspan = self.ycur - cell.row + 1

    def end_group(self):
        """«ending a row group»: неявные строки доходят до конца группы."""
        self.b.stress(1)
        while self.ycur < self.g.height:
            self.b.stress(1)
            self._grow_downward()
            self.ycur += 1
        self.growing = []

    def group(self, element):
        """«processing row groups»: строки <thead>/<tbody>/<tfoot>."""
        self.b.stress(1)
        for tr in element.children:
            if tr.is_element() and tr.tag == "tr":
                self.row(tr, element.tag)
        self.end_group()

    def row(self, tr, group):
        """«processing rows»: разложить ячейки строки по свободным местам."""
        b = self.b
        b.stress(1)
        if self.g.height == self.ycur:
            self._add_rows(1)
        if self.g.row_nodes is not None:
            b.charge(SLOT_BYTES * 4)
            self.g.charged += SLOT_BYTES * 4
            self.g.row_nodes[self.ycur] = tr
        self._grow_downward()
        x = 0
        cells = [c for c in tr.children
                 if c.is_element() and c.tag in _CELL_TAGS]
        b.stress(len(cells))
        b.stress(self.g.width // 16)          # пропуск занятых мест — пачкой
        for td in cells:
            b.stress(1)
            row = self.g.slots[self.ycur]
            while x < self.g.width and row[x] is not None:
                x += 1
            colspan = _span(td.attrs.get("colspan"), COLSPAN_MAX, False)
            rowspan = _span(td.attrs.get("rowspan"), ROWSPAN_MAX, True)
            grows = rowspan == 0
            if grows:
                rowspan = 1
            if self.g.width < x + colspan:
                self._add_cols(x + colspan - self.g.width)
            if self.g.height < self.ycur + rowspan:
                self._add_rows(self.ycur + rowspan - self.g.height)
            b.charge(CELL_BYTES)
            self.g.charged += CELL_BYTES
            cell = TableCell(td, tr, group, self.ycur, x, rowspan, colspan)
            b.stress(rowspan)
            b.stress(colspan)
            b.stress(rowspan * colspan)
            for y in range(self.ycur, self.ycur + rowspan):
                line = self.g.slots[y]
                for cx in range(x, x + colspan):
                    if line[cx] is not None:
                        raise MalformedError(
                            "table cells overlap at row %d, column %d"
                            % (y + 1, cx + 1))
                    line[cx] = cell
            if grows:
                self.growing.append((cell, x, colspan))
            x += colspan
        self.ycur += 1


def form_table(node, budget, *, keep_rows=False):
    """<table> -> TableGrid по «forming a table» (WHATWG HTML §4.9.12).

    Кортизол сетки (grid.charged) остаётся заряженным: его отпускает
    владелец сетки, когда она больше не нужна."""
    budget.stress(1)
    grid = TableGrid(keep_rows)
    former = _Former(grid, budget)
    pending_tfoot = []
    for child in node.children:
        if not child.is_element():
            continue
        budget.stress(1)
        if child.tag == "tr":
            former.row(child, None)
        elif child.tag in _GROUPS:
            former.end_group()
            if child.tag == "tfoot":
                pending_tfoot.append(child)
            else:
                former.group(child)
    former.end_group()
    for tfoot in pending_tfoot:
        former.group(tfoot)
    return grid

# ---- ir_boxes ----
# --------------------------------------------------------------------------
# Роли тегов (HTML: WHATWG §15.3 «Rendering», стиль по умолчанию)
# --------------------------------------------------------------------------
#: Блочные элементы потока (display: block / list-item).
BLOCK_TAGS = frozenset((
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li",
    "blockquote", "pre", "section", "article", "main", "header", "footer",
    "nav", "aside", "figure", "figcaption", "address", "html", "body",
    "document", "center", "dl", "dt", "dd", "details", "summary", "form",
    "fieldset", "hgroup", "search"))
#: Строчные элементы (display: inline) — их текст идёт в абзац.
INLINE_TAGS = frozenset((
    "span", "b", "strong", "i", "em", "u", "ins", "s", "del", "strike",
    "code", "kbd", "samp", "var", "tt", "a", "abbr", "cite", "q", "dfn",
    "small", "big", "mark", "sub", "sup", "time", "data", "font", "label",
    "bdi", "bdo", "wbr", "br", "img", "page", "nobr"))
#: Метаданные — не содержимое.
META_TAGS = frozenset(("head", "title", "meta", "link", "script", "style",
                       "template", "noscript"))
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")

#: Стиль тегов по умолчанию (WHATWG §15.3.2–15.3.8): то, что в браузере
#: даёт сам тег. Писатель дополняет своим (профиль ГОСТ, стили заголовков).
TAG_DEFAULTS = {
    "b": {"font-weight": "bold"}, "strong": {"font-weight": "bold"},
    "i": {"font-style": "italic"}, "em": {"font-style": "italic"},
    "cite": {"font-style": "italic"}, "var": {"font-style": "italic"},
    "dfn": {"font-style": "italic"},
    "u": {"text-decoration": "underline"},
    "ins": {"text-decoration": "underline"},
    "s": {"text-decoration": "line-through"},
    "del": {"text-decoration": "line-through"},
    "strike": {"text-decoration": "line-through"},
    "code": {"font-family": "monospace"}, "kbd": {"font-family": "monospace"},
    "samp": {"font-family": "monospace"}, "tt": {"font-family": "monospace"},
    "pre": {"font-family": "monospace", "white-space": "pre"},
    "th": {"font-weight": "bold"},
    "center": {"text-align": "center"},
    "blockquote": {"margin-left": Length(30, "pt"),        # 40px
                   "margin-right": Length(30, "pt")},
}

#: Наследуемые свойства, которые действуют на ТЕКСТ (прогон) и на АБЗАЦ.
RUN_PROPS = frozenset(("font-family", "font-size", "font-weight",
                       "font-style", "text-decoration", "color",
                       "letter-spacing"))
#: Свойства бокса контейнера, которые переходят на его абзацы.
DISTRIBUTED = frozenset((
    "margin-top", "margin-right", "margin-bottom", "margin-left",
    "padding-top", "padding-right", "padding-bottom", "padding-left",
    "border", "border-top", "border-right", "border-bottom", "border-left",
    "background", "background-color", "page-break-before",
    "page-break-after"))
_BOX_SIDES = ("top", "right", "bottom", "left")
#: Длинное свойство и его запасное значение для фона и сторон рамки.
_BOX_PAINT = (("background", "background-color"),) + tuple(
    ("border-" + side, "border") for side in _BOX_SIDES)
#: Длины, проценты которых считаются от ширины контейнера (CSS 2.1 §8.3,
#: §8.4, §16.1) — опоры у потока абзацев нет.
_NEEDS_WIDTH = frozenset(("margin-top", "margin-right", "margin-bottom",
                          "margin-left", "padding-top", "padding-right",
                          "padding-bottom", "padding-left", "text-indent"))


def inherited(prop):
    spec = PROPS.get(prop)
    return bool(spec and spec[0])


# --------------------------------------------------------------------------
# Результат
# --------------------------------------------------------------------------
class InlineRun(object):
    """Кусок строки абзаца. kind: "text" | "br" | "img" | "page".
    style — вычисленный стиль строчного элемента, которому кусок
    принадлежит (или абзаца); bg — фон строчного предка (не наследуется,
    но закрашивает всё, что внутри него); node — элемент (img, page);
    link — узел <a>, общий для всех прогонов одной ссылки."""

    __slots__ = ("kind", "text", "style", "bg", "node", "link", "bg_origin")

    def __init__(self, kind, text, style, bg=None, node=None, link=None, bg_origin=None):
        self.kind = kind
        self.text = text
        self.style = style
        self.bg = bg
        self.node = node
        self.link = link
        self.bg_origin = bg_origin

    def __repr__(self):
        return "InlineRun(%s, %r)" % (self.kind, self.text)


class Box(object):
    """Геометрия абзаца от контейнеров: отступы слева/справа (pt),
    интервалы до/после (pt или None), разрывы. paint — фон и стороны рамки
    со ссылками на узлы, от которых получены значения."""

    __slots__ = ("left", "right", "before", "after", "paint",
                 "break_before", "break_after")

    def __init__(self):
        self.left = 0.0
        self.right = 0.0
        self.before = None
        self.after = None
        self.paint = ResolvedStyle()
        self.break_before = False
        self.break_after = False


class ListMark(object):
    """Принадлежность абзаца списку: уровень, нумерованный ли, номер пункта,
    marker — абзац несёт маркер (первый абзац пункта); top — внешний список
    дерева (по нему писатель заводит нумерацию), node — список этого
    уровня (его атрибут start)."""

    __slots__ = ("level", "ordered", "number", "marker", "top", "node")

    def __init__(self, level, ordered, number, marker, top=None, node=None):
        self.level = level
        self.ordered = ordered
        self.number = number
        self.marker = marker
        self.top = top
        self.node = node


class Para(object):
    """Абзац. role: "p" | "h1".."h6" | "li" | "anon" (анонимный) | "pre";
    node — элемент абзаца (None у анонимного); style — его вычисленный
    стиль (свои и унаследованные свойства); runs — прогоны (пробелы уже
    схлопнуты по CSS white-space); list — ListMark | None; box — Box."""

    __slots__ = ("role", "node", "style", "runs", "list", "box")

    def __init__(self, role, node, style, runs):
        self.role = role
        self.node = node
        self.style = style
        self.runs = runs
        self.list = None
        self.box = Box()

    def text(self):
        return "".join(r.text for r in self.runs if r.kind == "text")

    def __repr__(self):
        return "Para(%s, %r)" % (self.role, self.text()[:30])


class Atom(object):
    """Неделимый блок писателя (таблица, фигура, картинка-блок, диаграмма,
    линия, разрыв страницы…): узел, вычисленный стиль, геометрия от
    контейнеров. Таблицу писатель разворачивает сам (ir_table), ячейку —
    снова потоком (Flow.cell)."""

    __slots__ = ("tag", "node", "style", "box", "list")

    def __init__(self, node, style):
        self.tag = node.tag
        self.node = node
        self.style = style
        self.box = Box()
        self.list = None

    def __repr__(self):
        return "Atom(%s)" % self.tag


class Frame(Atom):
    """Контейнер с рамкой или фоном вокруг НЕСКОЛЬКИХ блоков (CSS: рамка
    охватывает весь бокс). Писатель, который это умеет (frames=True), рисует
    его одним боксом (DOCX — таблица из одной ячейки, как делает сам Word:
    рамка абзацев объединяется только при одинаковых отступах); прочим поток
    раздаёт рамку и фон абзацам. box — поля снаружи рамки; padding —
    отступы внутри (pt); border — {сторона: CSS}; items — поток внутри."""

    __slots__ = ("items", "padding", "border", "background")

    def __init__(self, node, style, items):
        Atom.__init__(self, node, style)
        self.tag = "frame"
        self.items = items
        self.padding = {}
        self.border = {}
        self.background = None


# --------------------------------------------------------------------------
# Поток
# --------------------------------------------------------------------------
class Flow(object):
    """Разметка писателя -> поток Para/Atom по правилам CSS.

    fmt — имя формата для предупреждений ("docx", "pptx"…);
    caps — что формат выражает: {"run", "para", "cell", "row", "table",
      "inline"} -> множество свойств; "inline" — свойства бокса строчного
      элемента (фон прогона); роль без записи — ничего;
    atoms — теги, которые писатель рисует сам (неделимые блоки);
    atom_caps — {тег: множество свойств} для проверки неделимых;
    skip — теги, которые поток пропускает (их обрабатывает писатель
      отдельно или они не содержимое): колонтитулы, тема, блобы…;
    tag_defaults — стиль тегов писателя ПОВЕРХ TAG_DEFAULTS;
    base — наследуемое у корня (кегль документа и т. п.);
    cell_paragraph — ключ caps для абзацев, которые писатель кладёт в ячейку.
    """

    def __init__(self, root, budget, fmt, caps, atoms=(), atom_caps=None,
                 skip=(), tag_defaults=None, base=None, sheet=None,
                 atom_of=None, frames=False, cell_paragraph="para"):
        budget.stress(1)
        self.budget = budget
        self.fmt = fmt
        self.caps = caps
        self.cell_paragraph = cell_paragraph
        self.atoms = frozenset(atoms)
        #: atom_of(узел, стиль) -> вид неделимого | None: неделимое по
        #: стилю (position:absolute у div — плавающая фигура)
        self.atom_of = atom_of
        #: frames — писатель рисует рамку вокруг нескольких блоков (Frame)
        self.frames = frames
        self.atom_caps = atom_caps or {}
        self.skip = frozenset(skip) | META_TAGS
        defaults = dict(TAG_DEFAULTS)
        for tag, decl in (tag_defaults or {}).items():
            merged = dict(defaults.get(tag, {}))
            merged.update(decl)
            defaults[tag] = merged
        self._checked = set()
        if sheet is None:
            sheet = self._sheet(root)
        self.styles = resolve_tree(root, sheet, defaults, budget,
                                   root_inherited=base, report=self._bad)
        self.root_style = ResolvedStyle(base or {})

    def _sheet(self, root):
        """<style> документа (правила по тегу и классу) — в каскад. Не
        разобралось — правила не действуют, предупреждение."""
        self.budget.stress(1)
        by_tag, by_class = {}, {}
        stack = [root]
        while stack:
            n = stack.pop()
            self.budget.stress(1)
            if not n.is_element():
                continue
            if n.tag == "style":
                text = "".join(c.text or "" for c in n.children
                               if not c.is_element())
                try:
                    tags, classes = parse_style_sheet(
                        text, self.budget,
                        report=lambda selector, prop, why: self._bad(
                            n, prop, "%s (rule %s)" % (why, selector[:80])))
                except (MalformedError, UnsupportedError) as e:
                    self.ignored(n, "style sheet: %s" % e)
                    continue
                for src, dst in ((tags, by_tag), (classes, by_class)):
                    for k, v in src.items():
                        dst.setdefault(k, {}).update(v)
                continue
            stack.extend(reversed(n.children))
        return by_tag, by_class

    # --- предупреждения ---------------------------------------------------
    def _bad(self, node, name, why):
        self.budget.stress(1)
        self.ignored(node, "style %s: %s" % (name, why))

    def ignored(self, node, message):
        """Указанное во входе не подействовало — в канал документа."""
        self.budget.stress(1)
        tag = "<%s>" % node.tag if node is not None else None
        warnings_of(self.budget).add(IGNORED, self.fmt, tag, message)

    def style(self, node):
        self.budget.stress(1)
        return self.styles.get(id(node), self.root_style)

    def check(self, node, role, paragraph="para"):
        """Проверить выигравшие свойства узла там, где они будут записаны.

        role — роль узла в потоке. paragraph — ключ caps назначения
        абзаца (обычный текст, заголовок слайда, текст ячейки и т. п.).
        Свойства предка проверяются у того узла, где они заданы."""
        self.budget.stress(1)
        key = (id(node), role, paragraph)
        if key in self._checked:
            return
        self._checked.add(key)
        style = self.style(node)
        for prop, source in sorted(style.origins.items()):
            self.budget.stress(1)
            if source.node is not node:
                continue
            if self.writer_checks(node, role, prop):
                continue
            default = source.kind == "tag-default"
            if default and role not in ("run", "para", "container"):
                continue
            why = self._why_not(node, role, prop, paragraph)
            if why is None and prop in _NEEDS_WIDTH and getattr(
                    style[prop], "unit", None) == "%":
                why = "percent needs the containing block width"
            if why:
                label = "%s (from the tag)" % prop if default else "style " + prop
                self.ignored(node, "%s: %s" % (label, why))

    def writer_checks(self, node, role, prop):
        """True там, где результат вычисленного свойства решает писатель."""
        self.budget.stress(1)
        return False

    def _why_not(self, node, role, prop, paragraph):
        self.budget.stress(1)
        caps = self.caps
        target = (self.fmt if paragraph == "para"
                  else "%s %s" % (self.fmt, paragraph))
        if role == "atom":
            kind = self.atom_kind(node) or node.tag
            if prop not in self.atom_caps.get(kind, ()):
                return "not supported on <%s> in %s" % (node.tag, self.fmt)
            return None
        if inherited(prop):
            if role == "run" and prop not in RUN_PROPS:
                return "applies to paragraphs, <%s> is inline" % node.tag
            family = "run" if prop in RUN_PROPS else paragraph
            if prop not in caps.get(family, ()):
                return "not expressible in %s" % target
            return None
        if role == "container":
            if prop not in DISTRIBUTED:
                return "no effect on a container in %s" % self.fmt
            base = "border" if prop.startswith("border") else prop
            supported = caps.get(paragraph, ())
            if base not in supported and prop not in supported:
                return "not expressible in %s" % target
            return None
        group = role
        if role == "run":
            group = "inline"
        elif role == "para":
            group = paragraph
        if prop not in caps.get(group, ()):
            return "not supported on <%s> in %s" % (node.tag, target)
        return None

    # --- классификация ----------------------------------------------------
    def atom_kind(self, node):
        """Вид неделимого блока писателя для узла или None."""
        self.budget.stress(1)
        if self.atom_of is not None:
            kind = self.atom_of(node, self.style(node))
            if kind:
                return kind
        return node.tag if node.tag in self.atoms else None

    def is_block(self, node):
        self.budget.stress(1)
        if not node.is_element():
            return False
        if self.atom_kind(node) or node.tag in BLOCK_TAGS:
            return True
        if node.tag in ("table", "hr"):
            return True
        display = self.style(node).get("display")
        return display == "block"

    def _has_block(self, node):
        """Есть ли среди детей (и внутри строчных детей) блочные."""
        self.budget.stress(1)
        for ch in node.children:
            if not ch.is_element() or ch.tag in self.skip:
                continue
            if self.is_block(ch):
                return True
            if ch.tag in INLINE_TAGS or ch.tag not in BLOCK_TAGS:
                if ch.children and self._has_block(ch):
                    return True
        return False

    # --- поток ------------------------------------------------------------
    def blocks(self, container, paragraph="para"):
        """Дети контейнера -> [Para | Atom] по порядку (сам контейнер своих
        свойств бокса не применяет — это делает вызывающий)."""
        self.budget.stress(1)
        out = []
        pending = []

        def flush():
            if pending:
                para = self._anon(container, pending)
                if para is not None:
                    out.append(para)
                del pending[:]

        for child in container.children:
            if not child.is_element():
                pending.append(child)
                continue
            tag = child.tag
            if tag in self.skip:
                continue
            if self.atom_kind(child):
                flush()
                out.append(self._atom(child))
            elif tag in ("ul", "ol"):
                flush()
                out.extend(self._list(child, 0, child, paragraph))
            elif self.is_block(child):
                flush()
                out.extend(self._block(child, paragraph))
            else:
                if tag not in INLINE_TAGS:
                    warnings_of(self.budget).add(
                        UNSUPPORTED, self.fmt, "<%s>" % tag,
                        "unknown tag: its content is kept as text")
                if self._has_block(child):
                    flush()
                    out.extend(self._container(child, paragraph))
                else:
                    pending.append(child)
        flush()
        return out

    def _atom(self, node):
        self.budget.stress(1)
        kind = self.atom_kind(node)
        if kind == "table":
            self.check(node, "table", self.cell_paragraph)
        else:
            self.check(node, "atom")
        atom = Atom(node, self.style(node))
        atom.tag = kind
        return atom

    def apply_container(self, node, items):
        """Свойства бокса внешнего контейнера (body, document…), чей поток
        писатель собирал сам, — на его абзацы."""
        self.budget.stress(1)
        self.check(node, "container")
        self._distribute(node, items)

    def cell(self, node):
        """Содержимое ячейки таблицы -> поток (ячейка — контейнер абзацев)."""
        self.budget.stress(1)
        return self.blocks(node, self.cell_paragraph)

    def _anon(self, container, nodes):
        """Анонимный абзац из строчного содержимого (CSS 2.1 §9.2.1.1):
        наследует от контейнера; из одних пробелов — не абзац."""
        self.budget.stress(1)
        if not any(n.is_element() or (n.text and n.text.strip())
                   for n in nodes):
            return None
        holder = type(container)("element", tag="p", children=list(nodes))
        style = inherited_subset(self.style(container))
        runs = self.runs(holder, style)
        return Para("anon", None, style, runs) if runs else None

    def _block(self, node, paragraph):
        """Блочный элемент: строчное содержимое — абзац; блочное —
        контейнер."""
        self.budget.stress(1)
        if self._has_block(node):
            return self._container(node, paragraph)
        self.check(node, "para", paragraph)
        role = node.tag if node.tag in HEADINGS + ("pre",) else "p"
        style = self.style(node)
        runs = self.runs(node, style)
        para = Para(role, node, style, runs)
        self._own_box(para, node)
        return [para]

    def _container(self, node, paragraph):
        """Контейнер: поток детей + свойства его бокса на их абзацы."""
        self.budget.stress(1)
        self.check(node, "container", paragraph)
        items = self.blocks(node, paragraph)
        return self._box_of(node, items)

    def _list(self, node, level, top, paragraph):
        """ul/ol -> абзацы пунктов (CSS Lists 3): маркер у первого абзаца
        пункта, прочие — продолжение; вложенный список — level + 1; блок
        прямо в списке — абзац списка без маркера."""
        self.budget.stress(1)
        self.budget.descend()
        try:
            self.check(node, "container", paragraph)
            ordered = node.tag == "ol"
            out = []
            number = 0
            pending = []

            def flush_loose():
                if pending:
                    para = self._anon(node, pending)
                    if para is not None:
                        para.list = ListMark(level, ordered, number, False,
                                             top, node)
                        out.append(para)
                    del pending[:]

            for child in node.children:
                if not child.is_element():
                    pending.append(child)
                    continue
                if child.tag in self.skip:
                    continue
                if child.tag == "li":
                    flush_loose()
                    number += 1
                    out.extend(self._item(child, level, ordered, number,
                                          top, node, paragraph))
                elif child.tag in ("ul", "ol"):
                    flush_loose()
                    out.extend(self._list(child, level + 1, top, paragraph))
                elif self.is_block(child):
                    flush_loose()
                    sub = ([self._atom(child)] if self.atom_kind(child)
                           else self._block(child, paragraph))
                    for item in sub:
                        if item.list is None:
                            item.list = ListMark(level, ordered, number, False,
                                                 top, node)
                    out.extend(sub)
                else:
                    pending.append(child)
            flush_loose()
            return self._box_of(node, out)
        finally:
            self.budget.ascend()

    def _item(self, li, level, ordered, number, top, owner, paragraph):
        """Пункт списка -> абзацы: строчное — абзац с маркером; с блоками —
        поток пункта, маркер у первого абзаца."""
        self.budget.stress(1)
        if not self._has_block(li):
            self.check(li, "para", paragraph)
            style = self.style(li)
            para = Para("li", li, style, self.runs(li, style))
            para.list = ListMark(level, ordered, number, True, top, owner)
            self._own_box(para, li)
            return [para]
        self.check(li, "container", paragraph)
        out = []
        pending = []

        def flush():
            if pending:
                para = self._anon(li, pending)
                if para is not None:
                    out.append(para)
                del pending[:]

        for child in li.children:
            if not child.is_element():
                pending.append(child)
            elif child.tag in self.skip:
                continue
            elif child.tag in ("ul", "ol"):
                flush()
                out.extend(self._list(child, level + 1, top, paragraph))
            elif self.atom_kind(child):
                flush()
                out.append(self._atom(child))
            elif self.is_block(child):
                flush()
                out.extend(self._block(child, paragraph))
            else:
                pending.append(child)
        flush()
        first = True
        for item in out:
            if item.list is None:
                item.list = ListMark(level, ordered, number, first, top, owner)
                first = False
        if first:                      # пункт без своего текста: пустой маркер
            para = Para("li", li, self.style(li), [])
            para.list = ListMark(level, ordered, number, True, top, owner)
            out.insert(0, para)
        return self._box_of(li, out)

    # --- геометрия --------------------------------------------------------
    def _own_box(self, para, node):
        """Свои свойства бокса абзаца — в его Box (писатель берёт оттуда
        вместе с полученными от контейнеров)."""
        self.budget.stress(1)
        st = self.style(node)
        box = para.box
        em = _box_em(st)
        for side in ("left", "right"):
            box_val = _box_pt(st.get("margin-" + side), em) + _box_pt(
                st.get("padding-" + side), em)
            setattr(box, side, getattr(box, side) + box_val)
        top = _box_sum_pt(st.get("margin-top"), st.get("padding-top"), em)
        bottom = _box_sum_pt(st.get("margin-bottom"), st.get("padding-bottom"), em)
        if top is not None:
            box.before = top
        if bottom is not None:
            box.after = bottom
        box.paint = _box_paint(st)
        if st.get("page-break-before") == "always":
            box.break_before = True
        if st.get("page-break-after") == "always":
            box.break_after = True

    def _box_of(self, node, items):
        """Свойства бокса контейнера: рамка/фон вокруг нескольких блоков —
        Frame (если писатель умеет), иначе — раздать абзацам."""
        self.budget.stress(1)
        st = self.style(node)
        framed = (st.get("background", st.get("background-color")) is not None
                  or any(st.get(k) is not None for k in (
                      "border", "border-top", "border-right", "border-bottom",
                      "border-left")))
        if not (self.frames and framed and (
                len(items) > 1 or any(not isinstance(it, Para)
                                      or it.list is not None
                                      for it in items))):
            self._distribute(node, items)
            return items
        frame = Frame(node, st, items)
        em = _box_em(st)
        for side in _BOX_SIDES:
            raw = st.get("border-" + side, st.get("border"))
            if raw is not None:
                frame.border[side] = raw
            pad = st.get("padding-" + side)
            if pad is not None:
                frame.padding[side] = _box_pt(pad, em)
        frame.background = st.get("background", st.get("background-color"))
        box = frame.box
        box.left = _box_pt(st.get("margin-left"), em)
        box.right = _box_pt(st.get("margin-right"), em)
        if st.get("margin-top") is not None:
            box.before = _box_pt(st.get("margin-top"), em)
        if st.get("margin-bottom") is not None:
            box.after = _box_pt(st.get("margin-bottom"), em)
        box.break_before = st.get("page-break-before") == "always"
        box.break_after = st.get("page-break-after") == "always"
        frame.list = items[0].list if items else None
        return [frame]

    def _distribute(self, node, items):
        """Свойства бокса контейнера node -> его абзацы (и рамки)."""
        self.budget.stress(1)
        st = self.style(node)
        em = _box_em(st)
        left = _box_pt(st.get("margin-left"), em) + _box_pt(st.get("padding-left"), em)
        right = (_box_pt(st.get("margin-right"), em)
                 + _box_pt(st.get("padding-right"), em))
        top = _box_sum_pt(st.get("margin-top"), st.get("padding-top"), em)
        bottom = _box_sum_pt(st.get("margin-bottom"), st.get("padding-bottom"), em)
        paint = _box_paint(st)
        brk_b = st.get("page-break-before") == "always"
        brk_a = st.get("page-break-after") == "always"
        has_box = (left or right or top is not None or bottom is not None
                   or paint or brk_b or brk_a)
        if not has_box:
            return
        paras = [it for it in items if isinstance(it, (Para, Frame))]
        if not paras:
            self.ignored(node, "box properties: the container has no "
                               "paragraphs to carry them")
            return
        for it in paras:
            it.box.left += left
            it.box.right += right
            for prop, value in paint.items():
                if prop not in it.box.paint:
                    it.box.paint[prop] = value
                    if prop in paint.origins:
                        it.box.paint.origins[prop] = paint.origins[prop]
        first, last = paras[0], paras[-1]
        if top is not None:
            # схлопывание полей (CSS 2.1 §8.3.1): смежные — больший
            first.box.before = max(top, first.box.before or 0.0)
        if bottom is not None:
            last.box.after = max(bottom, last.box.after or 0.0)
        if brk_b:
            first.box.break_before = True
        if brk_a:
            last.box.break_after = True

    # --- строка -----------------------------------------------------------
    def runs(self, node, style):
        """Строчное содержимое node -> [InlineRun]; пробелы — по CSS white-space
        (normal — схлопнуть, pre — как есть, перевод строки — разрыв)."""
        self.budget.stress(1)
        self.budget.stress(1)
        raw = []

        def walk(n, st, bg, link, bg_origin):
            if not n.is_element():
                if n.text:
                    self.budget.stress(1 + (len(n.text) >> 6))
                    raw.append(InlineRun("text", n.text, st, bg, link=link,
                                         bg_origin=bg_origin))
                return
            tag = n.tag
            if tag in self.skip:
                return
            own = self.style(n)
            if tag == "br":
                self.check(n, "run")
                raw.append(InlineRun("br", "\n", own, bg, n, link, bg_origin))
                return
            if tag in ("img", "page"):
                self.check(n, "atom")
                raw.append(InlineRun(tag, "", own, bg, n, link, bg_origin))
                return
            if tag in ("ul", "ol") or self.is_block(n):
                return                       # блоки — потоком, не строкой
            self.check(n, "run")
            if tag == "a" and n.attrs.get("href"):
                link = n
            prop = "background" if "background" in own else "background-color"
            mine = own.get(prop)
            if mine is not None:
                bg, bg_origin = mine, own.origins.get(prop)
            for c in n.children:
                walk(c, own, bg, link, bg_origin)

        for c in node.children:
            walk(c, style, None, None, None)
        pre = style.get("white-space") == "pre"
        if pre:
            out = []
            for r in raw:
                if r.kind != "text":
                    out.append(r)
                    continue
                parts = r.text.split("\n")
                for i, part in enumerate(parts):
                    if i:
                        out.append(InlineRun("br", "\n", r.style, r.bg, link=r.link,
                                             bg_origin=r.bg_origin))
                    if part:
                        out.append(InlineRun("text", part, r.style, r.bg, link=r.link,
                                             bg_origin=r.bg_origin))
            while out and out[-1].kind == "br":
                out.pop()
            return out
        pieces = [r.text if r.kind == "text" else None for r in raw]
        texts = collapse_white_space(pieces)
        out = []
        after_br = False
        for r, t in zip(raw, texts):
            if t is None:
                out.append(r)
                after_br = r.kind == "br"
                continue
            if after_br:
                t = t.lstrip(" ")
            if t:
                after_br = False
                r.text = t
                out.append(r)
        while out and out[-1].kind == "br":
            out.pop()                        # разрыв в конце строки — пустой
        return out


def _box_paint(style):
    """Фон и стороны рамки с учётом сокращённых записей CSS."""
    paint = ResolvedStyle()
    for prop, alias in _BOX_PAINT:
        key = prop if prop in style else alias
        value = style.get(key)
        if value is not None:
            paint[prop] = value
            if key in style.origins:
                paint.origins[prop] = style.origins[key]
    return paint


def _box_em(style):
    size = style.get("font-size")
    if size is not None and not size.is_relative():
        return size.to_pt()
    return 12.0


def _box_pt(value, em):
    """Длина -> pt; % (опоры — ширины контейнера — здесь нет) -> 0."""
    if value is None or not hasattr(value, "to_pt"):
        return 0.0
    if value.unit == "%":
        return 0.0
    return value.to_pt({"em": em})


def _box_sum_pt(a, b, em):
    if a is None and b is None:
        return None
    return _box_pt(a, em) + _box_pt(b, em)

# ---- ir_layout ----
# блочные теги, дающие отдельный блок вёрстки
# Маркер img-run: run = (IMG_MARK, ref, w_pt, h_pt, valign). Текстовый run —
# (text, key). \x00 в тексте не встречается.
IMG_MARK = "\x00img"


def _is_img_run(run):
    return len(run) >= 2 and run[0] == IMG_MARK


def _px_to_pt(v, em_base=14.0):
    """Размер из атрибута -> pt. '30'/'30px' -> px*0.75 (96 DPI); '20pt' -> 20;
    '1em' -> em_base (базовый кегль, типовой для текста)."""
    if v is None:
        return None
    t = str(v).strip().lower()
    try:
        if t.endswith("em"):
            return float(t[:-2]) * em_base
        if t.endswith("pt"):
            return float(t[:-2])
        if t.endswith("px"):
            return float(t[:-2]) * 0.75
        return float(t) * 0.75
    except ValueError:
        return None


def _img_size_pt(attrs, spec):
    """Размер inline-картинки в pt. attrs — атрибуты <img>, spec — данные
    [kind,data,wpx,hpx,ch]. Оба заданы -> они; один -> по aspect; нет -> нат*0.75."""
    nat_w_px = spec[2] if spec and len(spec) > 3 else 1
    nat_h_px = spec[3] if spec and len(spec) > 3 else 1
    aspect = (nat_h_px / nat_w_px) if nat_w_px else 1.0
    w = _px_to_pt(attrs.get("width"))
    h = _px_to_pt(attrs.get("height"))
    if w is not None and h is not None:
        return (w, h)
    if w is not None:
        return (w, w * aspect)
    if h is not None:
        return (h / aspect if aspect else h, h)
    return (nat_w_px * 0.75, nat_h_px * 0.75)


#: Что выражают бэкенды ГОСТ (microdocx, micropdf): оформление задаёт
#: профиль; из разметки берутся жирный и курсив (ключ прогона), моноширинный
#: (code), выравнивание по центру и вправо, разрыв страницы, абсолютный
#: бокс. Прочее — IGNORED в канале документа (core_warn): прежде цвет,
#: кегль, подчёркивание, отступы молча пропадали.
_GOST_CAPS = {
    "run": frozenset(("font-weight", "font-style", "font-family")),
    "inline": frozenset(),
    "para": frozenset(("text-align", "page-break-before", "white-space")),
    "cell": frozenset(),
    "row": frozenset(),
    "table": frozenset(),
}
_GOST_ATOM_CAPS = {
    "table": frozenset(), "hr": frozenset(),
    "abs": frozenset(("position", "left", "top", "width", "height")),
}


def _gost_atom_of(node, style):
    """position:absolute — бокс с координатами (spec §6.2)."""
    return "abs" if style.get("position") == "absolute" else None


def _ir_len_pt(computed, key, default=None):
    """Length-свойство из computed -> pt (или default).

    Своё имя (не _len_pt): в собранной либе одноимённая _len_pt(value,
    default) из ooxml_pml перекрывала эту — вызовы молча шли не туда."""
    v = computed.get(key)
    return v.to_pt() if v is not None and not v.is_relative() else default


def _gost_key(style):
    """Вычисленный стиль прогона -> ключ r/b/i/bi/code."""
    family = str(style.get("font-family") or "").split(",")[0].strip().lower()
    if family == "monospace":
        return "code"
    bold = style.get("font-weight") == "bold"
    ital = style.get("font-style") == "italic"
    return "bi" if bold and ital else "b" if bold else "i" if ital else "r"


def _gost_runs(runs, flow, images):
    """Прогоны ГОСТ. В DOCX сохраняется узел ссылки, а в PDF — текст и стиль."""
    out = []
    word = flow.fmt == "docx"
    for r in runs:
        flow.budget.stress(1)
        if r.kind == "img":
            ref = r.node.attrs.get("src", "")
            w, h = _img_size_pt(r.node.attrs, (images or {}).get(ref))
            run = (IMG_MARK, ref, w, h, r.node.attrs.get("valign") or "baseline")
            out.append(run + (r.link,) if word else run)
            continue
        if r.kind == "page":
            flow.ignored(r.node, "<page/> inside text is not supported here")
            continue
        if r.kind == "br":
            text, key = "\n", "r"
        else:
            text, key = r.text, _gost_key(r.style)
            if r.style.get("font-family") and key != "code":
                flow.ignored(None, "style font-family: the profile sets "
                                   "the font")
        attributes = (key, r.link) if word else (key,)
        if out and not _is_img_run(out[-1]) and out[-1][1:] == attributes:
            out[-1] = (out[-1][0] + text,) + attributes
        else:
            out.append((text,) + attributes)
    return [r for r in out if _is_img_run(r) or r[0]]


def _gost_block_style(para):
    """Выравнивание (центр, вправо) и разрыв страницы -> dict блока | None."""
    out = {}
    align = para.style.get("text-align")
    if align in ("center", "right"):
        out["align"] = align
    if para.box.break_before:
        out["page_break"] = True
    return out or None


def _gost_blocks(items, flow, images, sink):
    """Поток (ir_boxes) -> блоки вёрстки бэкенда (spec §9)."""
    for item in items:
        flow.budget.stress(1)
        if not hasattr(item, "runs"):
            _gost_atom(item, flow, images, sink)
            continue
        para = item
        only = [r for r in para.runs if r.kind != "text" or r.text.strip()]
        if len(only) == 1 and only[0].kind == "img" and not only[0].link:
            img = only[0].node                    # одна картинка -> блок
            sink.append(("img", img.attrs.get("src", ""),
                         img.attrs.get("alt", "")))
            continue
        runs = _gost_runs(para.runs, flow, images)
        bs = _gost_block_style(para)
        mark = para.list
        if para.role in ("h1", "h2", "h3", "h4", "h5", "h6"):
            blk = ("h", int(para.role[1]), runs)
        elif mark is not None and mark.marker:
            marker = ("%d." % mark.number) if mark.ordered else "-"
            sink.append(("li", mark.level, marker, runs))
            continue
        else:
            if mark is not None:
                warnings_of(flow.budget).add(
                    APPROXIMATED, flow.fmt, "<li>",
                    "a second paragraph of a list item is set as a plain "
                    "paragraph (no list indent)")
            blk = ("p", runs)
        sink.append(blk + (bs,) if bs else blk)


def _gost_atom(atom, flow, images, sink):
    node = atom.node
    if atom.tag == "hr":
        sink.append(("hr",))
    elif atom.tag == "table":
        _gost_table(node, flow, sink)
    elif atom.tag == "abs":
        comp = flow.style(node)
        inner = []
        _gost_blocks(flow.blocks(node), flow, images, inner)
        sink.append(("abs", _ir_len_pt(comp, "left", 0.0),
                     _ir_len_pt(comp, "top", 0.0), _ir_len_pt(comp, "width"),
                     _ir_len_pt(comp, "height"), inner))


def _gost_table(node, flow, sink):
    """Абзацы ячейки через пробел, с сохранением прогонов для Word."""
    rows, aligns = [], []
    for tr in _iter_rows(node):
        flow.check(tr, "row")
        cells = [c for c in tr.children
                 if c.is_element() and c.tag in ("td", "th")]
        texts = []
        for c in cells:
            flow.check(c, "cell")
            paras = [p for p in flow.cell(c) if hasattr(p, "runs")]
            if len(paras) > 1:
                warnings_of(flow.budget).add(
                    APPROXIMATED, flow.fmt, "<%s>" % c.tag,
                    "several paragraphs in a table cell are joined into "
                    "one line")
            if flow.fmt == "docx":
                runs = []
                for paragraph in paras:
                    if runs:
                        runs.append((" ", "r", None))
                    runs.extend(_gost_runs(paragraph.runs, flow, None))
                texts.append(runs)
            else:
                texts.append(" ".join(p.text() for p in paras))
        rows.append(texts)
        if not aligns:
            aligns = [c.attrs.get("align", "l")[:1].lower() for c in cells]
    if not rows:
        return
    aligns = ([(a if a in ("l", "c", "r") else "l") for a in aligns]
              or ["l"] * len(rows[0]))
    sink.append(("table", aligns, rows[0], rows[1:]))


def _iter_rows(node):
    for ch in node.children:
        if not ch.is_element():
            continue
        if ch.tag == "tr":
            yield ch
        elif ch.tag in ("thead", "tbody", "tfoot"):
            for sub in ch.children:
                if sub.is_element() and sub.tag == "tr":
                    yield sub


def tree_to_blocks(root, budget, fmt, tag_defaults=None, images=None):
    """Дерево разметки -> список блоков вёрстки бэкенда ГОСТ (spec §9).

    Роли, наследование и геометрия — общий поток ir_boxes (правила CSS, те
    же, что у писателей microooxml); здесь — только перевод в блоки
    бэкенда. Режимы (spec §6): flow (по умолчанию) и явные <page>;
    position:absolute — бокс с координатами (внутри — снова поток)."""
    budget.stress(1)
    flow = Flow(root, budget, fmt, _GOST_CAPS, atoms=("table", "hr"),
                atom_caps=_GOST_ATOM_CAPS, tag_defaults=tag_defaults,
                atom_of=_gost_atom_of)
    top_blocks = []
    # Документ в <html><body> — тот же документ: страницы ищутся внутри
    # обёрток (прежде обёртка давала пустой документ).
    for wrapper in ("html", "body"):
        inner = next((c for c in root.children
                      if c.is_element() and c.tag == wrapper), None)
        if inner is not None:
            root = inner
    if not any(ch.is_element() and ch.tag == "page" for ch in root.children):
        _gost_blocks(flow.blocks(root), flow, images, top_blocks)
        return top_blocks
    # Явные страницы — ПО ПОРЯДКУ: <page> открывает новую страницу (свои
    # размер/поля/номера) и выкладывает своё содержимое; содержимое ВНЕ
    # <page> продолжает текущую страницу. Пустой <page/> — разрыв страницы.
    pending = []

    def flush():
        if pending:
            holder = type(root)("element", tag="div", children=list(pending))
            flow.styles[id(holder)] = flow.style(root)
            _gost_blocks(flow.blocks(holder), flow, images, top_blocks)
            del pending[:]

    for ch in root.children:
        if not (ch.is_element() and ch.tag == "page"):
            pending.append(ch)
            continue
        flush()
        comp = flow.style(ch)
        numbers = ch.attrs.get("numbers")         # "top"|"bottom"|None (выкл)
        if numbers not in ("top", "bottom"):
            numbers = None
        top_blocks.append(("page_new", _ir_len_pt(comp, "width"),
                           _ir_len_pt(comp, "height"), ch.attrs.get("size"),
                           ch.attrs.get("margin"), numbers))
        _gost_blocks(flow.blocks(ch), flow, images, top_blocks)
    flush()
    return top_blocks

# ---- ir_autoformat ----
class Rule:
    """Правило автоформатирования.

    pattern     — regex (строка или скомпилированный);
    scope       — "block" (деф.) | "document";
    bold/italic — обернуть текст матча в **/*;
    upper       — верхний регистр текста матча (для заголовка — части после #);
    align       — 'left'|'right'|'center'|'justify' на блок (только block-scope);
    page_break  — True -> разрыв страницы перед блоком (только block-scope);
    flags       — re-флаги (напр. re.IGNORECASE|re.MULTILINE).
    """

    __slots__ = ("pattern", "scope", "bold", "italic", "upper", "align",
                 "page_break", "_rx")

    def __init__(self, pattern, scope="block", bold=False, italic=False,
                 upper=False, align=None, page_break=False, flags=0):
        self.pattern = pattern
        self.scope = scope
        self.bold = bold
        self.italic = italic
        self.upper = upper
        self.align = align
        self.page_break = page_break
        self._rx = (_host_pattern(pattern, flags) if isinstance(pattern, str)
                    else pattern)

    def has_inline_delta(self):
        return self.bold or self.italic or self.upper

    def has_block_delta(self):
        return self.align is not None or self.page_break

    def block_deltas(self):
        """Блочные дельты правила как dict для блока вёрстки."""
        out = {}
        if self.align:
            out["align"] = self.align
        if self.page_break:
            out["page_break"] = True
        return out


def _host_pattern(pattern, flags):
    """Шаблон-строка вызывающего -> объект двери (HostMethods.regex)."""
    compile_ = getattr(get_host(), "regex", None)
    if compile_ is None:
        raise UnsupportedError("the host compiles no patterns; pass a compiled "
                               "pattern to Rule")
    return compile_(pattern, flags)


def _transform_match_text(text, rule):
    """Инлайновые дельты к тексту матча. Для строки-заголовка upper/обёртка
    применяются к содержательной части ПОСЛЕ ведущих '#', чтобы не трогать
    решётки/пробел."""
    m = re.match(r"^(#{1,6}\s*)(.*)$", text, re.S)
    lead, body = (m.group(1), m.group(2)) if m else ("", text)
    if rule.upper:
        body = body.upper()
    if rule.bold:
        body = "**" + body + "**"
    if rule.italic:
        body = "*" + body + "*"
    return lead + body


def apply_document_rules(md, rules, budget):
    """Применить document-scope правила к всему md (только инлайновые дельты).
    Возвращает изменённый md. Правила применяются по порядку, каждое видит
    результат предыдущего."""
    budget.stress(1)
    for rule in rules:
        if rule.scope != "document":
            continue
        budget.stress(1)
        if rule.has_block_delta():
            # блочные дельты в document-scope не имеют смысла — игнорируем осознанно
            pass

        def repl(m):
            budget.stress(1)
            return _transform_match_text(m.group(0), rule)

        md = rule._rx.sub(repl, md)
    return md


def apply_block_rules(chunk, rules, budget):
    """Применить block-scope правила к одному сырому чанку. Возвращает
    (изменённый_чанк, блочные_дельты). Правила по порядку, каждое видит
    результат предыдущего; блочные дельты накапливаются (позже перекрывает)."""
    budget.stress(1)
    deltas = {}
    for rule in rules:
        if rule.scope != "block":
            continue
        if not rule._rx.search(chunk):
            continue
        budget.stress(1)
        if rule.has_inline_delta():
            def repl(m):
                budget.stress(1)
                return _transform_match_text(m.group(0), rule)
            chunk = rule._rx.sub(repl, chunk)
        if rule.has_block_delta():
            deltas.update(rule.block_deltas())
    return chunk, deltas


def resolve_rules(autoformat, default_rules):
    """Разрешить параметр autoformat: None -> дефолт профиля; [] -> ничего;
    список -> он. default_rules — колбэк, дающий дефолтные правила профиля."""
    if autoformat is None:
        return list(default_rules())
    if autoformat == []:
        return []
    return list(autoformat)

# ---- ir_profile ----
class TranslationProfile:
    """База. Общие для ЛЮБОГО документа семантические дефолты тегов и пустой
    автоформат. Наследники дополняют/переопределяют."""

    # семантические дефолты тегов (spec §5.2): наследуемые свойства-дельты.
    # Инлайновые b/i/u/s/code и заголовки h1..h6 — универсальны, живут в базе.
    # Стиль тегов HTML (b, i, u, code…) — общий слой ir_boxes.TAG_DEFAULTS;
    # здесь — только своё профиля поверх него.
    _BASE_TAG_DEFAULTS = {
        # заголовки: полужирные (кегли задаёт пресет страницы через h_sizes)
        "h1": {"font-weight": "bold"}, "h2": {"font-weight": "bold"},
        "h3": {"font-weight": "bold"}, "h4": {"font-weight": "bold"},
        "h5": {"font-weight": "bold"}, "h6": {"font-weight": "bold"},
    }

    # имя пресета страницы для бэкенда (_resolve_style). База — дефолтный.
    page_preset = None

    def tag_defaults(self):
        """Дефолтные стили тегов для резолвера. Наследник может расширить."""
        return dict(self._BASE_TAG_DEFAULTS)

    def autoformat_rules(self):
        """Правила автоформатирования. База — пусто (ничего не навязываем)."""
        return []

    def page_style(self):
        """Имя/словарь пресета страницы для _resolve_style бэкенда."""
        return self.page_preset


class GostProfile(TranslationProfile):
    """Общее для всех ГОСТ. Структурные элементы (введение/заключение) —
    прописными, по центру, с новой страницы (ГОСТ 7.32) — как автоформат."""

    def autoformat_rules(self):
        import re as _re
        flags = _re.IGNORECASE | _re.MULTILINE
        return [
            # шаблоны свои — компилируются здесь, без двери хоста
            Rule(_re.compile(r"^#{1,6}\s*введение\s*$", flags), scope="block",
                 upper=True, align="center", page_break=True),
            Rule(_re.compile(r"^#{1,6}\s*заключение\s*$", flags),
                 scope="block", upper=True, align="center", page_break=True),
        ]


class GostSerifProfile(GostProfile):
    """ГОСТ с засечками (STIX). База — отчёт 7.32; наследники уточняют пресет."""
    page_preset = "gost-7.32"


class GostEskdProfile(GostSerifProfile):
    """ЕСКД 2.105: засечки + рамка + основная надпись."""
    page_preset = "gost-2.105-eskd"


class GostSansProfile(GostProfile):
    """ГОСТ без засечек (Noto), гротеск + трекинг: ОРД по ГОСТ Р 7.0.97."""
    page_preset = "gost-r-7.0.97"


# реестр профилей по имени (расширяемо; ключи стабильны для API export)
PROFILES = {
    "gost-7.32": GostSerifProfile,
    "gost-2.105-eskd": GostEskdProfile,
    "gost-r-7.0.97": GostSansProfile,
}


def get_profile(name):
    """Имя -> экземпляр профиля. Неизвестное -> дефолтный serif 7.32."""
    cls = PROFILES.get(name, GostSerifProfile)
    return cls()

# ---- ir_md ----
_LIST_RE_DASH = ("- ", "* ", "+ ")


class _MdLink:
    """Одна ссылка исходной разметки, независимо от стилей её подписи."""

    __slots__ = ("href",)

    def __init__(self, href):
        self.href = href



def _autolink_href(inner):
    """Содержимое <...> -> href автоссылки, либо None (не автоссылка).
    URL со схемой (scheme:...) -> сам url. Похоже на email -> mailto:. Пробелы
    или угловые скобки внутри -> не автоссылка (CommonMark)."""
    if not inner or " " in inner or "<" in inner or ">" in inner:
        return None
    # URI: схема из букв/цифр/+/-/. , затем ":" (например http:, mailto:, ftp:)
    m = re.match(r"[A-Za-z][A-Za-z0-9+.\-]*:", inner)
    if m:
        return inner
    # email: локальная@домен с точкой в домене
    if re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+$", inner):
        return "mailto:" + inner
    return None


_MD_ENTITY = re.compile(r"&#([0-9]{1,7});|&(lt|gt|amp|quot|apos);")
_MD_NAMES = {"lt": "<", "gt": ">", "amp": "&", "quot": '"', "apos": "'"}


def _md_entity(match):
    if match[2]:
        return _MD_NAMES[match[2]]
    n = int(match[1])
    return chr(n) if 32 <= n <= 0x10ffff and not 0xd800 <= n <= 0xdfff or n == 9 else match[0]


def _inline_segments(s):
    """markdown-инлайн -> список сегментов (текст, bold, italic, code).

    Общий разбор для _inline (HTML) и для ячеек md-таблицы (прогоны). Сегменты
    корректно вложены: перекрытие <b><i></b></i> исключено сегментной моделью."""
    segs = []
    buf = []
    i, n = 0, len(s)
    bold = ital = False

    def flush():
        if buf:
            segs.append(("".join(buf), bold, ital, False, None))
            buf.clear()

    while i < n:
        c = s[i]
        if c == "&" and (entity := _MD_ENTITY.match(s, i)):
            buf.append(_md_entity(entity))
            i = entity.end()
        elif c == "\\" and i+1 < n and s[i+1] in "\\`*_[]|<>":
            buf.append(s[i+1])
            i += 2
        elif c == "`":
            flush()
            j = s.find("`", i + 1)
            if j == -1:
                buf.append(c); i += 1; continue
            segs.append((s[i + 1:j], False, False, True, None))
            i = j + 1
        elif c == "<":
            # автоссылка CommonMark ИЛИ raw <img ...> (единственный HTML-тег,
            # который пропускаем в markdown — чтобы задать размеры inline-картинки).
            close = s.find(">", i + 1)
            if close != -1:
                inner = s[i + 1:close]
                low = inner.lstrip().lower()
                if low in ("br", "br/", "br /"):
                    flush()
                    segs.append(("\n", bold, ital, False, None))
                    i = close + 1
                    continue
                if low.startswith("img ") or low.startswith("img/") or low == "img":
                    flush()
                    # raw-сегмент: href="raw:" + полный тег, _inline выведет как есть
                    segs.append(("<" + inner + ">", False, False, False, "\x00raw"))
                    i = close + 1
                    continue
                href = _autolink_href(inner)
                if href is not None:
                    flush()
                    segs.append((inner, False, False, False, _MdLink(href)))
                    i = close + 1
                    continue
            buf.append(c); i += 1
        elif c == "[":
            close = s.find("]", i + 1)
            if close != -1 and close + 1 < n and s[close + 1] == "(":
                url_end = s.find(")", close + 2)
                if url_end != -1:
                    # ![alt](url) — инлайн-КАРТИНКА, если перед [ стоит '!'.
                    # Иначе [текст](url) — ссылка. (Раньше '!' отваливался, и
                    # картинка в тексте становилась ссылкой — регрессия.)
                    is_img = bool(buf) and buf[-1] == "!"
                    if is_img:
                        buf.pop()               # убрать '!' из текста
                    flush()
                    label = s[i + 1:close]
                    url = _MD_ENTITY.sub(_md_entity, s[close + 2:url_end])
                    if is_img:
                        # картинка: текст = alt, href помечен префиксом img:
                        segs.append((label or " ", False, False, False,
                                     "img:" + url))
                    else:
                        link = _MdLink(url)
                        for lt, lb, li_, lc, _ in _inline_segments(label):
                            segs.append((lt, lb or bold, li_ or ital, lc, link))
                    i = url_end + 1
                    continue
            buf.append(c); i += 1
        elif s.startswith("**", i):
            flush(); bold = not bold; i += 2
        elif c in "*_":
            flush(); ital = not ital; i += 1
        else:
            buf.append(c); i += 1
    flush()
    return [(t, b, it, code, href) for (t, b, it, code, href) in segs if t]


def _inline(s):
    """markdown-инлайн -> HTML-теги. Сегменты оборачиваются корректно вложенными
    тегами (см. _inline_segments)."""
    out = []
    for target, segments in groupby(_inline_segments(s), key=lambda item: item[-1]):
        linked = isinstance(target, _MdLink) and target.href
        if linked:
            out.append('<a href="%s">' % xml_attr(target.href))
        for text, bold, italic, code, _target in segments:
            if text == "\n" and not code:
                out.append("<br/>")
            elif code:
                out.append("<code>" + xml_escape(text) + "</code>")
            elif target == "\x00raw":
                out.append(text)
            elif isinstance(target, str) and target.startswith("img:"):
                out.append('<img src="%s" alt="%s"/>' %
                           (xml_escape(target[4:]), xml_escape(text)))
            else:
                before = ("<b>" if bold else "") + ("<i>" if italic else "")
                after = ("</i>" if italic else "") + ("</b>" if bold else "")
                out.append(before + xml_escape(text) + after)
        if linked:
            out.append("</a>")
    return "".join(out)


# --- вспомогательное для списков/таблиц (зеркалит _md_blocks) ---

def _mdh_list_marker(line):
    t = line.lstrip(" ")
    if t[:2] in _LIST_RE_DASH:
        return ("-", t[2:], False)
    i = 0
    while i < len(t) and t[i].isdigit():
        i += 1
    if i and t[i:i + 2] == ". ":
        return (t[:i] + ".", t[i + 2:], True)
    return None


def _same_list_kind(lines_a, lines_b):
    """Оба чанка — списки одного рода (оба нумерованные или оба маркерные)?
    Сравниваем поле ordered первого маркера каждого."""
    def first_ordered(lines):
        for l in lines:
            if l.strip():
                m = _mdh_list_marker(l)
                return m[2] if m else None
        return None
    a = first_ordered(lines_a)
    b = first_ordered(lines_b)
    return a is not None and a == b


def _mdh_split_row(line, *, merge_markers=False):
    t = line.strip()
    if t.startswith("|"):
        t = t[1:]
    cells, buf, i = [], [], 0
    boundary = False
    while i < len(t):
        c = t[i]
        boundary = False
        if c == "\\" and i + 1 < len(t):
            nxt = t[i + 1]
            if merge_markers and nxt in "^<":
                buf.append("\x00" + nxt)
            elif nxt in ("|", "\\"):
                buf.append(nxt)
            else:
                buf.extend((c, nxt))
            i += 2
            continue
        if c == "|":
            cells.append("".join(buf).strip())
            buf = []
            boundary = True
        else:
            buf.append(c)
        i += 1
    if not boundary:
        cells.append("".join(buf).strip())
    return cells


def _mdh_is_table_sep(cells):
    if not cells:
        return False
    for c in cells:
        s = c.strip().strip(":")
        if not s or any(ch != "-" for ch in s):
            return False
    return True


def _mdh_row_align(cells):
    out = []
    for c in cells:
        s = c.strip()
        l = s.startswith(":")
        r = s.endswith(":")
        out.append("c" if l and r else "r" if r else "l")
    return out


def _deltas_to_style(deltas):
    """Блочные дельты автоформата -> inline-style строка (или '')."""
    props = []
    if deltas.get("align"):
        props.append("text-align:" + deltas["align"])
    if deltas.get("page_break"):
        props.append("page-break-before:always")
    return ";".join(props)


def _split_atx(chunks):
    """Заголовок ATX («# …») — блок в одну строку (CommonMark §4.2): текст
    сразу под ним — уже следующий блок, а не продолжение заголовка (прежде
    «# Итоги\nТекст» давал заголовок «Итоги Текст»)."""
    for raw in chunks:
        part = []
        lines = raw.split("\n")
        in_table = False
        for index, line in enumerate(lines):
            begins = ("|" in line and index+1 < len(lines) and "|" in lines[index+1]
                      and _mdh_is_table_sep(_mdh_split_row(lines[index+1])))
            if begins or (in_table and "|" not in line):
                if part:
                    yield "\n".join(part)
                    part = []
                in_table = begins
            if line.lstrip().startswith("#") and not in_table:
                if part:
                    yield "\n".join(part)
                yield line
                part = []
            else:
                part.append(line)
        if part:
            yield "\n".join(part)


def md_to_html(md, profile=None, *, budget, autoformat=None):
    """markdown -> строка нашего HTML. profile — экземпляр TranslationProfile
    (даёт дефолтные правила автоформата). autoformat: None -> правила профиля;
    [] -> ничего; список Rule -> он."""
    budget.stress(1)
    if not isinstance(md, str):
        raise MalformedError("md must be str")
    default_rules = profile.autoformat_rules if profile is not None else (lambda: [])
    rules = resolve_rules(autoformat, default_rules)
    doc_rules = [r for r in rules if r.scope == "document"]
    block_rules = [r for r in rules if r.scope == "block"]

    # document-scope правила — до разбивки на чанки (только инлайновые дельты)
    md = apply_document_rules(md, doc_rules, budget)

    out = []
    # CommonMark: пустые строки между пунктами делают список РАЗРЕЖЁННЫМ, но он
    # остаётся ОДНИМ списком. split("\n\n") рвёт его на чанки-одиночки — склеиваем
    # соседние чанки, если оба целиком состоят из маркеров списка того же рода.
    chunks = []
    for raw in _split_atx(md.split("\n\n")):
        stripped = raw.strip("\n")
        if not stripped.strip():
            continue
        cur_lines = stripped.split("\n")
        cur_is_list = (bool([l for l in cur_lines if l.strip()])
                       and all(_mdh_list_marker(l) for l in cur_lines if l.strip()))
        if cur_is_list and chunks:
            prev_lines = chunks[-1].split("\n")
            prev_is_list = all(_mdh_list_marker(l)
                               for l in prev_lines if l.strip())
            if prev_is_list and _same_list_kind(prev_lines, cur_lines):
                chunks[-1] = chunks[-1] + "\n" + stripped   # один список
                continue
        chunks.append(stripped)

    for chunk in chunks:
        budget.stress(1)
        # block-scope правила: (изменённый чанк, блочные дельты) — структурно
        chunk, deltas = apply_block_rules(chunk, block_rules, budget)
        sattr = ""
        s = _deltas_to_style(deltas)
        if s:
            sattr = ' style="%s"' % s
        lines = chunk.split("\n")
        # таблица GFM
        if (len(lines) >= 2 and "|" in lines[0]
                and _mdh_is_table_sep(_mdh_split_row(lines[1]))):
            header = _mdh_split_row(lines[0])
            aligns = _mdh_row_align(_mdh_split_row(lines[1]))
            body = [_mdh_split_row(l) for l in lines[2:] if l.strip()]
            out.append(_emit_table(header, aligns, body))
            continue
        # список: все непустые строки — маркеры
        if all(_mdh_list_marker(l) for l in lines if l.strip()):
            out.append(_emit_list(lines))
            continue
        line = " ".join(chunk.split())
        m_img = re.match(r"^!\[([^\]]*)\]\(([^)]*)\)$", line)
        if m_img:
            alt = xml_escape(m_img.group(1))
            src = xml_escape(m_img.group(2))
            out.append('<img src="%s" alt="%s"/>' % (src, alt))
        elif line.startswith("#"):
            i = 0
            while i < len(line) and line[i] == "#":
                i += 1
            lvl = min(i, 6)
            out.append("<h%d%s>%s</h%d>" % (lvl, sattr, _inline(line[i:].strip()), lvl))
        elif line in ("---", "***", "___"):
            out.append("<hr/>")
        else:
            out.append("<p%s>%s</p>" % (sattr, _inline(line)))
    return "\n".join(out)


def _emit_list(lines):
    """Строки-маркеры -> вложенные <ul>/<ol>. Вложенный список кладётся ВНУТРЬ
    родительского <li> (валидная структура), уровень по отступам (пробелы//2)."""
    items = []
    for l in lines:
        if not l.strip():
            continue
        indent = (len(l) - len(l.lstrip(" "))) // 2
        marker, txt, ordered = _mdh_list_marker(l)
        items.append((indent, ordered, " ".join(txt.split())))
    if not items:
        return ""

    def emit(idx, level):
        """Вывести пункты уровня level с idx; вернуть (след_idx, html)."""
        ordered = items[idx][1]
        out = ["<ol>" if ordered else "<ul>"]
        i = idx
        while i < len(items) and items[i][0] == level:
            out.append("<li>" + _inline(items[i][2]))
            if i + 1 < len(items) and items[i + 1][0] > level:
                j, inner = emit(i + 1, items[i + 1][0])
                out.append(inner)
                i = j
            else:
                i += 1
            out.append("</li>")
        out.append("</ol>" if ordered else "</ul>")
        return i, "".join(out)

    _, html = emit(0, items[0][0])
    return html


def _emit_table(header, aligns, body):
    """header/aligns/body -> <table>. Выравнивание вешаем на ячейки первой
    строки (там его читает адаптер ir_layout)."""
    if len(aligns) < len(header):
        aligns = aligns + ["l"] * (len(header) - len(aligns))
    parts = ["<table>"]
    cells = "".join('<th align="%s">%s</th>' % (aligns[i], _inline(header[i]))
                    for i in range(len(header)))
    parts.append("<thead><tr>%s</tr></thead>" % cells)
    for row in body:
        rc = "".join("<td>%s</td>" % _inline(c) for c in row)
        parts.append("<tr>%s</tr>" % rc)
    parts.append("</table>")
    return "".join(parts)


def markdown_table(rows, budget):
    """Emit already escaped cells; bound rectangular expansion before padding ragged rows."""
    budget.stress(1)
    if not rows:
        return ""
    width = max(1, max(map(len, rows)))
    size = (len(rows) + 1) * width
    budget.stress(size)
    budget.charge(8 * size)
    lines = []
    for i, row in enumerate(rows):
        budget.stress(1 + len(row))
        lines.append("| " + " | ".join(row + [""] * (width-len(row))) + " |")
        if not i:
            lines.append("| " + " | ".join(["---"] * width) + " |")
    return "\n".join(lines)


def markdown_from_html(source, budget):
    """Convert the project HTML tree to blocks. No resource resolver or executable content."""
    budget.stress(1)
    budget.stress(len(source))
    source = re.sub(r"^\s*<!doctype\s+html\s*>", "", source, flags=re.I)
    source = re.sub(r"&(?![A-Za-z]+;|#(?:\d+|[xX][0-9a-fA-F]+);)", "&amp;", source)
    root = parse_tree(source, budget, void_tags=frozenset(("br","hr","img","link","meta","input","source","wbr")))
    ignored = ("head", "style", "script", "template", "iframe", "object")

    def render(node, cell=False):
        budget.stress(1)
        if node.kind == "text":
            return markdown_literal(" ".join(node.text.splitlines()), cell=cell)
        tag = node.tag
        if tag in ignored:
            return ""
        if tag == "br":
            return "<br>"
        if tag == "img":
            return markdown_literal(node.attrs.get("alt", ""), cell=cell)
        if tag == "table":
            if cell:
                raise MalformedError("Nested tables need HTML. Use the HTML input directly.")
            rows = []
            for group in node.children:
                if group.tag == "caption":
                    raise MalformedError("A table caption needs HTML. Use the HTML input directly.")
                for row in (group.children if group.tag in ("thead", "tbody", "tfoot") else [group]):
                    budget.stress(1)
                    if row.tag != "tr":
                        continue
                    values = []
                    for item in row.children:
                        if item.tag not in ("th", "td"):
                            continue
                        if any(item.attrs.get(name, "1") != "1" for name in ("rowspan", "colspan")):
                            raise MalformedError("Markdown cannot preserve merged cells. Use the HTML input directly.")
                        values.append(render(item, True).strip())
                    rows.append(values)
            return "\n\n" + markdown_table(rows, budget) + "\n\n"
        if tag in ("ul", "ol"):
            lines = []
            for item in node.children:
                if item.tag == "li":
                    prefix = "- " if tag == "ul" else str(len(lines)+1) + ". "
                    lines.append(prefix + render(item, cell).strip())
            return "\n\n" + "\n".join(lines) + "\n\n"
        content = "".join(render(child, cell) for child in node.children)
        if tag == "a" and node.attrs.get("href"):
            href = node.attrs["href"].strip()
            if re.match(r"(?i)^(javascript|data|vbscript):", href):
                return content
            target = "".join("&#%d;" % ord(c) if c in "()&| " else c for c in href)
            return "[" + (content or markdown_literal(href, cell=cell)) + "](" + target + ")"
        if tag in ("b", "strong", "em", "i"):
            mark = "**" if tag in ("b","strong") else "*"
            return mark + content + mark
        if tag in ("h1","h2","h3","h4","h5","h6"):
            return "\n\n" + "#" * int(tag[1]) + " " + content.strip() + "\n\n"
        if tag in ("p","div","section","article","main","header","footer"):
            return "\n\n" + content.strip() + "\n\n"
        if tag in ("td","th"):
            return re.sub(r"\n+", "<br>", content.strip())
        return content

    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)*", "\n\n", render(root)).strip()

# ---- ir_providers ----
def ir_profile_of(profile):
    """Имя профиля -> профиль IR (правила автоформата, умолчания тегов);
    не имя из PROFILES (None, словарь) — пустой профиль."""
    if isinstance(profile, str) and profile in PROFILES:
        return get_profile(profile)
    return get_profile("")


class IrMarkdown(MarkupConverter):
    """markdown -> псевдо-HTML. Правила профиля (ГОСТ) — уже здесь."""

    library = "IR"

    def to_html(self, text, profile, organism):
        name, _overrides, extras = split_profile(profile)
        # autoformat: None — правила профиля; [] — никаких; список Rule — он
        return md_to_html(text, ir_profile_of(name), budget=organism,
                          autoformat=extras.get("autoformat"))


REGISTRY.register("markup", "markdown", IrMarkdown())

# ---- ooxml_pkg ----
from collections.abc import MutableMapping



# Фиксированная метка времени для ВСЕХ записей архива (детерминизм).
# 1980-01-01 00:00:00 — минимальная дата, представимая в формате ZIP.
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)
_FIXED_ATTR = 0o600 << 16          # rw------- , тоже часть байтов записи


# --------------------------------------------------------------------------
# Content-Type по расширению (элемент <Default> в [Content_Types].xml).
# Растровые форматы стоят строку каждый — мы их НЕ декодируем, поэтому
# поддержка нового формата бесплатна.
# --------------------------------------------------------------------------
DEFAULT_CT = {
    "rels": "application/vnd.openxmlformats-package.relationships+xml",
    "xml": "application/xml",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "tiff": "image/tiff",
    "svg": "image/svg+xml",
    "emf": "image/x-emf",
    "wmf": "image/x-wmf",
}

# Типы отношений (Relationship Type). Короткое имя -> URI.
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

REL_TYPES = {
    "officeDocument": _OFFICE + "/officeDocument",
    "image": _OFFICE + "/image",
    "hyperlink": _OFFICE + "/hyperlink",
    "theme": _OFFICE + "/theme",
    "styles": _OFFICE + "/styles",
    "numbering": _OFFICE + "/numbering",
    "settings": _OFFICE + "/settings",
    "fontTable": _OFFICE + "/fontTable",
    "header": _OFFICE + "/header",
    "footer": _OFFICE + "/footer",
    "pptx.chart": ("ppt/charts/chart{n}.xml",
                   "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
                   "chart"),
    "xlsx.drawing": ("xl/drawings/drawing{n}.xml",
                     "application/vnd.openxmlformats-officedocument.drawing+xml",
                     "drawing"),
    "xlsx.chart": ("xl/charts/chart{n}.xml",
                   "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
                   "chart"),
    "docx.chart": ("word/charts/chart{n}.xml",
                   "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
                   "chart"),
    # pptx
    "slide": _OFFICE + "/slide",
    "slideMaster": _OFFICE + "/slideMaster",
    "slideLayout": _OFFICE + "/slideLayout",
    "notesMaster": _OFFICE + "/notesMaster",
    "notesSlide": _OFFICE + "/notesSlide",
    # xlsx
    "vmlDrawing": _OFFICE + "/vmlDrawing",
    "table": _OFFICE + "/table",
    "comments": _OFFICE + "/comments",
    "worksheet": _OFFICE + "/worksheet",
    "sharedStrings": _OFFICE + "/sharedStrings",
    "drawing": _OFFICE + "/drawing",
    # задел: диаграммы (§9 плана) — тип уже объявлен, начинка появится позже
    "chart": _OFFICE + "/chart",
    # embedded xlsx с данными диаграммы (редактируемость «Изменить данные»)
    "package": _OFFICE + "/package",
}


# --------------------------------------------------------------------------
# Реестр видов частей: имя -> (путь, content-type, тип отношения).
# Добавить диаграмму = добавить сюда строку. Упаковка не меняется.
# --------------------------------------------------------------------------
_WML = "application/vnd.openxmlformats-officedocument.wordprocessingml"
_PML = "application/vnd.openxmlformats-officedocument.presentationml"
_SML = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_DML = "application/vnd.openxmlformats-officedocument.drawingml"

# ЛОВУШКА, пойманная на живом Office. Content-type темы — БЕЗ сегмента
# "drawingml": у диаграммы он есть, у темы нет. С неверным типом Excel не
# опознаёт часть и МОЛЧА ВЫБРАСЫВАЕТ тему («Удалённые записи: тема документа»),
# а Word предлагает «восстановить документ». LibreOffice, PowerPoint и браузерные
# просмотрщики это прощают — потому проверять надо в настоящем Word/Excel.
_THEME_CT = "application/vnd.openxmlformats-officedocument.theme+xml"

PARTS = {
    # docx
    "docx.document": ("word/document.xml", _WML + ".document.main+xml",
                      "officeDocument"),
    "docx.styles": ("word/styles.xml", _WML + ".styles+xml", "styles"),
    "docx.numbering": ("word/numbering.xml", _WML + ".numbering+xml",
                       "numbering"),
    "docx.settings": ("word/settings.xml", _WML + ".settings+xml", "settings"),
    "docx.fontTable": ("word/fontTable.xml", _WML + ".fontTable+xml", "fontTable"),
    "docx.header": ("word/header{n}.xml", _WML + ".header+xml", "header"),
    "docx.footer": ("word/footer{n}.xml", _WML + ".footer+xml", "footer"),
    "pptx.chart": ("ppt/charts/chart{n}.xml",
                   "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
                   "chart"),
    "pptx.chartData": ("ppt/embeddings/Microsoft_Excel_Sheet{n}.xlsx",
                       _SML + ".sheet", "package"),
    "docx.chartData": ("word/embeddings/Microsoft_Excel_Sheet{n}.xlsx",
                       _SML + ".sheet", "package"),
    "xlsx.chartData": ("xl/embeddings/Microsoft_Excel_Sheet{n}.xlsx",
                       _SML + ".sheet", "package"),
    "xlsx.drawing": ("xl/drawings/drawing{n}.xml",
                     "application/vnd.openxmlformats-officedocument.drawing+xml",
                     "drawing"),
    "xlsx.chart": ("xl/charts/chart{n}.xml",
                   "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
                   "chart"),
    "docx.chart": ("word/charts/chart{n}.xml",
                   "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
                   "chart"),
    # pptx
    "pptx.presentation": ("ppt/presentation.xml",
                          _PML + ".presentation.main+xml", "officeDocument"),
    "pptx.slide": ("ppt/slides/slide{n}.xml", _PML + ".slide+xml", "slide"),
    "pptx.slideMaster": ("ppt/slideMasters/slideMaster{n}.xml",
                         _PML + ".slideMaster+xml", "slideMaster"),
    "pptx.slideLayout": ("ppt/slideLayouts/slideLayout{n}.xml",
                         _PML + ".slideLayout+xml", "slideLayout"),
    "pptx.notesSlide": ("ppt/notesSlides/notesSlide{n}.xml",
                        _PML + ".notesSlide+xml", "notesSlide"),
    # xlsx
    "xlsx.workbook": ("xl/workbook.xml", _SML + ".sheet.main+xml",
                      "officeDocument"),
    "xlsx.printDrawing": ("xl/drawings/vmlDrawing{n}.vml", "application/vnd.openxmlformats-officedocument.vmlDrawing", "vmlDrawing"),
    "xlsx.comments": ("xl/comments/comment{n}.xml", _SML + ".comments+xml", "comments"),
    "xlsx.table": ("xl/tables/table{n}.xml", _SML + ".table+xml", "table"),
    "xlsx.worksheet": ("xl/worksheets/sheet{n}.xml", _SML + ".worksheet+xml",
                       "worksheet"),
    # ВНИМАНИЕ №1: styles.xml формально необязателен, ПРАКТИЧЕСКИ обязателен.
    # Excel и LibreOffice подставят дефолты сами, а строгий читатель (например,
    # браузерный просмотрщик) прочитает cellXf = null и упадёт. Пишем всегда.
    # ВНИМАНИЕ №2: content-type здесь ".styles+xml", хотя КОРНЕВОЙ ЭЛЕМЕНТ части
    # называется <styleSheet>. Логике имени не поддаваться.
    "xlsx.styles": ("xl/styles.xml", _SML + ".styles+xml", "styles"),
    "xlsx.sharedStrings": ("xl/sharedStrings.xml",
                           _SML + ".sharedStrings+xml", "sharedStrings"),
    # общее
    "theme": ("{root}/theme/theme{n}.xml", _THEME_CT, "theme"),
    # ЗАДЕЛ под диаграммы: часть объявлена, содержимое — отдельная работа.
    # У диаграммы, в отличие от темы, сегмент "drawingml" ЕСТЬ.
    "chart": ("{root}/charts/chart{n}.xml", _DML + ".chart+xml", "chart"),
}


def part_spec(kind, n=1, root=""):
    """Вид части -> (путь, content-type, короткое имя типа отношения).
    Неизвестный вид -> MalformedError (а не тихая подстановка)."""
    if kind not in PARTS:
        raise MalformedError("unknown part kind: %r" % kind)
    path, ct, rt = PARTS[kind]
    return path.format(n=n, root=root), ct, rt


def _xml_esc_attr(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


class Package:
    """Пакет OOXML: части + отношения. Собирается в детерминированный ZIP.

    Части складываются по имени, отношения — по владельцу ("" = корень пакета).
    Блобы картинок дедуплицируются по содержимому: один и тот же блоб, вставленный
    в документ десять раз, лежит в media ОДИН раз (десять ссылок на одну часть).
    """

    def __init__(self, budget, *, occupied=(), relations=None):
        self._parts = {}       # имя части -> (content_type, bytes)
        self._rels = {}        # владелец -> [(rid, короткий тип, цель, режим)]
        self._blob_index = {}  # sha256 блоба -> имя части в media
        self._budget = budget
        self._occupied = set(occupied)
        self._relation_ids = {
            owner: {rid for rid, _type, _target, _mode in links}
            for owner, links in (relations or {}).items()
        }

    # -- части ------------------------------------------------------------
    def add_part(self, name, content_type, data):
        """Добавить часть. Данные — bytes (XML уже сериализован) или str."""
        b = self._budget
        b.stress(1)
        if not name or name.startswith("/") or "\\" in name or ".." in name:
            raise MalformedError("bad part name: %r" % name)
        if name in self._parts or name in self._occupied:
            raise MalformedError("duplicate part: %r" % name)
        if isinstance(data, str):
            data = data.encode("utf-8")
        b.stress(1)
        b.stress(len(data) >> 8)   # объём части — не бесплатен
        b.charge(len(data))              # часть остаётся живой в пакете
        self._parts[name] = (content_type, data)
        return name

    def has_part(self, name):
        self._budget.stress(1)
        return name in self._parts or name in self._occupied

    def part(self, name):
        """Сырые данные уже подготовленной части."""
        self._budget.stress(1)
        return self._parts[name][1]

    def add_blob(self, data, ext, content_type=None, root=""):
        """Положить блоб картинки в media КАК ЕСТЬ (ноль кодирования).

        Дедуп по содержимому: повторный блоб не создаёт новую часть, а
        возвращает имя существующей. Возвращает имя части."""
        b = self._budget
        b.stress(1)
        b.stress(len(data) >> 8)         # вес блоба — до хеширования (§14)
        ext = ext.lower().lstrip(".")
        if content_type is None:
            content_type = DEFAULT_CT.get(ext)
            if content_type is None:
                raise MalformedError("unknown image extension: %r" % ext)
        key = hashlib.sha256(data).digest()
        if key in self._blob_index:
            return self._blob_index[key]     # тот же блоб — та же часть
        n = sum(1 for k in self._parts if "/media/image" in k or
                k.startswith("media/image")) + 1
        prefix = (root + "/") if root else ""
        name = "%smedia/image%d.%s" % (prefix, n, ext)
        while name in self._occupied or name in self._parts:
            b.stress(1)
            n += 1
            name = "%smedia/image%d.%s" % (prefix, n, ext)
        self.add_part(name, content_type, data)
        self._blob_index[key] = name
        return name

    # -- отношения --------------------------------------------------------
    def add_rel(self, owner, rid, rel_type, target, mode=None):
        """Отношение владельца (часть или "" для корня) к цели.

        rel_type — короткое имя из REL_TYPES. target — путь относительно
        владельца (или URL при mode="External")."""
        b = self._budget
        b.stress(1)
        if rel_type not in REL_TYPES and "://" not in rel_type:
            raise MalformedError("unknown relationship type: %r" % rel_type)
        taken = self._relation_ids.setdefault(owner, set())
        if rid in taken:
            raise MalformedError("duplicate relationship id %r in %r" % (rid, owner))
        taken.add(rid)
        self._rels.setdefault(owner, []).append((rid, rel_type, target, mode))
        return rid

    def link_part(self, owner, role, part):
        """Связать две части пакета и вернуть локальный идентификатор связи."""
        return self.add_rel(owner, self.next_rid(owner), role, part_target(owner, part))

    def next_rid(self, owner):
        """Следующий свободный rId для владельца."""
        self._budget.stress(1)
        taken = self._relation_ids.get(owner, ())
        n = len(taken) + 1
        while "rId%d" % n in taken:
            self._budget.stress(1)
            n += 1
        return "rId%d" % n

    # -- сериализация -----------------------------------------------------
    def _content_types_xml(self):
        b = self._budget
        b.stress(1)
        b.stress(len(self._parts) // 8)
        exts = sorted({n.rsplit(".", 1)[-1].lower()
                       for n in self._parts if "." in n} | {"rels", "xml"})
        # Каждой части нужен Default по расширению или собственный Override.
        return _types_xml(
            [(e, DEFAULT_CT[e]) for e in exts if DEFAULT_CT.get(e)],
            [(name, self._parts[name][0]) for name in sorted(self._parts)
             if self._parts[name][0] != DEFAULT_CT.get(name.rsplit(".", 1)[-1].lower())])

    def _rels_xml(self, owner):
        b = self._budget
        b.stress(1)
        b.stress(len(self._rels[owner]) // 8)
        return _relationships_xml(self._rels[owner], lambda kind: REL_TYPES.get(kind, kind))

    def to_bytes(self):
        """Собрать ZIP. Байты ДЕТЕРМИНИРОВАНЫ: фиксированный timestamp,
        фиксированные права, стабильный порядок записей:
        [Content_Types].xml — первым, как принято в OPC-пакетах, затем
        отношения, затем части."""
        self._budget.stress(1)
        entries = [("[Content_Types].xml", self._content_types_xml())]
        entries += [(opc_rels_path(o), self._rels_xml(o)) for o in sorted(self._rels)]
        entries += [(n, self._parts[n][1]) for n in sorted(self._parts)]
        return _zip_bytes(entries, self._budget)


# --------------------------------------------------------------------------
# РАСПАКОВКА (round-trip слой 0): ZIP -> части + отношения.
# Симметрична упаковке. Сохраняет ВСЁ, включая непонятные части (как сырьё),
# чтобы можно было записать обратно байт-в-байт.
# --------------------------------------------------------------------------

# обратные карты: полный URI content-type/rel-type -> короткое имя реестра.
# Нужны, чтобы распознать роль части/отношения. Неизвестное сохраняем как есть.
_CT_TO_KIND = None
_RT_TO_NAME = None


def _build_reverse_maps():
    global _CT_TO_KIND, _RT_TO_NAME
    if _CT_TO_KIND is None:
        # собрать целиком, затем опубликовать одним присваиванием: соседний
        # поток не увидит недостроенный словарь
        built = {}
        for e, ct in DEFAULT_CT.items():
            built.setdefault(ct, e)
        _CT_TO_KIND = built
    if _RT_TO_NAME is None:
        _RT_TO_NAME = {uri: name for name, uri in REL_TYPES.items()}


class _PartTrees(MutableMapping):
    """Current XML documents, indexed in both directions.

    Only document roots are indexed. Moving a block inside a document does
    not invalidate its descendants. Replacing a part retires the entire tree.
    """
    def __init__(self):
        self._by_name = {}
        self._by_tree = {}

    def __getitem__(self, name):
        return self._by_name[name]

    def __iter__(self):
        return iter(self._by_name)

    def __len__(self):
        return len(self._by_name)

    def check(self, name, tree):
        if self._by_tree.get(tree, name) != name:
            raise MalformedError("an XML tree cannot belong to two package parts")

    def __setitem__(self, name, tree):
        self.check(name, tree)
        previous = self._by_name.get(name)
        if previous is not None:
            del self._by_tree[previous]
        self._by_name[name] = tree
        self._by_tree[tree] = name

    def __delitem__(self, name):
        del self._by_tree[self._by_name.pop(name)]

    def clear(self):
        self._by_tree.clear()
        self._by_name.clear()

    def owner(self, tree):
        return self._by_tree.get(tree)


class OpenPackage:
    """Распакованный пакет OOXML: части (сырые байты) + отношения + типы.

    В отличие от Package (сборка с нуля), этот держит УЖЕ существующий пакет
    для чтения и правки. Хранит ВСЁ: понятные и непонятные части одинаково —
    как сырьё, чтобы неизменённое ушло обратно байт-в-байт.

    Устройство:
      parts       имя части -> bytes (сырьё; XML не разобран, это делает слой 1)
      content_types  имя части -> полный content-type (из [Content_Types].xml)
      defaults    расширение -> content-type (элементы <Default>)
      rels        владелец ("" = корень) -> [(rid, полный_тип, target, mode)]
    """

    __slots__ = ("parts", "content_types", "defaults", "rels", "_budget",
                 "_order", "_ct_raw", "_source_types", "_rels_raw", "_rels_dirty", "trees", "_fingerprints")

    #: Вегетативка: доступ к уже распакованному оплачен unpack (запись по
    #: объёму, отношения и типы — тем же разбором); работа (разбор XML
    #: части, правка, пересборка) платит сама.
    _VEG_EXEMPT = {
        "part": "сырьё части — доступ к распакованному",
        "has_part": "проверка имени",
        "part_names": "имена частей",
        "content_type_of": "тип части из разобранных карт",
        "kind_of": "роль части из разобранных карт",
        "rels_of": "отношения владельца из разобранных карт",
        "main_document": "корневые отношения из разобранных карт",
        "format": "по главной части из разобранных карт",
    }

    def __init__(self, budget):
        self.parts = {}
        self.content_types = {}
        self.defaults = {}
        self.rels = {}
        self._budget = budget
        self._order = []            # исходный порядок частей (для стабильности)
        self._source_types = None
        self.trees = _PartTrees()
        self._fingerprints = {}
        self._ct_raw = None         # сырьё [Content_Types].xml (байт-в-байт)
        self._rels_raw = {}         # владелец -> сырьё .rels (байт-в-байт)
        self._rels_dirty = set()    # владельцы, чьи rels изменены (перегенерить)

    # -- доступ ------------------------------------------------------------
    def part(self, name):
        """Сырые байты части по имени. KeyError, если нет."""
        return self.parts[name]

    def has_part(self, name):
        return name in self.parts

    def part_names(self):
        """Имена частей в исходном порядке."""
        return list(self._order)

    def content_type_of(self, name):
        """Полный content-type части: из Override или из Default по расширению."""
        if name in self.content_types:
            return self.content_types[name]
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        return self.defaults.get(ext)

    def kind_of(self, name):
        """Короткое имя роли части (по обратной карте content-type). Или None."""
        _build_reverse_maps()
        ct = self.content_type_of(name)
        return _CT_TO_KIND.get(ct)

    def rels_of(self, owner):
        """Отношения владельца ("" — корень пакета). Список кортежей."""
        return self.rels.get(owner, [])

    def related_part(self, owner, role):
        """First internal part with the requested Office relationship type."""
        self._budget.stress(1)
        wanted = REL_TYPES.get(role) or "http://schemas.openxmlformats.org/officeDocument/2006/relationships/" + role
        for _, kind, target, mode in self.rels_of(owner):
            self._budget.stress(1)
            if kind == wanted and mode != "External":
                return resolve_part_target(owner, target)
        return None

    def main_document(self):
        """Имя главной части документа (по корневому отношению officeDocument)."""
        return opc_main_part(self.rels_of(""))

    def format(self):
        main = self.main_document()
        return opc_main_format(self.content_type_of(main)) if main in self.parts else None

    # -- разобранное XML-дерево части (слой 1) -----------------------------
    def xml_tree(self, name):
        """Распарсить XML-часть в дословное дерево (ooxml_xml). Кэш не держим:
        дерево живёт у вызывающего, обратно кладётся через set_tree."""
        self._budget.stress(1)
        return parse(self.part(name), self._budget)

    def part_of(self, node):
        """Resolve a live node in time proportional to its depth."""
        self._budget.stress(1)
        while node is not None and node.parent is not None:
            self._budget.stress(1)
            node = node.parent
        owner = self.trees.owner(node)
        if owner is None:
            raise MalformedError("the XML element does not belong to a current part of this document")
        return owner

    def current_tree(self, name):
        self._budget.stress(1)
        if name not in self.trees:
            tree = self.xml_tree(name)
            self._fingerprints[name] = self._fingerprint(to_bytes(tree))
            self.trees[name] = tree
        return self.trees[name]

    def _fingerprint(self, data):
        self._budget.stress(1)
        self._budget.stress(len(data) // 256)
        return hashlib.sha256(data).digest()

    def set_tree(self, name, tree):
        self._budget.stress(1)
        self.trees.check(name, tree)
        data = to_bytes(tree)
        fingerprint = self._fingerprint(data)
        if self.trees.get(name) is tree and self._fingerprints.get(name) == fingerprint:
            return
        self._check_xml_links(name, tree, self.rels_of(name), self.has_part)
        self.set_part(name, data)
        self.trees[name] = tree
        self._fingerprints[name] = fingerprint

    def set_part(self, name, data, content_type=None):
        b = self._budget
        b.stress(1)
        if isinstance(data, str):
            data = data.encode("utf-8")
        b.stress(len(data) >> 8)
        b.charge(len(data))
        old = self.parts.get(name)
        if old is None:
            self._order.append(name)
        else:
            b.release(len(old))
        self.parts[name] = data
        self.trees.pop(name, None)
        self._fingerprints.pop(name, None)
        if content_type is not None and self.content_types.get(name) != content_type:
            self.content_types[name] = content_type
            self._ct_raw = None

    def ensure_default_type(self, extension, content_type):
        self._budget.stress(1)
        if extension not in self.defaults:
            self.defaults[extension] = content_type
            self._ct_raw = None

    def remove_link(self, owner, rid):
        self._budget.stress(1)
        self._budget.stress(len(self.rels_of(owner)))
        links = self.rels_of(owner)
        if not any(key == rid for key, *_ in links):
            raise MalformedError("missing relationship %s in %s" % (rid, owner))
        self.rels[owner] = [link for link in links if link[0] != rid]
        self._rels_dirty.add(owner)

    def check_part_owner(self, name, incoming=None):
        """Check exclusive ownership before changing a part."""
        self._check_removal({name: incoming})

    def _check_removal(self, plan):
        """An incoming relationship must be unique outside the removal set."""
        self._budget.stress(1)
        self._budget.stress(len(plan))
        for name, incoming in plan.items():
            if name not in self.parts:
                raise MalformedError("no such part: %s" % name)
            if incoming is not None:
                owner, key = incoming
                links = self.rels_of(owner)
                self._budget.stress(1 + len(links))
                if owner in plan or not any(rid == key and mode != "External" and
                        resolve_part_target(owner, target) == name for rid, _, target, mode in links):
                    raise MalformedError("relationship %s in %s does not point to %s" % (key, owner, name))
        for owner, links in self.rels.items():
            self._budget.stress(1 + len(links))
            if owner in plan:
                continue
            for rid, _, target, mode in links:
                if mode != "External":
                    name = resolve_part_target(owner, target)
                    if name in plan and plan[name] != (owner, rid):
                        raise MalformedError("part %s is still referenced by %s %s" % (name, owner, rid))

    def remove_part(self, name, incoming=None):
        self.remove_parts({name: incoming})

    def remove_parts(self, plan):
        """Prepare replacements before publishing any change to the package."""
        self._check_removal(plan)
        # New order, surviving link lists, pending link sets and their mappings.
        links = sum(len(self.rels_of(owner)) for owner in
                    {link[0] for link in plan.values() if link is not None})
        size = 16 * (len(self._order) + links) + 512 * len(plan)
        self._budget.charge(size)
        try:
            self._publish_removal(plan)
        finally:
            self._budget.release(size)

    def _publish_removal(self, plan):
        self._budget.stress(1)
        unlink = {}
        for link in plan.values():
            if link is not None:
                owner, rid = link
                unlink.setdefault(owner, set()).add(rid)
        self._budget.stress(1 + len(self._order) + len(plan))
        order = [name for name in self._order if name not in plan]
        retained = {}
        for owner, ids in unlink.items():
            links = self.rels_of(owner)
            self._budget.stress(1 + len(links))
            retained[owner] = [link for link in links if link[0] not in ids]
        # No more validation or budget checkpoints after publication starts.
        self._order = order
        self.rels.update(retained)
        self._rels_dirty.update(retained)
        for name in plan:
            self._budget.release(len(self.parts.pop(name)))
            self.trees.pop(name, None)
            self._fingerprints.pop(name, None)
            if self.content_types.pop(name, None) is not None:
                self._ct_raw = None
            self.rels.pop(name, None)
            self._rels_raw.pop(name, None)
            self._rels_dirty.discard(name)

    def owned_parts(self, name, incoming, roles):
        """Plan removal in owner-first order, keeping descendants still in use."""
        self._budget.stress(1)
        self._budget.stress(len(self.rels))
        # One reverse edge per link, two sets of part names and a pending stack.
        size = 256 * len(self.parts) + 384 * sum(map(len, self.rels.values()))
        self._budget.charge(size)
        try:
            return self._owned_parts(name, incoming, roles)
        finally:
            self._budget.release(size)

    def _owned_parts(self, name, incoming, roles):
        self._budget.stress(1)
        owners = {}
        for owner, links in self.rels.items():
            self._budget.stress(1 + len(links))
            for rid, role, target, mode in links:
                if mode != "External":
                    dest = resolve_part_target(owner, target)
                    owners.setdefault(dest, set()).add((owner, rid))
        queue = [name]
        plan = {}
        while queue:
            part = queue.pop()
            self._budget.stress(1)
            if part in plan:
                continue
            plan[part] = incoming if part == name else None
            for rid, role, target, mode in self.rels_of(part):
                self._budget.stress(1)
                if mode == "External":
                    continue
                dest = resolve_part_target(part, target)
                owners[dest].discard((part, rid))
                if (not owners[dest] and role.rsplit("/", 1)[-1] in roles
                        and self.has_part(dest)):
                    queue.append(dest)
        return plan

    def new_fragment(self):
        """Писатель может собрать новые части и связи до записи правки."""
        self._budget.stress(1)
        self._budget.stress(len(self.parts) // 16)
        return Package(self._budget, occupied=self.parts, relations=self.rels)

    def attach_fragment(self, fragment, trees=None):
        """Передать подготовленные части и отношения из того же бюджета."""
        self._budget.stress(1)
        self._budget.stress(len(fragment._parts) + len(fragment._rels))
        if fragment._budget is not self._budget:
            raise ValueError("fragment and package must use the same budget")
        if self.parts.keys() & fragment._parts.keys():
            raise MalformedError("fragment parts overlap existing parts")
        def exists(part):
            return part in self.parts or part in fragment._parts
        links = {}
        for owner, incoming in fragment._rels.items():
            if owner and not exists(owner):
                raise MalformedError("missing relationship owner: %s" % owner)
            existing = self.rels_of(owner)
            ids = {rel[0] for rel in existing}
            additions = [(rid, REL_TYPES.get(kind, kind), target, mode)
                         for rid, kind, target, mode in incoming]
            if any(rid in ids for rid, *_ in additions):
                raise MalformedError("fragment relationships overlap in %s" % owner)
            for rid, _type, target, mode in additions:
                if mode != "External" and not exists(resolve_part_target(owner, target)):
                    raise MalformedError("missing target %s for %s in %s" % (target, rid, owner))
            links[owner] = existing + additions
        if trees:
            self._budget.stress(len(trees))
            if len(set(trees.values())) != len(trees):
                raise MalformedError("an XML tree cannot belong to two package parts")
        for owner, tree in (trees or {}).items():
            self.trees.check(owner, tree)
            if not exists(owner):
                raise MalformedError("missing edited part: %s" % owner)
            self._check_xml_links(owner, tree, links.get(owner, self.rels_of(owner)), exists)
        for name, (content_type, data) in fragment._parts.items():
            self.parts[name] = data
            self.content_types[name] = content_type
            self._order.append(name)
        if fragment._parts:
            self._ct_raw = None
        self.rels.update(links)
        self._rels_dirty.update(links)

        if trees:
            self.trees.update(trees)

    def _check_xml_links(self, owner, tree, links, exists):
        """Check relationship attributes in the part being published, in its owner's scope."""
        self._budget.stress(1)
        self._budget.stress(len(links))
        targets = {rid: (target, mode) for rid, _, target, mode in links}
        todo = [tree]
        while todo:
            node = todo.pop()
            self._budget.stress(1 + len(node.attrs))
            for key, _ in node.attrs:
                prefix, colon, _local = key.partition(":")
                if not colon or node.ns_map().get(prefix) != NS["r"]:
                    continue
                rid = node.get(key)
                if rid not in targets:
                    raise MalformedError("missing relationship %s in %s" % (rid, owner))
                target, mode = targets[rid]
                if mode != "External" and not exists(resolve_part_target(owner, target)):
                    raise MalformedError("missing target %s for %s in %s" % (target, rid, owner))
            todo.extend(node.children)

    # -- пересборка --------------------------------------------------------
    def to_bytes(self):
        """Запаковать обратно в детерминированный ZIP. Части, которые не трогали,
        уходят байт-в-байт. [Content_Types] и _rels — сырьём, если не
        менялись, иначе восстанавливаются из карт."""
        self._budget.stress(1)
        for name, tree in list(self.trees.items()):
            self.set_tree(name, tree)
        ct = self._ct_raw if self._ct_raw is not None \
            else self._rebuild_content_types()
        entries = [("[Content_Types].xml", ct)]
        written = set()
        for owner in sorted(self.rels):
            raw = self._rels_raw.get(owner) if owner not in self._rels_dirty else None
            entries.append((opc_rels_path(owner),
                            raw if raw is not None else self._rebuild_rels(owner)))
            written.add(opc_rels_path(owner))
        entries += [(n, self.parts[n]) for n in self._order
                    if n != "[Content_Types].xml" and n not in written]
        return _zip_bytes(entries, self._budget)

    def _rebuild_content_types(self):
        b = self._budget
        b.stress(1)
        b.stress((len(self.defaults) + len(self.content_types)) // 8)
        if self._source_types is not None:
            rows = {("Default", ext): {"Extension": ext, "ContentType": ct}
                    for ext, ct in self.defaults.items()}
            rows.update({("Override", "/" + part): {"PartName": "/" + part, "ContentType": ct}
                         for part, ct in self.content_types.items()})
            return _update_opc_xml(self._source_types, OPC_TYPES, rows,
                                   {"Default": "Extension", "Override": "PartName"}, b)
        return _types_xml(sorted(self.defaults.items()),
                          sorted(self.content_types.items())).encode("utf-8")

    def _rebuild_rels(self, owner):
        b = self._budget
        b.stress(1)
        b.stress(len(self.rels[owner]) // 8)
        raw = self._rels_raw.get(owner)
        if raw is not None:
            rows = {}
            for rid, role, target, mode in self.rels[owner]:
                attrs = {"Id": rid, "Type": role, "Target": target}
                if mode is not None:
                    attrs["TargetMode"] = mode
                rows[("Relationship", rid)] = attrs
            return _update_opc_xml(raw, OPC_RELATIONS, rows, {"Relationship": "Id"}, b)
        return _relationships_xml(self.rels[owner], lambda uri: uri).encode("utf-8")


# --------------------------------------------------------------------------
# Сериализация OPC — ОДНА на сборку (Package) и пересборку (OpenPackage).
# --------------------------------------------------------------------------
def _update_opc_xml(raw, uri, rows, keys, budget):
    """Update known entries in place, keeping unrelated XML and extension attributes."""
    tree = parse(raw, budget)
    root = tree.first_element()
    children = []
    for node in root.children:
        kind = node.local()
        if kind in keys and node.matches(uri, kind):
            key = node.get(keys[kind], "")
            if kind == "Default":
                key = key.casefold()
            attrs = rows.pop((kind, key), None)
            if attrs is None:
                continue
            for name, value in attrs.items():
                if node.get(name) != value:
                    node.set(name, _xml_esc_attr(value))
            if kind == "Relationship" and "TargetMode" not in attrs:
                node.attrs = [(k, v) for k, v in node.attrs if k != "TargetMode"]
        children.append(node)
    for (kind, _), attrs in rows.items():
        name = root.qualified_name(uri, kind, "opc")
        node = XmlNode("elem", name, [(k, _xml_esc_attr(v)) for k, v in attrs.items()])
        node.self_closing = True
        node.parent = root
        children.append(node)
    root.children = children
    if children:
        root.self_closing = False
    return to_bytes(tree)


def _types_xml(defaults, overrides):
    """[Content_Types].xml: defaults — [(расширение, тип)], overrides —
    [(имя части, тип)] (ECMA-376 ч. 2, §10.1.2)."""
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<Types xmlns="http://schemas.openxmlformats.org/package/'
           '2006/content-types">']
    for ext, ct in defaults:
        out.append('<Default Extension="%s" ContentType="%s"/>' % (ext, ct))
    for name, ct in overrides:
        out.append('<Override PartName="/%s" ContentType="%s"/>'
                   % (_xml_esc_attr(name), ct))
    out.append("</Types>")
    return "".join(out)


def _relationships_xml(rels, type_uri):
    """Часть отношений: rels — [(rId, тип, цель, режим)], type_uri(тип) ->
    полный URI типа (ECMA-376 ч. 2, §9.3)."""
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<Relationships xmlns="http://schemas.openxmlformats.org/'
           'package/2006/relationships">']
    for rid, rt, target, mode in rels:
        extra = ' TargetMode="%s"' % mode if mode else ""
        out.append('<Relationship Id="%s" Type="%s" Target="%s"%s/>'
                   % (rid, _xml_esc_attr(type_uri(rt)), _xml_esc_attr(target), extra))
    out.append("</Relationships>")
    return "".join(out)


def _zip_bytes(entries, budget):
    """Charge the growing ZIP and the returned bytes separately, even on cancellation."""
    budget.stress(1)
    import io as _io

    class _ZipBuffer(_io.BytesIO):
        # zipfile seeks back to rewrite headers. Only expansion needs more storage.
        extent = 0

        def write(self, block):
            end = self.tell() + len(block)
            if end > self.extent:
                budget.charge(end - self.extent)
                self.extent = end
            return super().write(block)

    baseline = budget.memory_live
    keep = 0
    try:
        # Keep individual compressor inputs bounded, including for large media.
        chunk_size = 64 * 1024
        with _ZipBuffer() as buf:
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for name, data in entries:
                    budget.stress(1)
                    if isinstance(data, str):
                        data = data.encode("utf-8")
                    zi = zipfile.ZipInfo(name, date_time=_FIXED_TIME)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zi.external_attr = _FIXED_ATTR
                    zi.file_size = len(data)
                    with z.open(zi, "w") as stream:
                        view = memoryview(data)
                        for offset in range(0, len(data), chunk_size):
                            chunk = view[offset:offset + chunk_size]
                            budget.stress(1 + len(chunk) // 256)
                            stream.write(chunk)
            budget.charge(buf.extent)
            result = buf.getvalue()
            keep = len(result)
            return result
    finally:
        budget.settle(baseline, keep)


def unpack(data, budget):
    """Байты .pptx/.xlsx/.docx -> OpenPackage. Симметрично to_bytes.

    Защита от zip-бомбы — ценами, без стены: ЗАЯВЛЕННЫЙ размер записи
    заряжает кортизол ДО распаковки (канон §25: верь худшему, что файл о себе
    сказал; zipfile больше заявленного не выдаст — расхождение ловит CRC) и
    серотонин по объёму. Бомба гаснет на потолке кортизола раньше, чем
    распакуется. Прежняя стена «степень сжатия > 200» убита: она же
    отвергала честный повторяющийся XML (лист с одинаковыми строками сжимается
    сильнее), а бомбу и так останавливает кортизол. Число частей — стресс."""
    budget.stress(1)
    import io as _io
    if not isinstance(data, (bytes, bytearray)):
        raise MalformedError("package data must be bytes")
    if data[:2] != b"PK":
        raise MalformedError("not a ZIP/OOXML package")

    pkg = OpenPackage(budget)
    try:
        zf = zipfile.ZipFile(_io.BytesIO(data))
        infos = zf.infolist()
    except ZIP_ERRORS as exc:
        raise MalformedError("corrupt ZIP package: %s" % exc) from exc

    budget.stress(1)
    budget.stress(len(infos))            # число записей — не бесплатно

    content_types_xml = None
    rels_raw = {}                                # владелец -> сырой .rels

    for info in infos:
        name = info.filename
        if name.endswith("/"):                   # директория-запись
            continue
        budget.stress(1)
        budget.stress(info.file_size >> 8)   # объём заявлен — цена §14
        budget.charge(info.file_size)        # кортизол по заявленному — ДО (§25)
        try:
            raw = zf.read(name)
        except ZIP_ERRORS as exc:
            raise MalformedError("corrupt ZIP member %r: %s"
                                 % (name, exc)) from exc
        if len(raw) < info.file_size:        # заявил больше, чем было: излишек
            budget.release(info.file_size - len(raw))

        if name == "[Content_Types].xml":
            content_types_xml = raw
            pkg._ct_raw = raw          # сырьё для байт-в-байт
            continue
        if name == "_rels/.rels":
            rels_raw[""] = raw
            pkg._rels_raw[""] = raw
            continue
        if ("/_rels/" in name or name.startswith("_rels/")) and name.endswith(".rels"):
            owner = _owner_of_rels(name)
            rels_raw[owner] = raw
            pkg._rels_raw[owner] = raw
            continue
        pkg.parts[name] = raw
        pkg._order.append(name)

    if content_types_xml is not None:
        pkg._source_types = content_types_xml
        pkg.defaults, pkg.content_types = opc_types(content_types_xml, budget)
    for owner, raw in rels_raw.items():
        pkg.rels[owner] = opc_relations(raw, budget)

    return pkg


def _owner_of_rels(rels_name):
    """'word/_rels/document.xml.rels' -> 'word/document.xml' (владелец)."""
    # путь вида <dir>/_rels/<file>.rels ; владелец = <dir>/<file>
    directory, name = posixpath.split(rels_name)
    return posixpath.join(posixpath.dirname(directory), name[:-5])

# ---- ooxml_xml ----
# Зарезервированное пространство имён xml: (XML Namespaces §3): префикс xml
# связан с этим URI всегда и не требует объявления.
_XML_NS = "http://www.w3.org/XML/1998/namespace"

# Пространства имён OOXML. Ключ — привычный префикс (для читаемости кода),
# значение — URI, по которому идёт РЕАЛЬНАЯ адресация.
NS = {
    "a":    "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p":    "http://schemas.openxmlformats.org/presentationml/2006/main",
    "w":    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "x":    "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "xdr":  "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
    "wp":   "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "c":    "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "pic":  "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "dgm":  "http://schemas.openxmlformats.org/drawingml/2006/diagram",
    "r":    "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel":  "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct":   "http://schemas.openxmlformats.org/package/2006/content-types",
    "mc":   "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "wps":  "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
    "wpg":  "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup",
    "a14":  "http://schemas.microsoft.com/office/drawing/2010/main",
    "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
    "p14":  "http://schemas.microsoft.com/office/powerpoint/2010/main",
    "c14":  "http://schemas.microsoft.com/office/drawing/2007/8/2/chart",
    "x14":  "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main",
    "xml":  _XML_NS,
}

# типы узлов
_ELEM = "elem"
_TEXT = "text"
_RAW = "raw"          # комментарии, CDATA, PI, DOCTYPE — хранятся дословно


class XmlNode:
    """Узел XML-дерева. kind: elem|text|raw.

    Для elem: tag (с префиксом), attrs (список пар для сохранения порядка),
    children, self_closing (был ли <.../>).
    Для text/raw: text — дословное содержимое."""

    __slots__ = ("kind", "tag", "attrs", "children", "text", "self_closing",
                 "parent", "_nsc")

    def __init__(self, kind, tag=None, attrs=None, text=None,
                 self_closing=False):
        self.kind = kind
        self.tag = tag
        self.attrs = attrs if attrs is not None else []
        self.children = []
        self.text = text
        self.self_closing = self_closing
        self.parent = None
        self._nsc = None            # кэш карты префикс->URI (лениво)

    def detach(self):
        """Unlink both directions, returning the original sibling position."""
        parent = self.parent
        if parent is None:
            raise MalformedError("cannot detach root")
        index = parent.children.index(self)
        parent.children.pop(index)
        self.parent = None
        return parent, index

    def is_element(self):
        return self.kind == _ELEM

    def get(self, name, default=None):
        """Значение атрибута с РАЗВЁРНУТЫМИ сущностями.

        В XML значения атрибутов всегда экранированы, и потребителю нужно
        готовое значение: формат числа `[&gt;=0.9]…` без разворачивания
        превращается в нераспознанное условие, и цвета секций молча теряются.
        Дословные значения остаются в `attrs` — сериализация берёт их оттуда,
        поэтому round-trip не страдает.
        """
        for k, v in self.attrs:
            if k == name:
                return unescape(v) if (v and "&" in v) else v
        return default

    def get_raw(self, name, default=None):
        """Дословное значение атрибута (для сериализации и сравнения)."""
        for k, v in self.attrs:
            if k == name:
                return v
        return default

    def set(self, name, value):
        """Установить/заменить атрибут, сохраняя позицию существующего."""
        if name == "xmlns" or name.startswith("xmlns:"):
            self.clear_ns_cache()
        for i, (k, _) in enumerate(self.attrs):
            if k == name:
                self.attrs[i] = (name, value)
                return
        self.attrs.append((name, value))

    def find_all(self, tag):
        """Все потомки с данным тегом (обход в глубину, сверху вниз)."""
        out = []
        stack = list(reversed(self.children))
        while stack:
            n = stack.pop()
            if n.kind == _ELEM:
                if n.tag == tag:
                    out.append(n)
                stack.extend(reversed(n.children))
        return out

    def first(self, tag):
        """Первый потомок с данным тегом или None."""
        for n in self.children:
            if n.kind == _ELEM and n.tag == tag:
                return n
        return None

    def text_content(self):
        """Склеенный текст всех текстовых потомков (дословно)."""
        out, stack = [], [self]
        while stack:
            n = stack.pop()
            if n.kind == _TEXT:
                out.append(n.text)
            elif n.kind == _ELEM:
                stack.extend(reversed(n.children))
        return "".join(out)

    # ---- namespace-aware слой -------------------------------------------
    # Элемент адресуется парой (URI пространства имён, локальное имя). Префикс
    # в документе произволен (XML Namespaces §2), поэтому искать по 'w:p'
    # нельзя: тот же документ от другого производителя придёт с 'ns0:p'.

    def ns_map(self):
        """Карта префикс->URI, действующая для ЭТОГО элемента (с учётом
        объявлений предков и перекрытий). Кэшируется: деклараций мало, а
        подъём по дереву на каждый поиск дорог."""
        if self._nsc is not None:
            return self._nsc
        parent_map = self.parent.ns_map() if self.parent is not None else {}
        own = None
        for k, v in self.attrs:
            if k == "xmlns":
                own = own or dict(parent_map)
                own[""] = unescape(v)
            elif k.startswith("xmlns:"):
                own = own or dict(parent_map)
                own[k[6:]] = unescape(v)
        self._nsc = own if own is not None else parent_map
        return self._nsc

    def ns(self):
        """URI пространства имён элемента или None."""
        if self.kind != _ELEM or not self.tag:
            return None
        pos = self.tag.find(":")
        if pos < 0:
            return self.ns_map().get("") or None    # xmlns="" clears an inherited default
        prefix = self.tag[:pos]
        if prefix == "xml":
            return _XML_NS
        return self.ns_map().get(prefix)

    def local(self):
        """Локальное имя элемента (без префикса)."""
        if not self.tag:
            return None
        pos = self.tag.find(":")
        return self.tag[pos + 1:] if pos >= 0 else self.tag

    def matches(self, uri, local):
        """Совпадает ли элемент с (URI, локальное имя). uri=None — элемент вне
        пространств имён; uri='*' — любое."""
        if self.kind != _ELEM or self.local() != local:
            return False
        return True if uri == "*" else self.ns() == uri

    def iter_ns(self, uri, local):
        """Все потомки на любой глубине, совпадающие с (uri, local)."""
        stack = list(reversed(self.children))
        while stack:
            n = stack.pop()
            if n.kind == _ELEM:
                if n.matches(uri, local):
                    yield n
                stack.extend(reversed(n.children))

    def find_all_ns(self, uri, local):
        return list(self.iter_ns(uri, local))

    def first_ns(self, uri, local):
        """Первый ПРЯМОЙ потомок с (uri, local) или None."""
        for n in self.children:
            if n.kind == _ELEM and n.matches(uri, local):
                return n
        return None

    def find_ns(self, uri, local):
        """Первый потомок на любой глубине или None."""
        for n in self.iter_ns(uri, local):
            return n
        return None

    def clear_ns_cache(self):
        stack = [self]
        while stack:
            node = stack.pop()
            node._nsc = None
            stack.extend(node.children)

    def attribute_key(self, uri, local):
        if not uri:
            return local
        mapping = self.ns_map()
        for key, _value in self.attrs:
            prefix, colon, name = key.partition(":")
            if colon and name == local and (prefix == "xml" and uri == _XML_NS
                                            or mapping.get(prefix) == uri):
                return key
        return None

    def qualified_name(self, uri, local, preferred, attribute=False):
        if not uri:
            return local
        if uri == _XML_NS:
            return "xml:" + local
        if attribute:
            key = self.attribute_key(uri, local)
            if key:
                return key
        mapping = self.ns_map()
        for prefix, value in mapping.items():
            if value == uri and (prefix or not attribute):
                return prefix + ":" + local if prefix else local
        preferred = preferred or "ns"
        prefix = preferred
        suffix = 0
        while prefix in mapping:
            suffix += 1
            prefix = preferred + str(suffix)
        self.set("xmlns:" + prefix, xml_attr(uri))
        return prefix + ":" + local

    def get_ns(self, uri, local, default=None):
        key = self.attribute_key(uri, local)
        return self.get(key, default) if key is not None else default

    def elements(self):
        """Прямые потомки-элементы (без текста и raw)."""
        return [n for n in self.children if n.kind == _ELEM]

    def first_element(self):
        """Первый элемент среди потомков — корень документа после пролога."""
        for n in self.children:
            if n.kind == _ELEM:
                return n
        return None

    def path(self):
        """Путь от корня: /tag[i]/tag[i]... где i — 1-based индекс среди
        СИБЛИНГОВ С ТЕМ ЖЕ ТЕГОМ. Уникально адресует узел для round-trip."""
        parts = []
        node = self
        while node.parent is not None:
            p = node.parent
            idx = 1
            for sib in p.children:
                if sib is node:
                    break
                if sib.kind == _ELEM and sib.tag == node.tag:
                    idx += 1
            parts.append("%s[%d]" % (node.tag, idx))
            node = p
        parts.reverse()
        return "/" + "/".join(parts) if parts else "/"


# --------------------------------------------------------------------------
# Разбор
# --------------------------------------------------------------------------
def parse(text, budget):
    """XML-строка -> корневой XmlNode. Сохраняет всё дословно для верной сериализации.

    Пролог (<?xml ...?>) и прочие <?...?>/<!--...-->/<!...> хранятся как raw-узлы
    верхнего уровня, чтобы вернуться на своё место.

    budget — существо процесса, ОБЯЗАТЕЛЬНО: разбор чужого XML — работа
    (канон §7, §20). Прежде None значило «даром», и строковые пути разбора в
    слое отрисовки шли мимо вегетативки."""
    budget.stress(1)
    if isinstance(text, (bytes, bytearray)):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise MalformedError("xml is not valid UTF-8: %s" % exc) from exc
    if not isinstance(text, str):
        raise MalformedError("xml must be str or bytes")

    n = len(text)
    i = 0
    root_holder = XmlNode(_ELEM, tag="#document")   # виртуальный контейнер верха
    stack = [root_holder]

    while i < n:
        if text[i] == "<":
            if text.startswith("<?", i):
                j = text.find("?>", i)
                if j == -1:
                    raise MalformedError("unterminated processing instruction")
                _add(stack[-1], XmlNode(_RAW, text=text[i:j + 2]))
                i = j + 2
            elif text.startswith("<!--", i):
                j = text.find("-->", i)
                if j == -1:
                    raise MalformedError("unterminated comment")
                _add(stack[-1], XmlNode(_RAW, text=text[i:j + 3]))
                i = j + 3
            elif text.startswith("<![CDATA[", i):
                j = text.find("]]>", i)
                if j == -1:
                    raise MalformedError("unterminated CDATA")
                _add(stack[-1], XmlNode(_RAW, text=text[i:j + 3]))
                i = j + 3
            elif text.startswith("<!", i):
                j = text.find(">", i)
                if j == -1:
                    raise MalformedError("unterminated declaration")
                _add(stack[-1], XmlNode(_RAW, text=text[i:j + 1]))
                i = j + 1
            elif text.startswith("</", i):
                j = text.find(">", i)
                if j == -1:
                    raise MalformedError("unterminated close tag")
                tag = text[i + 2:j].strip()
                if len(stack) < 2:
                    raise MalformedError("unexpected close tag: %r" % tag)
                top = stack[-1]
                if top.tag != tag:
                    raise MalformedError("tag mismatch: <%s> vs </%s>"
                                         % (top.tag, tag))
                stack.pop()
                i = j + 1
            else:
                i = _parse_open_tag(text, i, n, stack, budget)
        else:
            j = text.find("<", i)
            if j == -1:
                j = n
            chunk = text[i:j]
            budget.stress(len(chunk) >> 8)
            _add(stack[-1], XmlNode(_TEXT, text=chunk))
            i = j

    if len(stack) != 1:
        raise MalformedError("unclosed tags: %r"
                             % [s.tag for s in stack[1:]])
    return root_holder


def _add(parent, child):
    child.parent = parent
    parent.children.append(child)


def _parse_open_tag(text, i, n, stack, budget):
    """Разобрать открывающий тег с позиции i (text[i] == '<'). Двигает стек."""
    budget.stress(1)
    # вложенность жжётся по реальной глубине стека (§15): чем глубже дерево,
    # тем дороже узел. Биллион-лафс/бездонная вложенность гибнут эмерджентно.
    depth = len(stack)
    for _ in range(depth):
        budget.descend()
    for _ in range(depth):
        budget.ascend()
    j = i + 1
    # имя тега: до пробела или > или /
    while j < n and text[j] not in " \t\r\n/>":
        j += 1
    tag = text[i + 1:j]
    if not tag:
        raise MalformedError("empty tag name")

    attrs = []
    self_closing = False
    while j < n:
        # пропустить пробелы
        while j < n and text[j] in " \t\r\n":
            j += 1
        if j >= n:
            raise MalformedError("unterminated tag <%s>" % tag)
        c = text[j]
        if c == ">":
            j += 1
            break
        if c == "/" and j + 1 < n and text[j + 1] == ">":
            self_closing = True
            j += 2
            break
        # атрибут: имя = "значение" | имя='значение' | имя (без значения)
        k = j
        while k < n and text[k] not in "= \t\r\n/>":
            k += 1
        aname = text[j:k]
        if not aname:
            # «/» не перед «>» или «=» без имени: разбор не двигался бы с
            # места, копя пустые атрибуты, — битый тег
            raise MalformedError("bad character %r in tag <%s>" % (text[j], tag))
        # пропуск пробелов до =
        m = k
        while m < n and text[m] in " \t\r\n":
            m += 1
        if m < n and text[m] == "=":
            m += 1
            while m < n and text[m] in " \t\r\n":
                m += 1
            if m < n and text[m] in "\"'":
                q = text[m]
                e = text.find(q, m + 1)
                if e == -1:
                    raise MalformedError("unterminated attribute value")
                aval = text[m + 1:e]
                attrs.append((aname, aval))
                j = e + 1
            else:
                raise MalformedError("unquoted attribute value in <%s>" % tag)
        else:
            attrs.append((aname, None))    # атрибут без значения (редко в XML)
            j = k
        budget.stress(1)

    node = XmlNode(_ELEM, tag=tag, attrs=attrs, self_closing=self_closing)
    _add(stack[-1], node)
    if not self_closing:
        stack.append(node)
    return j


# --------------------------------------------------------------------------
# Сериализация — дословная
# --------------------------------------------------------------------------
def serialize(node):
    """XmlNode (или #document) -> строка. Цель: serialize(parse(x)) == x."""
    out = []
    _ser(node, out)
    return "".join(out)


def _ser(node, out):
    if node.kind == _TEXT:
        out.append(node.text)
        return
    if node.kind == _RAW:
        out.append(node.text)
        return
    # элемент
    if node.tag == "#document":
        for c in node.children:
            _ser(c, out)
        return
    out.append("<")
    out.append(node.tag)
    for k, v in node.attrs:
        if v is None:
            out.append(" " + k)
        else:
            out.append(' %s="%s"' % (k, v))
    if node.self_closing:
        out.append("/>")
        return
    out.append(">")
    for c in node.children:
        _ser(c, out)
    out.append("</%s>" % node.tag)


def to_bytes(node):
    return serialize(node).encode("utf-8")


# --------------------------------------------------------------------------
# Навигация по пути (адресация round-trip)
# --------------------------------------------------------------------------
def find_by_path(root, path):
    """Найти узел по пути из XmlNode.path(). root — #document или элемент."""
    if path == "/" or not path:
        return root
    node = root
    for step in path.strip("/").split("/"):
        tag, _, idx = step.partition("[")
        idx = int(idx.rstrip("]")) if idx else 1
        count = 0
        found = None
        for c in node.children:
            if c.kind == _ELEM and c.tag == tag:
                count += 1
                if count == idx:
                    found = c
                    break
        if found is None:
            raise MalformedError("path not found: %r (at %s)" % (path, step))
        node = found
    return node


# --------------------------------------------------------------------------
# Модульные хелперы: имя, атрибуты, текст, mc:
# --------------------------------------------------------------------------
def ns_of(el):
    """URI пространства имён элемента или None."""
    return el.ns() if el is not None else None


def w_attr(node, name):
    """Атрибут WordprocessingML `w:name` — по пространству имён, иначе по
    префиксу (фрагменты без объявления xmlns); узла нет — None. ОДНА
    реализация вместо копий в модулях docx (стили, таблица, ячейка,
    нумерация, рамки, цвет, настройки, граница)."""
    if node is None:
        return None
    return node.get_ns(NS["w"], name) or node.get("w:" + name)


def local_of(el):
    """Локальное имя элемента или None."""
    return el.local() if el is not None else None


# ST_OnOff (§17.18.67) и xsd:boolean допускают разные написания. Пустое
# значение атрибута трактуется как истина (встречается у ST_OnOff).
_TRUE_WORDS = ("1", "true", "on", "t", "yes", "")
_FALSE_WORDS = ("0", "false", "off", "f", "no")


def attr_bool(el, name, uri=None):
    """Тристейт: None (не задано) | True | False.

    Возвращать False вместо None нельзя: «атрибут отсутствует» означает
    «наследуй», а «атрибут = 0» означает «выключено явно». Схлопывание этих
    состояний — источник целого класса ошибок.
    """
    if el is None:
        return None
    raw = el.get_ns(uri, name) if uri else el.get(name)
    if raw is None:
        return None
    low = raw.strip().lower()
    if low in _TRUE_WORDS:
        return True
    if low in _FALSE_WORDS:
        return False
    return None


def attr_int(el, name, uri=None, default=None):
    """Целое или default. Нечисловое значение — не исключение, а default."""
    if el is None:
        return default
    raw = el.get_ns(uri, name) if uri else el.get(name)
    if raw is None:
        return default
    try:
        return short_int(raw)            # ширина поля по схеме (§25, §14)
    except (ValueError, AttributeError):
        # Штатная развилка, а не потеря: атрибут может отсутствовать или
        # быть пустым, и тогда действует умолчание схемы. Вызывающий
        # отличает «не задано» по самому default.
        return default


def attr_float(el, name, uri=None, default=None):
    if el is None:
        return default
    raw = el.get_ns(uri, name) if uri else el.get(name)
    if raw is None:
        return default
    try:
        return float(raw.strip())
    except (ValueError, AttributeError):
        # То же: отсутствующий или нечисловой атрибут даёт умолчание схемы.
        return default


_NAMED_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}


def unescape(s):
    """Развернуть XML-сущности: пять именованных и числовые (&#N; / &#xN;).

    Единственная функция на всю библиотеку. Числовые сущности обязательны:
    ими кодируются типографские знаки и эмодзи в реальных документах.
    """
    if not s or "&" not in s:
        return s
    out = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c != "&":
            out.append(c)
            i += 1
            continue
        j = s.find(";", i + 1, i + 12)
        if j < 0:
            out.append(c)
            i += 1
            continue
        body = s[i + 1:j]
        if body.startswith("#"):
            try:
                cp = int(body[2:], 16) if body[1:2] in ("x", "X") else int(body[1:])
                out.append(chr(cp))
                i = j + 1
                continue
            except (ValueError, OverflowError):
                # Битая числовая сущность выводится как есть — так поступают
                # разборщики XML с некорректным вводом, содержимое не
                # теряется.
                pass
        elif body in _NAMED_ENTITIES:
            out.append(_NAMED_ENTITIES[body])
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _collapse(s):
    """Схлопнуть пробельные последовательности и обрезать края (поведение по
    умолчанию, когда xml:space не 'preserve')."""
    return " ".join(s.split())


def adopt_xml_nodes(parent, nodes, at=None):
    """Вставить готовые узлы с объявлениями нужных префиксов у границы."""
    known = parent.ns_map()
    for node in nodes:
        if node.is_element():
            for prefix, uri in node.ns_map().items():
                if known.get(prefix) != uri:
                    node.set("xmlns:" + prefix if prefix else "xmlns", xml_attr(uri))
        if node.is_element() and not node.ns() and ":" not in node.tag and known.get(""):
            node.set("xmlns", "")
        node.clear_ns_cache()
        node.parent = parent
    index = len(parent.children) if at is None else at
    if nodes:
        parent.self_closing = False
    parent.children[index:index] = nodes


def text_of(el, collapse=None):
    """Текст элемента с учётом сущностей, CDATA и xml:space.

    collapse задаёт схлопывание пробелов явно: None — по xml:space (правило
    разметки), False — сохранить как есть. Второе нужно там, где перевод
    строки является ДАННЫМИ (значения кэша диаграммы), а не оформлением.

    xml:space='preserve' (наследуется от предков) сохраняет пробелы как есть;
    иначе они схлопываются — так поступает Office с <a:t>/<w:t>/<t> без
    preserve.
    """
    if el is None:
        return ""
    preserve = False
    node = el
    while node is not None:
        val = node.get_ns(_XML_NS, "space") if node.kind == _ELEM else None
        if val is not None:
            preserve = (val == "preserve")
            break
        node = node.parent
    parts = []
    stack = [el]
    while stack:
        n = stack.pop()
        if n.kind == _TEXT:
            parts.append(unescape(n.text or ""))
        elif n.kind == _RAW:
            raw = n.text or ""
            if raw.startswith("<![CDATA["):      # CDATA — это текст как есть
                parts.append(raw[9:-3])
        elif n.kind == _ELEM:
            stack.extend(reversed(n.children))
    s = "".join(parts)
    if collapse is False:
        return s
    return s if preserve else _collapse(s)


def sml_text_nodes(container, budget):
    """Текст и его внешняя разметка. Фонетические подсказки исключены."""
    budget.stress(1)
    for node in container.elements():
        budget.stress(1)
        if node.matches(NS["x"], "t"):
            yield node, None
        elif node.matches(NS["x"], "r"):
            text = node.first_ns(NS["x"], "t")
            if text is not None:
                yield text, node


def resolve_mc(root, understood, budget):
    """Разрешить mc:AlternateContent на месте (Part 3 §10).

    Правило: берётся ПЕРВАЯ mc:Choice, все пространства имён из чьего Requires
    обработчик понимает; если такой нет — mc:Fallback; никогда обе ветки.
    Без этого фигура из Choice и её замена из Fallback рисуются обе — объект
    задваивается.

    understood — множество ПРЕФИКСОВ (как их пишет Requires), которые мы
    реально умеем читать.

    Обход ОДИН, изнутри наружу (обратный порядок документа): вложенный
    AlternateContent разрешается раньше объемлющего — внутри выбранной ветки
    он уже заменён, внутри отброшенной — уходит вместе с ней. Прежде: проход
    разрешал ОДИН элемент и начинал заново, не больше 64 проходов — у слайда
    со многими объектами mc остаток рисовался обеими ветками (стена молча
    задваивала объекты), и каждый проход был новым обходом дерева.
    Оплата: пол, затем число элементов пачкой (§22).
    """
    budget.stress(1)
    mc = NS["mc"]
    alts = root.find_all_ns(mc, "AlternateContent")
    budget.stress(len(alts))
    for alt in reversed(alts):
        parent = alt.parent
        if parent is None:
            continue
        chosen = None
        for ch in alt.elements():
            if not ch.matches(mc, "Choice"):
                continue
            req = (ch.get("Requires") or "").split()
            if all(p in understood for p in req):
                chosen = ch
                break
        if chosen is None:
            for ch in alt.elements():
                if ch.matches(mc, "Fallback"):
                    chosen = ch
                    break
        idx = parent.children.index(alt)
        replacement = list(chosen.children) if chosen is not None else []
        for node in replacement:
            node.parent = parent
            node._nsc = None          # карта namespace пересчитается
        parent.children[idx:idx + 1] = replacement
    return root


# Стандартные пространства имён OOXML: нужны для разбора ФРАГМЕНТОВ.
_FRAGMENT_NS = ("a", "p", "r", "c", "xdr", "w", "wp", "pic", "mc", "x", "wps")


def ensure_ns_declared(fragment):
    """Дописать объявления пространств имён во фрагмент, если их нет.

    Фрагмент, вырезанный из документа, ссылается на префиксы, объявленные на
    корне. Разбор такого куска сам по себе не может связать префикс с URI, и
    любой поиск по URI возвращает пустоту — молча. Регулярка по префиксу
    этого не замечала, поэтому при переводе на дерево проблема всплывает.
    """
    if not fragment or "<" not in fragment:
        return fragment
    gt = fragment.find(">")
    if gt < 0:
        return fragment
    head = fragment[:gt]
    if head.endswith("/"):
        head = head[:-1]
        tail = "/>" + fragment[gt + 1:]
    else:
        tail = ">" + fragment[gt + 1:]
    add = []
    for prefix in _FRAGMENT_NS:
        if 'xmlns:%s=' % prefix in head:
            continue
        if ("<%s:" % prefix) in fragment or (" %s:" % prefix) in fragment:
            add.append(' xmlns:%s="%s"' % (prefix, NS[prefix]))
    if not add:
        return fragment
    return head + "".join(add) + tail


# `xml_escape` перенесена в ЯДРО (core_helpers): ею пользуются слои ниже
# ooxml (HTML-IR). Импорт оставлен, чтобы модули, берущие её отсюда, не
# менялись.

# ---- ooxml_theme ----
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"

# Порядок слотов важен: схема OOXML требует именно такую последовательность.
_SLOTS = ("dk1", "lt1", "dk2", "lt2",
          "accent1", "accent2", "accent3", "accent4", "accent5", "accent6",
          "hlink", "folHlink")

# Палитра по умолчанию — привычная офисная (Office 2013+).
DEFAULT_PALETTE = {
    "dk1": "000000", "lt1": "FFFFFF",
    "dk2": "44546A", "lt2": "E7E6E6",
    "accent1": "4472C4", "accent2": "ED7D31", "accent3": "A5A5A5",
    "accent4": "FFC000", "accent5": "5B9BD5", "accent6": "70AD47",
    "hlink": "0563C1", "folHlink": "954F72",
}

DEFAULT_MAJOR_FONT = "Calibri Light"   # заголовки
DEFAULT_MINOR_FONT = "Calibri"         # основной текст


_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def css_hex(value):
    """Цвет для ЗАПИСИ в OOXML -> 'RRGGBB' или None (цвета нет: None,
    пусто, none/transparent). Принимает кортеж (r, g, b) — каналы зажимаются
    в 0..255 — и CSS-цвет ('#4472C4', '#abc', 'red', 'rgb(…)'); голый hex
    ('4472C4', 'abc') — как с решёткой. Разбор — общий CSS-движок
    (ir_style); неверное — MalformedError, а не мусор в файле. ОДНО место
    для всех писателей (прежде в каждом своя копия без проверки)."""
    if value is None:
        return None
    if isinstance(value, (tuple, list)) and len(value) == 3:
        try:
            r, g, b = (max(0, min(255, int(round(float(c))))) for c in value)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("bad color: %r" % (value,))
        return "%02X%02X%02X" % (r, g, b)
    text = str(value).strip()
    if not text:
        return None
    if len(text) in (3, 6) and all(c in _HEX_DIGITS for c in text):
        text = "#" + text
    parsed = _parse_color(text)
    if parsed == "none":
        return None
    return "%02X%02X%02X" % parsed


_BORDER_WIDTHS = {"thin": 0.75, "medium": 1.5, "thick": 2.25}
_BORDER_STYLES = frozenset(("none", "hidden", "solid", "dashed", "dotted",
                            "double", "dashdot"))
_BORDER_TOKEN = re.compile(r"rgba?\([^)]*\)|\S+")


#: Общее семейство CSS -> шрифт Office. monospace — Consolas (как у
#: Office и прежнего <code>); прочие общие — шрифт темы документа (None).
_OFFICE_GENERIC = {"monospace": "Consolas"}


def css_font_name(value):
    """CSS font-family -> имя шрифта для OOXML (rFonts, a:latin, font
    xlsx): первое имя как есть (ir_style.font_family_name); общее
    семейство — по _OFFICE_GENERIC. ОДНО правило для DOCX, PPTX, XLSX."""
    name = font_family_name(value)
    if name or not value:
        return name
    first = str(value).split(",")[0].strip().strip("'\"").strip().lower()
    return _OFFICE_GENERIC.get(first)


def css_border(raw, budget):
    """CSS-рамка «1pt solid #ccc» (части в любом порядке, CSS 2.1 §8.5.4)
    -> (толщина pt, стиль, 'RRGGBB' | None) или None — рамки нет (none,
    hidden, нулевая толщина). Толщина по умолчанию — medium (1,5 pt), как в
    CSS; стиль по умолчанию — solid (в CSS none: «1pt #ccc» рамки не дал
    бы, а пишущий её явно хочет — так и прежние фигуры); цвет не задан —
    None (писатель берёт свой «авто»). Чужое слово — MalformedError: ОДНО
    место разбора для всех писателей."""
    budget.stress(1)
    width, style, colour = 1.5, None, None
    for tok in _BORDER_TOKEN.findall(str(raw)):
        budget.stress(1)
        low = tok.lower()
        if low in _BORDER_STYLES:
            style = low
        elif low in _BORDER_WIDTHS:
            width = _BORDER_WIDTHS[low]
        elif tok[:1].isdigit() or tok[:1] in ".-+":
            length = parse_length(tok, budget)
            if length.is_relative():
                raise MalformedError("border width must be absolute: %r" % tok)
            width = length.to_pt()
        else:
            try:
                colour = css_hex(tok)
            except MalformedError as exc:
                raise MalformedError(
                    "unknown border token %r. Use a width, a style (%s) and a color"
                    % (tok, ", ".join(sorted(_BORDER_STYLES)))) from exc
    if style in ("none", "hidden") or width <= 0:
        return None
    return (width, style or "solid", colour)


def to_srgb(value):
    """Цвет палитры темы -> 'RRGGBB' (css_hex; «нет цвета» — ошибка)."""
    out = css_hex(value)
    if out is None:
        raise MalformedError("palette color is empty: %r" % (value,))
    return out


class Theme:
    """Тема документа: палитра + пара шрифтов."""

    __slots__ = ("name", "palette", "major_font", "minor_font")

    def __init__(self, name="microooxml", palette=None,
                 major_font=DEFAULT_MAJOR_FONT, minor_font=DEFAULT_MINOR_FONT):
        self.name = name
        self.palette = dict(DEFAULT_PALETTE)
        if palette:
            for slot, colour in palette.items():
                if slot not in DEFAULT_PALETTE:
                    raise MalformedError("unknown theme slot: %r" % slot)
                self.palette[slot] = to_srgb(colour)
        self.major_font = major_font
        self.minor_font = minor_font

    def color(self, slot):
        """Цвет слота палитры в виде 'RRGGBB'."""
        if slot not in self.palette:
            raise MalformedError("unknown theme slot: %r" % slot)
        return self.palette[slot]


def parse_theme(attrs, budget, strict=False):
    """Атрибуты элемента <theme> -> Theme.

    Понимает слоты палитры (`accent1`, `dk1`, …), `major-font`, `minor-font`,
    `name`. Неизвестный атрибут: при strict — MalformedError, иначе игнор
    (щадящий режим, §5.5 плана)."""
    budget.stress(1)
    palette, major, minor, name = {}, DEFAULT_MAJOR_FONT, DEFAULT_MINOR_FONT, \
        "microooxml"
    for key, value in (attrs or {}).items():
        budget.stress(1)
        k = key.strip().lower()
        if k in DEFAULT_PALETTE:
            palette[k] = value
        elif k == "major-font":
            major = value
        elif k == "minor-font":
            minor = value
        elif k == "name":
            name = value
        elif strict:
            raise MalformedError("unknown <theme> attribute: %r" % key)
    return Theme(name, palette, major, minor)


def _font_scheme(major, minor):
    def block(tag, face):
        return ('<a:%s><a:latin typeface="%s"/><a:ea typeface=""/>'
                '<a:cs typeface=""/></a:%s>' % (tag, face, tag))
    return ('<a:fontScheme name="%s">%s%s</a:fontScheme>'
            % ("office", block("majorFont", major), block("minorFont", minor)))


def _fmt_scheme():
    """Схема форматирования: обязательна по схеме OOXML.

    `phClr` = placeholder colour: сюда подставится цвет, которым вызывающий
    заливает фигуру. Три уровня (тонкий/обычный/выразительный) — минимально
    корректные; выразительность добавим вместе с градиентами и тенями."""
    solid = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    fills = "<a:fillStyleLst>%s</a:fillStyleLst>" % (solid * 3)
    # Порядок внутри <a:ln> задан схемой: заливка -> штрих -> тип соединения.
    lines = "<a:lnStyleLst>%s</a:lnStyleLst>" % "".join(
        '<a:ln w="%d" cap="flat" cmpd="sng" algn="ctr">%s'
        '<a:prstDash val="solid"/><a:miter lim="800000"/></a:ln>' % (w, solid)
        for w in (6350, 12700, 19050))          # 0.5pt / 1pt / 1.5pt в EMU
    effects = "<a:effectStyleLst>%s</a:effectStyleLst>" % (
        "<a:effectStyle><a:effectLst/></a:effectStyle>" * 3)
    bg = "<a:bgFillStyleLst>%s</a:bgFillStyleLst>" % (solid * 3)
    return ('<a:fmtScheme name="office">%s%s%s%s</a:fmtScheme>'
            % (fills, lines, effects, bg))


def theme_xml(theme=None):
    """Theme -> содержимое theme1.xml (строка)."""
    t = theme or Theme()
    slots = "".join('<a:%s><a:srgbClr val="%s"/></a:%s>'
                    % (s, t.palette[s], s) for s in _SLOTS)
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<a:theme xmlns:a="%s" name="%s">'
            '<a:themeElements>'
            '<a:clrScheme name="office">%s</a:clrScheme>'
            '%s%s'
            '</a:themeElements>'
            '<a:objectDefaults/><a:extraClrSchemeLst/>'
            '</a:theme>'
            % (_A_NS, t.name, slots,
               _font_scheme(t.major_font, t.minor_font), _fmt_scheme()))


def add_theme(pkg, theme=None, root="ppt", n=1):
    """Положить тему в пакет и вернуть (имя части, короткий тип отношения).
    Отношение вешает вызывающий: у pptx на мастер, у docx/xlsx на документ."""
    path, ct, rt = part_spec("theme", n=n, root=root)
    pkg.add_part(path, ct, theme_xml(theme))
    return path, rt


# Имена слотов в WordprocessingML ОТЛИЧАЮТСЯ от имён внутри темы: там `dark1`,
# а не `dk1`, и `hyperlink`, а не `hlink` (перечень задан типом ST_ThemeColor).
_WML_SLOT = {
    "dk1": "dark1", "lt1": "light1", "dk2": "dark2", "lt2": "light2",
    "hlink": "hyperlink", "folHlink": "followedHyperlink",
    "accent1": "accent1", "accent2": "accent2", "accent3": "accent3",
    "accent4": "accent4", "accent5": "accent5", "accent6": "accent6",
}


def wml_color_attrs(theme, slot):
    """Атрибуты цвета для WML: РАЗРЕШЁННОЕ значение + ссылка на тему.

    Ловушка, пойманная на живых читателях. В схеме WML у `w:color` атрибут
    `w:val` ОБЯЗАТЕЛЕН. Если написать только `w:themeColor`, Word додумает цвет
    по теме, а строгий читатель прочтёт «auto» и покрасит в чёрный.
    Сам Word пишет ОБА: <w:color w:val="943634" w:themeColor="accent2"/>.

    Так и делаем: `val` — чтобы цвет увидели все; `themeColor` — чтобы смена
    темы перекрашивала документ. Пояс и подтяжки.
    """
    t = theme or Theme()
    if slot not in _WML_SLOT:
        raise MalformedError("unknown theme slot for WML: %r" % slot)
    return 'w:val="%s" w:themeColor="%s"' % (t.color(slot), _WML_SLOT[slot])

# ---- ooxml_draw ----
_A = NS["a"]      # пространство DrawingML — из общего словаря ooxml_xml

EMU_PER_MM = 36000
EMU_PER_INCH = 914400


def emu(pt):
    """Пункты -> EMU. Округляем к ближайшему: доли EMU не существует."""
    return int(round(float(pt) * EMU_PER_PT))


def deg60k(degrees):
    """Градусы -> 1/60000 градуса, нормализовано в [0, 360)."""
    return int(round((float(degrees) % 360.0) * 60000))


def pct1k(fraction):
    """Доля -> 1/1000 процента (100% = 100000).

    Потолка тут НЕТ: межстрочный интервал бывает 150% (=150000). Ограничение
    сверху нужно только прозрачности — её зажимает _alpha()."""
    v = int(round(float(fraction) * 100000))
    return max(0, v)


def _alpha(fraction):
    """Прозрачность: доля 0..1 -> 0..100000, с потолком."""
    return max(0, min(100000, int(round(float(fraction) * 100000))))


# --------------------------------------------------------------------------
# Цвет: либо абсолютный srgb, либо ССЫЛКА на слот темы. Ссылка позволяет теме
# перекрашивать документ; в DrawingML (в отличие от WML) ссылка самодостаточна —
# отдельного «разрешённого значения» рядом класть не нужно и некуда.
# --------------------------------------------------------------------------
def _norm_hex(rrggbb, alpha):
    """Нормализовать hex-цвет к (6-hex, alpha). Понимает #RRGGBB, RRGGBB,
    #RRGGBBAA (альфа из 8-й пары перекрывает), #RGB. srgbClr требует РОВНО 6 hex
    (PowerPoint отвергает 8-символьный val и удаляет фигуру)."""
    s = str(rrggbb).lstrip("#").strip()
    if any(c not in "0123456789abcdefABCDEF" for c in s):
        raise MalformedError("bad hex color: %r" % rrggbb)
    if len(s) == 8:                          # RRGGBBAA — вытащить альфу
        aa = int(s[6:8], 16)
        if alpha is None:
            alpha = aa / 255.0
        s = s[:6]
    elif len(s) == 3:                        # RGB -> RRGGBB
        s = s[0] * 2 + s[1] * 2 + s[2] * 2
    if len(s) != 6 or any(c not in "0123456789abcdefABCDEF" for c in s):
        raise MalformedError("bad hex color: %r" % rrggbb)
    return s.upper(), alpha


def srgb(rrggbb, alpha=None):
    """Абсолютный цвет. alpha — доля 0..1 (None = непрозрачный). Принимает
    #RRGGBB / RRGGBB / #RRGGBBAA / #RGB — нормализует к валидным 6 hex."""
    hexv, alpha = _norm_hex(rrggbb, alpha)
    inner = "" if alpha is None else '<a:alpha val="%d"/>' % _alpha(alpha)
    return '<a:srgbClr val="%s">%s</a:srgbClr>' % (hexv, inner) \
        if inner else '<a:srgbClr val="%s"/>' % hexv


def scheme(slot, alpha=None):
    """Ссылка на слот темы: accent1..6, dk1/2, lt1/2, hlink, folHlink."""
    inner = "" if alpha is None else '<a:alpha val="%d"/>' % _alpha(alpha)
    return '<a:schemeClr val="%s">%s</a:schemeClr>' % (slot, inner) \
        if inner else '<a:schemeClr val="%s"/>' % slot


def _ooxml_color(spec, alpha=None):
    """spec: 'RRGGBB' | '#RRGGBB' | ('scheme', 'accent1') | готовый XML.

    Своё имя (не _color): _color из render_svg2pdf — ДРУГАЯ (цвет SVG ->
    RGB 0..1); в собранном microviz побеждала последняя."""
    if isinstance(spec, tuple) and len(spec) == 2 and spec[0] == "scheme":
        return scheme(spec[1], alpha)
    s = str(spec)
    if s.startswith("<a:"):
        return s
    return srgb(s.lstrip("#"), alpha)


# --------------------------------------------------------------------------
# Заливки
# --------------------------------------------------------------------------
def fill_none():
    return "<a:noFill/>"


def fill_solid(color, alpha=None):
    return "<a:solidFill>%s</a:solidFill>" % _ooxml_color(color, alpha)


def fill_gradient(stops, angle_deg=90.0, *, budget):
    """Линейный градиент. stops: [(позиция 0..1, цвет), ...], минимум два.

    Соответствие с CSS: у `linear-gradient` угол 0deg направлен ВВЕРХ, 90deg —
    вправо. В OOXML угол отсчитывается по часовой от оси +X (вправо). Значит
    ooxml = css - 90. Перевод делает вызывающий (backend), сюда приходят градусы
    OOXML-конвенции.
    """
    budget.stress(1)
    if not stops or len(stops) < 2:
        raise MalformedError("gradient needs at least two stops")
    parts = []
    for pos, colour in stops:
        budget.stress(1)              # каждый стоп — операция (§1)
        parts.append('<a:gs pos="%d">%s</a:gs>'
                     % (pct1k(pos), _ooxml_color(colour)))
    return ('<a:gradFill rotWithShape="1"><a:gsLst>%s</a:gsLst>'
            '<a:lin ang="%d" scaled="0"/></a:gradFill>'
            % ("".join(parts), deg60k(angle_deg)))


def css_angle_to_ooxml(css_deg):
    """CSS linear-gradient: 0deg вверх, 90deg вправо, 180deg вниз.
    OOXML a:lin ang: по часовой от оси +X (вправо). Значит сдвиг на -90."""
    return (float(css_deg) - 90.0) % 360.0


# --------------------------------------------------------------------------
# Обводка
# --------------------------------------------------------------------------
_DASH = {"solid": "solid", "dashed": "dash", "dotted": "sysDot",
         "dashdot": "dashDot", "none": None}


# CT_LineProperties. Child choices are mutually exclusive within each slot.
_LINE_SLOTS = (
    ("noFill", "solidFill", "gradFill", "pattFill"),
    ("prstDash", "custDash"),
    ("round", "bevel", "miter"),
    ("headEnd",), ("tailEnd",), ("extLst",),
)
_LINE_RANK = {name: i for i, group in enumerate(_LINE_SLOTS) for name in group}
_LINE_ATTRS = {"width": "w", "cap": "cap", "compound": "cmpd", "alignment": "algn"}
_LINE_ENDS = {side + "_" + prop: (side + "End", attr)
              for side in ("head", "tail")
              for prop, attr in (("end", "type"), ("width", "w"), ("length", "len"))}
_LINE_VALUES = {
    "compound": ("sng", "dbl", "thickThin", "thinThick", "tri"),
    "alignment": ("ctr", "in"),
    "cap": ("flat", "rnd", "sq"),
    "join": _LINE_SLOTS[2],
    "dash": ("solid", "dot", "dash", "lgDash", "dashDot", "lgDashDot",
             "lgDashDotDot", "sysDash", "sysDot", "sysDashDot", "sysDashDotDot"),
    "fill": ("solidFill", "noFill"),
}
_LINE_VALUES.update({
    name: ("none", "triangle", "stealth", "diamond", "oval", "arrow")
    if attr == "type" else ("sm", "med", "lg")
    for name, (_, attr) in _LINE_ENDS.items()
})


def _line_set(node, key, value):
    if value is None:
        node.attrs = [(k, v) for k, v in node.attrs if k != key]
    else:
        node.set(key, xml_attr(str(value)))


def _line_child(parent, name):
    tag = parent.qualified_name(_A, name, "a")
    child = XmlNode("elem", tag, self_closing=True)
    child.parent = parent
    parent.self_closing = False
    parent.children.append(child)
    return child


def _line_choice(ln, slot, name):
    """Update a choice in place, retaining extension nodes and live references."""
    selected = None
    children = []
    for child in ln.children:
        if child.is_element() and child.matches(_A, child.local()) and child.local() in _LINE_SLOTS[slot]:
            if child.local() != name or selected is not None:
                child.parent = None
                continue
            selected = child
        children.append(child)
    ln.children = children
    if name and selected is None:
        selected = _line_child(ln, name)
    return selected


def _line_order(ln):
    # Repair the order of known children without moving comments or foreign nodes.
    positions = [i for i, n in enumerate(ln.children)
                 if n.is_element() and n.ns() == _A and n.local() in _LINE_RANK]
    ordered = sorted((ln.children[i] for i in positions), key=lambda n: _LINE_RANK[n.local()])
    for i, child in zip(positions, ordered):
        ln.children[i] = child


def _line_percent(value, key):
    if type(value) not in (int, float) or not 0 <= value <= 2147483647 / 100000:
        raise MalformedError(key + " requires a finite nonnegative ratio up to 21474.83647")
    return round(value * 100000)


def _line_value(key, value, budget):
    budget.stress(1)
    if key not in _LINE_VALUES and key not in ("width", "custom_dash", "miter_limit"):
        raise UnsupportedError("unknown line property: " + key)
    if value is None:
        return None
    if key in _LINE_VALUES:
        if value not in _LINE_VALUES[key]:
            raise UnsupportedError(key + " must be one of " + ", ".join(_LINE_VALUES[key]))
    elif key == "width":
        if type(value) is not int or not 0 <= value <= 20116800:
            raise MalformedError("line width must be 0..20116800 EMU")
    elif key == "miter_limit":
        value = _line_percent(value, key)
        if value < 100000:
            raise MalformedError("miter_limit must be at least 1")
    elif key == "custom_dash":
        if not isinstance(value, (tuple, list)) or not value:
            raise MalformedError("custom_dash requires a list of pairs such as [(2, 1)]")
        pairs = []
        for pair in value:
            budget.stress(1)
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise MalformedError("custom_dash needs (dash, space) pairs")
            d, gap = (_line_percent(v, key) for v in pair)
            if not d and not gap:
                raise MalformedError("custom_dash needs a positive dash or gap per pair")
            pairs.append((d, gap))
        return pairs
    return value


def drawing_line_value(ln, key):
    """Read an explicit attribute without materializing a theme default."""
    if ln is None:
        return None
    if key in _LINE_ATTRS:
        return ln.get(_LINE_ATTRS[key])
    if key == "join":
        return next((tag for tag in _LINE_SLOTS[2] if ln.first_ns(_A, tag) is not None), None)
    tag, attr = _LINE_ENDS[key]
    end = ln.first_ns(_A, tag)
    return end.get(attr) if end is not None else None


def set_drawing_line_color(ln, tag, value):
    """Change the color base while retaining its alpha and other transforms."""
    paint = ln.first_ns(_A, "solidFill")
    color = paint.first_element()
    if color is None:
        color = _line_child(paint, tag)
    elif not color.matches(_A, tag):
        color.tag = paint.qualified_name(_A, tag, "a")
        color.attrs = [(k, v) for k, v in color.attrs if k.startswith("xmlns") or ":" in k]
        color.clear_ns_cache()
    _line_set(color, "val", value)


def edit_drawing_line(ln, key, value, *, budget):
    """Edit a local declaration. Return a detached line if the owner lacks one."""
    budget = budget_or_new(budget)
    budget.stress(1)
    if ln is not None:
        budget.stress(len(ln.children))
    if not isinstance(key, str):
        raise MalformedError("line property must be a name such as 'width' or 'dash'")
    if key in ("head", "tail") and value is None:
        if ln is not None:
            _line_choice(ln, _LINE_RANK[key + "End"], None)
            _line_order(ln)
        return ln
    value = _line_value(key, value, budget)
    if ln is None:
        if value is None:
            return None
        ln = XmlNode("elem", "a:ln", [("xmlns:a", _A)], self_closing=True)
    if key in _LINE_ATTRS:
        _line_set(ln, _LINE_ATTRS[key], value)
    elif key == "fill":
        _line_choice(ln, 0, value)
    elif key in ("dash", "custom_dash"):
        if value is None:
            _line_choice(ln, 1, None)
        elif key == "dash":
            _line_set(_line_choice(ln, 1, "prstDash"), "val", value)
        else:
            dash = _line_choice(ln, 1, "custDash")
            retained = []
            for child in dash.children:
                if child.is_element() and child.matches(_A, "ds"):
                    child.parent = None
                else:
                    retained.append(child)
            dash.children = retained
            for d, gap in value:
                pair = _line_child(dash, "ds")
                pair.set("d", str(d))
                pair.set("sp", str(gap))
    elif key == "join":
        _line_choice(ln, 2, value)
    elif key == "miter_limit":
        join = ln.first_ns(_A, "miter") if value is None else _line_choice(ln, 2, "miter")
        if join is not None:
            _line_set(join, "lim", value)
    else:
        tag, attr = _LINE_ENDS[key]
        end = ln.first_ns(_A, tag)
        if end is None and value is not None:
            end = _line_child(ln, tag)
        if end is not None:
            _line_set(end, attr, value)
            if not end.children and not any(not k.startswith("xmlns") for k, _ in end.attrs):
                _line_choice(ln, _LINE_RANK[tag], None)
    _line_order(ln)
    return ln


def line(width_pt=1.0, color="000000", dash="solid", alpha=None, *,
         cap="flat", compound="sng", alignment="ctr", join="miter",
         custom_dash=None, budget=None):
    """Create a line using the same DrawingML choices as the live editor."""
    budget = budget_or_new(budget)
    budget.stress(1)
    if dash == "none" or width_pt <= 0:
        return line_none()
    if custom_dash is not None and dash != "solid":
        raise UnsupportedError("choose a preset dash or custom_dash")
    ln = edit_drawing_line(None, "width", emu(width_pt), budget=budget)
    for key, value in (("cap", cap), ("compound", compound), ("alignment", alignment),
                       ("fill", "solidFill"), ("join", join)):
        edit_drawing_line(ln, key, value, budget=budget)
    if custom_dash is not None:
        edit_drawing_line(ln, "custom_dash", custom_dash, budget=budget)
    else:
        edit_drawing_line(ln, "dash", _DASH.get(dash, dash), budget=budget)
    if join == "miter":
        edit_drawing_line(ln, "miter_limit", 8, budget=budget)
    paint = ln.first_ns(_A, "solidFill")
    paint.self_closing = False
    paint.children.append(XmlNode("raw", text=_ooxml_color(color, alpha)))
    # Generated fragments inherit the a namespace from the containing part.
    ln.attrs = [(k, v) for k, v in ln.attrs if k != "xmlns:a"]
    return serialize(ln)


def drawing_line_from_border(raw, node, flow, strict):
    """CSS border shared by presentation shapes and Word drawings."""
    if raw:
        try:
            border = css_border(raw, flow.budget)
            if border:
                width, kind, color = border
                return line(width, color or "000000", "solid" if kind == "double" else kind,
                            compound="dbl" if kind == "double" else "sng", budget=flow.budget)
        except (MalformedError, UnsupportedError) as exc:
            if strict:
                raise
            flow.ignored(node, "style border: %s" % exc)
    return line_none()


def line_none():
    return '<a:ln><a:noFill/></a:ln>'


# --------------------------------------------------------------------------
# Эффекты: внешняя тень (CSS box-shadow)
# --------------------------------------------------------------------------
def shadow(dx_pt=3.0, dy_pt=3.0, blur_pt=5.0, color="000000", alpha=0.4):
    """Внешняя тень. CSS даёт смещение (dx, dy); OOXML — расстояние и угол."""
    dist = math.hypot(float(dx_pt), float(dy_pt))
    direction = math.degrees(math.atan2(float(dy_pt), float(dx_pt)))
    return ('<a:effectLst><a:outerShdw blurRad="%d" dist="%d" dir="%d" '
            'rotWithShape="0">%s</a:outerShdw></a:effectLst>'
            % (emu(blur_pt), emu(dist), deg60k(direction),
               _ooxml_color(color, alpha)))


def effects_none():
    return "<a:effectLst/>"


# --------------------------------------------------------------------------
# Геометрия и трансформация
# --------------------------------------------------------------------------
def xfrm(x_pt, y_pt, w_pt, h_pt, rot_deg=0.0, flip_h=False, flip_v=False):
    """Положение, размер, поворот (CSS transform: rotate)."""
    return xfrm_emu(emu(x_pt), emu(y_pt), emu(w_pt), emu(h_pt), rot_deg, flip_h, flip_v)


def xfrm_emu(x, y, w, h, rot_deg=0.0, flip_h=False, flip_v=False):
    """Трансформация в исходных целых единицах Office."""
    attrs = ""
    if rot_deg:
        attrs += ' rot="%d"' % deg60k(rot_deg)
    if flip_h:
        attrs += ' flipH="1"'
    if flip_v:
        attrs += ' flipV="1"'
    return ('<a:xfrm%s><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            % (attrs, x, y, w, h))


def prst_geom(preset="rect", adjust=None):
    """Автофигура по ИМЕНИ пресета. Геометрию рисует получатель — таблица
    геометрии нужна только для чтения, но не для записи."""
    if adjust is None:
        return '<a:prstGeom prst="%s"><a:avLst/></a:prstGeom>' % preset
    gds = "".join('<a:gd name="%s" fmla="val %d"/>' % (xml_attr(k), v)
                  for k, v in adjust.items())
    return '<a:prstGeom prst="%s"><a:avLst>%s</a:avLst></a:prstGeom>' % (preset, gds)


def radius_to_adj(radius_pt, w_pt, h_pt):
    """CSS border-radius -> параметр adj у roundRect.

    У roundRect радиус = adj/100000 * min(ширина, высота); adj=50000 даёт
    полностью скруглённые торцы. Больше 50000 не бывает."""
    m = min(float(w_pt), float(h_pt))
    if m <= 0:
        raise MalformedError("bad shape size")
    return max(0, min(50000, int(round(float(radius_pt) / m * 100000))))


def custom_geom(path_d, w_pt, h_pt):
    """Произвольная геометрия из SVG-подобного пути (M/L/C/Z, координаты в pt).
    Для сложных форм проще вставить SVG картинкой — см. picture()."""
    scale = 1.0
    cmds, i = [], 0
    tokens = path_d.replace(",", " ").split()
    while i < len(tokens):
        c = tokens[i]
        if c in ("M", "L"):
            x, y = float(tokens[i + 1]) * scale, float(tokens[i + 2]) * scale
            tag = "moveTo" if c == "M" else "lnTo"
            cmds.append('<a:%s><a:pt x="%d" y="%d"/></a:%s>'
                        % (tag, emu(x), emu(y), tag))
            i += 3
        elif c == "C":
            pts = [float(t) * scale for t in tokens[i + 1:i + 7]]
            cmds.append('<a:cubicBezTo>%s</a:cubicBezTo>' % "".join(
                '<a:pt x="%d" y="%d"/>' % (emu(pts[k]), emu(pts[k + 1]))
                for k in (0, 2, 4)))
            i += 7
        elif c == "Z":
            cmds.append("<a:close/>")
            i += 1
        else:
            raise UnsupportedError("unsupported path command: %r" % c)
    return ('<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/>'
            '<a:rect l="0" t="0" r="r" b="b"/><a:pathLst>'
            '<a:path w="%d" h="%d">%s</a:path></a:pathLst></a:custGeom>'
            % (emu(w_pt), emu(h_pt), "".join(cmds)))


# --------------------------------------------------------------------------
# Текст внутри фигуры
# --------------------------------------------------------------------------
_ALIGN = {"left": "l", "center": "ctr", "right": "r", "justify": "just"}
_ANCHOR = {"top": "t", "middle": "ctr", "bottom": "b"}



def text_body(paragraphs, anchor="middle", wrap=True, *, budget):
    """Тело текста фигуры. paragraphs: список dict:

        {"runs": [{"text":..., "size":18, "bold":False, "italic":False,
                   "underline":False, "strike":False,
                   "color":"FFFFFF"|("scheme","lt1"),
                   "font":"+mn-lt"|"Georgia", "spacing":0.0}],
         "align":"center", "line_height":1.5,
         "margin_left": pt, "margin_right": pt, "indent": pt (первая
         строка, отрицательный — висячий), "space_before": pt,
         "space_after": pt, "autonum": номер первого пункта (нумерованный
         список: a:buAutoNum), "bullet": False (не пункт: a:buNone)}
    """
    budget.stress(1)
    if anchor is None:
        # Геометрию текста заполнителя определяют макет и образец.
        head = '<a:bodyPr/><a:lstStyle/>'
    else:
        if anchor not in _ANCHOR:
            raise MalformedError("bad vertical-align: %r" % anchor)
        head = ('<a:bodyPr anchor="%s" wrap="%s" rtlCol="0"><a:normAutofit/>'
                '</a:bodyPr><a:lstStyle/>'
                % (_ANCHOR[anchor], "square" if wrap else "none"))
    if not paragraphs:
        # PowerPoint отвергает пустой <a:p/> без свойств конца абзаца и УДАЛЯЕТ
        # фигуру при открытии. endParaRPr делает пустой абзац валидным для Office
        # (LibreOffice прощает и без него, PowerPoint — нет).
        return head + "<a:p><a:endParaRPr/></a:p>"

    out = []
    for para in paragraphs:
        budget.stress(1)
        attrs, inner = "", ""
        # CT_TextParagraphProperties: атрибуты marL, marR, lvl, indent, algn
        for key, attr in (("margin_left", "marL"), ("margin_right", "marR")):
            if para.get(key) is not None:
                attrs += ' %s="%d"' % (attr, emu(max(0.0, para[key])))
        level = para.get("level")
        if level:
            attrs += ' lvl="%d"' % int(level)      # уровень маркированного списка
        if para.get("indent") is not None:
            attrs += ' indent="%d"' % emu(para["indent"])
        align = para.get("align")
        if align:
            if align not in _ALIGN:
                raise MalformedError("bad text-align: %r" % align)
            attrs += ' algn="%s"' % _ALIGN[align]
        lh = para.get("line_height")
        if lh:
            inner = '<a:lnSpc><a:spcPct val="%d"/></a:lnSpc>' % pct1k(float(lh))
        # порядок внутри a:pPr задан схемой: lnSpc, spcBef, spcAft, … буллит
        for key, tag in (("space_before", "spcBef"), ("space_after", "spcAft")):
            if para.get(key) is not None:
                inner += ('<a:%s><a:spcPts val="%d"/></a:%s>'
                          % (tag, int(round(max(0.0, para[key]) * 100)), tag))
        if para.get("autonum") is not None:
            start = int(para["autonum"])
            inner += ('<a:buAutoNum type="arabicPeriod"%s/>'
                      % (' startAt="%d"' % start if start != 1 else ""))
        elif para.get("bullet") is False:
            inner += "<a:buNone/>"                 # абзац, а не пункт списка
        ppr = ("<a:pPr%s>%s</a:pPr>" % (attrs, inner)) if (attrs or inner) else ""

        runs = []
        for run in para.get("runs", ()):
            if run.get("break"):                       # перенос строки -> a:br
                runs.append("<a:br/>")
                continue
            text = run.get("text", "")
            budget.stress(1)
            budget.stress(len(text) >> 6)    # объём текста не бесплатен
            rpr = ['lang="ru-RU"']
            size = run.get("size", 18)
            if size is not None:
                try:
                    size_pt = float(size)
                except (TypeError, ValueError):
                    raise MalformedError("bad font size: %r" % size)
                rpr.append('sz="%d"' % int(round(size_pt * 100)))
            for key, attr, on, off in (("bold", "b", "1", "0"), ("italic", "i", "1", "0"),
                                       ("underline", "u", "sng", "none"), ("strike", "strike", "sngStrike", "noStrike")):
                if key in run:
                    rpr.append('%s="%s"' % (attr, on if run[key] else off))
            spc = run.get("spacing")
            if spc is not None:
                rpr.append('spc="%d"' % int(round(float(spc) * 100)))
            body = ""
            if run.get("color") is not None:
                body += fill_solid(run["color"])
            font = run.get("font")
            if font:
                # имя из пользовательского CSS — ЭКРАНИРОВАТЬ (кавычка или &
                # в имени ломали XML документа)
                body += '<a:latin typeface="%s"/>' % xml_attr(font)
            if run.get("link_id"):
                body += '<a:hlinkClick r:id="%s"/>' % xml_attr(run["link_id"])
            runs.append('<a:r><a:rPr %s>%s</a:rPr><a:t>%s</a:t></a:r>'
                        % (" ".join(rpr), body, xml_escape(text)))
        out.append("<a:p>%s%s</a:p>" % (ppr, "".join(runs)))
    return head + "".join(out)


# --------------------------------------------------------------------------
# Обёртки: фигура, картинка, группа, контейнер-рамка
# Префикс задаёт формат: "p" (pptx), "xdr" (xlsx).
# --------------------------------------------------------------------------
def shape(prefix, sid, name, geometry, transform, fill=None, stroke=None,
          effects=None, body=None, *, budget):
    """Фигура: геометрия + трансформация + заливка + обводка + эффекты + текст."""
    budget.stress(1)
    p = prefix
    sp_pr = (transform + geometry + (fill or "") + (stroke or "")
             + (effects or ""))
    if p == "wps":
        if body is not None:
            raise UnsupportedError("Word shapes with text require a wps:txbx container")
        return ('<wps:wsp><wps:cNvPr id="%d" name="%s"/><wps:cNvSpPr/>'
                '<wps:spPr>%s</wps:spPr><wps:bodyPr/></wps:wsp>' % (sid, xml_attr(name), sp_pr))
    tx = (body if body is not None
          else "<a:bodyPr/><a:lstStyle/><a:p><a:endParaRPr/></a:p>")
    return ('<{p}:sp><{p}:nvSpPr><{p}:cNvPr id="{id}" name="{nm}"/>'
            '<{p}:cNvSpPr/>{nv}</{p}:nvSpPr>'
            '<{p}:spPr>{spPr}</{p}:spPr>'
            '<{p}:txBody>{tx}</{p}:txBody></{p}:sp>'
            .format(p=p, id=sid, nm=xml_attr(name), spPr=sp_pr, tx=tx, nv="<p:nvPr/>" if p == "p" else ""))


CONNECTOR_PRESETS = {
    "straight": ("line", "straightConnector1"),
    "elbow": ("bentConnector3", "bentConnector2", "bentConnector4", "bentConnector5"),
    "curve": ("curvedConnector3", "curvedConnector2", "curvedConnector4", "curvedConnector5"),
}


def connector(prefix, sid, name, preset, begin, end, *, start_site=None,
              end_site=None, adjust=None, stroke=None, budget):
    """Соединитель в локальных EMU. Сайт — пара (id фигуры, индекс точки)."""
    budget.stress(1)
    if prefix not in ("p", "xdr", "wps"):
        raise UnsupportedError("unsupported connector container: %r" % prefix)
    if not any(preset in family for family in CONNECTOR_PRESETS.values()):
        raise UnsupportedError("unsupported connector preset: %r" % preset)
    bx, by = begin
    ex, ey = end
    transform = xfrm_emu(min(bx, ex), min(by, ey), abs(ex - bx), abs(ey - by),
                         flip_h=bx > ex, flip_v=by > ey)
    sites = ""
    for tag, site in (("stCxn", start_site), ("endCxn", end_site)):
        if site is not None:
            shape_id, index = site
            if type(shape_id) is not int or type(index) is not int or min(shape_id, index) < 0:
                raise MalformedError("invalid connection site: %r" % (site,))
            sites += '<a:%s id="%d" idx="%d"/>' % (tag, shape_id, index)
    identity = '<%s:cNvPr id="%d" name="%s"/>' % (prefix, sid, xml_attr(name))
    props = transform + prst_geom(preset, adjust) + (stroke or "")
    style = ('<{p}:style><a:lnRef idx="2"><a:schemeClr val="accent1"/></a:lnRef>'
             '<a:fillRef idx="0"><a:schemeClr val="accent1"/></a:fillRef>'
             '<a:effectRef idx="0"><a:schemeClr val="accent1"/></a:effectRef>'
             '<a:fontRef idx="minor"><a:schemeClr val="tx1"/></a:fontRef></{p}:style>'
             .format(p=prefix))
    if prefix == "wps":
        return ('<wps:wsp>%s<wps:cNvCnPr>%s</wps:cNvCnPr><wps:spPr>%s</wps:spPr>'
                '%s<wps:bodyPr/></wps:wsp>' % (identity, sites, props, style))
    return ('<{p}:cxnSp><{p}:nvCxnSpPr>{identity}<{p}:cNvCxnSpPr>{sites}'
            '</{p}:cNvCxnSpPr>{nv}</{p}:nvCxnSpPr><{p}:spPr>{props}</{p}:spPr>'
            '{style}</{p}:cxnSp>').format(p=prefix, identity=identity, sites=sites,
                                         nv="<p:nvPr/>" if prefix == "p" else "",
                                         props=props, style=style)


def picture_blip(rid, svg_rid=None):
    if svg_rid:
        return ('<a:blip r:embed="%s"><a:extLst><a:ext uri="{96DAC541-7B7A-'
                '43D3-8B79-37D633B846F1}"><asvg:svgBlip xmlns:asvg="%s" '
                'r:embed="%s"/></a:ext></a:extLst></a:blip>' % (rid, NS["asvg"], svg_rid))
    return '<a:blip r:embed="%s"/>' % rid


def picture(prefix, sid, name, transform, rid, svg_rid=None, geometry=None,
            no_nvpr=False, *, budget):
    """Картинка-блоб. svg_rid — векторный вариант рядом с растровым (Office 2016+).

    prefix: 'p' для pptx (<p:pic> прямо на слайде, с <p:nvPr/>), 'pic' для
    docx/xlsx (<pic:pic> внутри a:graphicData, без nvPr — no_nvpr=True)."""
    budget.stress(1)
    p = prefix
    blip = picture_blip(rid, svg_rid)
    geom = geometry or prst_geom("rect")
    nvpr = "" if no_nvpr else "<{p}:nvPr/>".format(p=p)
    return ('<{p}:pic><{p}:nvPicPr><{p}:cNvPr id="{id}" name="{nm}"/>'
            '<{p}:cNvPicPr/>{nvpr}</{p}:nvPicPr>'
            '<{p}:blipFill>{blip}<a:stretch><a:fillRect/></a:stretch></{p}:blipFill>'
            '<{p}:spPr>{xf}{geom}</{p}:spPr></{p}:pic>'
            .format(p=p, id=sid, nm=xml_escape(name), blip=blip, xf=transform,
                    geom=geom, nvpr=nvpr))


def group(prefix, sid, name, transform, children, budget):
    """Группа фигур. Вложенность жжётся эмерджентно (§15 канона).

    ВАЖНО про учёт вложенности. Python вычисляет аргументы ДО вызова, поэтому
    `group(..., [построить_детей()])` строит детей раньше, чем мы успели войти в
    `descend()` — и глубина не накапливается. Чтобы вложенность считалась честно,
    `children` можно передать ОТЛОЖЕННО, функцией без аргументов: тогда рекурсия
    происходит внутри descend/ascend и «группа в группе» дорожает экспоненциально.

        group(p, 1, "g", xf, lambda: [group(p, 2, "g2", xf2, lambda: [...])])

    Список тоже принимается (удобно для плоских случаев), но тогда вложенность
    обязан считать вызывающий обходчик.
    """
    budget.stress(1)
    budget.descend()
    try:
        kids = children() if callable(children) else children
        p = prefix
        # у группы к xfrm добавляется дочерняя система координат
        child_frame = transform.replace(
            "</a:xfrm>",
            transform[transform.index("<a:off"):transform.index("</a:xfrm>")]
            .replace("<a:off", "<a:chOff").replace("<a:ext", "<a:chExt")
            + "</a:xfrm>")
        inner = "".join(kids)
        return ('<{p}:grpSp><{p}:nvGrpSpPr><{p}:cNvPr id="{id}" name="{nm}"/>'
                '<{p}:cNvGrpSpPr/><{p}:nvPr/></{p}:nvGrpSpPr>'
                '<{p}:grpSpPr>{xf}</{p}:grpSpPr>{inner}</{p}:grpSp>'
                .format(p=p, id=sid, nm=xml_escape(name), xf=child_frame, inner=inner))
    finally:
        budget.ascend()


# URI видов содержимого рамки. Диаграмма объявлена заранее — это и есть задел
# (§9 плана): каркас готов, начинка появится отдельной работой.
GRAPHIC_URI = {
    "table": "http://schemas.openxmlformats.org/drawingml/2006/table",
    "chart": "http://schemas.openxmlformats.org/drawingml/2006/chart",
}


def graphic_frame(prefix, sid, name, transform, kind, payload, budget):
    """Контейнер для «не-фигурного» содержимого: таблица, диаграмма."""
    budget.stress(1)
    if kind not in GRAPHIC_URI:
        raise UnsupportedError("unsupported graphic frame kind: %r" % kind)
    p = prefix
    # graphicFrame хранит трансформацию в своём пространстве имён
    xf = transform.replace("<a:xfrm", "<%s:xfrm" % p).replace(
        "</a:xfrm>", "</%s:xfrm>" % p)
    return ('<{p}:graphicFrame><{p}:nvGraphicFramePr>'
            '<{p}:cNvPr id="{id}" name="{nm}"/><{p}:cNvGraphicFramePr/>'
            '{nv}</{p}:nvGraphicFramePr>{xf}'
            '<a:graphic><a:graphicData uri="{uri}">{payload}</a:graphicData>'
            '</a:graphic></{p}:graphicFrame>'
            .format(p=p, id=sid, nm=xml_escape(name), xf=xf,
                    uri=GRAPHIC_URI[kind], payload=payload, nv="" if p == "xdr" else "<%s:nvPr/>" % p))


def sp_tree(prefix, children, budget):
    """Корневое дерево фигур слайда/листа."""
    budget.stress(1)
    p = prefix
    return ('<{p}:spTree><{p}:nvGrpSpPr><{p}:cNvPr id="1" name=""/>'
            '<{p}:cNvGrpSpPr/><{p}:nvPr/></{p}:nvGrpSpPr>'
            '<{p}:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm>'
            '</{p}:grpSpPr>{inner}</{p}:spTree>'
            .format(p=p, inner="".join(children)))


# --------------------------------------------------------------------------
# Таблица DrawingML (a:tbl) — для слайда и как задел под docx/xlsx
# --------------------------------------------------------------------------
def table_grid(rows, col_widths_emu, row_heights_emu, budget):
    """Таблица a:tbl из строк ячеек.

    rows: список строк; ячейка — dict {"text": [runs], "rowspan":1, "colspan":1,
          "merged": False, "fill": None|цвет}. merged=True -> a:tc с hMerge/vMerge.
    col_widths_emu / row_heights_emu — габариты.
    """
    budget.stress(1)
    cols = "".join('<a:gridCol w="%d"/>' % w for w in col_widths_emu)
    out = ['<a:tbl><a:tblPr firstRow="1" bandRow="1">'
           '<a:tableStyleId>{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}'
           '</a:tableStyleId></a:tblPr>'
           '<a:tblGrid>%s</a:tblGrid>' % cols]
    for ri, row in enumerate(rows):
        budget.stress(1)
        h = row_heights_emu[ri] if ri < len(row_heights_emu) else 370840
        out.append('<a:tr h="%d">' % h)
        for cell in row:
            budget.stress(1)
            out.append(_table_cell(cell, budget=budget))
        out.append("</a:tr>")
    out.append("</a:tbl>")
    return "".join(out)


def _table_cell(cell, *, budget):
    budget.stress(1)
    span = ""
    if cell.get("colspan", 1) > 1:
        span += ' gridSpan="%d"' % cell["colspan"]
    if cell.get("rowspan", 1) > 1:
        span += ' rowSpan="%d"' % cell["rowspan"]
    if cell.get("merged"):
        # продолжение слияния: горизонтальное/вертикальное
        attr = span
        if cell.get("hmerge"):
            attr += ' hMerge="1"'
        if cell.get("vmerge"):
            attr += ' vMerge="1"'
        return ('<a:tc%s><a:txBody><a:bodyPr/><a:lstStyle/>'
                '<a:p><a:endParaRPr/></a:p></a:txBody>'
                '<a:tcPr/></a:tc>' % attr)
    paragraphs = cell.get("paragraphs")
    if paragraphs is None:
        paragraphs = [{"align": cell.get("align", "left"), "runs": cell.get("text") or []}]
    body = text_body(paragraphs, anchor=cell.get("anchor", "middle"), budget=budget)
    fill = ""
    if cell.get("fill"):
        fill = fill_solid(cell["fill"])
    tcpr = "<a:tcPr>%s</a:tcPr>" % fill if fill else "<a:tcPr/>"
    return ("<a:tc%s><a:txBody>%s</a:txBody>%s</a:tc>" % (span, body, tcpr))

# ---- ooxml_blob ----
# Расширение файла для media по MIME-типу. Только то, что реально бывает в
# документах; неизвестный тип -> ошибка (а не тихий .bin).
_MIME_EXT = {
    "image/jpeg": "jpeg", "image/jpg": "jpeg", "image/png": "png",
    "image/gif": "gif", "image/bmp": "bmp", "image/tiff": "tiff",
    "image/svg+xml": "svg", "image/x-emf": "emf", "image/x-wmf": "wmf",
    "image/emf": "emf", "image/wmf": "wmf",
}

# Подпись формата по первым байтам — когда type не указан у data: без MIME или
# у программного блоба. Растровые сигнатуры; SVG узнаём по '<'.
_MAGIC = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF87a", "gif"), (b"GIF89a", "gif"),
    (b"BM", "bmp"),
    (b"II*\x00", "tiff"), (b"MM\x00*", "tiff"),
    (b"\x01\x00\x00\x00", "emf"),
    (b"\xd7\xcd\xc6\x9a", "wmf"),
)


def _sniff_ext(data):
    """Определить расширение по сигнатуре. SVG — по началу текста."""
    for magic, ext in _MAGIC:
        if data.startswith(magic):
            return ext
    head = data[:256].removeprefix(b"\xef\xbb\xbf").lstrip()
    if head[:1] == b"<" and (b"<svg" in data[:512].lower()):
        return "svg"
    raise UnsupportedError("cannot determine image format from content")


def _decode_transport(text, encoding, budget):
    """Снять ТРАНСПОРТНУЮ обёртку: base85/base64 -> байты. Изображение не трогаем.

    Стресс списывается по длине ДО декода (§14): длинный блоб дорог сразу, а не
    после разворачивания в память."""
    budget.stress(1)
    enc = (encoding or "").strip().lower()
    budget.stress(1)
    budget.stress(len(text) >> 8)       # объём текста -> цена (§14)
    raw = "".join(text.split())                    # убрать переводы строк/пробелы
    try:
        if enc in ("base85", "b85", "ascii85"):
            data = base64.b85decode(raw)
        elif enc in ("base64", "b64", ""):
            data = base64.b64decode(raw, validate=True)
        else:
            raise UnsupportedError("unknown blob encoding: %r" % encoding)
    except (binascii.Error, ValueError):
        raise MalformedError("bad %s data in <blob>" % (enc or "base64"))
    budget.charge(len(data))                   # живые байты -> кортизол (§16)
    budget.release(len(data))
    return data


def blob_to_bytes(text, type_=None, encoding=None, *, budget):
    """Содержимое <blob> -> (kind, data). kind — расширение для media.

    SVG кладётся как есть (это текст). Растр декодируется из транспорта.
    """
    budget.stress(1)
    mime = (type_ or "").strip().lower()
    if mime == "image/svg+xml" or (mime == "" and encoding is None
                                    and text.lstrip()[:1] == "<"):
        budget.stress(1)
        budget.stress(len(text) >> 8)
        data = text.strip().encode("utf-8")
        return "svg", data
    data = _decode_transport(text, encoding, budget)
    if mime in _MIME_EXT:
        return _MIME_EXT[mime], data
    return _sniff_ext(data), data


def parse_data_uri(uri, budget):
    """data:image/png;base64,.... -> (kind, data). Форму ЛЛМ знает наизусть."""
    budget.stress(1)
    if not uri.startswith("data:"):
        raise MalformedError("not a data URI")
    header, _, payload = uri[5:].partition(",")
    if not _:
        raise MalformedError("malformed data URI")
    mime, is_b64 = header, False
    if ";" in header:
        mime, param = header.split(";", 1)
        is_b64 = "base64" in param
    mime = mime.strip().lower()
    if mime == "image/svg+xml" and not is_b64:
        budget.stress(1)
        budget.stress(len(payload) >> 8)
        # проценты в svg-data (%20, %3C…) — свой разбор, без urllib
        return "svg", percent_decode(payload).encode("utf-8")
    data = _decode_transport(payload, "base64" if is_b64 else "base64", budget)
    if mime in _MIME_EXT:
        return _MIME_EXT[mime], data
    return _sniff_ext(data), data


def collect_blobs(root, budget, strict=False):
    """Обойти дерево, собрать все <blob> в реестр {id: (kind, data)}.

    Возвращает словарь по id. Блоб без id пропускается (strict -> ошибка):
    он недостижим по ссылке. Дубликаты id -> ошибка."""
    budget.stress(1)
    out = {}
    stack = [root]
    while stack:
        node = stack.pop()
        if not node.is_element():
            continue
        if node.tag == "blob":
            bid = node.attrs.get("id")
            if not bid:
                if strict:
                    raise MalformedError("<blob> without id is unreachable")
                continue
            if bid in out:
                raise MalformedError("duplicate blob id: %r" % bid)
            text = _raw_text(node)
            kind, data = blob_to_bytes(text, node.attrs.get("type"),
                                       node.attrs.get("encoding"), budget=budget)
            out[bid] = (kind, data)
        stack.extend(node.children)
    return out


def _raw_text(node):
    """Сырое содержимое raw-text элемента: один текстовый ребёнок (без декода)."""
    parts = []
    for c in node.children:
        if c.kind == "text" and c.text is not None:
            parts.append(c.text)
    return "".join(parts)


def resolve_image_ref(src, blobs, images=None, *, budget):
    """Ссылка <img src> -> (kind, data) | None.

    Формы src:
      'data:...'            инлайн data-URI
      '#id' | 'id'          ссылка на <blob> или программный images[id]
      '{picture:id}'        то же, что '#id' (алиас для программных картинок)

    images[id] принимает ОБА формата:
      bytes                 голые байты — формат определяется по сигнатуре
      ('png', bytes)        формат указан явно (страховка для нестандартных)

    Ничего не нашли -> None (вызывающий решает: пропустить или strict-ошибка)
    и запись MISSING_PART в канале документа (core_warn): прежде на месте
    картинки молча оставалась пустота."""
    budget.stress(1)
    if src is None:
        warnings_of(budget).add(MISSING_PART, None, "<img>",
                                "image without src: skipped")
        return None
    s = src.strip()
    try:
        if s.startswith("data:"):
            return parse_data_uri(s, budget)
        # {picture:id} -> id (алиас, единый механизм с #id)
        if s.startswith("{picture:") and s.endswith("}"):
            ref = s[len("{picture:"):-1].strip()
        else:
            ref = s.lstrip("#")
        if ref in blobs:
            return blobs[ref]
        if images:
            if src in images:
                return _image_spec(images[src], budget)
            if ref in images:
                return _image_spec(images[ref], budget)
    except (MalformedError, UnsupportedError) as exc:
        raise type(exc)("%s: %s" % (image_address(src), exc)) from exc
    warnings_of(budget).add(MISSING_PART, None, image_address(src),
                            "image not found: skipped")
    return None


def _image_spec(spec, budget):
    """Значение images[id] -> (kind, data). Принимает голые bytes (формат по
    сигнатуре) или кортеж (kind, data) с явным форматом."""
    budget.stress(1)
    if isinstance(spec, (bytes, bytearray)):
        data = bytes(spec)
        kind = _sniff_ext(data)          # формат по сигнатуре
        budget.stress(1)
        budget.stress(len(data) >> 8)
        return (kind, data)
    if isinstance(spec, (tuple, list)) and len(spec) == 2:
        kind, data = spec[0], spec[1]
        if not isinstance(data, (bytes, bytearray)):
            raise MalformedError("image data must be bytes")
        budget.stress(1)
        budget.stress(len(data) >> 8)
        return (str(kind).lower().lstrip("."), bytes(data))
    raise MalformedError("image spec must be bytes or (kind, bytes)")


def image_address(src):
    """Короткий адрес для диагностики, в том числе при встроенном data URI."""
    return "<img src=%r>" % src[:256] if src else "<img>"


def skip_office_picture(node, fmt, reason, budget):
    warnings_of(budget).add(MISSING_PART, fmt,
                            image_address(node.attrs.get("src")), reason)


def prepare_office_picture(node, spec, size_pt, budget):
    """Хранимый блоб и дополнительный SVG для DrawingML picture."""
    budget.stress(1)
    return prepare_picture_data(node.attrs.get("src"), spec, size_pt, node.attrs.get("svg", "raster"), budget)


def prepare_picture_data(source, spec, size_pt, mode, budget):
    """Prepare a visible raster and optional SVG original at the final placement size."""
    budget.stress(1)
    kind, data = spec
    address = image_address(source)
    if any(not math.isfinite(side) or side <= 0 for side in size_pt):
        raise MalformedError("%s: image width and height must be positive" % address)
    if mode not in ("raster", "vector"):
        raise MalformedError("%s: svg must be 'raster' or 'vector'" % address)
    if kind != "svg":
        if mode == "vector":
            raise MalformedError("%s: svg='vector' requires an SVG image" % address)
        return kind, data, None

    mi = host_library("microimg")
    if mi is None:
        raise UnsupportedError("%s: SVG rasterization is unavailable" % address)
    target = tuple(max(1, round(SVG_RASTER_DPI * (side / 72)))
                   for side in size_pt)
    img_org = MicroimgOrganism(budget, mi)
    with img_org.scope():
        try:
            source = data.decode("utf-8-sig")
            roots = parse(source, budget).elements()
            if len(roots) != 1 or roots[0].tag != "svg":
                raise MalformedError("the root element must be svg")
            del roots
        except (MalformedError, UnicodeDecodeError) as exc:
            raise MalformedError("%s: could not read SVG markup (%s)" % (address, exc)) from exc
        svg = svg_fit_viewport(source, target, budget)
        canvas = microimg_call(budget, mi, mi.render_svg, svg,
                               homeostasis=img_org, fit_max=max(target))
        if canvas is None:
            raise MalformedError("%s: could not rasterize SVG" % address)
        # Пока canvas и копия для энкодера одновременно живы, учтены обе.
        budget.charge(2 * len(canvas.data))
        png = microimg_call(budget, mi, mi.encode_png, canvas.to_frame(),
                            homeostasis=img_org)
        if png is None:
            raise MalformedError("%s: could not encode SVG as PNG" % address)
    return "png", png, data if mode == "vector" else None

# ---- ooxml_md ----
r"""Разбор <md>-таблицы со слияниями для xlsx/pptx/docx.

<md> — raw-text элемент: внутри markdown-таблица, теги не парсятся (это дал
токенизатор на этапе 4.5). Здесь мы разбираем ЕЁ СОДЕРЖИМОЕ в структуру ячеек
с учётом слияний — того, чего в обычном markdown нет.

СЛИЯНИЯ (осознанный диалект, см. план §6):
    ^   слить с ячейкой СВЕРХУ  (конвенция MultiMarkdown)
    <   слить с ячейкой СЛЕВА   (наше добавление: пустая ячейка в Excel обычна,
                                 поэтому colspan нельзя обозначать пустотой)
    \^  \<   литеральные символы
Якорь области слияния — верхняя левая ячейка; продолжения помечены ^/<.
Область ОБЯЗАНА быть прямоугольной, иначе MalformedError.

ФОРМУЛЫ И ТИП (для xlsx; pptx/docx игнорируют):
    ведущий =   формула (=SUM(B2:B3)), адреса абсолютные по листу
    ведущий '   литеральный текст (снять апостроф): '=не формула, '007

Результат — Table: строки ячеек, где каждая ячейка это Cell(value, kind, align,
rowspan, colspan) либо MERGED (продолжение чужого слияния, не выводится).

Гомеостаз: строка и ячейка стоят стресса (§1); площадь слияния считается
аналитически (§22), а не разворачивается в ячейки.
"""



# маркер продолжения слияния — ячейка, поглощённая соседом
MERGED = object()


class Cell:
    """Ячейка таблицы. kind: 'text'|'number'|'formula'|'bool'|'auto'."""

    __slots__ = ("value", "kind", "align", "rowspan", "colspan", "raw",
                 "style", "element", "paras", "row")

    def __init__(self, value, kind="auto", align="l", rowspan=1, colspan=1,
                 raw="", style=None, element=None, paras=None, row=None):
        self.value = value
        self.kind = kind
        self.align = align
        self.rowspan = rowspan
        self.colspan = colspan
        self.raw = raw
        #: Стиль ячейки: у HTML-таблицы — ВЫЧИСЛЕННЫЙ (ir_boxes: свой у
        #: <td> + наследуемое от <tr>, <table> и выше, как в CSS); у <md> —
        #: встроенный CSS ячейки.
        self.style = style or {}
        #: HTML-ячейка: её элемент и содержимое потоком (ir_boxes.Para |
        #: Atom) — абзацы, списки, оформленный текст. У <md> — None.
        self.element = element
        self.paras = paras
        self.row = row                   # <tr> ячейки (фон строки)

    def __repr__(self):
        span = ""
        if self.rowspan > 1 or self.colspan > 1:
            span = " %dx%d" % (self.rowspan, self.colspan)
        return "Cell(%r %s%s)" % (self.value, self.kind, span)

    def runs(self, size=14, base_bold=False, link_id=None):
        """Прогоны текста ячейки с развёрнутым markdown (**жир**, *кур*, `код`).

        Формулы и литералы НЕ разбираются как markdown: '=B2+B3' и '007' — это
        данные, а не размеченный текст. У них один прогон целиком."""
        if self.kind in ("formula",):
            return [{"text": self.value, "size": size, "bold": base_bold}]
        out = []
        for text, bold, ital, code, target in _inline_segments(self.value):
            if text == "\n" and not code:
                out.append({"text": text, "break": True})
                continue
            run = {"text": text, "size": size, "bold": bold or base_bold,
                   "italic": ital}
            if link_id and isinstance(target, _MdLink):
                run["link_id"] = link_id(target.href, None)
            if code:
                run["font"] = "Consolas"
            out.append(run)
        return out or [{"text": self.value, "size": size, "bold": base_bold}]


class Table:
    """Разобранная таблица: список строк из Cell|MERGED, выравнивания колонок.

    charged — кортизол, который держит таблица (сетка из HTML может быть
    много больше разметки: rowspan даёт неявные строки); потребитель
    отпускает его, когда таблица записана. У <md> — 0 (сетка не больше
    текста)."""

    __slots__ = ("rows", "aligns", "has_header", "charged", "row_nodes")

    def __init__(self, rows, aligns, has_header=True, charged=0, row_nodes=None):
        self.row_nodes = row_nodes or {}
        self.rows = rows
        self.aligns = aligns
        self.has_header = has_header
        self.charged = charged

    @property
    def ncols(self):
        return len(self.aligns)

    @property
    def nrows(self):
        return len(self.rows)


def _split_row(line, budget):
    r"""Строка '| a | b |' -> список сырых ячеек. Экранирование \| \^ \<.

    Тонкость: экранированные \^ и \< должны стать ЛИТЕРАЛАМИ '^' и '<', а не
    маркерами слияния. Помечаем их служебным префиксом \x00, который снимаем
    уже ПОСЛЕ проверки ячейки на роль маркера."""
    budget.stress(1)
    budget.stress(len(line))
    return _mdh_split_row(line, merge_markers=True)


def _is_sep(cells):
    """Строка-разделитель заголовка: только -, : и пробелы, есть хоть один -."""
    if not cells:
        return False
    seen = False
    for c in cells:
        s = c.strip().strip(":")
        if not s:
            return False
        for ch in s:
            if ch != "-":
                return False
        seen = True
    return seen


def _align_of(cell):
    s = cell.strip()
    l, r = s.startswith(":"), s.endswith(":")
    return "c" if l and r else ("r" if r else "l")


def _classify(raw):
    """Сырой текст ячейки -> (kind, value). Формула по =, литерал по '.

    Служебный префикс \\x00 (защита экранированных ^/<) снимается здесь —
    ячейка уже прошла проверку на роль маркера слияния."""
    s = raw.replace("\x00", "").strip()
    if s.startswith("="):
        return "formula", s
    if s.startswith("'"):
        return "text", s[1:]           # снять апостроф-защиту
    return "auto", s                   # тип уточнит CSS -x-type; иначе текст


def parse_md_table(text, budget, strict=False):
    """Содержимое <md> -> Table со слияниями. Первая строка — заголовок, если за
    ней идёт разделитель (|---|). Иначе таблица без заголовка."""
    budget.stress(1)
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        raise MalformedError("<md> table is empty")

    rows_raw = [_split_row(ln, budget) for ln in lines]
    for _ in rows_raw:
        budget.stress(1)                    # каждая строка — операция (§1)

    has_header = len(rows_raw) >= 2 and _is_sep(rows_raw[1])
    if has_header:
        aligns = [_align_of(c) for c in rows_raw[1]]
        header = rows_raw[0]
        body = rows_raw[2:]
        grid_raw = [header] + body
    else:
        ncols = max(len(r) for r in rows_raw)
        aligns = ["l"] * ncols
        grid_raw = rows_raw

    ncols = len(aligns)
    # выровнять ширину строк: рваные строки дополняем пустыми ячейками
    for r in grid_raw:
        while len(r) < ncols:
            r.append("")
        if len(r) > ncols:
            if strict:
                raise MalformedError("row wider than header: %r" % r)
            del r[ncols:]

    nrows = len(grid_raw)
    # сетка ячеек; сначала все как одиночные, потом растворяем ^/<
    grid = [[None] * ncols for _ in range(nrows)]

    for ri in range(nrows):
        for ci in range(ncols):
            token = grid_raw[ri][ci]
            budget.stress(1)                # каждая ячейка — операция (§1)
            if token == "^":
                grid[ri][ci] = ("up",)
            elif token == "<":
                grid[ri][ci] = ("left",)
            else:
                kind, value = _classify(token)
                al = aligns[ci] if ci < len(aligns) else "l"
                grid[ri][ci] = Cell(value, kind, al, raw=token)

    _resolve_merges(grid, nrows, ncols, strict)
    return Table(grid, aligns, has_header)


def _resolve_merges(grid, nrows, ncols, strict):
    """Растворить ^/< в спаны якорных ячеек. Область обязана быть прямоугольной."""
    # шаг 1: связать каждую ^/< с якорем, нарастить спаны
    for ri in range(nrows):
        for ci in range(ncols):
            cell = grid[ri][ci]
            if not isinstance(cell, tuple):
                continue
            direction = cell[0]
            if direction == "up":
                if ri == 0:
                    raise MalformedError("'^' in first row has nothing above")
                anchor = _anchor_of(grid, ri - 1, ci)
                if anchor is None:
                    raise MalformedError("'^' does not resolve to a cell")
            else:  # left
                if ci == 0:
                    raise MalformedError("'<' in first column has nothing left")
                anchor = _anchor_of(grid, ri, ci - 1)
                if anchor is None:
                    raise MalformedError("'<' does not resolve to a cell")
            grid[ri][ci] = MERGED

    # шаг 2: пересчитать прямоугольные спаны по «поглощённым» соседям
    _recompute_spans(grid, nrows, ncols, strict)


def _anchor_of(grid, ri, ci):
    """Найти реальную ячейку (Cell) в позиции: если там MERGED, идём... нет,
    после растворения ^/< указывают на непосредственного соседа, а он либо Cell,
    либо уже MERGED (часть той же области). Возвращаем Cell или None."""
    cell = grid[ri][ci]
    if isinstance(cell, Cell):
        return cell
    if cell is MERGED:
        return cell            # сосед уже влит — цепочка ведёт к одному якорю
    return None


def _recompute_spans(grid, nrows, ncols, strict):
    """Для каждой Cell определить прямоугольную область поглощённых MERGED."""
    owner = [[None] * ncols for _ in range(nrows)]

    # присвоить каждой MERGED владельца поиском вверх/влево до Cell
    for ri in range(nrows):
        for ci in range(ncols):
            cell = grid[ri][ci]
            if isinstance(cell, Cell):
                owner[ri][ci] = (ri, ci)

    changed = True
    while changed:
        changed = False
        for ri in range(nrows):
            for ci in range(ncols):
                if grid[ri][ci] is not MERGED or owner[ri][ci] is not None:
                    continue
                # взять владельца сверху или слева
                src = None
                if ri > 0 and owner[ri - 1][ci] is not None:
                    src = owner[ri - 1][ci]
                elif ci > 0 and owner[ri][ci - 1] is not None:
                    src = owner[ri][ci - 1]
                if src is not None:
                    owner[ri][ci] = src
                    changed = True

    # собрать габариты каждой области, проверить прямоугольность
    from collections import defaultdict
    cells = defaultdict(list)
    for ri in range(nrows):
        for ci in range(ncols):
            o = owner[ri][ci]
            if o is not None:
                cells[o].append((ri, ci))

    for (ar, ac), members in cells.items():
        if len(members) == 1:
            continue
        rs = [r for r, _ in members]
        cs = [c for _, c in members]
        r0, r1, c0, c1 = min(rs), max(rs), min(cs), max(cs)
        area = (r1 - r0 + 1) * (c1 - c0 + 1)
        if area != len(members):
            raise MalformedError(
                "merged region at %s is not rectangular" % ((ar, ac),))
        if (r0, c0) != (ar, ac):
            raise MalformedError("merge anchor must be top-left")
        anchor = grid[ar][ac]
        anchor.rowspan = r1 - r0 + 1
        anchor.colspan = c1 - c0 + 1


# --------------------------------------------------------------------------
# Трансляция Table -> HTML-таблица (для pptx/docx, где слияния = colspan/rowspan)
# --------------------------------------------------------------------------
_ALIGN_CSS = {"l": "left", "r": "right", "c": "center"}


def _cell_text(cell):
    v = cell.value
    return (v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _cell_html(cell):
    """Ячейка -> HTML с развёрнутым markdown (**жир**, *кур*, `код`)."""
    parts = []
    for run in cell.runs():
        if run.get("break"):
            parts.append("<br/>")
            continue
        text = (run["text"].replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;"))
        if run.get("font") == "Consolas":
            text = "<code>%s</code>" % text
        else:
            if run.get("italic"):
                text = "<i>%s</i>" % text
            if run.get("bold"):
                text = "<b>%s</b>" % text
        parts.append(text)
    return "".join(parts)


def table_to_html(table):
    """Table -> строка <table>...</table>. Слияния становятся colspan/rowspan.
    MERGED-ячейки не выводятся (они поглощены якорем). Markdown в ячейках
    разворачивается (**жир**, *кур*, `код`)."""
    out = ["<table>"]
    for ri, row in enumerate(table.rows):
        out.append("<tr>")
        for ci, cell in enumerate(row):
            if cell is MERGED:
                continue
            tag = "th" if (table.has_header and ri == 0) else "td"
            attrs = ""
            if cell.colspan > 1:
                attrs += ' colspan="%d"' % cell.colspan
            if cell.rowspan > 1:
                attrs += ' rowspan="%d"' % cell.rowspan
            al = _ALIGN_CSS.get(cell.align, "left")
            if al != "left":
                attrs += ' style="text-align:%s"' % al
            out.append("<%s%s>%s</%s>" % (tag, attrs, _cell_html(cell), tag))
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def parse_md_element(node, budget, strict=False):
    """Узел <md> из дерева -> Table. Содержимое — сырой текст (raw-text)."""
    budget.stress(1)
    text = "".join(c.text for c in node.children
                   if c.kind == "text" and c.text is not None)
    return parse_md_table(text, budget, strict)


def parse_html_table(node, budget, flow, *, keep_rows=False):
    """HTML <table> -> Table (для office-экспорта) по ОБЩЕЙ модели таблицы
    HTML (ir_table.form_table: свободные места, colspan/rowspan, неявные
    строки, thead/tbody/tfoot). Место, покрытое чужим слиянием, — MERGED;
    место без ячейки — пустая Cell. Заголовок — строки <thead> или первая
    строка из одних <th>. Выравнивание колонок — атрибут `align` якорей
    первой строки (по всей ширине их colspan). Содержимое и стиль ячейки —
    из потока писателя (flow: ir_boxes.Flow): абзацы ячейки, вычисленный
    стиль; значение — текст абзацев через перевод строки (прежде ячейка
    перегонялась в markdown и обратно: оформление span терялось, абзацы
    слипались).

    Кортизол сетки отпускается здесь (она умирает), строки Table — в
    table.charged, их отпускает потребитель."""
    budget.stress(1)
    grid = form_table(node, budget, keep_rows=keep_rows)
    try:
        return _table_of_grid(node, grid, budget, flow)
    finally:
        budget.release(grid.charged)


def _table_of_grid(node, grid, budget, flow):
    """TableGrid -> Table: якорь -> Cell со стилем, покрытое -> MERGED."""
    budget.stress(1)
    flow.check(node, "table", flow.cell_paragraph)
    rows, charged, done = [], 0, False
    try:
        for y, line in enumerate(grid.slots):
            budget.stress(1)
            budget.stress(grid.width)
            nbytes = grid.width * (SLOT_BYTES + CELL_BYTES)
            budget.charge(nbytes)
            charged += nbytes
            cells = []
            for x, tc in enumerate(line):
                if tc is None:
                    cells.append(Cell("", kind="auto"))
                elif not tc.is_anchor(y, x):
                    cells.append(MERGED)
                else:
                    td = tc.element
                    if tc.tr is not None:
                        flow.check(tc.tr, "row", flow.cell_paragraph)
                    flow.check(td, "cell", flow.cell_paragraph)
                    paras = flow.cell(td)
                    text = "\n".join(p.text() for p in paras
                                     if hasattr(p, "runs"))
                    cells.append(Cell(text, kind="auto",
                                      align=td.attrs.get("align", "l")[:1]
                                      or "l",
                                      rowspan=tc.rowspan, colspan=tc.colspan,
                                      style=flow.style(td), element=td,
                                      paras=paras, row=tc.tr))
            rows.append(cells)
        done = True
    finally:
        if not done:                     # сбой посреди — строки умерли
            budget.release(charged)
    anchors = grid.anchor_rows()
    aligns = ["l"] * grid.width
    for tc in (anchors[0] if anchors else ()):
        al = tc.element.attrs.get("align", "l")[:1] or "l"
        for k in range(tc.col, tc.col + tc.colspan):
            aligns[k] = al
    has_header = bool(anchors) and (
        any(c.group == "thead" for c in anchors[0])
        or (bool(anchors[0]) and all(c.header for c in anchors[0])))
    # Владение ссылками на tr переходит от временной сетки к таблице писателя.
    row_bytes = len(grid.row_nodes or ()) * SLOT_BYTES * 4
    grid.charged -= row_bytes
    return Table(rows, aligns, has_header, charged + row_bytes, grid.row_nodes)

# ---- ooxml_grid ----
# Границы адресного пространства Excel.
MAX_COL = 16384        # XFD
MAX_ROW = 1048576
_MAX_COL_LETTERS = 3   # XFD
_MAX_ROW_DIGITS = 7    # 1048576

_ORD_A = ord("A")


def col_to_num(letters):
    """Буквы колонки -> номер (1-based). Гейт §14: не длиннее XFD, до арифметики."""
    if not letters or len(letters) > _MAX_COL_LETTERS:
        raise MalformedError("bad column: %r" % letters)
    n = 0
    for ch in letters:
        if not ("A" <= ch <= "Z"):
            raise MalformedError("bad column letter: %r" % letters)
        n = n * 26 + (ord(ch) - _ORD_A + 1)
    if n > MAX_COL:
        raise MalformedError("column out of range: %r" % letters)
    return n


def num_to_col(n):
    """Номер колонки (1-based) -> буквы."""
    if n < 1 or n > MAX_COL:
        raise MalformedError("column number out of range: %d" % n)
    out = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(_ORD_A + rem))
    return "".join(reversed(out))


def _row_to_num(digits):
    """Цифры строки -> номер. Гейт §14: не длиннее 1048576, до int()."""
    if not digits or len(digits) > _MAX_ROW_DIGITS:
        raise MalformedError("bad row: %r" % digits)
    if not digits.isdigit():
        raise MalformedError("bad row: %r" % digits)
    n = int(digits)
    if n < 1 or n > MAX_ROW:
        raise MalformedError("row out of range: %r" % digits)
    return n


def _split_addr(addr):
    """'B12' -> ('B', '12'). Разделяет буквы и цифры под гейтом длины."""
    i = 0
    n = len(addr)
    while i < n and addr[i].isalpha():
        i += 1
        if i > _MAX_COL_LETTERS:
            raise MalformedError("column part too long: %r" % addr)
    letters, digits = addr[:i], addr[i:]
    if not letters or not digits:
        raise MalformedError("bad cell address: %r" % addr)
    if len(digits) > _MAX_ROW_DIGITS:
        raise MalformedError("row part too long: %r" % addr)
    return letters, digits


def parse_cell(addr):
    """'B12' -> (col, row), 1-based. Оба под гейтом."""
    letters, digits = _split_addr(addr.strip())
    return col_to_num(letters), _row_to_num(digits)


# Тип селектора и его специфичность (больше = сильнее в каскаде).
SPEC_ALL = 0
SPEC_LINE = 1        # колонка или строка целиком
SPEC_RECT = 2        # прямоугольник
SPEC_CELL = 3        # одиночная ячейка


class Range:
    """Прямоугольная область листа. Хранит ГРАНИЦЫ, не разворачивается.

    Границы 1-based включительно. Полуоткрытые «колонка/строка целиком»
    представлены как c1..c2 при r1=1,r2=MAX_ROW (или наоборот)."""

    __slots__ = ("c1", "r1", "c2", "r2", "spec")

    def __init__(self, c1, r1, c2, r2, spec):
        self.c1, self.r1, self.c2, self.r2 = c1, r1, c2, r2
        self.spec = spec

    def area(self):
        """Число ячеек — ОДНО умножение, без итераций (§22). Так бомба
        A1:XFD1048576 оценивается за O(1), а не за 17 млрд шагов."""
        return (self.c2 - self.c1 + 1) * (self.r2 - self.r1 + 1)

    def contains(self, col, row):
        """Лежит ли ячейка в области. Применение ЛЕНИВОЕ — к реальным ячейкам."""
        return self.c1 <= col <= self.c2 and self.r1 <= row <= self.r2

    def is_full_sheet(self):
        return (self.c1 == 1 and self.r1 == 1
                and self.c2 == MAX_COL and self.r2 == MAX_ROW)

    def __repr__(self):
        return "Range(%s%d:%s%d spec=%d)" % (
            num_to_col(self.c1), self.r1, num_to_col(self.c2), self.r2, self.spec)


def parse_selector(sel):
    """Строка селектора -> Range. Нормализует полноэкстентные к '*'/колонке/строке.

    Формы: 'A1', 'A1:B2', 'B:B', 'A:C', '4:4', '2:5', '*'.
    Весь разбор под гейтом §14 (длина букв/цифр), площадь не разворачивается."""
    s = sel.strip()
    if s == "*":
        return Range(1, 1, MAX_COL, MAX_ROW, SPEC_ALL)

    if ":" in s:
        left, right = s.split(":", 1)
        left, right = left.strip(), right.strip()
        # строка целиком: '4:4', '2:5' (обе части — только цифры)
        if left.isdigit() and right.isdigit():
            r1, r2 = _row_to_num(left), _row_to_num(right)
            if r1 > r2:
                r1, r2 = r2, r1
            return Range(1, r1, MAX_COL, r2, SPEC_LINE)
        # колонка целиком: 'B:B', 'A:C' (обе части — только буквы)
        if left.isalpha() and right.isalpha():
            c1, c2 = col_to_num(left), col_to_num(right)
            if c1 > c2:
                c1, c2 = c2, c1
            return Range(c1, 1, c2, MAX_ROW, SPEC_LINE)
        # прямоугольник: 'A1:B2'
        c1, r1 = parse_cell(left)
        c2, r2 = parse_cell(right)
        if c1 > c2:
            c1, c2 = c2, c1
        if r1 > r2:
            r1, r2 = r2, r1
        rng = Range(c1, r1, c2, r2, SPEC_RECT)
        return _normalize(rng)

    # одиночная ячейка
    c, r = parse_cell(s)
    return Range(c, r, c, r, SPEC_CELL)


def _normalize(rng):
    """Полноэкстентный прямоугольник вырождается в '*' / колонку / строку.

    A1:XFD1048576 -> весь лист; A1:XFD5 -> строки 1..5; B1:B1048576 -> колонка B.
    В OOXML это одна запись вместо разворота в миллионы ячеек."""
    full_cols = rng.c1 == 1 and rng.c2 == MAX_COL
    full_rows = rng.r1 == 1 and rng.r2 == MAX_ROW
    if full_cols and full_rows:
        return Range(1, 1, MAX_COL, MAX_ROW, SPEC_ALL)
    if full_rows:                      # тянется на все строки -> колонка(и)
        return Range(rng.c1, 1, rng.c2, MAX_ROW, SPEC_LINE)
    if full_cols:                      # тянется на все колонки -> строка(и)
        return Range(1, rng.r1, MAX_COL, rng.r2, SPEC_LINE)
    return rng


class GridStyle:
    """Каскад CSS-правил по диапазонам. Правила НЕ разворачиваются.

    Каждое правило — (Range, declarations, порядок). Стиль ячейки вычисляется
    ЛЕНИВО: перебираем правила, чьи диапазоны накрывают ячейку, применяем по
    возрастанию (специфичность, затем порядок). Ни одна бомба-диапазон не
    материализуется — она лишь участвует в проверке contains()."""

    __slots__ = ("_rules", "_order")

    def __init__(self):
        self._rules = []     # список (Range, dict-объявлений)
        self._order = 0

    def add_rule(self, selector, declarations, budget):
        """Добавить правило. Диапазон разбирается под гейтом; НЕ разворачивается."""
        budget.stress(1)                 # правило — операция, не площадь (§1)
        rng = parse_selector(selector)
        self._rules.append((rng, declarations, self._order))
        self._order += 1
        return rng

    def style_for(self, col, row, budget):
        """Итоговый стиль ячейки: каскад накрывающих правил.
        Сложность — по числу ПРАВИЛ, не по площади диапазонов."""
        budget.stress(1)
        hits = [(rng.spec, order, decl)
                for (rng, decl, order) in self._rules
                if rng.contains(col, row)]
        if not hits:
            return {}
        hits.sort(key=lambda t: (t[0], t[1]))    # спецификация, затем порядок
        out = {}
        for _, _, decl in hits:
            budget.stress(1)
            out.update(decl)
        return out

    def rules(self):
        """Правила как есть (для тех, кому нужны диапазоны колонок/строк:
        ширины, скрытия — они пишутся в <cols>/<rows>, а не по ячейкам)."""
        return list(self._rules)


def parse_grid_style(text, budget, strict=False):
    """Тело <style> листа -> GridStyle. Селекторы — диапазоны (A1, B:B, 4:4, *).

    Грамматика: последовательность «селектор { декларации }». Селектор может
    быть списком через запятую (A1, B2 { ... }). Тело разбирается общим
    parse_declarations (щадящий режим по умолчанию, §5.5)."""
    budget.stress(1)

    grid = GridStyle()
    # убрать комментарии /* ... */
    if "/*" in text:
        out, j = [], 0
        while True:
            k = text.find("/*", j)
            if k == -1:
                out.append(text[j:]); break
            out.append(text[j:k])
            e = text.find("*/", k + 2)
            if e == -1:
                raise MalformedError("unterminated comment in <style>")
            j = e + 2
        text = "".join(out)

    i, n = 0, len(text)
    while i < n:
        br = text.find("{", i)
        if br == -1:
            rest = text[i:].strip()
            if rest:
                raise MalformedError("grid style: selector without body: %r" % rest)
            break
        selector = text[i:br].strip()
        end = text.find("}", br)
        if end == -1:
            raise MalformedError("grid style: unterminated rule")
        body = text[br + 1:end]
        decls = parse_declarations(body, budget, strict)
        for sel in selector.split(","):
            sel = sel.strip()
            if not sel:
                continue
            try:
                grid.add_rule(sel, decls, budget)
            except MalformedError:
                if strict:
                    raise
                # щадящий режим: кривой селектор игнорируем, лист не роняем
        i = end + 1
    return grid


def check_sheet_position(row, column):
    """Physical worksheet bounds, independent of column label utilities."""
    for name, value, limit in (("row", row, MAX_ROW), ("column", column, MAX_COL)):
        if type(value) is not int or not 1 <= value <= limit:
            raise MalformedError("%s must be an integer in 1..%d" % (name, limit))

# ---- ooxml_chart ----
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_A = NS["a"]      # пространство DrawingML — из общего словаря ooxml_xml
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'

# фиксированные id осей (любые стабильные uint; важна лишь связность catAx<->valAx)
_AX_CAT = 111111111
_AX_VAL = 222222222

CHART_TYPES = ("bar", "line", "pie")



class Series:
    """Одна серия данных: имя + точки (категория, значение)."""
    __slots__ = ("name", "cats", "vals", "color", "references")

    def __init__(self, name=None, color=None):
        self.name = name
        self.cats = []
        self.vals = []
        self.color = color
        self.references = None  # optional local sheet formulas for title, categories and values

    def add_point(self, cat, val):
        self.cats.append(cat)
        self.vals.append(val)


def _chart_point_value(text, budget):
    """Строка -> число для значения точки ряда. Гейт §14 на длину до float().

    Своё имя: прежде _num — а _num из render_svg2pdf ДРУГАЯ (число SVG с
    единицами), в собранном microviz побеждала последняя. Имя _chart_num
    тоже занято (viz_chart_draw: подпись числа на диаграмме) — сборщик
    поймал."""
    budget.stress(1)
    s = str(text).strip()
    # Длина сверх смысловой нормы числа (II.C §4: ~24 знака с порядком) —
    # квадратом ДО перевода (стены «длиннее 24 — ошибка» нет: длинное честное
    # проходит, абсурдное гаснет на заряде).
    over = len(s) - 24
    if over > 0:
        budget.stress(over * over)
    try:
        v = float(s)
    except ValueError:
        raise MalformedError("chart value is not a number: %r" % s)
    budget.stress(1)
    return v


def parse_chart(node, budget, strict=False):
    """<chart> -> (chart_type, title, [Series]). Данные из <series>/<point>."""
    budget.stress(1)
    ctype = node.attrs.get("type", "bar").strip().lower()
    if ctype not in CHART_TYPES:
        if strict:
            raise UnsupportedError("unknown chart type: %r" % ctype)
        ctype = "bar"
    title = node.attrs.get("title")

    series = []
    for s_node in node.children:
        if not s_node.is_element() or s_node.tag != "series":
            continue
        budget.stress(1)
        ser = Series(s_node.attrs.get("name"), s_node.attrs.get("color"))
        for p in s_node.children:
            if not p.is_element() or p.tag != "point":
                continue
            cat = p.attrs.get("cat", "")
            val = _chart_point_value(p.attrs.get("val", "0"), budget)
            ser.add_point(cat, val)
        if ser.vals:
            series.append(ser)

    if not series:
        raise MalformedError("<chart> has no data series")
    return ctype, title, series


# --------------------------------------------------------------------------
# Генерация chart part
# --------------------------------------------------------------------------
def _str_lit(cats):
    """Категории как строковый литерал c:strLit (кэш без ссылки на лист)."""
    pts = "".join('<c:pt idx="%d"><c:v>%s</c:v></c:pt>' % (i, xml_escape(str(c)))
                  for i, c in enumerate(cats))
    return ('<c:cat><c:strLit><c:ptCount val="%d"/>%s</c:strLit></c:cat>'
            % (len(cats), pts))


def _numeric_data(tag, vals, formula=None):
    """One numeric data source for values, X coordinates or Y coordinates."""
    points = "".join('<c:pt idx="%d"><c:v>%s</c:v></c:pt>' % (i, _fmt_num(v))
                     for i, v in enumerate(vals) if v is not None)
    data = ('<c:formatCode>General</c:formatCode><c:ptCount val="%d"/>%s'
            % (len(vals), points))
    if formula:
        content = ('<c:numRef><c:f>%s</c:f><c:numCache>%s</c:numCache></c:numRef>'
                   % (xml_escape(formula), data))
    else:
        content = '<c:numLit>%s</c:numLit>' % data
    return '<c:%s>%s</c:%s>' % (tag, content, tag)


def _fmt_num(v):
    """Число -> компактная строка (целое без .0)."""
    if v == int(v):
        return str(int(v))
    return repr(v)


_DATA_SHEET = "Data"


def _category_columns(series):
    """Индексы столбцов категорий. B и далее зарезервированы под значения."""
    by_categories = {}
    columns = []
    for ser in series:
        categories = tuple(map(str, ser.cats))
        if categories not in by_categories:
            by_categories[categories] = len(series) + len(by_categories) if by_categories else 0
        columns.append(by_categories[categories])
    return columns


def _series_tx(name, col, use_ref, formula=None):
    if not name:
        return ""
    if not use_ref and not formula:
        return '<c:tx><c:v>%s</c:v></c:tx>' % xml_escape(name)
    return ('<c:tx><c:strRef><c:f>%s</c:f><c:strCache>'
            '<c:ptCount val="1"/><c:pt idx="0"><c:v>%s</c:v></c:pt>'
            '</c:strCache></c:strRef></c:tx>'
            % (xml_escape(formula or "%s!$%s$1" % (_DATA_SHEET, col)), xml_escape(name)))


def _series_color(color):
    """Цвет серии -> c:spPr с solidFill."""
    hexv = css_hex(color) if color else None
    if hexv is None:
        return ""
    return ('<c:spPr><a:solidFill><a:srgbClr val="%s"/></a:solidFill></c:spPr>'
            % hexv)


def _str_ref(cats, col="A", formula=None):
    """Категории как c:strRef — ссылка на диапазон листа Data + кэш значений.
    Кэш нужен, чтобы график рисовался без открытия Excel; ссылка — чтобы
    «Изменить данные» связало график с встроенным xlsx."""
    n = len(cats)
    pts = "".join('<c:pt idx="%d"><c:v>%s</c:v></c:pt>' % (i, xml_escape(str(c)))
                  for i, c in enumerate(cats))
    return ('<c:cat><c:strRef><c:f>%s</c:f>'
            '<c:strCache><c:ptCount val="%d"/>%s</c:strCache>'
            '</c:strRef></c:cat>' % (xml_escape(formula or _data_range(col, n)), n, pts))


def _data_range(col, n):
    return "%s!$%s$2:$%s$%d" % (_DATA_SHEET, col, col, n + 1)


def _legend_xml(pos, default="b"):
    """Легенда: None->default; "none"->без; иначе top/bottom/left/right."""
    p = pos if pos else default
    if p == "none":
        return ""
    slot = {"top":"t","bottom":"b","left":"l","right":"r","t":"t","b":"b","l":"l","r":"r"}.get(p, default)
    return '<c:legend><c:legendPos val="%s"/></c:legend>' % slot


def _ser_xml(ser, idx, category_col, use_ref, xy=False):
    """Одна c:ser. Порядок по XSD: idx -> order -> tx -> spPr -> cat -> val.
    use_ref=True — cat/val ссылаются на встроенный лист Data (редактируемо);
    иначе литералы (обратная совместимость, данные зашиты в chart)."""
    col = _col_letter(idx + 1)
    tx, cats, vals = ser.references or (None, None, None)
    if use_ref:
        cats = _data_range(_col_letter(category_col), len(ser.cats))
        vals = _data_range(col, len(ser.vals))
    if xy:
        cat = _numeric_data("xVal", ser.cats, cats)
    elif cats:
        cat = _str_ref(ser.cats, formula=cats)
    else:
        cat = _str_lit(ser.cats)
    val = _numeric_data("yVal" if xy else "val", ser.vals, vals)
    style = _series_color(ser.color)
    if xy:
        style = ('<c:spPr><a:ln><a:noFill/></a:ln></c:spPr>'
                 '<c:marker><c:symbol val="circle"/><c:size val="6"/>%s</c:marker>' % style)
    return ('<c:ser><c:idx val="%d"/><c:order val="%d"/>%s%s%s%s</c:ser>'
            % (idx, idx, _series_tx(ser.name, col, use_ref, tx), style, cat, val))


def _scatter_plot(series, use_ref):
    sers = "".join(_ser_xml(s, i, cat, use_ref, xy=True)
                   for i, (s, cat) in enumerate(zip(series, _category_columns(series))))
    return ('<c:scatterChart><c:scatterStyle val="marker"/><c:varyColors val="0"/>%s'
            '<c:axId val="%d"/><c:axId val="%d"/></c:scatterChart>'
            % (sers, _AX_CAT, _AX_VAL))


def _bar_plot(series, use_ref=False, stacked=False, bar_dir="col"):
    sers = "".join(_ser_xml(s, i, cat, use_ref)
                   for i, (s, cat) in enumerate(zip(series, _category_columns(series))))
    grouping = "stacked" if stacked else "clustered"
    overlap = '<c:overlap val="100"/>' if stacked else ""
    return ('<c:barChart><c:barDir val="%s"/><c:grouping val="%s"/>'
            '<c:varyColors val="0"/>%s%s'
            '<c:axId val="%d"/><c:axId val="%d"/></c:barChart>'
            % (bar_dir, grouping, sers, overlap, _AX_CAT, _AX_VAL))


def _line_plot(series, use_ref=False, smooth=False, markers=True):
    sers = "".join(_ser_xml(s, i, cat, use_ref)
                   for i, (s, cat) in enumerate(zip(series, _category_columns(series))))
    sm = '<c:smooth val="1"/>' if smooth else '<c:smooth val="0"/>'
    return ('<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>%s'
            '<c:marker val="%d"/>%s'
            '<c:axId val="%d"/><c:axId val="%d"/></c:lineChart>'
            % (sers, int(markers), sm, _AX_CAT, _AX_VAL))


def _pie_plot(series, use_ref=False):
    # круг: одна серия; порядок idx->order->tx->cat->val, без осей
    return ('<c:pieChart><c:varyColors val="1"/>%s</c:pieChart>'
            % _ser_xml(series[0], 0, 0, use_ref))


def _axes(xy=False):
    """Оси категорий и значений для bar/line. Взаимные ссылки crossAx."""
    x_tag = "valAx" if xy else "catAx"
    cat = ('<c:%s><c:axId val="%d"/><c:scaling><c:orientation val="minMax"/>'
           '</c:scaling><c:delete val="0"/><c:axPos val="b"/>'
           '<c:crossAx val="%d"/></c:%s>' % (x_tag, _AX_CAT, _AX_VAL, x_tag))
    val = ('<c:valAx><c:axId val="%d"/><c:scaling><c:orientation val="minMax"/>'
           '</c:scaling><c:delete val="0"/><c:axPos val="l"/>'
           '<c:majorGridlines/><c:crossAx val="%d"/></c:valAx>'
           % (_AX_VAL, _AX_CAT))
    return cat + val


def _title_xml(title):
    if not title:
        return '<c:autoTitleDeleted val="1"/>'
    return ('<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:r>'
            '<a:t>%s</a:t></a:r></a:p></c:rich></c:tx>'
            '<c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/>'
            % xml_escape(title))


def chart_xml(chart_type, title, series, budget, data_rid=None,
              legend=None, stacked=False, bar_dir="col", smooth=False, markers=True):
    """Собрать полный chart part (c:chartSpace). data_rid — r:id встроенного
    xlsx с данными: тогда PowerPoint/Word/Excel даёт «Изменить данные»
    (редактируемая диаграмма). Без него данные видны, но не правятся через UI."""
    budget.stress(1)
    for ser in series:
        budget.stress(1 + len(ser.cats) + len(ser.vals))
    use_ref = bool(data_rid)
    if chart_type == "scatter":
        plot = _scatter_plot(series, use_ref)
        axes = _axes(xy=True)
        legend_xml = _legend_xml(legend, default="b")
    elif chart_type == "pie":
        plot = _pie_plot(series, use_ref)
        axes = ""
        legend_xml = _legend_xml(legend, default="r")
    elif chart_type == "line":
        plot = _line_plot(series, use_ref, smooth, markers)
        axes = _axes()
        legend_xml = _legend_xml(legend, default="b")
    else:
        plot = _bar_plot(series, use_ref, stacked, bar_dir)
        axes = _axes()
        legend_xml = _legend_xml(legend, default="b")

    return (_DECL + '<c:chartSpace xmlns:c="%s" xmlns:a="%s" xmlns:r="%s">'
            '<c:chart>%s<c:plotArea><c:layout/>%s%s</c:plotArea>%s'
            '<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart>'
            '%s</c:chartSpace>'
            % (_C, _A, _R, _title_xml(title), plot, axes, legend_xml,
               ('<c:externalData r:id="%s"><c:autoUpdate val="0"/>'
                '</c:externalData>' % data_rid) if data_rid else ""))


def chart_reference(prefix, rid):
    """payload для graphic_frame: ссылка на chart part через r:id."""
    return ('<c:chart xmlns:c="%s" xmlns:r="%s" r:id="%s"/>' % (_C, _R, rid))


# --------------------------------------------------------------------------
# Встроенный xlsx с данными диаграммы (для редактируемости: «Изменить данные»)
# --------------------------------------------------------------------------
def _col_letter(idx0):
    """0->A, 1->B, ... 25->Z, 26->AA (для номера столбца)."""
    s = ""
    n = idx0
    while True:
        s = chr(65 + n % 26) + s
        n = n // 26 - 1
        if n < 0:
            break
    return s


def chart_embedded_xlsx(chart_type, title, series, budget):
    """Минимальный самодостаточный .xlsx с данными диаграммы (байты).

    Колонка A хранит категории первой серии, B и далее — значения серий.
    Другие наборы категорий занимают отдельные колонки после значений. Office открывает его по «Изменить данные», правка чисел
    перерисовывает график. Пакет собирается напрямую (zipfile) без зависимости
    от sml — чтобы не плодить циклы импорта.
    """
    budget.stress(1)
    import zipfile
    import io as _io
    budget.stress(1)

    categories = _category_columns(series)
    columns = {}
    for i, ser in enumerate(series):
        columns.setdefault(categories[i], (chart_type == "scatter", "", ser.cats))
        columns[i + 1] = (True, ser.name or "Series %d" % (i + 1), ser.vals)
    nrows = max((len(values) for _, _, values in columns.values()), default=0)
    rows = [[] for _ in range(nrows + 1)]
    for index in sorted(columns):
        numeric, header, values = columns[index]
        col = _col_letter(index)
        rows[0].append('<c r="%s1" t="inlineStr"><is><t>%s</t></is></c>'
                       % (col, xml_escape(header)))
        for row, value in enumerate(values, 2):
            budget.stress(1)
            if value is None:
                continue
            if numeric:
                cell = '<c r="%s%d"><v>%s</v></c>' % (col, row, _fmt_num(value))
            else:
                cell = '<c r="%s%d" t="inlineStr"><is><t>%s</t></is></c>' % (
                    col, row, xml_escape(str(value)))
            rows[row - 1].append(cell)
    rows_xml = ['<row r="%d">%s</row>' % (i, "".join(cells))
                for i, cells in enumerate(rows, 1)]
    last_col = _col_letter(max(columns, default=0))
    dim = "A1:%s%d" % (last_col, nrows + 1)
    sheet = (_DECL + '<worksheet xmlns="%s" xmlns:r="%s">'
             '<dimension ref="%s"/><sheetData>%s</sheetData></worksheet>'
             % ("http://schemas.openxmlformats.org/spreadsheetml/2006/main",
                _R, dim, "".join(rows_xml)))

    workbook = (_DECL + '<workbook xmlns="%s" xmlns:r="%s"><sheets>'
                '<sheet name="%s" sheetId="1" r:id="rId1"/></sheets></workbook>'
                % ("http://schemas.openxmlformats.org/spreadsheetml/2006/main",
                   _R, _DATA_SHEET))

    wb_rels = (_DECL + '<Relationships xmlns="%s">'
               '<Relationship Id="rId1" Type="%s/worksheet" '
               'Target="worksheets/sheet1.xml"/></Relationships>'
               % ("http://schemas.openxmlformats.org/package/2006/relationships",
                  "http://schemas.openxmlformats.org/officeDocument/2006/"
                  "relationships"))

    content_types = (_DECL + '<Types xmlns="%s">'
                     '<Default Extension="rels" ContentType="application/'
                     'vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/xl/workbook.xml" ContentType='
                     '"application/vnd.openxmlformats-officedocument.'
                     'spreadsheetml.sheet.main+xml"/>'
                     '<Override PartName="/xl/worksheets/sheet1.xml" '
                     'ContentType="application/vnd.openxmlformats-officedocument.'
                     'spreadsheetml.worksheet+xml"/></Types>'
                     % "http://schemas.openxmlformats.org/package/2006/content-types")

    root_rels = (_DECL + '<Relationships xmlns="%s"><Relationship Id="rId1" '
                 'Type="%s/officeDocument" Target="xl/workbook.xml"/>'
                 '</Relationships>'
                 % ("http://schemas.openxmlformats.org/package/2006/relationships",
                    "http://schemas.openxmlformats.org/officeDocument/2006/"
                    "relationships"))

    buf = _io.BytesIO()
    zf = zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED)
    zf.writestr("[Content_Types].xml", content_types)
    zf.writestr("_rels/.rels", root_rels)
    zf.writestr("xl/workbook.xml", workbook)
    zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
    zf.writestr("xl/worksheets/sheet1.xml", sheet)
    zf.close()
    return buf.getvalue()


# --------------------------------------------------------------------------
# Единая регистрация диаграммы в пакете (общая для pptx/docx/xlsx)
# --------------------------------------------------------------------------
def register_chart(pkg, fmt, n, chart_type, title, series, budget):
    """Зарегистрировать РЕДАКТИРУЕМУЮ диаграмму в пакете: chart part +
    встроенный xlsx с данными + связь между ними. Формат-НЕЗАВИСИМАЯ часть —
    одна на pptx/docx/xlsx (разнятся только рецепты путей part_spec и способ,
    которым формат ССЫЛАЕТСЯ на chart part — это делает вызывающий).

    fmt: "pptx" | "docx" | "xlsx" (выбирает рецепты частей).
    n:   сквозной номер диаграммы в документе.
    Возвращает путь chart part (напр. "ppt/charts/chart1.xml") — вызывающий
    создаёт на него отношение своей обёрткой (graphicFrame/drawing/anchor).
    """
    # 1. chart part + встроенный xlsx с данными
    budget.stress(1)
    cpart, cct, _crt = part_spec(fmt + ".chart", n=n)
    xpart, xct, _xrt = part_spec(fmt + ".chartData", n=n)
    pkg.add_part(xpart, xct, chart_embedded_xlsx(chart_type, title, series,
                                                 budget))
    # 2. связь chart -> xlsx (в rels самого chart part; отсюда externalData)
    data_rid = pkg.link_part(cpart, "package", xpart)
    # 3. chart part со ссылкой на данные (strRef/numRef + externalData)
    pkg.add_part(cpart, cct, chart_xml(chart_type, title, series, budget,
                                       data_rid=data_rid))
    return cpart


# --------------------------------------------------------------------------
# Публичный API: гибкий строитель диаграмм
# --------------------------------------------------------------------------
class Chart:
    """Программный конструктор диаграммы (строитель-цепочка).

        chart = (Chart("bar", title="Продажи")
                 .add_series("2024", [("Q1", 100), ("Q2", 150)], color="4472C4")
                 .add_series("2025", [("Q1", 120), ("Q2", 180)], color="ED7D31")
                 .set_legend("bottom"))

    Вставляется в документ как объект (через objects={ref: chart}) или напрямую
    в разметке <chart>. Тип объекта распознаётся при вставке — диаграмма
    встаёт в свой контейнер (graphicFrame в pptx, drawing в docx, anchor в xlsx),
    во всех форматах РЕДАКТИРУЕМАЯ (встроенный Excel с данными).
    """
    __slots__ = ("kind", "title", "series", "legend", "stacked",
                 "bar_dir", "smooth", "markers")

    def __init__(self, kind="bar", title=None):
        if kind not in CHART_TYPES + ("scatter",):
            raise UnsupportedError("unknown chart kind: %r" % kind)
        self.kind = kind
        self.title = title
        self.series = []
        self.legend = None              # None -> по умолчанию для типа; "none"/"top"/…
        self.stacked = False            # bar/area: накопление
        self.bar_dir = "col"            # bar: "col" (столбцы) | "bar" (полосы)
        self.markers = True
        self.smooth = False             # line: сглаживание

    def add_series(self, name, points, color=None):
        """Добавить серию. points — [(категория, значение), ...] или {cat: val}.
        color — hex 'RRGGBB' (без #). Возвращает self (цепочка)."""
        ser = Series(name, color)
        if isinstance(points, dict):
            items = list(points.items())
        else:
            items = list(points)
        for cat, val in items:
            ser.add_point(cat, val)
        if ser.vals:
            self.series.append(ser)
        return self

    def set_legend(self, pos):
        """Позиция легенды: 'none' | 'top' | 'bottom' | 'left' | 'right'."""
        self.legend = pos
        return self

    def set_stacked(self, on=True):
        """bar/area: накопление серий друг на друга."""
        self.stacked = bool(on)
        return self

    def set_bar_direction(self, direction):
        """bar: 'col' (вертикальные столбцы) | 'bar' (горизонтальные полосы)."""
        self.bar_dir = direction
        return self

    def to_xml(self, budget, data_rid=None):
        """chart part XML (c:chartSpace) с текущими настройками."""
        budget.stress(1)
        return chart_xml(self.kind, self.title, self.series, budget,
                         data_rid=data_rid, legend=self.legend,
                         stacked=self.stacked, bar_dir=self.bar_dir,
                         smooth=self.smooth, markers=self.markers)

    def embedded_xlsx(self, budget):
        """Байты встроенного xlsx с данными (для редактируемости)."""
        budget.stress(1)
        return chart_embedded_xlsx(self.kind, self.title, self.series, budget)


def _register_chart_obj(pkg, fmt, n, chart, budget):
    """Регистрация РЕДАКТИРУЕМОЙ диаграммы из Chart-объекта (с его настройками:
    legend/stacked/bar_dir/smooth). Как register_chart, но chart XML берётся из
    chart.to_xml() — чтобы опции объекта попали в part. Возвращает путь chart part."""
    budget.stress(1)
    cpart, cct, _crt = part_spec(fmt + ".chart", n=n)
    xpart, xct, _xrt = part_spec(fmt + ".chartData", n=n)
    pkg.add_part(xpart, xct, chart.embedded_xlsx(budget))
    data_rid = pkg.link_part(cpart, "package", xpart)
    pkg.add_part(cpart, cct, chart.to_xml(budget, data_rid=data_rid))
    return cpart

# ---- ooxml_docstyle ----
_TWIPS = 20.0        # пунктов -> twips (1/20 pt)


class DocStyle(object):
    """Оформление документа DOCX. None у поля — «как в теме/по умолчанию
    Word» (писатель тогда пишет прежний вариант)."""

    __slots__ = ("font", "heading_font", "font_size", "spacing_pt", "line_pt",
                 "space_after", "first_indent", "heading_sizes",
                 "heading_bold", "heading_color", "page", "margins",
                 "eskd_frame", "page_numbers",
                 "page_number_skip_first")

    def __init__(self):
        self.font = None                 # None — шрифт темы (minorHAnsi)
        self.heading_font = None         # None — шрифт темы (majorHAnsi)
        self.font_size = 11.0            # прежнее w:sz 22
        self.line_pt = None              # None — прежний множитель 259/240
        self.space_after = 8.0           # прежнее w:after 160
        self.first_indent = None         # прежде — не задавался
        self.heading_sizes = {1: 16.0, 2: 13.0, 3: 11.0}   # прежний _HEADING
        self.heading_bold = True
        #: None — акцентный цвет темы (прежнее поведение); иначе "RRGGBB"
        #: (ГОСТ — чёрные заголовки "000000").
        self.heading_color = None
        self.page = None                 # None — размер из <section size>
        self.margins = (56.7, 56.7, 56.7, 56.7)             # прежние 1134 twips
        self.spacing_pt = 0.0
        self.eskd_frame = False
        self.page_numbers = None
        self.page_number_skip_first = False

    @classmethod
    def default(cls):
        return cls()

    @classmethod
    def from_profile(cls, profile):
        """Словарь профиля (схема в шапке) поверх умолчаний."""
        style = cls()
        if not profile:
            return style
        for key in ("font", "heading_font", "font_size", "spacing_pt", "line_pt",
                    "space_after", "first_indent", "heading_color", "page",
                    "margins", "eskd_frame", "page_numbers", "page_number_skip_first"):
            if profile.get(key) is not None:
                setattr(style, key, profile[key])
        if profile.get("heading_sizes"):
            sizes = dict(style.heading_sizes)
            sizes.update({int(k): float(v)
                          for k, v in profile["heading_sizes"].items()})
            style.heading_sizes = sizes
        if profile.get("heading_bold") is not None:
            style.heading_bold = bool(profile["heading_bold"])
        if style.heading_font is None:
            style.heading_font = style.font
        return style

    @classmethod
    def from_named_profile(cls, name, overrides=None):
        """Именованный профиль (например, "gost-7.32") -> DocStyle.

        Профили ГОСТ живут в самодостаточной либе microdocx (решение
        автора); здесь — РЕЖИМ при её наличии рядом: берём её данные
        (microdocx.docx_profile -> словарь) и применяем в своём писателе
        (колонтитулы, фигуры, диаграммы остаются). Нет microdocx — понятная
        ошибка, а не тихое оформление по умолчанию."""
        gost = host_library("microdocx")
        if gost is None:
            raise UnsupportedError(
                "profile %r requires the microdocx library (GOST styling), "
                "which is not available; export without a profile or "
                "provide microdocx" % name)
        if not hasattr(gost, "docx_profile"):
            raise UnsupportedError("microdocx without docx_profile: outdated version")
        foreign = getattr(gost, "MicroError", ())
        try:
            profile = gost.docx_profile(name, overrides)
        except foreign as e:
            # Граница либ: её классы нашим `except` не ловятся (§2.5).
            raise own_error(e) from e
        return cls.from_profile(profile)

    # --- в единицах OOXML ------------------------------------------------
    @staticmethod
    def twips(pt):
        return int(round(pt * _TWIPS))

    @staticmethod
    def half_points(pt):
        return int(round(pt * 2.0))

# ---- ooxml_pml ----
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_A = NS["a"]      # пространство DrawingML — из общего словаря ooxml_xml
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_NS = 'xmlns:p="%s" xmlns:a="%s" xmlns:r="%s"' % (_P, _A, _R)

# Размеры слайда в EMU. Высота одна, меняется ширина.
SLIDE_SIZES = {
    "16:9": (12192000, 6858000),
    "16:10": (10972800, 6858000),
    "4:3": (9144000, 6858000),
}

# Плейсхолдеры — долями слайда, чтобы работало и для 4:3.
_PH_BOX = {
    "title":    (0.069, 0.053, 0.863, 0.193),
    "body":     (0.069, 0.266, 0.863, 0.634),
    "ctrTitle": (0.069, 0.300, 0.863, 0.250),
    "subTitle": (0.069, 0.580, 0.863, 0.200),
}

LAYOUTS = ("title", "title-content", "blank")

# Кегли уровней списка (pt), как в стандартных темах PowerPoint.
_BODY_SIZES = (28, 24, 20, 18, 18)

# В HTML подряд идущие пробелы/переводы строк схлопываются в один пробел.
# Без этого «Методика\n        » уехала бы в слайд второй строкой.
_WS = re.compile(r"\s+")


def _kids(node, tag):
    return [c for c in node.children if c.is_element() and c.tag == tag]


def _first(node, *tags):
    for c in node.children:
        if c.is_element() and c.tag in tags:
            return c
    return None


def _text_of(node):
    out, stack = [], [node]
    while stack:
        n = stack.pop()
        if n.is_element():
            stack.extend(reversed(n.children))
        elif n.text:
            out.append(n.text)
    return "".join(out).strip()


# --------------------------------------------------------------------------
# CSS -> PPTX: что PPTX умеет выразить (поток — ir_boxes)
# --------------------------------------------------------------------------
# Роль элемента, наследование и геометрия контейнеров — общий слой ir_boxes
# (правила CSS, одни для всех писателей). Здесь — отображение в DrawingML
# (a:pPr, a:rPr) и перечень выразимого. Невыразимое — IGNORED в канале
# документа (core_warn): прежде оформление абзацев и прогонов слайда
# выбрасывалось молча, даже неизвестное свойство.
_P_FILL = frozenset(("background", "background-color"))
_P_TABLE_BOX = frozenset(("left", "top", "width", "height", "position"))
# CSS run properties and their DrawingML model values. The same keys describe
# the writer's capabilities to the input flow. Explicit False removes an
# inherited decoration; an absent key leaves the layout's value in effect.
def _p_absolute(value):
    return None if value.is_relative() else value.to_pt()


_P_RUN_VALUES = {
    "font-weight": (("bold", lambda value: value == "bold"),),
    "font-style": (("italic", lambda value: value == "italic"),),
    "text-decoration": (("underline", lambda value: value == "underline"),
                        ("strike", lambda value: value == "line-through")),
    "color": (("color", css_hex),),
    "font-family": (("font", css_font_name),),
    "font-size": (("size", _p_absolute),),
    "letter-spacing": (("spacing", _p_absolute),),
}

_P_CAPS = {
    "run": _P_RUN_VALUES.keys(),
    "inline": frozenset(),
    "para": frozenset(("text-align", "line-height", "text-indent",
                       "white-space", "margin-left", "margin-right",
                       "margin-top", "margin-bottom", "padding-left",
                       "padding-right", "padding-top", "padding-bottom")),
    "column": frozenset(("width",)),
    "cell": _P_FILL | {"width", "height"},
    "row": _P_FILL | {"height"},
    "table": _P_TABLE_BOX,
}
_P_SHAPE_CSS = frozenset(("position", "left", "top", "width", "height",
                          "background", "background-color", "opacity",
                          "border", "border-radius", "box-shadow",
                          "transform", "text-align", "vertical-align"))
_P_ATOM_CAPS = {
    "shape": _P_SHAPE_CSS | _P_RUN_VALUES.keys(),
    "img": frozenset(("position", "left", "top", "width", "height",
                      "transform")),
    "chart": frozenset(),
    "table": _P_TABLE_BOX,
    "md": _P_TABLE_BOX,
}
#: Кегль для текста вне наследования от образца.
_P_PARA_SIZE = 24
_P_SHAPE_SIZE = 18
_P_CELL_SIZE = 14
_P_BASE = Length(18.0, "pt")


def _p_atom_of(node, style):
    """position:absolute у блока или картинки — свободный объект слайда."""
    if node.tag not in ("shape", "table", "md") and style.get("position") == "absolute":
        return "shape" if node.tag != "img" else "img"
    return None


def _p_flow(root, budget):
    """Поток презентации по правилам CSS (ir_boxes) с возможностями PPTX."""
    budget.stress(1)
    return Flow(root, budget, "pptx", _P_CAPS, atoms=_P_ATOM_CAPS.keys(),
                atom_caps=_P_ATOM_CAPS,
                skip=("notes", "theme", "blob"), base={"font-size": _P_BASE},
                atom_of=_p_atom_of)


def _p_run(run, flow, size, bold_default=False):
    """InlineRun (ir_boxes) -> прогон text_body; size — кегль роли, если
    свой не задан."""
    if run.kind == "br":
        return {"break": True}
    st = run.style
    out = {"text": run.text, "size": size}
    if bold_default:
        out["bold"] = True
    for prop, targets in _P_RUN_VALUES.items():
        if prop not in st or (prop == "font-size" and prop not in st.origins):
            continue
        for key, convert in targets:
            value = convert(st[prop])
            if value is None or (key == "size" and not 1 <= value <= 4000):
                origin = st.origins.get(prop)
                if origin is not None:
                    flow.ignored(origin.node, "style %s: value cannot be represented in slide text" % prop)
                continue
            out[key] = value
    return out


def _p_runs(runs, flow, size, bold_default, link_id):
    """Прогоны потока -> прогоны text_body. Картинка и <page/> внутри
    текста слайда не выражаются — UNSUPPORTED (прежде пропадали молча)."""
    out = []
    for run in runs:
        flow.budget.stress(1)
        if run.kind == "img":
            skip_office_picture(run.node, "pptx",
                                "place the image directly on the slide with "
                                "left, top, width and height", flow.budget)
            continue
        if run.kind == "page":
            warnings_of(flow.budget).add(
                UNSUPPORTED, "pptx", "<%s>" % run.kind,
                "inside slide text: not supported, skipped")
            continue
        item = _p_run(run, flow, size, bold_default)
        if run.link is not None and run.kind == "text":
            item["link_id"] = link_id(run.link.attrs["href"], run.link)
        out.append(item)
    return out


def _p_para(para, flow, size, align_default="left", bold_default=False, *, link_id):
    """Para (ir_boxes) -> абзац text_body: выравнивание, интервал, поля,
    отступ первой строки, интервалы до/после; пункт списка — уровень и
    маркер мастера (нумерованный — a:buAutoNum), продолжение пункта и
    обычный абзац — без маркера."""
    st, box, mark = para.style, para.box, para.list
    if mark is not None and size is not None:
        size = _BODY_SIZES[min(mark.level, len(_BODY_SIZES) - 1)]
    out = {"runs": _p_runs(para.runs, flow, size, bold_default, link_id),
           "align": st.get("text-align") or align_default}
    lh = st.get("line-height")
    if lh is not None:
        if lh > 0:
            out["line_height"] = lh
        else:
            flow.ignored(para.node, "style line-height: must be positive")
    if mark is not None:
        out["level"] = min(mark.level, 8)
        if mark.marker and mark.ordered:
            start = mark.node.attrs.get("start") if mark.node is not None else None
            out["autonum"] = (int(start) if start is not None
                              and str(start).strip().isdigit() else 1) + (
                mark.number - 1)
        elif not mark.marker:
            out["bullet"] = False
    else:
        out["bullet"] = False
    if box.left:
        # у пункта — от отступа уровня мастера (lvlNpPr marL)
        base = (228600 / 12700.0 * (min(mark.level, 4) + 1)
                if mark is not None else 0.0)
        out["margin_left"] = base + box.left
    if box.right:
        out["margin_right"] = box.right
    ti = st.get("text-indent")
    if ti is not None and not ti.is_relative():
        out["indent"] = ti.to_pt()
    if box.before is not None:
        out["space_before"] = box.before
    if box.after is not None:
        out["space_after"] = box.after
    return out


# --------------------------------------------------------------------------
# style="..." -> геометрия и оформление
# --------------------------------------------------------------------------
def _len_pt(value, default=None, *, budget):
    budget.stress(1)
    if value is None:
        return default
    if hasattr(value, "to_pt"):
        return value.to_pt()
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if s.endswith("%"):
        raise UnsupportedError("percent lengths not supported in slides")
    return parse_length(s, budget=budget).to_pt()


def _abs_box(style, strict=False, *, budget):
    """position:absolute + left/top/width/height -> (x, y, w, h) в пунктах."""
    budget.stress(1)
    need = ("left", "top", "width", "height")
    if any(k not in style for k in need):
        if strict:
            raise MalformedError("absolute box needs left/top/width/height")
        return None
    return tuple(_len_pt(style[k], budget=budget) for k in need)


def _color_of(value):
    """Цвет CSS -> цвет DrawingML: ('scheme', слот) для «scheme-accent1»;
    «#RRGGBBAA» — как есть (альфу вынет srgb/_norm_hex); иначе css_hex
    (None — цвета нет: none/transparent)."""
    s = value if isinstance(value, (tuple, list)) else str(value).strip()
    if isinstance(s, str) and s.startswith("scheme-"):   # ссылка на слот темы
        return ("scheme", s[len("scheme-"):])
    if isinstance(s, str) and len(s.lstrip("#")) == 8:
        return s.lstrip("#")
    return css_hex(s)


def _gradient_of(css, strict=False, *, budget):
    """linear-gradient(180deg, #A 0%, #B 100%) -> a:gradFill."""
    budget.stress(1)
    inner = css[css.index("(") + 1:css.rindex(")")]
    parts = [p.strip() for p in inner.split(",")]
    angle_css = 180.0
    if parts and parts[0].endswith("deg"):
        angle_css = float(parts[0][:-3])
        parts = parts[1:]
    if len(parts) < 2:
        if strict:
            raise MalformedError("gradient needs two colour stops")
        return None
    stops = []
    for i, p in enumerate(parts):
        bits = p.split()
        pos = (float(bits[1].rstrip("%")) / 100.0 if len(bits) > 1
               else i / float(len(parts) - 1))
        stops.append((pos, bits[0].lstrip("#")))
    return fill_gradient(stops, css_angle_to_ooxml(angle_css), budget=budget)


def _fill_of(style, strict=False, *, budget):
    budget.stress(1)
    bg = style.get("background")
    if bg is None:
        bg = style.get("background-color")
    if bg is None:
        return None
    if isinstance(bg, str) and bg.strip().startswith("linear-gradient"):
        return _gradient_of(bg, strict, budget=budget)
    colour = _color_of(bg)
    if colour is None:                       # none/transparent — без заливки
        return None
    opacity = style.get("opacity")
    alpha = float(opacity) if opacity is not None else None
    return fill_solid(colour, alpha)


def _effects_of(style, *, budget):
    budget.stress(1)
    sh = style.get("box-shadow")
    if not sh:
        return None
    bits = str(sh).split()
    dx = _len_pt(bits[0], budget=budget) if len(bits) > 0 else 3.0
    dy = _len_pt(bits[1], budget=budget) if len(bits) > 1 else 3.0
    blur = _len_pt(bits[2], budget=budget) if len(bits) > 2 else 5.0
    colour = (_color_of(bits[3]) if len(bits) > 3 else None) or "000000"
    return shadow(dx, dy, blur, colour, 0.4)


def _rotation_of(style):
    tr = style.get("transform")
    if not tr or "rotate" not in str(tr):
        return 0.0
    s = str(tr)
    return float(s[s.index("(") + 1:s.index(")")].replace("deg", "").strip())


# --------------------------------------------------------------------------
# Мастер, макеты, заметки
# --------------------------------------------------------------------------
def _ph_shape(sid, ph_type, idx, box, w, h):
    x, y, cx, cy = box
    return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="%s"%s/></p:nvPr></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            '<p:txBody><a:bodyPr%s/><a:lstStyle/><a:p><a:endParaRPr lang="ru-RU"/></a:p>'
            '</p:txBody></p:sp>'
            % (sid, ph_type, ph_type,
               ' idx="%d"' % idx if idx is not None else "",
               int(x * w), int(y * h), int(cx * w), int(cy * h),
               ' anchor="ctr"' if ph_type == "ctrTitle" else ""))


def _master_xml(w, h, *, budget):
    budget.stress(1)
    levels = "".join(
        '<a:lvl%dpPr marL="%d" indent="-228600"><a:buFont typeface="Arial"/>'
        '<a:buChar char="\u2022"/><a:defRPr sz="%d">'
        '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
        '<a:latin typeface="+mn-lt"/></a:defRPr></a:lvl%dpPr>'
        % (i + 1, 228600 * (i + 1), _BODY_SIZES[i] * 100, i + 1)
        for i in range(5))
    shapes = (_ph_shape(2, "title", None, _PH_BOX["title"], w, h)
              + _ph_shape(3, "body", 1, _PH_BOX["body"], w, h))
    layout_ids = "".join('<p:sldLayoutId id="%d" r:id="rId%d"/>'
                         % (2147483649 + i, i + 1) for i in range(len(LAYOUTS)))
    return (_DECL + '<p:sldMaster %s><p:cSld>'
            '<p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
            '%s</p:cSld>'
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
            'accent2="accent2" accent3="accent3" accent4="accent4" '
            'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            '<p:sldLayoutIdLst>%s</p:sldLayoutIdLst>'
            '<p:txStyles>'
            '<p:titleStyle><a:lvl1pPr algn="l"><a:defRPr sz="4000" b="1">'
            '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
            '<a:latin typeface="+mj-lt"/></a:defRPr></a:lvl1pPr></p:titleStyle>'
            '<p:bodyStyle>%s</p:bodyStyle>'
            '<p:otherStyle><a:defPPr><a:defRPr lang="ru-RU"/></a:defPPr>'
            '</p:otherStyle></p:txStyles></p:sldMaster>'
            % (_NS, sp_tree("p", [shapes], budget=budget), layout_ids, levels))


def _layout_xml(kind, w, h, *, budget):
    budget.stress(1)
    if kind == "title":
        shapes = (_ph_shape(2, "ctrTitle", None, _PH_BOX["ctrTitle"], w, h)
                  + _ph_shape(3, "subTitle", 1, _PH_BOX["subTitle"], w, h))
        ltype, name = "title", "Titulnyi"
    elif kind == "title-content":
        shapes = (_ph_shape(2, "title", None, _PH_BOX["title"], w, h)
                  + _ph_shape(3, "body", 1, _PH_BOX["body"], w, h))
        ltype, name = "obj", "Zagolovok i obekt"
    elif kind == "blank":
        shapes, ltype, name = "", "blank", "Pustoy"
    else:
        raise UnsupportedError("unknown layout: %r" % kind)
    return (_DECL + '<p:sldLayout %s type="%s" preserve="1">'
            '<p:cSld name="%s">%s</p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
            % (_NS, ltype, name, sp_tree("p", [shapes] if shapes else [], budget=budget)))


def _notes_xml(text, budget):
    budget.stress(1)
    body = text_body([{"align": "left", "runs": [{"text": text, "size": 12}]}],
                     anchor="top", budget=budget)
    sp = ('<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes"/>'
          '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
          '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
          '<p:spPr/><p:txBody>%s</p:txBody></p:sp>' % body)
    return (_DECL + '<p:notes %s><p:cSld>%s</p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>'
            % (_NS, sp_tree("p", [sp], budget=budget)))


# --------------------------------------------------------------------------
# Слайд
# --------------------------------------------------------------------------
def _add_slide_notes(pkg, owner, n, slide, budget, master=None):
    budget.stress(1)
    note = _first(slide, "notes")
    if note is None:
        return
    while pkg.has_part(part_spec("pptx.notesSlide", n=n)[0]):
        budget.stress(1)
        n += 1
    part, ct, role = part_spec("pptx.notesSlide", n=n)
    pkg.add_part(part, ct, _notes_xml(_text_of(note), budget))
    pkg.link_part(owner, role, part)
    pkg.link_part(part, "slide", owner)
    if master is not None:
        pkg.link_part(part, "notesMaster", master)


def _ph_text_shape(sid, ph_type, idx, paragraphs, anchor="top", *, budget):
    """Плейсхолдер с текстом: кегль и маркеры наследуются от мастера."""
    budget.stress(1)
    body = text_body(paragraphs, anchor=anchor, budget=budget)
    return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="%s"%s/></p:nvPr></p:nvSpPr>'
            '<p:spPr/><p:txBody>%s</p:txBody></p:sp>'
            % (sid, ph_type, ph_type,
               ' idx="%d"' % idx if idx is not None else "", body))


def _free_shape(node, sid, flow, images, blobs, pkg, owner, strict, budget, link_id):
    """Свободный объект слайда: <shape> или <img> с position:absolute.
    Оформление — вычисленный стиль (ir_boxes), текст — абзацы потока."""
    budget.stress(1)
    style = flow.style(node)
    box = _abs_box(style, strict, budget=budget)
    if box is None:
        if node.tag == "img":
            skip_office_picture(node, "pptx",
                                "image placement needs left, top, width and height", budget)
        return None
    x, y, w, h = box
    rot = _rotation_of(style)

    if node.tag == "img":
        src = node.attrs.get("src", "")
        spec = resolve_image_ref(src, blobs, images, budget=budget)
        if spec is None:
            if strict:
                raise MalformedError("unknown image ref: %r" % src)
            return None
        kind, data, svg = prepare_office_picture(node, spec, (w, h), budget)

        def picture_ref(blob, ext):
            part = pkg.add_blob(blob, ext, root="ppt")
            return pkg.link_part(owner, "image", part)

        rid = picture_ref(data, kind)
        svg_rid = picture_ref(svg, "svg") if svg is not None else None
        return picture("p", sid, node.attrs.get("alt", "Picture"),
                       xfrm(x, y, w, h, rot), rid, svg_rid=svg_rid, budget=budget)

    geom_name = node.attrs.get("geom", "rect")
    radius = style.get("border-radius")
    if radius is not None and geom_name == "rect":
        geom_name = "roundRect"
    adjust = ({"adj": radius_to_adj(_len_pt(radius, budget=budget), w, h)}
              if radius is not None and geom_name == "roundRect" else None)

    fill = _fill_of(style, strict, budget=budget) or fill_none()
    stroke = drawing_line_from_border(style.get("border"), node, flow, strict)
    effects = _effects_of(style, budget=budget)

    align = str(style.get("text-align", "center"))
    paras = [_p_para(p, flow, _P_SHAPE_SIZE, align, link_id=link_id)
             for p in flow.blocks(node) if hasattr(p, "runs")]
    paras = [p for p in paras if p["runs"]]
    anchor = str(style.get("vertical-align", "middle"))
    body = text_body(paras,
                     anchor=anchor if anchor in ("top", "middle", "bottom") else "middle",
                     budget=budget)
    return shape("p", sid, node.attrs.get("name", node.tag),
                 prst_geom(geom_name, adjust), xfrm(x, y, w, h, rot),
                 fill, stroke, effects, body, budget=budget)



def _chart_frame(node, sid, pkg, owner, chart_ids, strict, budget,
                 objects=None):
    """<chart> на слайде -> graphicFrame + chart part в ppt/charts."""
    budget.stress(1)
    ref = node.attrs.get("ref")
    obj = (objects or {}).get(ref) if ref else None
    if obj is not None:                 # программный Chart-объект
        ctype, title, series = obj.kind, obj.title, obj.series
    else:                               # inline <chart> в разметке
        ctype, title, series = parse_chart(node, budget, strict)
    chart_ids[0] += 1
    while any(pkg.has_part(part_spec(role, n=chart_ids[0])[0])
              for role in ("pptx.chart", "pptx.chartData")):
        budget.stress(1)
        chart_ids[0] += 1
    n = chart_ids[0]
    # единая регистрация: chart part + встроенный xlsx + связь (редактируемо).
    # Для Chart-объекта — его настройки (legend/stacked/…) через _register_obj.
    if obj is not None:
        part = _register_chart_obj(pkg, "pptx", n, obj, budget)
    else:
        part = register_chart(pkg, "pptx", n, ctype, title, series, budget)
    rid = pkg.link_part(owner, "chart", part)
    # позиция диаграммы: основная область слайда
    return graphic_frame("p", sid, "chart",
                         xfrm(48, 120, 864, 360), "chart",
                         chart_reference("p", rid), budget=budget)


def _slide_text(sid, slot, role, paragraphs, slide_size, budget):
    budget.stress(1)
    if slot is not None:
        return _ph_text_shape(sid, *slot, paragraphs, anchor=None, budget=budget)
    box = [ratio * slide_size[i % 2] / EMU_PER_PT
           for i, ratio in enumerate(_PH_BOX[role])]
    return shape("p", sid, role, prst_geom("rect"), xfrm(*box), fill_none(),
                 line_none(), body=text_body(paragraphs, anchor="top", budget=budget),
                 budget=budget)


def _slide_xml(slide, images, blobs, pkg, owner, chart_ids, strict, budget,
               objects=None, flow=None, *, slide_size, slots=None):
    budget.stress(1)
    layout = slide.attrs.get("layout", "title-content")
    if layout not in LAYOUTS:
        if strict:
            raise UnsupportedError("unknown layout: %r" % layout)
        layout = "title-content"

    if slots is None:
        title = ("ctrTitle" if layout == "title" else "title", None)
        body_slot = ("subTitle" if layout == "title" else "body", 1)
        if layout == "blank":
            title = body_slot = None
    else:
        title, body_slot = slots

    links = {}

    def link_id(href, node):
        if href.startswith("#"):
            flow.ignored(node, "internal hyperlink needs a slide target")
            return None
        if href not in links:
            links[href] = pkg.add_rel(owner, pkg.next_rid(owner), "hyperlink", href, "External")
        return links[href]

    shapes, sid = [], 1
    heading = _first(slide, "h1", "h2", "h3")

    if heading is not None:
        sid += 1
        paragraphs = []
        for item in flow._block(heading, "para"):
            if hasattr(item, "runs"):
                paragraphs.append(_p_para(item, flow, None if title else 40, align_default=None, link_id=link_id))
            else:
                flow.ignored(item.node, "a block inside a slide title is not supported")
        shapes.append(_slide_text(sid, title, "title", paragraphs, slide_size, budget))
    else:
        heading = None

    # прочее содержимое слайда — поток (ir_boxes): абзацы и списки — в
    # плейсхолдер тела, неделимые (фигуры, картинки, таблицы, диаграммы) —
    # объектами слайда
    body = type(slide)("element", tag="_slide", children=[
        c for c in slide.children if c is not heading])
    flow.styles[id(body)] = flow.style(slide)
    items = flow.blocks(body)
    flow.apply_container(slide, items)
    body_paras = []
    for item in items:
        budget.stress(1)
        if hasattr(item, "runs"):
            if body_slot is None:
                para = _p_para(item, flow, _P_PARA_SIZE, link_id=link_id)
            else:
                para = _p_para(item, flow, None, align_default=None, link_id=link_id)
            if para["runs"]:
                body_paras.append(para)
            continue
        node, kind = item.node, item.tag
        if kind in ("shape", "img"):
            sid += 1
            frag = _free_shape(node, sid, flow, images, blobs, pkg, owner,
                               strict, budget, link_id)
            if frag:
                shapes.append(frag)
        elif kind in ("md", "table"):
            sid += 1
            # таблица занимает основную область слайда
            shapes.append(_md_table_frame(node, sid, slide_size, budget, flow, link_id))
        elif kind == "chart":
            sid += 1
            frag = _chart_frame(node, sid, pkg, owner, chart_ids, strict,
                                budget, objects)
            if frag:
                shapes.append(frag)

    if body_paras:
        sid += 1
        shapes.append(_slide_text(sid, body_slot, "body", body_paras, slide_size, budget))

    return (_DECL + '<p:sld %s><p:cSld>%s</p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
            % (_NS, sp_tree("p", shapes, budget=budget)), layout)



def _md_table_frame(node, sid, slide_size, budget, flow, link_id):
    """<md>/<table> -> p:graphicFrame с a:tbl. Слияния -> gridSpan/rowSpan.

    Тип продолжения слияния (hMerge/vMerge) определяем геометрически: строим
    карту, к какому якорю принадлежит каждая MERGED-клетка, и сравниваем её
    строку/столбец с якорем."""
    budget.stress(1)
    if node.tag == "table":
        table = parse_html_table(node, budget, flow, keep_rows=True)   # HTML <table><tr><td>
    else:
        table = parse_md_element(node, budget)    # <md> markdown-таблица
    try:
        return _table_frame(table, node, sid, slide_size, budget, flow, link_id)
    finally:
        budget.release(table.charged)            # сетка таблицы умирает


def _p_table_length(style, prop, reference, fallback=None):
    value = style.get(prop)
    if value is None:
        return fallback
    font = style.get("font-size", _P_BASE)
    pt = value.to_pt({"ref": reference, "em": font.to_pt({"em": _P_CELL_SIZE})})
    if not math.isfinite(pt):
        raise MalformedError("pptx table %s must be finite" % prop)
    if prop in ("width", "height") and pt <= 0:
        raise MalformedError("pptx table %s must be positive" % prop)
    return pt


def _p_tracks(count, hints, available, prop, node, flow):
    """Одноклеточные ограничения первыми; объединение задаёт размер всего диапазона."""
    budget = flow.budget
    budget.stress(1)
    if not count:
        raise MalformedError("a PowerPoint table needs at least one row and column")
    sizes = [0.0] * count
    for (start, span), requested in sorted(hints.items(), key=lambda pair: pair[0][1]):
        budget.stress(span)
        stop = start + span
        deficit = requested - sum(sizes[start:stop])
        if deficit > 0:
            free = [i for i in range(start, stop) if not sizes[i]] or range(start, stop)
            share = deficit / len(free)
            for i in free:
                sizes[i] += share
    free = sizes.count(0.0)
    used = sum(sizes)
    if free:
        # Если заданные треки заняли всю рамку, оставшимся всё равно нужен размер.
        auto = (available - used) / free if available > used else available / count
        sizes = [val or auto for val in sizes]
    if prop in flow.style(node):
        total = sum(sizes)
        if abs(total - available) * EMU_PER_PT > 1:
            flow.ignored(node, "preferred track sizes adjusted to fit table " + prop)
        scale = available / total
        sizes = [val * scale for val in sizes]
    # Округление границ сохраняет суммарный размер рамки в EMU.
    result, edge, previous = [], 0.0, 0
    for size in sizes:
        edge += size
        boundary = emu(edge)
        if boundary <= previous:
            raise MalformedError("pptx table track is smaller than one EMU")
        result.append(boundary - previous)
        previous = boundary
    return result


def _p_column_hints(node, count, width, flow):
    """Колонки задают предпочтения для существующих столбцов сетки HTML."""
    flow.budget.stress(1)
    hints = {}
    index = 0
    for group in node.children:
        if not group.is_element() or group.tag not in ("col", "colgroup"):
            continue
        elements = [c for c in group.children if c.is_element() and c.tag == "col"]
        flow.check(group, "column")
        group_width = _p_table_length(flow.style(group), "width", width)
        for col in elements or [group]:
            flow.budget.stress(1)
            flow.check(col, "column")
            value = _p_table_length(flow.style(col), "width", width, group_width)
            try:
                span = short_int(col.attrs.get("span", "1"))
            except ValueError as exc:
                raise MalformedError("column span must be a positive integer") from exc
            if span < 1 or span > count - index:
                raise MalformedError("column span exceeds the PowerPoint table grid")
            if value is not None:
                flow.budget.stress(span)
                for ci in range(index, index + span):
                    hints[ci, 1] = value
            index += span
    return hints


def _p_table_geometry(table, node, slide_size, flow):
    flow.budget.stress(1)
    sw, sh = (v / EMU_PER_PT for v in slide_size)
    style = flow.style(node)
    x = _p_table_length(style, "left", sw, sw * .05)
    y = _p_table_length(style, "top", sh, sh * 2 / 9)
    width = _p_table_length(style, "width", sw, sw * .9)
    height = _p_table_length(style, "height", sh, sh * 2 / 3)
    widths = _p_column_hints(node, table.ncols, width, flow)
    heights = {}
    for ri, row in enumerate(table.rows):
        flow.budget.stress(1 + len(row))
        tr = table.row_nodes.get(ri)
        if tr is not None:
            flow.check(tr, "row", flow.cell_paragraph)
            h = _p_table_length(flow.style(tr), "height", height)
            if h is not None:
                heights[ri, 1] = h
        for ci, cell in enumerate(row):
            if cell is MERGED:
                continue
            for prop, hints, key, reference in (
                    ("width", widths, (ci, cell.colspan), width),
                    ("height", heights, (ri, cell.rowspan), height)):
                value = _p_table_length(cell.style, prop, reference)
                if value is not None:
                    hints[key] = max(value, hints.get(key, 0))
    return (x, y, _p_tracks(table.ncols, widths, width, "width", node, flow),
            _p_tracks(table.nrows, heights, height, "height", node, flow))


def _table_frame(table, node, sid, slide_size, budget, flow, link_id):
    """Table -> p:graphicFrame с a:tbl (см. _md_table_frame)."""
    budget.stress(1)
    ncols, nrows = table.ncols, table.nrows
    x_pt, y_pt, col_w, row_h = _p_table_geometry(table, node, slide_size, flow)
    w_pt, h_pt = sum(col_w) / EMU_PER_PT, sum(row_h) / EMU_PER_PT

    # карта принадлежности: (ri,ci) -> (ar,ac) якорь. Одиночные -> сами себе.
    owner = {}
    for ri in range(nrows):
        for ci in range(ncols):
            cell = table.rows[ri][ci]
            if cell is not MERGED:
                for dr in range(cell.rowspan):
                    for dc in range(cell.colspan):
                        owner[(ri + dr, ci + dc)] = (ri, ci)

    rows = []
    for ri in range(nrows):
        cells = []
        for ci in range(ncols):
            cell = table.rows[ri][ci]
            if cell is MERGED:
                ar, ac = owner.get((ri, ci), (ri, ci))
                anchor = table.rows[ar][ac]
                cells.append({"merged": True,
                              "colspan": anchor.colspan if ci == ac else 1,
                              "rowspan": anchor.rowspan if ri == ar else 1,
                              "hmerge": ci > ac,      # правее якоря в его строках
                              "vmerge": ri > ar})
                continue
            head = table.has_header and ri == 0
            align = {"l": "left", "r": "right",
                     "c": "center"}.get(cell.align, "left")
            fill = "E7E6E6" if head else None
            if cell.paras is not None:
                paragraphs = []
                for para in cell.paras:
                    if hasattr(para, "runs"):
                        paragraphs.append(_p_para(para, flow, _P_CELL_SIZE, align, bold_default=head, link_id=link_id))
                    else:
                        flow.ignored(para.node, "a block inside a pptx table cell is not supported")
                own = cell.style.get("background",
                                     cell.style.get("background-color"))
                if own is None and cell.row is not None:
                    rs = flow.style(cell.row)
                    own = rs.get("background", rs.get("background-color"))
                fill = css_hex(own) or fill
            else:
                paragraphs = [{"align": align, "runs": cell.runs(size=_P_CELL_SIZE, base_bold=head, link_id=link_id)}]
            cells.append({"paragraphs": paragraphs, "colspan": cell.colspan,
                          "rowspan": cell.rowspan, "align": align,
                          "fill": fill})
        rows.append(cells)
    tbl = table_grid(rows, col_w, row_h, budget)
    return graphic_frame("p", sid, "table", xfrm(x_pt, y_pt, w_pt, h_pt),
                         "table", tbl, budget=budget)


# --------------------------------------------------------------------------
# Публичная точка
# --------------------------------------------------------------------------
def _write_pptx(html, serotonin=None, images=None, strict=False,
                objects=None):
    # (прежде публичный export_pptx; публично — create(to="pptx", …))
    """Псевдо-HTML -> байты .pptx.

    images: {ref: (kind, data, ...)} — готовые блобы (дополняют <blob> из
    разметки). strict: по умолчанию False (щадящий режим).

    <img svg="vector"> сохраняет SVG вместе с PNG. По умолчанию пишется PNG.
    """
    if not isinstance(html, str):
        raise MalformedError("html must be str")
    budget = serotonin
    if budget is None:
        # §8: одно существо на весь конвейер. Если не дали — заводим своё.
        budget = Budget(DEFAULT, None)
    budget.stress(1)
    budget.stress(len(html) >> 8)
    _mem_base = budget.memory_live   # транзакция: живая память на входе
    root = parse_tree(html, budget)
    pres = _first(root, "presentation")
    if pres is None:
        raise MalformedError("pptx export needs <presentation> root")

    size = pres.attrs.get("size", "16:9")
    if size not in SLIDE_SIZES:
        if strict:
            raise UnsupportedError("unknown slide size: %r" % size)
        size = "16:9"
    w, h = SLIDE_SIZES[size]

    theme_node = _first(pres, "theme")
    theme = (parse_theme(theme_node.attrs, budget, strict)
             if theme_node is not None else Theme())

    # поток по правилам CSS (ir_boxes): роли, наследование, геометрия
    flow = _p_flow(root, budget)
    # блобы из разметки (<blob>) + программные images — единый реестр
    blobs = collect_blobs(root, budget, strict)
    chart_ids = [0]  # сквозной счётчик диаграмм по всей презентации

    slides = [c for c in pres.children
              if c.is_element() and c.tag in ("slide", "page")]
    if not slides:
        raise MalformedError("presentation has no slides")

    pkg = Package(budget)
    pres_part, pres_ct, pres_rt = part_spec("pptx.presentation")
    mast_part, mast_ct, mast_rt = part_spec("pptx.slideMaster", n=1)
    thm_part, thm_rt = add_theme(pkg, theme, root="ppt", n=1)

    pkg.add_part(mast_part, mast_ct, _master_xml(w, h, budget=budget))
    for i, kind in enumerate(LAYOUTS, 1):
        lay_part, lay_ct, lay_rt = part_spec("pptx.slideLayout", n=i)
        pkg.add_part(lay_part, lay_ct, _layout_xml(kind, w, h, budget=budget))
        pkg.add_rel(mast_part, "rId%d" % i, lay_rt,
                    "../slideLayouts/slideLayout%d.xml" % i)
        pkg.add_rel(lay_part, "rId1", mast_rt, "../slideMasters/slideMaster1.xml")
    # тема мастера — после макетов, чтобы rId не столкнулись
    pkg.add_rel(mast_part, "rId%d" % (len(LAYOUTS) + 1), thm_rt,
                "../theme/theme1.xml")

    for n, slide in enumerate(slides, 1):
        budget.stress(1)
        sld_part, sld_ct, sld_rt = part_spec("pptx.slide", n=n)
        xml, layout = _slide_xml(slide, images, blobs, pkg, sld_part, chart_ids,
                                 strict, budget, objects, flow, slide_size=(w, h))
        pkg.add_part(sld_part, sld_ct, xml)
        pkg.link_part(sld_part, "slideLayout", part_spec("pptx.slideLayout", n=LAYOUTS.index(layout) + 1)[0])

        _add_slide_notes(pkg, sld_part, n, slide, budget)

    pkg.add_rel(pres_part, "rId1", mast_rt, "slideMasters/slideMaster1.xml")
    sld_rids = {}
    for n in range(1, len(slides) + 1):
        sld_rids[n] = "rId%d" % (n + 1)
        pkg.add_rel(pres_part, sld_rids[n], "slide", "slides/slide%d.xml" % n)
    pkg.add_rel(pres_part, "rId%d" % (len(slides) + 2), thm_rt, "theme/theme1.xml")

    pkg.add_part(pres_part, pres_ct, _DECL +
                 '<p:presentation %s saveSubsetFonts="1">'
                 '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/>'
                 '</p:sldMasterIdLst><p:sldIdLst>%s</p:sldIdLst>'
                 '<p:sldSz cx="%d" cy="%d"/>'
                 '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>'
                 % (_NS,
                    "".join('<p:sldId id="%d" r:id="%s"/>' % (255 + n, sld_rids[n])
                            for n in range(1, len(slides) + 1)), w, h))
    pkg.add_rel("", "rId1", pres_rt, pres_part)
    _result = pkg.to_bytes()
    budget.settle(_mem_base, len(_result))   # отпустить внутренние буферы
    return _result

# ---- ooxml_formula ----
class CellFormulaError(UnsupportedError):
    """Refusal for one interpreted spreadsheet cell."""
    def __init__(self, address, key, **values):
        self.address = address
        self.key = key
        self.values = values
        detail = {"formula_mode": "pass formulas=True to write this formula",
                  "formula_broken": "unclosed quote", "formula_function": "unsupported function",
                  "formula_external": "external reference"}[key]
        super().__init__("%s: %s (%s)" % (address, detail, ", ".join(str(v) for v in values.values())))


#: Функции, которые формула ячейки может вызывать: арифметика, статистика, логика, текст, даты, поиск внутри книги,
#: проверки значений, финансовая арифметика. Каждая считает только из своих аргументов и ячеек этой книги.
#: Не входят — и это осознанно: вынос данных и сеть (`WEBSERVICE`, `FILTERXML`, `HYPERLINK`, `IMPORTXML`,
#: `STOCKHISTORY`, `ENCODEURL`, `IMAGE`, `RTD`, `CUBE*`), ссылки, собранные из текста или смещением (`INDIRECT`,
#: `OFFSET`: так строится ссылка на другую книгу или файл в обход проверки), чтение среды (`INFO`, `CELL`), вызовы и
#: макросы (`CALL`, `REGISTER`, `REGISTER.ID`, `EXEC`, `EVALUATE`), свои функции книги (`LAMBDA`, `LET` и имена,
#: которые они вводят), случайность (`RAND`, `RANDBETWEEN`: документ меняется при каждом открытии).
SAFE_FUNCTIONS = frozenset((
    # арифметика и округление
    'SUM', 'SUMPRODUCT', 'SUMSQ', 'PRODUCT', 'ABS', 'INT', 'MOD', 'QUOTIENT', 'POWER', 'SQRT', 'EXP', 'LN', 'LOG',
    'LOG10', 'PI', 'SIGN', 'ROUND', 'ROUNDUP', 'ROUNDDOWN', 'MROUND', 'TRUNC', 'CEILING', 'CEILING.MATH', 'FLOOR',
    'FLOOR.MATH', 'EVEN', 'ODD', 'GCD', 'LCM', 'FACT', 'SIN', 'COS', 'TAN', 'ASIN', 'ACOS', 'ATAN', 'ATAN2',
    'DEGREES', 'RADIANS',
    # статистика
    'AVERAGE', 'AVERAGEA', 'MEDIAN', 'MODE', 'MODE.SNGL', 'MIN', 'MAX', 'MINA', 'MAXA', 'COUNT', 'COUNTA',
    'COUNTBLANK', 'COUNTIF', 'COUNTIFS', 'SUMIF', 'SUMIFS', 'AVERAGEIF', 'AVERAGEIFS', 'MINIFS', 'MAXIFS', 'LARGE',
    'SMALL', 'RANK', 'RANK.EQ', 'RANK.AVG', 'PERCENTILE', 'PERCENTILE.INC', 'PERCENTILE.EXC', 'QUARTILE',
    'QUARTILE.INC', 'QUARTILE.EXC', 'STDEV', 'STDEV.S', 'STDEV.P', 'STDEVP', 'VAR', 'VAR.S', 'VAR.P', 'VARP',
    'CORREL',
    # логика
    'IF', 'IFS', 'IFERROR', 'IFNA', 'AND', 'OR', 'NOT', 'XOR', 'TRUE', 'FALSE', 'SWITCH', 'CHOOSE',
    # текст
    'LEN', 'LEFT', 'RIGHT', 'MID', 'UPPER', 'LOWER', 'PROPER', 'TRIM', 'CLEAN', 'CONCAT', 'CONCATENATE', 'TEXTJOIN',
    'TEXT', 'VALUE', 'NUMBERVALUE', 'FIXED', 'FIND', 'SEARCH', 'SUBSTITUTE', 'REPLACE', 'REPT', 'EXACT', 'CHAR',
    'CODE',
    # даты и время (TODAY и NOW — часы машины, на которой книгу открыли)
    'DATE', 'TIME', 'TODAY', 'NOW', 'YEAR', 'MONTH', 'DAY', 'HOUR', 'MINUTE', 'SECOND', 'WEEKDAY', 'WEEKNUM',
    'ISOWEEKNUM', 'EDATE', 'EOMONTH', 'DATEDIF', 'DAYS', 'NETWORKDAYS', 'WORKDAY', 'DATEVALUE', 'TIMEVALUE',
    'YEARFRAC',
    # поиск внутри книги
    'VLOOKUP', 'HLOOKUP', 'XLOOKUP', 'LOOKUP', 'INDEX', 'MATCH', 'XMATCH', 'ROW', 'ROWS', 'COLUMN', 'COLUMNS',
    # проверки значений
    'ISBLANK', 'ISNUMBER', 'ISTEXT', 'ISNONTEXT', 'ISLOGICAL', 'ISERROR', 'ISERR', 'ISNA', 'ISEVEN', 'ISODD', 'NA',
    # финансовая арифметика
    'PMT', 'FV', 'PV', 'NPV', 'IRR', 'RATE', 'NPER',
))
#: Служебные приставки имён новых функций в файле xlsx (`_xlfn.XLOOKUP`): к белому списку сверяется имя без них.
FUTURE_PREFIXES = ('_XLFN.', '_XLWS.')
#: Длина формулы в тексте отказа: формула — данные агента, в отказе нужно узнаваемое начало, а не она целиком.
SHOWN_CHARS = 80

#: Внутри формулы: пробелы между именем функции и «(», знаки внешних ссылок вне литералов (`[книга]`, DDE `|`,
#: путь `\\`), знаки пути в имени листа в кавычках.
_FORMULA_WS = frozenset(' \t\r\n')
_EXTERNAL_CHARS = '[]|\\'
_PATH_IN_SHEET = '[]|\\/:'


def _shown_formula(formula):
    return formula if len(formula) <= SHOWN_CHARS else formula[:SHOWN_CHARS] + '…'


def _quoted(text, start, quote):
    """Литерал в кавычках `quote` с удвоением внутри; `start` — позиция открывающей. → (содержимое, позиция после)."""
    out, i, n = [], start + 1, len(text)
    while i < n:
        if text[i] == quote:
            if i + 1 < n and text[i + 1] == quote:
                out.append(quote)
                i += 2
                continue
            return ''.join(out), i + 1
        out.append(text[i])
        i += 1
    return None, n


def function_name(name):
    """Имя функции для сверки с белым списком: без регистра и без служебных приставок файла xlsx."""
    upper = name.upper()
    changed = True
    while changed:
        changed = False
        for prefix in FUTURE_PREFIXES:
            if upper.startswith(prefix):
                upper, changed = upper[len(prefix):], True
    return upper


def check_cell_formula(formula, address="cell"):
    """Формула (`=…`) пропускается, только если каждая её функция из `SAFE_FUNCTIONS` и в ней нет внешних ссылок;
    иначе — `CellFormulaError` с причиной. Строковый литерал — данные: имена в нём функциями не считаются."""
    body = formula[1:] if formula.startswith('=') else formula
    i, n = 0, len(body)
    while i < n:
        char = body[i]
        if char == '"':
            literal, i = _quoted(body, i, '"')
            if literal is None:
                raise CellFormulaError(address, 'formula_broken', formula=_shown_formula(formula))
            continue
        if char == "'":
            sheet, i = _quoted(body, i, "'")
            if sheet is None:
                raise CellFormulaError(address, 'formula_broken', formula=_shown_formula(formula))
            if any(mark in sheet for mark in _PATH_IN_SHEET):
                raise CellFormulaError(address, 'formula_external', formula=_shown_formula(formula), what=f"'{sheet}'")
            continue
        if char in _EXTERNAL_CHARS:
            raise CellFormulaError(address, 'formula_external', formula=_shown_formula(formula), what=char)
        if char == ':' and body.startswith('//', i + 1):
            raise CellFormulaError(address, 'formula_external', formula=_shown_formula(formula), what='://')
        if char.isalpha() or char == '_':
            end = i
            while end < n and (body[end].isalnum() or body[end] in '_.'):
                end += 1
            after = end
            while after < n and body[after] in _FORMULA_WS:
                after += 1
            if after < n and body[after] == '(' and function_name(body[i:end]) not in SAFE_FUNCTIONS:
                raise CellFormulaError(address, 'formula_function', formula=_shown_formula(formula), name=body[i:end])
            i = end
            continue
        i += 1



def xlsx_formula_mode(formulas, *, editing=False):
    """Only an explicit boolean may opt into writing formulas, even from a script."""
    if not isinstance(formulas, bool):
        raise UnsupportedError("formulas must be a boolean (True or False)")
    if formulas:
        return "checked"
    return "reject" if editing else "text"


def classify_formula(value, mode, address):
    if mode == "text":
        return "text", value
    if mode == "reject":
        raise CellFormulaError(address, "formula_mode", value=_shown_formula(value))
    if mode != "checked":
        raise UnsupportedError("unknown formula mode: %r" % mode)
    check_cell_formula(value, address)
    return "formula", value


# Structural edits need reference analysis even for formulas accepted by the
# writer. Walk only the subset we can prove independent. Never rewrite a token.
_A1_TOKEN = re.compile(r"(?:[\w.\$]+)")
_A1_NUMBER = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")


def sheet_references(body, default_sheet, budget):
    """Yield (sheet, Range) or refuse an ambiguous reference."""
    budget.stress(1)
    budget.stress(len(body))
    i = 0
    while i < len(body):
        ch = body[i]
        if ch in " \n\t\r=+-*/^%(),;&<>":
            i += 1
            continue
        if ch == '"':
            literal, i = _quoted(body, i, '"')
            if literal is None:
                raise UnsupportedError("unterminated formula string")
            continue
        owner = default_sheet
        if ch == "'":
            owner, i = _quoted(body, i, "'")
            if not owner or any(c in owner for c in _PATH_IN_SHEET) or body[i:i+1] != "!":
                raise UnsupportedError("external or multi-sheet reference")
            i += 1
        else:
            token = _A1_TOKEN.match(body, i)
            if token is None:
                raise UnsupportedError("unsupported formula reference")
            name = token.group()
            end = token.end()
            if body[end:end+1] == "!":
                owner = name
                i = end + 1
            else:
                j = end
                while j < len(body) and body[j] in _FORMULA_WS:
                    j += 1
                if body[j:j+1] == "(":
                    if function_name(name) not in SAFE_FUNCTIONS:
                        raise UnsupportedError("unknown or dynamic function " + name)
                    i = j + 1
                    continue
                number = _A1_NUMBER.match(body, i)
                if number and number.end() >= end and body[number.end():number.end()+1] != ":":
                    i = number.end()
                    continue
                if name.upper() in ("TRUE", "FALSE"):
                    i = end
                    continue
        start = i
        token = _A1_TOKEN.match(body, i)
        if token is None:
            raise UnsupportedError("missing cell address")
        i = token.end()
        if body[i:i+1] == ":":
            token = _A1_TOKEN.match(body, i + 1)
            if not token or body[token.end():token.end()+1] == "!":
                raise UnsupportedError("ambiguous or multi-sheet range")
            i = token.end()
        address = body[start:i].replace("$", "").upper()
        try:
            area = parse_selector(address)
        except MalformedError:
            raise UnsupportedError("unknown name or range " + address) from None
        yield owner, area

# ---- ooxml_sml ----
_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'



def _esc_attr(s):
    return xml_escape(s).replace('"', "&quot;")


# --------------------------------------------------------------------------
# Значение ячейки: тип и как записать
# --------------------------------------------------------------------------
def _looks_number(s):
    """Похоже ли на число (для типа auto). Пустое и ведущий 0 — НЕ трогаем."""
    t = s.strip()
    if not t:
        return False
    try:
        float(t)
    except ValueError:
        # Развилка типа ячейки, а не ошибка: строка, которая не разбирается
        # как число, и есть текст. Именно так Excel отличает «123» от «Дом».
        return False
    # 007, +7-916 и подобное трактуем как текст: ведущий 0 при длине>1
    if len(t) > 1 and t[0] == "0" and t[1] not in ".eE":
        return False
    return True


class SharedStrings:
    """Таблица общих строк с дедупликацией. Кортизол растёт на РЕАЛЬНОМ объёме."""

    __slots__ = ("_index", "_list", "_budget", "inline")

    def __init__(self, budget, *, inline=False):
        self.inline = inline
        self._index = {}
        self._list = []
        self._budget = budget

    def intern_rich(self, runs):
        """Форматированная строка (§18.4.4 r/rPr): runs — ((текст, rPr), …)."""
        self._budget.stress(1)
        return self.intern(tuple(runs))

    def intern(self, text):
        self._budget.stress(1)
        idx = self._index.get(text)
        if idx is not None:
            return idx
        idx = len(self._list)
        self._index[text] = idx
        self._list.append(text)
        size = (sum(len(t) + len(r) for t, r in text)
                if isinstance(text, tuple) else len(text))
        self._budget.charge(size)            # живой объём -> кортизол (§16)
        return idx

    def xml(self):
        self._budget.stress(1)
        self._budget.stress(len(self._list) // 8)
        total = len(self._list)
        parts = [_DECL, '<sst xmlns="%s" count="%d" uniqueCount="%d">'
                 % (_S, total, total)]
        for index in range(total):
            parts.append("<si>%s</si>" % self.item_xml(index))
        parts.append("</sst>")
        return "".join(parts)

    def plain(self, index):
        self._budget.stress(1)
        entry = self._list[index]
        return "".join(text for text, _ in entry) if isinstance(entry, tuple) else entry

    def item_xml(self, index):
        self._budget.stress(1)
        entry = self._list[index]
        if isinstance(entry, tuple):
            return "".join('<r>%s<t xml:space="preserve">%s</t></r>'
                           % ("<rPr>%s</rPr>" % props if props else "", xml_escape(text))
                           for text, props in entry)
        return '<t xml:space="preserve">%s</t>' % xml_escape(entry)

    def __len__(self):
        return len(self._list)


# --------------------------------------------------------------------------
# Стили: styles.xml всегда, с накоплением уникальных форматов ячеек
# --------------------------------------------------------------------------
class StyleTable:
    """Накопитель форматов ячеек -> styles.xml. Дедупликация по подписи.

    ВНИМАНИЕ: styles.xml ОБЯЗАТЕЛЕН (строгий читатель падает на cellXf=null),
    поэтому индексы 0 (шрифт/заливка/граница по умолчанию) и 1 (fill gray125)
    зарезервированы даже когда стилей нет."""

    __slots__ = ("_fonts", "_fills", "_borders", "_numfmts", "_xfs",
                 "_xf_index", "_budget", "_index")

    _VEG_EXEMPT = {"_intern": "дедуп фрагмента внутри оплаченных _font/_fill/_border"}

    def __init__(self, budget):
        self._budget = budget
        # индекс 0 — дефолт; порядок и резерв важны для Excel
        self._fonts = ["<font>%s</font>" % _x_font_xml({}, rich=False)]
        self._fills = ['<fill><patternFill patternType="none"/></fill>',
                       '<fill><patternFill patternType="gray125"/></fill>']
        self._borders = ['<border><left/><right/><top/><bottom/><diagonal/></border>']
        self._numfmts = {}         # code -> id (id с 164)
        self._xfs = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>']
        self._xf_index = {(): 0}
        #: фрагмент -> номер, по таблице (id списка): дедуп словарём, а не
        #: поиском по списку (прежде `in` + `index` — квадрат по числу стилей)
        self._index = {id(t): {f: i for i, f in enumerate(t)}
                       for t in (self._fonts, self._fills, self._borders)}

    def _intern(self, table, frag):
        """Фрагмент -> номер в таблице; новый — кортизол за его размер (§16)."""
        index = self._index[id(table)]
        i = index.get(frag)
        if i is None:
            self._budget.charge(len(frag))
            i = index[frag] = len(table)
            table.append(frag)
        return i

    def _fill(self, colour):
        self._budget.stress(1)
        frag = ('<fill><patternFill patternType="solid">'
                '<fgColor rgb="FF%s"/><bgColor indexed="64"/></patternFill></fill>'
                % colour)
        return self._intern(self._fills, frag)

    def _border(self, sides):
        self._budget.stress(1)
        # sides: dict сторона -> (вид §18.18.3 ST_BorderStyle, цвет)
        def side(name):
            spec = sides.get(name)
            if not spec:
                return "<%s/>" % name
            kind, colour = spec
            return ('<%s style="%s"><color rgb="FF%s"/></%s>'
                    % (name, kind, colour, name))
        frag = ("<border>%s%s%s%s<diagonal/></border>"
                % (side("left"), side("right"), side("top"), side("bottom")))
        return self._intern(self._borders, frag)

    def _numfmt(self, code):
        self._budget.stress(1)
        if code in self._numfmts:
            return self._numfmts[code]
        fmt_id = 164 + len(self._numfmts)
        self._numfmts[code] = fmt_id
        return fmt_id

    def has_cell_formats(self):
        self._budget.stress(1)
        return len(self._xfs) > 1

    def cell_xf(self, style):
        """dict CSS-стиля ячейки -> индекс cellXf. Дедуплицируется."""
        self._budget.stress(1)
        if not style:
            return 0
        font_id = self._intern(self._fonts, "<font>%s</font>" % _x_font_xml(style, rich=False))
        fill_id = 0
        bg = css_hex(style.get("background") or style.get("background-color"))
        if bg:
            fill_id = self._fill(bg)

        border_id = 0
        sides = {}
        for css_side, xml_side in (("border-top", "top"), ("border-bottom", "bottom"),
                                   ("border-left", "left"), ("border-right", "right")):
            raw = style.get(css_side, style.get("border"))
            if raw:
                spec = _x_border(raw, self._budget)
                if spec is not None:
                    sides[xml_side] = spec
        if sides:
            border_id = self._border(sides)

        numfmt_id = 0
        code = style.get("-x-number-format")
        if code:
            numfmt_id = self._numfmt(str(code).strip().strip('"'))

        align = style.get("text-align")
        valign = style.get("vertical-align")
        wrap = style.get("white-space") == "normal"
        indent = style.get("-x-indent")
        try:
            indent = max(0, min(250, int(float(indent)))) if indent else 0
        except (TypeError, ValueError):
            indent = 0
        align_xml = ""
        if align or valign or wrap or indent:
            if indent and align not in ("right",):
                align = "left"            # §18.8.1: отступ — у left/right
            a = ' horizontal="%s"' % align if align in ("left", "center", "right") else ""
            v = ' vertical="%s"' % {"top": "top", "middle": "center",
                                    "bottom": "bottom"}.get(valign, "") if valign else ""
            w = ' wrapText="1"' if wrap else ""
            i = ' indent="%d"' % indent if indent else ""
            align_xml = "<alignment%s%s%s%s/>" % (a, v, w, i)

        sig = (font_id, fill_id, border_id, numfmt_id, align_xml)
        if sig in self._xf_index:
            return self._xf_index[sig]
        apply = ""
        if font_id:
            apply += ' applyFont="1"'
        if fill_id:
            apply += ' applyFill="1"'
        if border_id:
            apply += ' applyBorder="1"'
        if numfmt_id:
            apply += ' applyNumberFormat="1"'
        if align_xml:
            apply += ' applyAlignment="1"'
        xf = ('<xf numFmtId="%d" fontId="%d" fillId="%d" borderId="%d" xfId="0"%s>%s</xf>'
              % (numfmt_id, font_id, fill_id, border_id, apply, align_xml))
        idx = len(self._xfs)
        self._xfs.append(xf)
        self._xf_index[sig] = idx
        return idx

    def xml(self):
        b = self._budget
        b.stress(1)
        b.stress((len(self._fonts) + len(self._fills) + len(self._borders)
                  + len(self._xfs) + len(self._numfmts)) // 8)
        numfmts = ""
        if self._numfmts:
            items = "".join('<numFmt numFmtId="%d" formatCode="%s"/>'
                            % (fid, _esc_attr(code))
                            for code, fid in sorted(self._numfmts.items(),
                                                    key=lambda kv: kv[1]))
            numfmts = '<numFmts count="%d">%s</numFmts>' % (len(self._numfmts), items)
        return (_DECL + '<styleSheet xmlns="%s">%s'
                '<fonts count="%d">%s</fonts>'
                '<fills count="%d">%s</fills>'
                '<borders count="%d">%s</borders>'
                '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" '
                'borderId="0"/></cellStyleXfs>'
                '<cellXfs count="%d">%s</cellXfs>'
                '<cellStyles count="1"><cellStyle name="Normal" xfId="0" '
                'builtinId="0"/></cellStyles></styleSheet>'
                % (_S, numfmts,
                   len(self._fonts), "".join(self._fonts),
                   len(self._fills), "".join(self._fills),
                   len(self._borders), "".join(self._borders),
                   len(self._xfs), "".join(self._xfs)))


#: CSS-рамка -> вид рамки Excel (§18.18.3 ST_BorderStyle) по толщине.
_X_BORDER = {"solid": ("thin", "medium", "thick"),
             "dashed": ("dashed", "mediumDashed", "mediumDashed"),
             "dotted": ("dotted", "dotted", "dotted"),
             "dashdot": ("dashDot", "mediumDashDot", "mediumDashDot"),
             "double": ("double", "double", "double")}


def _x_border(raw, budget):
    """CSS-рамка -> (вид Excel, 'RRGGBB') | None (нет рамки). Прежде любая
    рамка писалась тонкой сплошной — толщина и вид терялись молча."""
    try:
        spec = css_border(raw, budget)
    except MalformedError as e:
        warnings_of(budget).add(IGNORED, "xlsx", None, "style border: %s" % e)
        return None
    if spec is None:
        return None
    width, kind, colour = spec
    step = 0 if width < 1.25 else (1 if width < 2.5 else 2)
    return _X_BORDER.get(kind, _X_BORDER["solid"])[step], colour or "000000"


def _pt(value):
    if hasattr(value, "to_pt"):
        try:
            return format(value.to_pt(), ".12g")
        except INPUT_ERRORS:
            # Значение объявляет to_pt, но перевести не смогло — записывать
            # мусор в документ хуже, чем опустить атрибут: Excel применит
            # умолчание, а не отвергнет файл.
            return None
    return str(value)


# --------------------------------------------------------------------------
# Лист: ячейки, размещение блоков, слияния, ширины колонок
# --------------------------------------------------------------------------
class SheetCell:
    """Ячейка листа: значение, тип, стиль-индекс, слияние."""
    __slots__ = ("value", "kind", "xf", "rowspan", "colspan", "href")

    def __init__(self, value, kind, xf=0, rowspan=1, colspan=1, href=None):
        self.value = value
        self.kind = kind
        self.xf = xf
        self.rowspan = rowspan
        self.colspan = colspan
        self.href = href


def _kids(node, tag):
    return [c for c in node.children if c.is_element() and c.tag == tag]


def _first(node, *tags):
    for c in node.children:
        if c.is_element() and c.tag in tags:
            return c
    return None


def _place_sheet_table(node, origin_col, origin_row, cells, merges, grid, styles,
                       shared, budget, flow, formula_mode):
    """Разложить <md> или <table> по листу начиная с origin. Возвращает
    габарит (макс col, макс row), заполняет cells/merges."""
    budget.stress(1)
    # Прямой вызов писателя без режима исторически разрешает формулы
    # только в <md>. Инструменты и редактор передают режим явно.
    if formula_mode is None:
        formula_mode = "checked" if node.tag == "md" else "text"
    if node.tag == "table":
        table = parse_html_table(node, budget, flow)
    else:
        table = parse_md_element(node, budget, strict=False)
    try:
        return _place_table(table, origin_col, origin_row, cells, merges,
                            grid, styles, shared, budget, flow, formula_mode)
    finally:
        budget.release(table.charged)            # сетка таблицы умирает


def _place_table(table, origin_col, origin_row, cells, merges, grid, styles,
                 shared, budget, flow, formula_mode):
    """Table -> ячейки и объединения листа (см. _place_sheet_table)."""
    budget.stress(1)
    max_c, max_r = origin_col, origin_row
    for ri in range(table.nrows):
        for ci in range(table.ncols):
            cell = table.rows[ri][ci]
            if cell is MERGED:
                continue
            col = origin_col + ci
            row = origin_row + ri
            budget.stress(1)                 # ячейка — операция (§1)
            css = grid.style_for(col, row, budget) if grid else {}
            rich = None
            links = set()
            if cell.style:
                # вычисленный стиль ячейки (ir_boxes: свой у <td> +
                # наследуемое от <tr>, <table> и выше) поверх сетки стилей —
                # главнее, как в CSS; фон строки — у ячейки без своего
                css = dict(css)
                css.update(_x_cell_css(cell.style))
                if (cell.row is not None and "background" not in css
                        and "background-color" not in css):
                    rs = flow.style(cell.row)
                    bg = rs.get("background", rs.get("background-color"))
                    if bg is not None:
                        css["background"] = bg
            address = "%s%d" % (num_to_col(col), row)
            kind, value = _resolve_kind(cell, css, formula_mode, address)
            if cell.paras is not None:
                css, rich = _x_format_text(cell.paras, css, flow, links, kind=kind, address=address)
                if "\n" in cell.value:
                    css = dict(css, **{"white-space": "normal"})
            elif kind == "text" and cell.kind == "auto" and any(c in value for c in "[<&"):
                segments = list(_inline_segments(value))
                links.update(target.href for _, _, _, _, target in segments
                             if isinstance(target, _MdLink))
                if links or "&" in value or "<br" in value.lower():
                    value = "".join(text for text, *_ in segments)
            xf = styles.cell_xf(_merge_align(css, cell.align))
            if value != "" or kind == "formula":
                if kind == "text":
                    value = str(shared.intern_rich(rich) if rich
                                else shared.intern(value))
            cells[(col, row)] = SheetCell(value, kind, xf,
                                     cell.rowspan, cell.colspan,
                                     _cell_href(links, address, budget))
            if cell.rowspan > 1 or cell.colspan > 1:
                merges.append((col, row, col + cell.colspan - 1,
                               row + cell.rowspan - 1))
            max_c = max(max_c, col + cell.colspan - 1)
            max_r = max(max_r, row + cell.rowspan - 1)
    return max_c, max_r


# --------------------------------------------------------------------------
# CSS -> XLSX: что XLSX умеет выразить (поток — ir_boxes)
# --------------------------------------------------------------------------
_X_FILL = frozenset(("background", "background-color"))
_X_BORDERS = frozenset(("border", "border-top", "border-right",
                        "border-bottom", "border-left"))
_X_TEXT = frozenset(("font-family", "font-size", "font-weight", "font-style",
                     "text-decoration", "color"))
_X_CAPS = {
    "run": _X_TEXT,
    "inline": frozenset(),
    "para": frozenset(("text-align", "white-space")) | _X_FILL | _X_BORDERS,
    "cell": (_X_FILL | _X_BORDERS
             | frozenset(("vertical-align", "white-space", "-x-type",
                          "-x-number-format", "-x-indent"))),
    "row": _X_FILL,
    "table": frozenset(),
}
_X_ATOM_CAPS = {"table": frozenset(), "md": frozenset(), "chart": frozenset(),
                "img": frozenset(("width", "height"))}
#: Заголовки на листе — жирные, кегль по HTML (2em, 1.5em… от 11 pt).
_X_TAG_DEFAULTS = {
    "h%d" % n: {"font-weight": "bold", "font-size": Length(em, "em")}
    for n, em in ((1, 2.0), (2, 1.5), (3, 1.17), (4, 1.0), (5, 0.83),
                  (6, 0.67))}
_X_BASE = Length(11.0, "pt")


def _x_flow(root, budget):
    """Поток книги по правилам CSS (ir_boxes) с возможностями XLSX. <style>
    листа — сетка ячеек (ooxml_grid), в каскад по тегам не идёт."""
    budget.stress(1)
    return Flow(root, budget, "xlsx", _X_CAPS, atoms=_X_ATOM_CAPS.keys(),
                atom_caps=_X_ATOM_CAPS, skip=("theme", "blob", "print-header", "print-footer"),
                tag_defaults=_X_TAG_DEFAULTS, base={"font-size": _X_BASE},
                sheet=({}, {}))


def _x_cell_css(style):
    """Вычисленный стиль -> CSS для cell_xf: кегль корня (никем не заданный)
    не пишется — у ячейки кегль книги."""
    out = dict(style)
    if out.get("font-size") is _X_BASE:
        del out["font-size"]
    return out


def _x_font_xml(style, *, rich):
    """One font model for CT_Font and CT_RPrElt. The latter uses rFont."""
    name = "rFont" if rich else "name"
    parts = ['<%s val="%s"/>' % (name, xml_attr(css_font_name(style.get("font-family")) or "Calibri"))]
    if style.get("font-weight") == "bold":
        parts.append("<b/>")
    if style.get("font-style") == "italic":
        parts.append("<i/>")
    if style.get("text-decoration") == "line-through":
        parts.append("<strike/>")
    colour = css_hex(style.get("color"))
    if colour:
        parts.append('<color rgb="FF%s"/>' % colour)
    size = style.get("font-size") or _X_BASE
    parts.append('<sz val="%s"/>' % (_pt(size) or "11"))
    if style.get("text-decoration") == "underline":
        parts.append("<u/>")
    return "".join(parts)


def _cell_href(links, address, budget):
    budget.stress(1)
    if len(links) > 1:
        warnings_of(budget).add(UNSUPPORTED, "xlsx", address,
                               "a cell supports one hyperlink destination; kept the text only")
        return None
    return next(iter(links), None)


def _x_format_text(paras, css, flow, links, *, kind="text", address=None):
    """Применить шрифт к ячейке или подготовить форматированные фрагменты строки."""
    pieces = []
    base_font = {prop: css[prop] for prop in _X_TEXT if prop in css}
    first_font = None
    for p in paras:
        flow.budget.stress(1)
        if not hasattr(p, "runs"):
            if p.tag == "img":
                skip_office_picture(p.node, "xlsx",
                                    "place the image directly on the sheet", flow.budget)
            else:
                flow.ignored(p.node, "a block inside an xlsx cell is not supported")
            continue
        if pieces:
            pieces.append(("\n", pieces[-1][1]))
        for r in p.runs:
            flow.budget.stress(1)
            if r.kind == "img":
                skip_office_picture(r.node, "xlsx",
                                    "place the image directly on the sheet", flow.budget)
                continue
            if r.kind == "page":
                warnings_of(flow.budget).add(
                    UNSUPPORTED, "xlsx", "<%s>" % r.kind,
                    "inside a cell: not supported, skipped")
                continue
            if r.link is not None:
                location = r.link.attrs.get("data-location")
                links.add("#" + location if location else r.link.attrs["href"])
            font = dict(base_font)
            font.update((prop, r.style[prop]) for prop in _X_TEXT if prop in r.style.origins)
            if first_font is None:
                first_font = font
            pieces.append(("\n" if r.kind == "br" else r.text, _x_font_xml(font, rich=True)))
    own = _x_font_xml(css, rich=True)
    if all(rpr == own for _t, rpr in pieces):
        return css, None
    if kind == "text":
        return css, pieces
    # Число, логическое значение и формула пишутся как значения ячейки,
    # поэтому формат их шрифта применяется ко всему значению.
    if all(rpr == pieces[0][1] for _t, rpr in pieces):
        return dict(css, **first_font), None
    warnings_of(flow.budget).add(
        IGNORED, "xlsx", address,
        "different font styles within a %s value cannot be stored; applied the cell font" % kind)
    return css, None


def _place_para(para, row, cells, styles, shared, flow):
    """Абзац потока -> ячейка A{row}: текст (пункт списка — с маркером и
    отступом уровня), стиль абзаца, форматированная строка при разном
    оформлении кусков."""
    flow.budget.stress(1)
    css = _x_cell_css(para.style)
    css = {k: v for k, v in css.items()
           if k in _X_TEXT or k in ("text-align", "white-space")}
    box = para.box
    css.update(box.paint)
    prefix = ""
    mark = para.list
    if mark is not None:
        if mark.marker:
            prefix = ("%d. " % mark.number) if mark.ordered else "\u2022 "
        css["-x-indent"] = mark.level + 1
    links = set()
    css, rich = _x_format_text([para], css, flow, links)
    text = None
    if rich is None:
        text = "".join("\n" if r.kind == "br" else r.text
                       for r in para.runs if r.kind in ("text", "br"))
    if "\n" in (text or "") or any(t == "\n" for t, _r in rich or ()):
        css["white-space"] = "normal"                 # перенос строк ячейки
    if rich is not None and prefix:
        rich = [(prefix, rich[0][1])] + list(rich)
    if rich is None and not (text or prefix):
        return
    xf = styles.cell_xf(css)
    idx = (shared.intern_rich(rich) if rich is not None
           else shared.intern(prefix + text))
    cells[(1, row)] = SheetCell(str(idx), "text", xf, href=_cell_href(links, "A%d" % row, flow.budget))


_ALIGN_CH = {"l": "left", "r": "right", "c": "center"}


def _merge_align(css, md_align):
    """Выравнивание из md-разделителя дополняет CSS (CSS сильнее, если задан)."""
    if "text-align" in css:
        return css
    out = dict(css)
    out["text-align"] = _ALIGN_CH.get(md_align, "left")
    return out


def _resolve_kind(cell, css, formula_mode, address):
    """Тип XLSX по собранному значению ячейки и её вычисленному стилю."""
    xtype = css.get("-x-type")
    if xtype:
        xtype = str(xtype).strip().lower()
    value = cell.value
    if xtype == "text":
        return "text", value
    # Markdown уже отличил формулу от литерала с апострофом.
    # В HTML учитываем весь текст <td>, включая фрагменты с разным стилем.
    if cell.kind == "formula" or (cell.element is not None and cell.element.tag == "td"
                                  and value.startswith("=")):
        return classify_formula(value, formula_mode, address)
    if xtype == "number":
        return ("number", value) if _looks_number(value) else ("text", value)
    if xtype == "bool":
        return "bool", ("1" if value.strip().lower() in ("true", "1", "да") else "0")
    # auto: число только если бесспорно похоже; иначе текст
    if cell.kind == "auto" and _looks_number(value):
        return "number", value
    return "text", value


def _cell_xml(col, row, cell, shared):
    """Одна ячейка -> <c>. text -> t="s" (индекс), number -> t="n", formula -> f."""
    ref = "%s%d" % (num_to_col(col), row)
    s_attr = ' s="%d"' % cell.xf if cell.xf else ""
    if cell.kind == "formula":
        return '<c r="%s"%s><f>%s</f></c>' % (ref, s_attr, xml_escape(cell.value[1:]))
    if cell.kind == "number":
        return '<c r="%s"%s><v>%s</v></c>' % (ref, s_attr, xml_escape(cell.value))
    if cell.kind == "bool":
        return '<c r="%s"%s t="b"><v>%s</v></c>' % (ref, s_attr, cell.value)
    # text: значение уже заменено на индекс sharedStrings
    if cell.value == "":
        return '<c r="%s"%s/>' % (ref, s_attr)
    if shared.inline:
        return '<c r="%s"%s t="inlineStr"><is>%s</is></c>' % (ref, s_attr, shared.item_xml(int(cell.value)))
    return '<c r="%s"%s t="s"><v>%s</v></c>'  % (ref, s_attr, cell.value)


# --------------------------------------------------------------------------
# Сборка sheet.xml
# --------------------------------------------------------------------------
def _cols_xml(grid, styles):
    """<cols>: ширины (width:Nch) и скрытия (display:none) из правил-колонок.
    Диапазоны колонок берём из правил spec=LINE, что тянутся на все строки."""
    if grid is None:
        return ""
    out = []
    for rng, decl, _ in grid.rules():
        # правило-колонка: тянется на все строки, конечное число колонок
        if rng.spec != SPEC_LINE:
            continue
        if not (rng.r1 == 1 and rng.r2 >= 1048576):
            continue
        width = decl.get("width")
        hidden = decl.get("display") == "none"
        if width is None and not hidden:
            continue
        attrs = 'min="%d" max="%d"' % (rng.c1, rng.c2)
        if width is not None:
            ch = width.ch_value() if hasattr(width, "ch_value") else None
            w = ch if ch is not None else 10.0
            attrs += ' width="%g" customWidth="1"' % w
        else:
            attrs += ' width="10"'
        if hidden:
            attrs += ' hidden="1"'
        out.append("<col %s/>" % attrs)
    return "<cols>%s</cols>" % "".join(out) if out else ""


def _rows_xml(cells, max_col, max_row, grid, styles, budget, shared):
    """Строки листа. Ячейки по строкам, пустые строки пропускаем."""
    budget.stress(1)
    by_row = {}
    for (col, row), cell in cells.items():
        by_row.setdefault(row, {})[col] = cell
    out = []
    for row in sorted(by_row):
        budget.stress(1)
        cols = by_row[row]
        # высота строки из правила-строки (height:pt)
        h_attr = ""
        if grid is not None:
            for rng, decl, _ in grid.rules():
                if (rng.spec == SPEC_LINE and rng.c1 == 1 and rng.c2 >= 16384
                        and rng.r1 <= row <= rng.r2 and "height" in decl):
                    ht = decl["height"]
                    pt = ht.to_pt() if hasattr(ht, "to_pt") else None
                    if pt:
                        h_attr = ' ht="%g" customHeight="1"' % pt
        cells_xml = "".join(_cell_xml(c, row, cols[c], shared) for c in sorted(cols))
        out.append('<row r="%d"%s>%s</row>' % (row, h_attr, cells_xml))
    return "".join(out)


def _sheet_hyperlinks(cells, owner, pkg, budget):
    budget.stress(1)
    entries = []
    rels = {}
    for (col, row), cell in cells.items():
        budget.stress(1)
        href = cell.href
        if not href:
            continue
        if href.startswith("#"):
            target = 'location="%s"' % _esc_attr(href[1:])
        else:
            if href not in rels:
                rels[href] = pkg.add_rel(owner, pkg.next_rid(owner), "hyperlink", href, "External")
            target = 'r:id="%s"' % rels[href]
        entries.append('<hyperlink ref="%s%d" %s/>' % (num_to_col(col), row, target))
    return "<hyperlinks>%s</hyperlinks>" % "".join(entries) if entries else ""


def _sheet_xml(cells, merges, max_col, max_row, freeze, grid, styles, budget, shared, tail):
    budget.stress(1)
    dim = "A1" if not cells else "A1:%s%d" % (num_to_col(max(1, max_col)), max(1, max_row))
    views = '<sheetView workbookViewId="0"'
    pane = ""
    if freeze:
        fc, fr = parse_cell(freeze)
        views += ' tabSelected="1"'
        # заморозка: pane с верхней левой видимой ячейкой freeze
        xsplit = fc - 1
        ysplit = fr - 1
        state = "frozen"
        pane = ('<pane xSplit="%d" ySplit="%d" topLeftCell="%s" '
                'activePane="bottomRight" state="%s"/>'
                % (xsplit, ysplit, freeze, state))
    views += ">%s</sheetView>" % pane

    cols = _cols_xml(grid, styles)
    rows = _rows_xml(cells, max_col, max_row, grid, styles, budget, shared)
    merge_xml = ""
    if merges:
        items = "".join('<mergeCell ref="%s%d:%s%d"/>'
                        % (num_to_col(c1), r1, num_to_col(c2), r2)
                        for (c1, r1, c2, r2) in merges)
        merge_xml = '<mergeCells count="%d">%s</mergeCells>' % (len(merges), items)

    return (_DECL + '<worksheet xmlns="%s" xmlns:r="%s">'
            '<dimension ref="%s"/>'
            '<sheetViews>%s</sheetViews>'
            '<sheetFormatPr defaultRowHeight="14.5"/>'
            '%s<sheetData>%s</sheetData>%s%s</worksheet>'
            % (_S, _R, dim, views, cols, rows, merge_xml,
               tail))


# --------------------------------------------------------------------------
# Публичная точка
# --------------------------------------------------------------------------
def _write_xlsx(html, serotonin=None, images=None, strict=False,
                objects=None, formula_mode=None):
    # (прежде публичный export_xlsx; публично — create(to="xlsx", …))
    """Псевдо-HTML -> байты .xlsx."""
    if not isinstance(html, str):
        raise MalformedError("html must be str")
    budget = serotonin
    if budget is None:
        budget = Budget(DEFAULT, None)
    budget.stress(1)
    budget.stress(len(html) >> 8)
    _mem_base = budget.memory_live   # транзакция: живая память на входе
    root = parse_tree(html, budget)
    wb = _first(root, "workbook")
    if wb is None:
        raise MalformedError("xlsx export needs <workbook> root")

    theme_node = _first(wb, "theme")
    theme = (parse_theme(theme_node.attrs, budget, strict)
             if theme_node is not None else Theme())

    sheets = _kids(wb, "sheet")
    if not sheets:
        raise MalformedError("workbook has no sheets")

    pkg = Package(budget)
    wbk_part, wbk_ct, wbk_rt = part_spec("xlsx.workbook")
    sty_part, sty_ct, sty_rt = part_spec("xlsx.styles")
    thm_part, thm_rt = add_theme(pkg, theme, root="xl", n=1)

    shared = SharedStrings(budget)
    styles = StyleTable(budget)
    tables = _ExcelTables()
    chart_seq = [0]   # сквозной номер chart-частей
    blobs = collect_blobs(root, budget, strict)
    sheet_meta = []

    # поток по правилам CSS (ir_boxes): роли, наследование; <style> листа —
    # сетка ячеек (ooxml_grid), не правила по тегам
    flow = _x_flow(root, budget)
    # общий <style> на уровне workbook — дефолт для всех листов
    wb_style_node = _first(wb, "style")
    wb_grid_css = _rawtext(wb_style_node) if wb_style_node is not None else ""

    for n, sheet in enumerate(sheets, 1):
        name = sheet.attrs.get("name", "Лист%d" % n)
        part, role = _write_sheet_part(sheet, n, pkg, flow, shared, styles,
                                       wb_grid_css=wb_grid_css, images=images, objects=objects,
                                       blobs=blobs, chart_seq=chart_seq, strict=strict, tables=tables, formula_mode=formula_mode)
        pkg.add_rel(wbk_part, "rId%d" % n, role, part_target(wbk_part, part))
        sheet_meta.append((name, n))

    # sharedStrings и styles — общие части
    if len(shared):
        ss_part, ss_ct, ss_rt = part_spec("xlsx.sharedStrings")
        pkg.add_part(ss_part, ss_ct, shared.xml())
        pkg.add_rel(wbk_part, "rId%d" % (len(sheets) + 1), ss_rt,
                    "sharedStrings.xml")
    pkg.add_part(sty_part, sty_ct, styles.xml())
    pkg.add_rel(wbk_part, "rId%d" % (len(sheets) + 2), sty_rt, "styles.xml")
    pkg.add_rel(wbk_part, "rId%d" % (len(sheets) + 3), thm_rt, "theme/theme1.xml")

    sheets_xml = "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>'
                         % (_esc_attr(name), n, n) for name, n in sheet_meta)
    pkg.add_part(wbk_part, wbk_ct, _DECL +
                 '<workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets></workbook>'
                 % (_S, _R, sheets_xml))
    pkg.add_rel("", "rId1", wbk_rt, wbk_part)
    _result = pkg.to_bytes()
    budget.settle(_mem_base, len(_result))   # отпустить внутренние буферы
    return _result


class _ExcelTables:
    """Имена и идентификаторы таблиц уникальны во всей книге."""
    def __init__(self):
        self.names = set()
        self.last_id = 0

    def write(self, node, bounds, cells, shared, pkg, owner, budget):
        budget.stress(1)
        left, top, right, bottom = bounds
        titles = []
        for col in range(left, right + 1):
            budget.stress(1)
            cell = cells.get((col, top))
            title = shared.plain(int(cell.value)) if cell and cell.kind == "text" and cell.value != "" else ""
            titles.append(title)
        return self.add(node.attrs["name"], bounds, titles, node.attrs.get("table-style", "TableStyleMedium2"),
                        pkg, owner, budget)

    def validate(self, name, titles, budget):
        budget.stress(1)
        if (not name or len(name) > 255 or not (name[0].isalpha() or name[0] == "_")
                or not all(c.isalnum() or c in "_." for c in name)
                or re.fullmatch(r"(?:[A-Za-z]{1,3}[1-9][0-9]*|R[0-9]*C[0-9]*|R|C)", name, re.I)):
            raise MalformedError("invalid Excel table name: %r" % name)
        if name.casefold() in self.names:
            raise MalformedError("Excel table or defined name already exists: %r" % name)
        used = set()
        for title in titles:
            budget.stress(1)
            if not isinstance(title, str) or not title.strip() or len(title) > 255 or title.casefold() in used:
                raise MalformedError("Excel table %r needs unique text column headings" % name)
            used.add(title.casefold())

    def add(self, name, bounds, titles, style, pkg, owner, budget):
        budget.stress(1)
        self.validate(name, titles, budget)
        self.names.add(name.casefold())
        left, top, right, bottom = bounds
        headers = ['<tableColumn id="%d" name="%s"/>' % (i, xml_attr(title))
                   for i, title in enumerate(titles, 1)]
        self.last_id += 1
        part, ct, role = part_spec("xlsx.table", n=self.last_id)
        while pkg.has_part(part):
            budget.stress(1)
            self.last_id += 1
            part, ct, role = part_spec("xlsx.table", n=self.last_id)
        ref = "%s%d:%s%d" % (num_to_col(left), top, num_to_col(right), bottom)
        pkg.add_part(part, ct, _DECL + '<table xmlns="%s" id="%d" name="%s" displayName="%s" ref="%s" '
                     'totalsRowShown="0"><autoFilter ref="%s"/><tableColumns count="%d">%s</tableColumns>'
                     '<tableStyleInfo name="%s" showRowStripes="1"/></table>'
                     % (_S, self.last_id, xml_attr(name), xml_attr(name), ref, ref, len(headers),
                        "".join(headers), xml_attr(style)))
        return pkg.add_rel(owner, pkg.next_rid(owner), role, part_target(owner, part))


def _sheet_bands(sheet, owner, pkg, flow, blobs, images):
    flow.budget.stress(1)
    bands, shapes = {}, {}
    vml = None
    for node in sheet.children:
        if not node.is_element() or node.tag not in ("print-header", "print-footer"):
            continue
        variant = node.attrs.get("variant", "odd")
        if variant not in ("odd", "even", "first"):
            raise MalformedError("print header/footer variant must be odd, even or first")
        tag = variant + ("Header" if node.tag == "print-header" else "Footer")
        if tag in bands:
            raise MalformedError("duplicate print header/footer: " + tag)
        parts = []
        for child in node.children:
            flow.budget.stress(1)
            if child.kind == "text":
                if "&G" in child.text:
                    raise MalformedError("use an img element for a print header/footer picture")
                parts.append(xml_escape(child.text))
                continue
            if not child.is_element():
                continue
            if child.tag != "img":
                raise UnsupportedError("print header/footer supports text, Excel fields and img")
            if variant != "odd":
                raise UnsupportedError("print images are supported in the ordinary (odd) header/footer")
            position = child.attrs.get("position", "center")
            code = {"left": "L", "center": "C", "right": "R"}.get(position)
            if not code:
                raise MalformedError("print image position must be left, center or right")
            shape_id = code + ("H" if node.tag == "print-header" else "F")
            if shape_id in shapes:
                raise MalformedError("two print images occupy " + shape_id)
            if vml is None:
                number = 1
                vml, ct, role = part_spec("xlsx.printDrawing", n=number)
                while pkg.has_part(vml):
                    flow.budget.stress(1)
                    number += 1
                    vml, ct, role = part_spec("xlsx.printDrawing", n=number)
            spec = resolve_image_ref(child.attrs.get("src"), blobs, images, budget=flow.budget)
            if spec is None:
                raise MalformedError("print image not found: %r" % child.attrs.get("src"))
            size = _sheet_image_size(flow.style(child), flow.budget)
            kind, data, vector = prepare_office_picture(child, spec, size, flow.budget)
            if vector is not None:
                raise UnsupportedError("use the raster SVG mode for an Excel print header/footer")
            media = pkg.add_blob(data, kind, root="xl")
            rid = pkg.add_rel(vml, pkg.next_rid(vml), "image", part_target(vml, media))
            shapes[shape_id] = ('<v:shape id="%s" o:spid="_x0000_s%d" type="#_x0000_t75" '
                                'style="position:absolute;width:%gpt;height:%gpt;z-index:%d">'
                                '<v:imagedata o:relid="%s" o:title="%s"/><o:lock v:ext="edit" rotation="t"/>'
                                '</v:shape>' % (shape_id, 1025 + len(shapes), *size, len(shapes) + 1,
                                                rid, xml_attr(child.attrs.get("alt", ""))))
            parts.append("&amp;%s&amp;G" % code)
        bands[tag] = "".join(parts)
    if not bands:
        return "", ""
    drawing = ""
    if shapes:
        pkg.add_part(vml, ct, '<xml xmlns:v="urn:schemas-microsoft-com:vml" '
                     'xmlns:o="urn:schemas-microsoft-com:office:office">'
                     '<o:shapelayout v:ext="edit"><o:idmap v:ext="edit" data="1"/></o:shapelayout>'
                     '<v:shapetype id="_x0000_t75" coordsize="21600,21600" o:spt="75" o:preferrelative="t" '
                     'path="m0,0l0,21600,21600,21600,21600,0xe" filled="f" stroked="f"><v:stroke joinstyle="miter"/>'
                     '<v:path o:connecttype="rect"/><o:lock v:ext="edit" aspectratio="t"/></v:shapetype>'
                     + "".join(shapes.values()) + "</xml>")
        rid = pkg.add_rel(owner, pkg.next_rid(owner), role, part_target(owner, vml))
        drawing = '<legacyDrawingHF r:id="%s"/>' % rid
    attrs = (' differentFirst="1"' if any(t.startswith("first") for t in bands) else "")
    if any(t.startswith("even") for t in bands):
        attrs += ' differentOddEven="1"'
    order = ("oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter")
    return "<headerFooter%s>%s</headerFooter>" % (attrs, "".join(
        "<%s>%s</%s>" % (tag, bands[tag], tag) for tag in order if tag in bands)), drawing


def _write_sheet_part(sheet, n, pkg, flow, shared, styles, *,
                      wb_grid_css, images, objects, blobs, chart_seq, strict, tables, formula_mode):
    """Собрать часть одного листа и её собственные рисунки и отношения."""
    budget = flow.budget
    budget.stress(1)
    freeze = sheet.attrs.get("freeze")

    # CSS листа: workbook-дефолт + локальный <style>
    local = _first(sheet, "style")
    css = wb_grid_css + "\n" + (_rawtext(local) if local is not None else "")
    grid = parse_grid_style(css, budget, strict) if css.strip() else None

    cells, merges = {}, []
    placed_ranges = []
    named_tables = []
    max_col = max_row = 1
    charts = []               # диаграммы этого листа: (chart_type, title, series)
    imgs = []                 # картинки этого листа: узлы <img>
    # содержимое листа — поток (ir_boxes): таблица без at, абзацы,
    # заголовки, пункты списков — сверху вниз по строкам (абзац —
    # строкой в столбце A; прежде пропадали молча); таблица с at — на
    # своё место
    items = flow.blocks(sheet)
    flow.apply_container(sheet, items)
    cursor = 1
    for item in items:
        budget.stress(1)
        if hasattr(item, "runs"):
            _place_para(item, cursor, cells, styles, shared, flow)
            placed_ranges.append((1, cursor, 1, cursor))
            max_row = max(max_row, cursor)
            cursor += 1
            continue
        block = item.node
        if item.tag in ("md", "table"):
            at = block.attrs.get("at")
            oc, orow = parse_cell(at) if at else (1, cursor)
            old_merges = len(merges)
            mc, mr = _place_sheet_table(block, oc, orow, cells, merges, grid,
                                        styles, shared, budget, flow, formula_mode)
            if mc > 16384 or mr > 1048576:
                raise MalformedError("table exceeds Excel worksheet bounds")
            if orow < cursor:
                for left, top, right, bottom in placed_ranges:
                    budget.stress(1)
                    if oc <= right and left <= mc and orow <= bottom and top <= mr:
                        raise MalformedError("overlapping Excel cells at %s%d"
                                             % (num_to_col(max(oc, left)), max(orow, top)))
            placed_ranges.append((oc, orow, mc, mr))
            if "name" in block.attrs:
                if len(merges) != old_merges:
                    raise MalformedError("named Excel tables cannot contain merged cells")
                named_tables.append((block, (oc, orow, mc, mr)))
            max_col = max(max_col, mc)
            max_row = max(max_row, mr)
            cursor = max(cursor, mr + 1)
        elif item.tag == "chart":
            _ref = block.attrs.get("ref")
            _obj = (objects or {}).get(_ref) if _ref else None
            if _obj is not None:
                charts.append(_obj)            # Chart-объект
            else:
                charts.append(parse_chart(block, budget, strict))
        elif item.tag == "img":
            imgs.append(block)

    sml_part, sml_ct, sml_rt = part_spec("xlsx.worksheet", n=n)
    # если есть диаграммы ИЛИ картинки — лист ссылается на drawing part
    draw_rid = None
    if charts or imgs:
        draw_rid = pkg.add_rel(sml_part, pkg.next_rid(sml_part), "drawing", part_target(sml_part, _draw_part_path(n)))
    table_ids = [tables.write(node, bounds, cells, shared, pkg, sml_part, budget)
                 for node, bounds in named_tables]
    tail = ('<drawing r:id="%s"/>' % draw_rid) if draw_rid else ""
    bands, print_drawing = _sheet_bands(sheet, sml_part, pkg, flow, blobs, images)
    tail = _sheet_hyperlinks(cells, sml_part, pkg, budget) + bands + tail + print_drawing
    if table_ids:
        tail += '<tableParts count="%d">%s</tableParts>' % (len(table_ids), "".join(
            '<tablePart r:id="%s"/>' % rid for rid in table_ids))
    xml = _sheet_xml(cells, merges, max_col, max_row, freeze, grid, styles,
                     budget, shared, tail)
    pkg.add_part(sml_part, sml_ct, xml)

    # drawing part: диаграммы + картинки в одном xdr:wsDr
    if charts or imgs:
        anchors = []
        rel_i = 0
        for ci, ch in enumerate(charts):
            chart_seq[0] += 1
            cn = chart_seq[0]
            # единая регистрация (редактируемо). Chart-объект vs кортеж данных.
            if isinstance(ch, tuple):
                ctype, title, series = ch
                register_chart(pkg, "xlsx", cn, ctype, title, series, budget)
            else:
                _register_chart_obj(pkg, "xlsx", cn, ch, budget)
            row0 = 1 + ci * 16
            rel_i += 1
            crid = "rId%d" % rel_i
            anchors.append(_chart_anchor(rel_i + 1, row0, crid))
            pkg.add_rel(_draw_part_path(n), crid, "chart",
                        "../charts/chart%d.xml" % cn)
        for ii, img in enumerate(imgs):
            spec = resolve_image_ref(img.attrs.get("src"), blobs, images,
                                     budget=budget)
            if spec is None:
                if strict:
                    raise MalformedError("image not found: %r"
                                         % img.attrs.get("src"))
                continue
            size = _sheet_image_size(flow.style(img), budget)
            kind, data, svg = prepare_office_picture(img, spec, size, budget)
            rel_i += 1
            irid = _sheet_media_ref(pkg, n, rel_i, kind, data)
            svg_rid = None
            if svg is not None:
                rel_i += 1
                svg_rid = _sheet_media_ref(pkg, n, rel_i, "svg", svg)
            anchors.append(_img_anchor(size, rel_i + 1, irid, ii, svg_rid,
                                       img.attrs.get("alt"), budget))
        dpart, dct, drt = part_spec("xlsx.drawing", n=n)
        pkg.add_part(dpart, dct, _drawing_xml(anchors))
    return sml_part, sml_rt


def _rawtext(node):
    if node is None:
        return ""
    return "".join(c.text for c in node.children
                   if c.kind == "text" and c.text is not None)


# --------------------------------------------------------------------------
# Диаграммы: drawing-обёртка (twoCellAnchor) вокруг chart part
# --------------------------------------------------------------------------
_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"


def _draw_part_path(sheet_n):
    """Путь drawing part листа (для добавления его отношений к chart)."""
    return "xl/drawings/drawing%d.xml" % sheet_n


def _chart_anchor(col0, row0, chart_rid):
    """twoCellAnchor: диаграмма от (col0,row0) на 8 колонок x 15 строк."""
    return ('<xdr:twoCellAnchor>'
            '<xdr:from><xdr:col>%d</xdr:col><xdr:colOff>0</xdr:colOff>'
            '<xdr:row>%d</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
            '<xdr:to><xdr:col>%d</xdr:col><xdr:colOff>0</xdr:colOff>'
            '<xdr:row>%d</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>'
            '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr>'
            '<xdr:cNvPr id="%d" name="Chart %d"/><xdr:cNvGraphicFramePr/>'
            '</xdr:nvGraphicFramePr>'
            '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm>'
            '<a:graphic><a:graphicData '
            'uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            'xmlns:r="%s" r:id="%s"/></a:graphicData></a:graphic>'
            '</xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>'
            % (col0, row0, col0 + 8, row0 + 15,
               int(chart_rid[3:]), int(chart_rid[3:]), _R, chart_rid))


def _sheet_media_ref(pkg, sheet, index, kind, data):
    part = pkg.add_blob(data, kind, root="xl")
    rid = "rId%d" % index
    pkg.add_rel(_draw_part_path(sheet), rid, "image", "../" + part[len("xl/"):])
    return rid


def _sheet_image_size(style, budget):
    """Рамка из вычисленного стиля листа, в пунктах."""
    budget.stress(1)
    size = []
    for prop, default in (("width", 240), ("height", 150)):
        value = style.get(prop)
        size.append(default if value is None or value.unit == "%"
                    else value.to_pt({"em": 11.0}))
    return tuple(size)


def _img_anchor(size, sid, rid, index, svg_rid, alt, budget):
    """oneCellAnchor: картинка с якорем-ячейкой и явной рамкой."""
    budget.stress(1)
    w, h = size
    cx, cy = int(round(w * EMU_PER_PT)), int(round(h * EMU_PER_PT))
    pic = picture("xdr", sid, alt or "Picture %d" % sid, xfrm(0, 0, w, h),
                  rid, svg_rid=svg_rid, no_nvpr=True, budget=budget)
    return sheet_anchor(1, 1 + index * 12, cx, cy, pic, budget)


def sheet_anchor(col, row, cx, cy, payload, budget):
    """oneCellAnchor for an image or chart at zero-based cell coordinates."""
    budget.stress(1)
    return ('<xdr:oneCellAnchor>'
            '<xdr:from><xdr:col>%d</xdr:col><xdr:colOff>0</xdr:colOff>'
            '<xdr:row>%d</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
            '<xdr:ext cx="%d" cy="%d"/>%s<xdr:clientData/>'
            '</xdr:oneCellAnchor>' % (col, row, cx, cy, payload))


def _drawing_xml(anchors):
    """Корневой wsDr со всеми якорями рисунков и диаграмм листа."""
    return (_DECL + '<xdr:wsDr xmlns:xdr="%s" xmlns:a="%s" xmlns:r="%s">%s</xdr:wsDr>'
            % (_XDR, "http://schemas.openxmlformats.org/drawingml/2006/main", _R,
               "".join(anchors)))

# ---- ooxml_wml ----
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_A = NS["a"]      # пространство DrawingML — из общего словаря ooxml_xml
_WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_W_NAMESPACES = {"w": _W, "r": _R, "wp": _WP, "a": _A, "wps": _WPS, "mc": _MC}


def _w_ns_attrs():
    return "".join(' xmlns:%s="%s"' % pair for pair in _W_NAMESPACES.items())

# EMU_PER_PT — из ядра (core_units): одно определение на семейство.

# размеры листа в twip (1/20 pt); A4 книжная/альбомная, Letter
PAGE_SIZES = {
    "A4": (11906, 16838, ""),
    "A4-landscape": (16838, 11906, ' w:orient="landscape"'),
    "letter": (12240, 15840, ""),
    "letter-landscape": (15840, 12240, ' w:orient="landscape"'),
}


def _w_esc(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _w_first(node, *tags):
    for c in node.children:
        if c.is_element() and c.tag in tags:
            return c
    return None


# --------------------------------------------------------------------------
# CSS -> DOCX: что DOCX умеет выразить
# --------------------------------------------------------------------------
# Роль элемента (абзац, контейнер, пункт, прогон), наследование и геометрия
# контейнеров — общий слой ir_boxes (правила CSS, одни для всех писателей
# семейства). Здесь — только отображение в WordprocessingML и перечень того,
# что DOCX выражает. Свойство, которое нигде не подействовало, — IGNORED в
# канале предупреждений документа (core_warn); документ создаётся.
_W_BORDERS = frozenset(("border", "border-top", "border-right",
                        "border-bottom", "border-left"))
_W_FILL = frozenset(("background", "background-color"))
_W_PADDING = frozenset(("padding-top", "padding-right", "padding-bottom",
                        "padding-left"))
_W_PARAGRAPH_STYLE = frozenset(("text-align", "line-height", "text-indent"))
_W_CAPS = {
    "inline": _W_FILL,
    "para": (frozenset(("white-space", "margin-top", "margin-right",
                        "margin-bottom", "margin-left", "page-break-before",
                        "page-break-after"))
             | _W_PADDING | _W_BORDERS | _W_FILL),
    "cell": _W_BORDERS | _W_FILL | _W_PADDING | frozenset(("vertical-align",)),
    "row": _W_FILL,
    "table": frozenset(("width", "border")),
}
#: Неделимые блоки писателя DOCX и что каждый принимает.
_W_ATOM_CAPS = {
    "table": _W_CAPS["table"],
    "shape": (frozenset(("position", "left", "top", "width", "height",
                         "border", "border-radius", "box-shadow",
                         "text-align"))
              | _W_FILL | RUN_PROPS),
    "hr": frozenset(("border", "border-bottom", "border-top")),
    "chart": frozenset(),
    "md": frozenset(),
}
#: Что принимают строчные объекты (картинка, <page/>): отдельно стоящие,
#: они — анонимный абзац из одного прогона (тот же XML, что прежний блок).
_W_INLINE_OBJECT_CAPS = {"img": frozenset(("width", "height"))}
#: Теги, которые поток пропускает: колонтитулы, тема, блобы — писатель
#: берёт их сам; <section> — разрыв раздела (делится до потока).
_W_SKIP = ("header", "footer", "theme", "blob")
#: Стиль тегов DOCX поверх стиля HTML: текст фигуры — 14 pt по центру.
_W_TAG_DEFAULTS = {"shape": {"text-align": "center",
                             "font-size": Length(14.0, "pt")},
                   "header": {"text-align": "center",
                              "text-indent": Length(0.0, "pt")},
                   "footer": {"text-align": "center",
                              "text-indent": Length(0.0, "pt")}}


def _w_atom_of(node, style):
    """position:absolute у любого блока — плавающая фигура (как <shape>)."""
    if node.tag not in ("shape", "img") and style.get("position") == "absolute":
        return "shape"
    return None


class _WordFlow(Flow):
    def writer_checks(self, node, role, prop):
        if role == "atom":
            return node.tag == "page"
        if role in ("para", "container"):
            return prop in RUN_PROPS or prop in _W_PARAGRAPH_STYLE
        return prop in RUN_PROPS


def _w_flow(root, budget, base_size):
    """Поток документа по правилам CSS (ir_boxes) с возможностями DOCX."""
    budget.stress(1)
    return _WordFlow(root, budget, "docx", _W_CAPS,
                atoms=_W_ATOM_CAPS.keys(),
                atom_caps=dict(_W_ATOM_CAPS, **_W_INLINE_OBJECT_CAPS),
                skip=_W_SKIP, tag_defaults=_W_TAG_DEFAULTS,
                base={"font-size": Length(base_size, "pt")},
                atom_of=_w_atom_of, frames=True)


def _w_shading(fill, flow, node, what, origin=None):
    """Заливка свойства Word: цвет, явный сброс или отказ с причиной."""
    if fill is None:
        return ""
    if fill == "none":
        return '<w:shd w:val="nil"/>'
    if isinstance(fill, str) and fill.startswith("linear-gradient"):
        _w_property_issue(flow, node, "background", what,
                          "a gradient background cannot be represented by Word shading", origin)
        return ""
    color = css_hex(fill)
    return '<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % color if color else ""


# --------------------------------------------------------------------------
# Прогоны
# --------------------------------------------------------------------------
def _w_style_issue(style, prop, flow, node, target, reason, code=IGNORED):
    """Сообщение о решении писателя с источником выигравшего объявления."""
    origin = style.origins.get(prop)
    if origin is None:
        return
    _w_property_issue(flow, node, prop, target, reason, origin, code)


def _w_property_issue(flow, node, prop, target, reason, origin=None, code=IGNORED):
    if origin is not None:
        node = origin.node or node
        prop += " (%s)" % origin.kind
    tag = "<%s>" % node.tag if node is not None else None
    warnings_of(flow.budget).add(code, "docx", tag,
                                "style %s on %s: %s" % (prop, target, reason))


def _w_rpr(style, bg, flow, node=None, *, target="text run", bg_origin=None):
    """Свойства прогона из ВЫЧИСЛЕННОГО стиля (CT_RPr §17.3.2, порядок
    схемы: rFonts, b, i, strike, color, spacing, sz, szCs, u, shd).
    Кегль из разметки пишется и при совпадении с базовым. Умолчание
    формата даёт выбрать кегль стилю Word, например Heading1."""
    flow.budget.stress(1)
    rpr, consumed = [], set()

    def value(prop):
        consumed.add(prop)
        return style.get(prop)

    font = css_font_name(value("font-family"))
    if font:
        # §17.3.2.26 rFonts: ЛЮБОЕ имя как есть; шрифт не вшивается
        rpr.append(_wml_fonts(font, None))
    for key, tag, enabled in (("font-weight", "b", "bold"),
                              ("font-style", "i", "italic")):
        toggle = value(key)
        if toggle == enabled:
            rpr.append("<w:%s/><w:%sCs/>" % (tag, tag))
        elif toggle == "normal":
            rpr.append('<w:%s w:val="0"/><w:%sCs w:val="0"/>' % (tag, tag))
    deco = value("text-decoration")
    if deco == "line-through":
        rpr.append("<w:strike/>")
    elif deco in ("none", "underline"):
        rpr.append('<w:strike w:val="0"/>')
    raw_color = value("color")
    color = "auto" if raw_color == "none" else css_hex(raw_color)
    if color:
        rpr.append('<w:color w:val="%s"/>' % color)
    spacing = value("letter-spacing")
    if spacing is not None:
        if spacing.is_relative():
            _w_style_issue(style, "letter-spacing", flow, node, target,
                           "needs an absolute length")
        else:
            twips = int(round(spacing.to_pt() * 20))
            rpr.append('<w:spacing w:val="%d"/>' % twips)
    size = value("font-size")
    if size is not None and "font-size" in style.origins:
        if size.is_relative() or size.to_pt() <= 0:
            _w_style_issue(style, "font-size", flow, node, target,
                           "needs a positive absolute size")
        else:
            half = max(1, int(round(size.to_pt() * 2)))
            rpr.append('<w:sz w:val="%d"/><w:szCs w:val="%d"/>' % (half, half))
    if deco == "underline":
        rpr.append('<w:u w:val="single"/>')
    elif deco in ("none", "line-through"):
        rpr.append('<w:u w:val="none"/>')
    direct_fill = value("background")
    direct_color = value("background-color")
    if target == "PAGE field" and (direct_fill is not None or direct_color is not None):
        bg = direct_fill if direct_fill is not None else direct_color
        bg_origin = style.origins.get("background" if direct_fill is not None else "background-color")
    shading = _w_shading(bg, flow, node, target, bg_origin)
    if shading:
        rpr.append(shading)
    if target == "PAGE field":
        for prop, origin in style.origins.items():
            if origin.node is node and prop not in consumed:
                _w_style_issue(style, prop, flow, node, target,
                               "does not apply to the field's text")
    return "<w:rPr>%s</w:rPr>" % "".join(rpr) if rpr else ""


def _w_run_xml(run, flow, ctx, page_field=False):
    """Run (ir_boxes) -> XML прогона: текст, разрыв строки, картинка,
    <page/> (номер страницы в колонтитуле, иначе разрыв страницы)."""
    if run.kind == "page":
        if page_field:
            return wml_page_field(rpr=_w_rpr(run.style, run.bg, flow, run.node,
                                             target="PAGE field", bg_origin=run.bg_origin))
        for prop, origin in run.style.origins.items():
            if origin.node is run.node:
                _w_style_issue(run.style, prop, flow, run.node, "page break",
                               "has no text to format")
        return '<w:r><w:br w:type="page"/></w:r>'
    if run.kind == "img":
        if ctx.get("shape_text"):
            skip_office_picture(run.node, "docx", "place the picture in a paragraph outside the shape", flow.budget)
            return ""
        return _img_run_xml(run.node, ctx, flow.budget) or ""
    rpr = _w_rpr(run.style, run.bg, flow, run.node, bg_origin=run.bg_origin)
    if run.kind == "br":
        return "<w:r>%s<w:br/></w:r>" % rpr
    return ('<w:r>%s<w:t xml:space="preserve">%s</w:t></w:r>'
            % (rpr, _w_esc(run.text)))


# --------------------------------------------------------------------------
# CSS фигуры (переиспользуем разбор из pml-логики, кратко)
# --------------------------------------------------------------------------
def _w_runs_xml(runs, flow, ctx, page_field=False):
    def relationship(link):
        href = link.attrs["href"]
        if href.startswith("#"):
            flow.ignored(link, "internal hyperlink needs a Word bookmark")
            return None
        return _w_relation(ctx, "hyperlink", href, "External")

    return wml_linked_runs(((run.link, _w_run_xml(run, flow, ctx, page_field)) for run in runs), relationship)


def _w_len_pt(value, default=None, *, budget):
    budget.stress(1)
    if value is None:
        return default
    if hasattr(value, "to_pt"):
        return value.to_pt()
    if isinstance(value, (int, float)):
        return float(value)
    return parse_length(str(value), budget=budget).to_pt()


def _w_fill_of(style, *, budget):
    budget.stress(1)
    bg = style.get("background") or style.get("background-color")
    if bg is None:
        return None
    if isinstance(bg, str) and bg.strip().startswith("linear-gradient"):
        return _w_gradient_of(bg, budget=budget)
    colour = css_hex(bg)
    return fill_solid(colour) if colour else None     # none — без заливки


def _w_gradient_of(css, *, budget):
    budget.stress(1)
    inner = css[css.index("(") + 1:css.rindex(")")]
    parts = [p.strip() for p in inner.split(",")]
    angle = 180.0
    if parts and parts[0].endswith("deg"):
        angle = float(parts[0][:-3]); parts = parts[1:]
    stops = []
    for i, p in enumerate(parts):
        bits = p.split()
        pos = (float(bits[1].rstrip("%")) / 100.0 if len(bits) > 1
               else i / float(max(1, len(parts) - 1)))
        stops.append((pos, bits[0].lstrip("#")))
    return fill_gradient(stops, css_angle_to_ooxml(angle), budget=budget)


def _emu(pt):
    return int(round(pt * EMU_PER_PT))


def _floating_shape(node, sid, flow, ctx):
    """Фигура как плавающий объект (wp:anchor) через mc:AlternateContent.

    Привязка: `position:absolute` — к странице (left/top от угла листа),
    без обтекания: фигура лежит поверх текста, как велено. Иначе — к своему
    абзацу (left от края колонки, top от абзаца; оба по умолчанию 0) с
    обтеканием сверху и снизу: текст не заходит под фигуру.

    Основная ветвь (mc:Choice) — wps:wsp, её понимают Word 2010+ и LibreOffice.
    Запасная (mc:Fallback) — простой прямоугольник VML пропущен ради краткости;
    современные читатели берут Choice.

    Оформление — вычисленный стиль (ir_boxes): своё у фигуры и
    унаследованное; текст — прогоны потока (жирный, цвет, шрифт…)."""
    budget = flow.budget
    budget.stress(1)
    style = flow.style(node)
    absolute = style.get("position") == "absolute"
    need = ("left", "top", "width", "height") if absolute else ("width", "height")
    missing = [k for k in need if k not in style]
    if missing:
        raise MalformedError("docx: <%s> needs %s" % (node.tag, ", ".join(need)))
    for key in ("left", "top", "width", "height"):
        if getattr(style.get(key), "unit", None) == "%":
            raise UnsupportedError("docx: percent %s of <%s> is not supported"
                                   % (key, node.tag))
    x = _w_len_pt(style.get("left"), 0.0, budget=budget)
    y = _w_len_pt(style.get("top"), 0.0, budget=budget)
    w = _w_len_pt(style["width"], budget=budget)
    h = _w_len_pt(style["height"], budget=budget)
    geom = node.attrs.get("geom", "rect")
    radius = style.get("border-radius")
    if radius is not None and geom == "rect":
        geom = "roundRect"
    adjust = ({"adj": radius_to_adj(_w_len_pt(radius, budget=budget), w, h)}
              if radius is not None and geom == "roundRect" else None)

    fill = _w_fill_of(style, budget=budget) or fill_solid("FFFFFF")
    stroke = drawing_line_from_border(style.get("border"), node, flow, ctx.get("strict"))
    effect = None
    if style.get("box-shadow"):
        b = str(style["box-shadow"]).split()
        effect = shadow(_w_len_pt(b[0], budget=budget) if b else 3, _w_len_pt(b[1], budget=budget) if len(b) > 1 else 3,
                        _w_len_pt(b[2], budget=budget) if len(b) > 2 else 5,
                        (css_hex(b[3]) if len(b) > 3 else None) or "000000", 0.4)

    # текст фигуры — прогоны потока (вычисленный стиль, CSS-наследование)
    paragraphs = []
    shape_ctx = dict(ctx, shape_text=True)
    align = str(style.get("text-align", "center"))

    for block in flow.blocks(node):
        if not isinstance(block, Para):
            raise UnsupportedError("docx: <%s> inside a shape needs a separate document block" % block.node.tag)
        paragraphs.append(_w_para_xml(block, flow, shape_ctx, ctx.get("page_field", False), align))

    sp_pr = (prst_geom(geom, adjust) + fill + stroke + (effect or ""))
    wsp = ('<wps:wsp><wps:cNvSpPr/><wps:spPr>'
           '<a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm>%s'
           '</wps:spPr><wps:txbx><w:txbxContent>%s</w:txbxContent></wps:txbx>'
           '<wps:bodyPr rot="0" anchor="ctr" lIns="0" tIns="0" rIns="0" '
           'bIns="0" anchorCtr="0"/></wps:wsp>'
           % (_emu(w), _emu(h), sp_pr,
              "".join(paragraphs) or "<w:p/>"))

    if absolute:
        frame_h, frame_v, wrap = "page", "page", "<wp:wrapNone/>"
    else:
        frame_h, frame_v, wrap = "column", "paragraph", "<wp:wrapTopAndBottom/>"
    anchor = ('<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" '
              'relativeHeight="%d" behindDoc="0" locked="0" layoutInCell="1" '
              'allowOverlap="1"><wp:simplePos x="0" y="0"/>'
              '<wp:positionH relativeFrom="%s"><wp:posOffset>%d</wp:posOffset>'
              '</wp:positionH><wp:positionV relativeFrom="%s">'
              '<wp:posOffset>%d</wp:posOffset></wp:positionV>'
              '<wp:extent cx="%d" cy="%d"/>'
              '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
              '%s<wp:docPr id="%d" name="Shape%d"/>'
              '<wp:cNvGraphicFramePr/>'
              '<a:graphic xmlns:a="%s"><a:graphicData '
              'uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
              '%s</a:graphicData></a:graphic></wp:anchor>'
              % (sid, frame_h, _emu(x), frame_v, _emu(y), _emu(w), _emu(h),
                 wrap, sid, sid, _A, wsp))

    return ('<w:p><w:r><mc:AlternateContent>'
            '<mc:Choice Requires="wps"><w:drawing>%s</w:drawing></mc:Choice>'
            '<mc:Fallback><w:pict/></mc:Fallback>'
            '</mc:AlternateContent></w:r></w:p>' % anchor)


# --------------------------------------------------------------------------
# Рамки абзаца и ячейки
# --------------------------------------------------------------------------
_W_BORDER_VAL = {"solid": "single", "dashed": "dashed", "dotted": "dotted",
                 "double": "double", "dashdot": "dotDash"}


def _w_border_xml(side, raw, flow, node):
    """Одна сторона рамки (§17.3.4): CSS-рамка -> <w:side …/>; нет рамки —
    w:val="nil" (явно снимает рамку стиля); не разобралась — IGNORED."""
    flow.budget.stress(1)
    try:
        spec = css_border(raw, flow.budget)
    except MalformedError as e:
        flow.ignored(node, "style border-%s: %s" % (side, e))
        return ""
    if spec is None:
        return '<w:%s w:val="nil"/>' % side
    width, kind, colour = spec
    eighths = max(2, min(96, int(round(width * 8))))
    return ('<w:%s w:val="%s" w:sz="%d" w:space="1" w:color="%s"/>'
            % (side, _W_BORDER_VAL[kind], eighths, colour or "auto"))


# --------------------------------------------------------------------------
# Абзацы и списки
# --------------------------------------------------------------------------
_HEADING = {"h1": "Heading1", "h2": "Heading2", "h3": "Heading3",
            "h4": "Heading4", "h5": "Heading5", "h6": "Heading6"}
_JC = {"left": "left", "center": "center", "right": "right", "justify": "both"}
#: Отступы уровней списка (twip) — те же, что в numbering.xml.
_W_LIST_STEP = 360
_W_LIST_HANG = 360


def _w_list_left(level):
    return 720 + level * _W_LIST_STEP


class _WNumbering(object):
    """Нумерация документа: на каждое дерево списков (внешний ul/ol) —
    свой abstractNum (вид уровня — от списка этого уровня: ul — маркер,
    ol — номер «1.», start — атрибут ol) и свой w:num: каждый список
    нумеруется с начала (прежде все списки, и ol тоже, шли маркерами одной
    нумерации)."""

    def __init__(self, abstract_start=0, num_start=1):
        self.trees = []                  # [(id внешнего, {уровень: (ol, start)})]
        self._ids = {}
        self._abstract_start = abstract_start
        self._num_start = num_start

    def num_id(self, mark):
        key = id(mark.top)
        if key not in self._ids:
            self.trees.append({})
            self._ids[key] = len(self.trees)
        levels = self.trees[self._ids[key] - 1]
        if mark.level not in levels:
            start = 1
            if mark.ordered and mark.node is not None:
                raw = mark.node.attrs.get("start")
                if raw is not None and str(raw).strip().lstrip("-").isdigit():
                    start = max(0, int(str(raw).strip()))
            levels[mark.level] = (mark.ordered, start)
        return self._num_start + self._ids[key] - 1

    def xml(self):
        """numbering.xml: abstractNum на дерево, w:num на дерево."""
        bullets = ("•", "o", "▪")
        abstract, nums = [], []
        trees = self.trees or [{}]
        for n, levels in enumerate(trees):
            lvls = []
            for i in range(9):
                ordered, start = levels.get(i, (False, 1))
                if ordered:
                    fmt, text = "decimal", "%%%d." % (i + 1)
                else:
                    fmt, text = "bullet", bullets[i % 3]
                lvls.append(
                    '<w:lvl w:ilvl="%d"><w:start w:val="%d"/>'
                    '<w:numFmt w:val="%s"/><w:lvlText w:val="%s"/>'
                    '<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="%d" '
                    'w:hanging="%d"/></w:pPr></w:lvl>'
                    % (i, start, fmt, text, _w_list_left(i), _W_LIST_HANG))
            abstract.append('<w:abstractNum w:abstractNumId="%d">%s'
                            '</w:abstractNum>' % (n + self._abstract_start, "".join(lvls)))
            nums.append('<w:num w:numId="%d"><w:abstractNumId w:val="%d"/>'
                        '</w:num>' % (n + self._num_start, n + self._abstract_start))
        return (_DECL + '<w:numbering xmlns:w="%s">%s%s</w:numbering>'
                % (_W, "".join(abstract), "".join(nums)))


def _w_para_xml(para, flow, ctx, page_field=False, jc_default=None):
    """Para (ir_boxes) -> <w:p>. CT_PPr (§17.3.1), порядок схемы: pStyle,
    pageBreakBefore, numPr, pBdr, shd, spacing, ind, jc."""
    budget = flow.budget
    budget.stress(1)
    st, box, mark = para.style, para.box, para.list
    node = para.node
    ppr = []
    style_id = ctx.get("heading_styles", _HEADING).get(para.role)
    if style_id:
        ppr.append('<w:pStyle w:val="%s"/>' % xml_attr(style_id))
    if box.break_before:
        ppr.append("<w:pageBreakBefore/>")
    if mark is not None and mark.marker:
        ppr.append('<w:numPr><w:ilvl w:val="%d"/><w:numId w:val="%d"/>'
                   '</w:numPr>' % (min(mark.level, 8),
                                   ctx["numbering"].num_id(mark)))
    paint = box.paint
    borders = []
    for side in ("top", "left", "bottom", "right"):
        prop = "border-" + side
        if prop in paint:
            borders.append(_w_border_xml(side, paint[prop], flow,
                                         paint.source_node(prop, node)))
    sides = "".join(borders)
    if sides:
        ppr.append("<w:pBdr>%s</w:pBdr>" % sides)
    shading = _w_shading(paint.get("background"), flow, node, "paragraph",
                         paint.origins.get("background"))
    if shading:
        ppr.append(shading)
    spacing = []
    for value, attr in ((box.before, "before"), (box.after, "after")):
        if value is None and ctx.get("shape_text"):
            value = 0
        if value is not None:
            spacing.append('w:%s="%d"' % (attr, int(round(max(0.0, value)
                                                           * 20))))
    lh = st.get("line-height", 1 if ctx.get("shape_text") else None)
    if lh is not None:
        if lh <= 0:
            _w_style_issue(st, "line-height", flow, node, "paragraph",
                           "needs a positive multiplier")
        else:
            spacing.append('w:line="%d" w:lineRule="auto"'
                           % int(round(240 * lh)))
    if spacing:
        ppr.append("<w:spacing %s/>" % " ".join(spacing))
    ind = _w_ind(para, flow)
    if ctx.get("shape_text") and mark is None and "w:firstLine=" not in ind and "w:hanging=" not in ind:
        ind = (ind + ' w:firstLine="0"').strip()
    if ind:
        ppr.append("<w:ind %s/>" % ind)
    align = st.get("text-align") or jc_default
    if align in _JC:
        ppr.append('<w:jc w:val="%s"/>' % _JC[align])
    if not style_id and para.role in _HEADING:
        ppr.append('<w:outlineLvl w:val="%s"/>' % (int(para.role[1]) - 1))
    body = _w_runs_xml(para.runs, flow, ctx, page_field)
    if box.break_after and not page_field:
        body += '<w:r><w:br w:type="page"/></w:r>'
    ppr_xml = "".join(ppr)
    ppr_xml = "<w:pPr>%s</w:pPr>" % ppr_xml if ppr_xml else ""
    return "<w:p>%s%s</w:p>" % (ppr_xml, body)


def _w_ind(para, flow):
    """w:ind абзаца: отступы от контейнеров и своих полей (Box), первая
    строка — text-indent (наследуется); у списка — от отступа уровня:
    маркер висит слева (hanging), продолжение пункта — вровень с текстом."""
    box, mark = para.box, para.list
    ti = para.style.get("text-indent")
    if ti is not None and ti.is_relative():
        _w_style_issue(para.style, "text-indent", flow, para.node, "paragraph",
                       "needs an absolute length")
        ti = None
    if ti is not None:
        ti = ti.to_pt()
    extra = int(round(box.left * 20))
    right = int(round(box.right * 20))
    parts = []
    if mark is not None:
        if mark.marker and not extra and not right and ti is None:
            return ""                       # отступ — из нумерации
        parts.append('w:left="%d"' % (_w_list_left(min(mark.level, 8))
                                       + extra))
        if right:
            parts.append('w:right="%d"' % right)
        if ti is not None:
            parts.append(_w_first_indent(ti))
        elif mark.marker:
            parts.append('w:hanging="%d"' % _W_LIST_HANG)
        else:
            parts.append('w:firstLine="0"')
        return " ".join(parts)
    def explicit(side):
        return any(key in para.style.origins and para.style[key].unit not in ("%", "ch")
                   for key in ("margin-" + side, "padding-" + side))

    if extra or explicit("left"):
        parts.append('w:left="%d"' % extra)
    if right or explicit("right"):
        parts.append('w:right="%d"' % right)
    if ti is not None:
        parts.append(_w_first_indent(ti))
    return " ".join(parts)


def _w_first_indent(pt):
    twips = int(round(pt * 20))
    if twips < 0:
        return 'w:hanging="%d"' % -twips
    return 'w:hanging="0" w:firstLine="%d"' % twips


def _w_blocks_xml(items, flow, ctx, jc_default=None):
    """Поток (Para | Atom) -> XML блоков по порядку. Две таблицы подряд
    Word сливает в одну — между ними пустой абзац высотой 1 pt."""
    out = []
    for item in items:
        flow.budget.stress(1)
        if isinstance(item, Para):
            frag = _w_para_xml(item, flow, ctx, ctx.get("page_field", False),
                               jc_default)
        else:
            frag = _w_atom_xml(item, flow, ctx)
        if not frag:
            continue
        if out and out[-1].endswith("</w:tbl>") and frag.startswith("<w:tbl>"):
            out.append(_w_spacer(1.0))
        out.append(frag)
    return out


def _w_spacer(pt):
    """Пустой абзац точной высоты (поле снаружи рамки, зазор между
    таблицами)."""
    return ('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="%d" '
            'w:lineRule="exact"/></w:pPr></w:p>' % max(20, int(round(pt * 20))))


def _w_frame_xml(frame, flow, ctx):
    """Frame (ir_boxes) -> таблица из одной ячейки: рамка и фон бокса —
    у ячейки, padding — поля ячейки, margin слева/справа — отступ и ширина
    таблицы, сверху/снизу — абзацы-зазоры; внутри — поток блоков. Так
    рамку вокруг нескольких абзацев делает сам Word (§17.4)."""
    budget = flow.budget
    budget.stress(1)
    node, box = frame.node, frame.box
    out = []
    if box.break_before:
        out.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    if box.before:
        out.append(_w_spacer(box.before))
    ind = int(round(box.left * 20))
    width = max(720, int(round(ctx.get("text_width", 481.9) * 20))
                - ind - int(round(box.right * 20)))
    sides = "".join(_w_border_xml(side, frame.border[side], flow, node)
                    for side in ("top", "left", "bottom", "right")
                    if side in frame.border)
    props = ['<w:tcW w:w="%d" w:type="dxa"/>' % width]
    if sides:
        props.append("<w:tcBorders>%s</w:tcBorders>" % sides)
    fill_prop = "background" if "background" in frame.style else "background-color"
    shading = _w_shading(frame.background, flow, node, "framed block",
                         frame.style.origins.get(fill_prop))
    if shading:
        props.append(shading)
    props.append("<w:tcMar>%s</w:tcMar>" % "".join(
        '<w:%s w:w="%d" w:type="dxa"/>' % (side, int(round(max(
            0.0, frame.padding.get(side, 0.0)) * 20)))
        for side in ("top", "left", "bottom", "right")))
    blocks = _w_blocks_xml(frame.items, flow, ctx)
    if not blocks or not blocks[-1].startswith("<w:p"):
        blocks.append(_W_EMPTY_P)
    out.append('<w:tbl><w:tblPr><w:tblW w:w="%d" w:type="dxa"/>'
               '<w:tblInd w:w="%d" w:type="dxa"/><w:tblLayout w:type="fixed"/>'
               '</w:tblPr><w:tblGrid><w:gridCol w:w="%d"/></w:tblGrid>'
               '<w:tr><w:tc><w:tcPr>%s</w:tcPr>%s</w:tc></w:tr></w:tbl>'
               % (width, ind, width, "".join(props), "".join(blocks)))
    if box.after:
        out.append(_w_spacer(box.after))
    if box.break_after:
        out.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    return "".join(out)


def _w_atom_xml(atom, flow, ctx):
    """Неделимый блок DOCX -> XML."""
    kind, node, budget = atom.tag, atom.node, flow.budget
    if kind == "table":
        return _table(node, flow, ctx)
    if kind == "frame":
        return _w_frame_xml(atom, flow, ctx)
    if kind == "hr":
        return _hr_paragraph(node, flow)
    if kind == "md":
        raise UnsupportedError("docx: <md> is not supported; use <table>")
    if kind == "chart":
        return _chart_paragraph(node, _w_drawing_id(ctx), ctx,
                                strict_=False, budget=budget)
    if kind == "shape":
        return _floating_shape(node, _w_drawing_id(ctx), flow, ctx)
    raise UnsupportedError("docx: <%s> is not supported" % node.tag)


# --------------------------------------------------------------------------
# Таблицы
# --------------------------------------------------------------------------
def _table(node, flow, ctx):
    """<table> -> <w:tbl> по ОБЩЕЙ модели таблицы HTML (ir_table.form_table:
    свободные места, colspan/rowspan, неявные строки, thead/tbody/tfoot).

    Слияния — по ECMA-376: по горизонтали `w:gridSpan` (§17.4.17) одной
    ячейкой, по вертикали `w:vMerge` (§17.4.85): restart у якоря, продолжение
    — ячейкой той же ширины в каждой следующей строке. Строки <thead> —
    повторяемая шапка `w:tblHeader` (§17.4.49). Место без ячейки — пустая
    ячейка. Ширины колонок равные; содержимое ячейки — поток абзацев
    (ir_boxes: абзацы, списки, вложенные таблицы); текстовые свойства
    таблицы, строки и ячейки наследуются её абзацами."""
    budget = flow.budget
    budget.stress(1)
    tgrid = form_table(node, budget)
    try:
        return _table_xml(tgrid, node, flow, ctx)
    finally:
        budget.release(tgrid.charged)            # сетка умирает


_GRID_SIDES = ("top", "left", "bottom", "right", "insideH", "insideV")
_CELL_SIDES = ("top", "left", "bottom", "right")
_W_EMPTY_P = '<w:p><w:r><w:t xml:space="preserve"></w:t></w:r></w:p>'


def _table_xml(tgrid, node, flow, ctx):
    """TableGrid -> XML <w:tbl> (см. _table)."""
    budget = flow.budget
    budget.stress(1)
    style = flow.style(node)
    ncols = tgrid.width
    if tgrid.height == 0 or ncols == 0:
        return ""

    # ширина: своя (width, pt или %) или полоса A4 при полях 1"
    available = max(1, int(round(ctx["text_width"] * 20)))
    total_w, tbl_w = available, '<w:tblW w:w="%d" w:type="dxa"/>' % available
    width = style.get("width")
    if width is not None:
        if width.unit == "%":
            pct = max(1.0, min(100.0, width.value))
            if pct != width.value:
                _w_style_issue(style, "width", flow, node, "table",
                               "constrained to 1–100% of the text area", APPROXIMATED)
            total_w = int(round(available * pct / 100.0))
            tbl_w = '<w:tblW w:w="%d" w:type="pct"/>' % int(round(pct * 50))
        else:
            total_w = max(1, int(round(width.to_pt({"em": 11.0}) * 20)))
            tbl_w = '<w:tblW w:w="%d" w:type="dxa"/>' % total_w
    col_w = max(1, total_w // ncols)
    grid = "".join('<w:gridCol w:w="%d"/>' % col_w for _ in range(ncols))

    # свойства таблицы: границы — сетка (своя рамка таблицы — на все линии)
    edge = style.get("border")
    borders = "".join(
        _w_border_xml(s, edge, flow, node) if edge is not None else
        '<w:%s w:val="single" w:sz="4" w:space="0" w:color="auto"/>' % s
        for s in _GRID_SIDES)
    table_style = ctx.get("table_style", "TableGrid")
    style_xml = '<w:tblStyle w:val="%s"/>' % xml_attr(table_style) if table_style else ""
    tbl_pr = ('<w:tblPr>%s%s<w:tblBorders>%s</w:tblBorders></w:tblPr>'
              % (style_xml, tbl_w, borders))

    out = ["<w:tbl>", tbl_pr, "<w:tblGrid>%s</w:tblGrid>" % grid]
    for y, line in enumerate(tgrid.slots):
        budget.stress(1)
        budget.stress(ncols)
        head = any(c is not None and c.group == "thead" for c in line)
        out.append("<w:tr><w:trPr><w:tblHeader/></w:trPr>" if head
                   else "<w:tr>")
        for x, cell in enumerate(line):
            if cell is not None and x != cell.col:
                continue                         # внутри gridSpan соседа
            span = cell.colspan if cell is not None else 1
            # CT_TcPr (§17.4.70): tcW, gridSpan, vMerge, tcBorders, shd,
            # tcMar, vAlign
            props = ['<w:tcW w:w="%d" w:type="dxa"/>' % (col_w * span)]
            if span > 1:
                props.append('<w:gridSpan w:val="%d"/>' % span)
            body = _W_EMPTY_P
            if cell is not None and cell.rowspan > 1:
                props.append('<w:vMerge w:val="restart"/>' if cell.row == y
                             else "<w:vMerge/>")
            if cell is not None:
                td = cell.element
                if cell.tr is not None:
                    flow.check(cell.tr, "row")
                flow.check(td, "cell")
                st = flow.style(td)
                sides = "".join(
                    _w_border_xml(side, st.get("border-" + side,
                                               st.get("border")), flow, td)
                    for side in _CELL_SIDES
                    if st.get("border-" + side, st.get("border")) is not None)
                if sides:
                    props.append("<w:tcBorders>%s</w:tcBorders>" % sides)
                fill_node = td
                fill_style = st
                raw_fill = fill_style.get("background", fill_style.get("background-color"))
                if raw_fill is None and cell.tr is not None:
                    fill_node = cell.tr
                    fill_style = flow.style(fill_node)
                    raw_fill = fill_style.get("background", fill_style.get("background-color"))
                fill_prop = "background" if "background" in fill_style else "background-color"
                origin = fill_style.origins.get(fill_prop)
                shading = _w_shading(raw_fill, flow, fill_node, "table cell", origin)
                if shading:
                    props.append(shading)
                margins = []
                for side in ("top", "left", "bottom", "right"):
                    pad = st.get("padding-" + side)
                    if pad is not None and not pad.is_relative():
                        margins.append('<w:%s w:w="%d" w:type="dxa"/>' % (
                            side, int(round(max(0.0, pad.to_pt()) * 20))))
                if margins:
                    props.append("<w:tcMar>%s</w:tcMar>" % "".join(margins))
                valign = st.get("vertical-align")
                if valign:
                    props.append('<w:vAlign w:val="%s"/>' % {
                        "top": "top", "middle": "center",
                        "bottom": "bottom"}[valign])
                if cell.row == y:
                    cell_ctx = dict(ctx, text_width=col_w * span / 20.0)
                    blocks = _w_blocks_xml(flow.cell(td), flow, cell_ctx)
                    # ячейка обязана кончаться абзацем (§17.4.66)
                    if not blocks or not blocks[-1].startswith("<w:p"):
                        blocks.append(_W_EMPTY_P)
                    body = "".join(blocks)
            out.append("<w:tc><w:tcPr>%s</w:tcPr>%s</w:tc>"
                       % ("".join(props), body))
        out.append("</w:tr>")
    out.append("</w:tbl>")
    return "".join(out)


def _hr_paragraph(node, flow):
    """<hr> -> пустой абзац с нижней границей (линия во всю ширину)."""
    flow.budget.stress(1)
    st = flow.style(node)
    raw = st.get("border-bottom", st.get("border", st.get("border-top")))
    line_xml = (_w_border_xml("bottom", raw, flow, node) if raw is not None
                else '<w:bottom w:val="single" w:sz="6" w:space="1" '
                     'w:color="auto"/>')
    return "<w:p><w:pPr><w:pBdr>%s</w:pBdr></w:pPr></w:p>" % line_xml




def _img_run_xml(node, ctx, budget):
    """<img src=...> в docx -> RUN с inline-картинкой (<w:r><w:drawing>...).
    Байты берутся из <blob> или программного словаря images (ноль перегона)."""
    budget.stress(1)
    src = node.attrs.get("src")
    spec = resolve_image_ref(src, ctx["blobs"], ctx["images"], budget=budget)
    if spec is None:
        if ctx.get("strict"):
            raise MalformedError("image not found: %r" % src)
        return None
    size = _w_img_size(node, *spec, ctx, budget)
    kind, data, svg = prepare_office_picture(node, spec, size, budget)

    def picture_ref(blob, ext):
        part = ctx["pkg"].add_blob(blob, ext, root="word")
        return _w_relation(ctx, "image", part)

    rid = picture_ref(data, kind)
    svg_rid = picture_ref(svg, "svg") if svg is not None else None
    cx, cy = (_emu(v) for v in size)
    n = _w_drawing_id(ctx)
    xfrm = ('<a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            % (cx, cy))
    pic = picture("pic", n, node.attrs.get("alt", "Picture %d" % n),
                  xfrm, rid, svg_rid=svg_rid, no_nvpr=True, budget=budget)
    # pic: объявляется на graphicData (в docx нет слайда, где он был бы объявлен)
    pic = pic.replace(
        "<pic:pic>",
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/'
        '2006/picture">', 1)
    return ('<w:r><w:drawing>'
            '<wp:inline distT="0" distB="0" distL="0" distR="0">'
            '<wp:extent cx="%d" cy="%d"/>'
            '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
            '<wp:docPr id="%d" name="Picture %d"/>'
            '<wp:cNvGraphicFramePr><a:graphicFrameLocks '
            'xmlns:a="%s" noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            '<a:graphic xmlns:a="%s"><a:graphicData '
            'uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            '%s</a:graphicData></a:graphic>'
            '</wp:inline></w:drawing></w:r>'
            % (cx, cy, n, n, _A, _A, pic))


def _natural_px(kind, data, budget):
    """Размер картинки в пикселях из заголовка (PNG IHDR, JPEG SOF, SVG
    width/height/viewBox) или None."""
    budget.stress(1)
    try:
        if kind == "png" and data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            w, h = _wml_struct.unpack(">II", data[16:24])
            return (w, h) if w and h else None
        if kind == "jpeg":
            info = jpeg_info(data, budget)
            return (info[0], info[1]) if info and info[0] and info[1] else None
        if kind == "svg":
            return svg_pixel_size(data.decode("utf-8", "replace")
                                  if isinstance(data, bytes) else data)
    except INPUT_ERRORS:
        return None
    return None


def _w_img_size(node, kind, data, ctx, budget):
    """Размер картинки (pt): width/height из style; задан один — второй по
    пропорции картинки; не задано ничего — свой размер при 96 dpi, но не шире
    полосы набора; размер неизвестен — 12 × 7,2 см."""
    budget.stress(1)
    flow = ctx["flow"]
    st = flow.style(node)

    def size(key):
        v = st.get(key)
        if v is None:
            return None
        if v.unit == "%":
            flow.ignored(node, "style %s: percent needs the containing "
                               "block width" % key)
            return None
        return v.to_pt({"em": 11.0})

    w, h = size("width"), size("height")
    if w is not None and h is not None:
        return (w, h)
    px = _natural_px(kind, data, budget)
    if px is None:
        dw, dh = 340.2, 204.1                 # прежние 12 × 7,2 см
    else:
        dw, dh = px[0] * 0.75, px[1] * 0.75
    if w is not None:
        return (w, w * dh / dw)
    if h is not None:
        return (h * dw / dh, h)
    limit = ctx.get("text_width") or dw
    if dw > limit:
        dw, dh = limit, dh * limit / dw
    return (dw, dh)


def _chart_paragraph(node, sid, ctx, strict_, budget):
    """<chart> в docx -> абзац с inline w:drawing, ссылающимся на chart part."""
    budget.stress(1)
    ref = node.attrs.get("ref")
    obj = (ctx.get("objects") or {}).get(ref) if ref else None
    ctx["chart_seq"][0] += 1
    n = ctx["chart_seq"][0]
    # единая регистрация (редактируемо). Chart-объект -> его настройки.
    if obj is not None:
        _register_chart_obj(ctx["pkg"], "docx", n, obj, budget)
    else:
        ctype, title, series = parse_chart(node, budget, strict_)
        register_chart(ctx["pkg"], "docx", n, ctype, title, series, budget)
    rid = _w_relation(ctx, "chart", "word/charts/chart%d.xml" % n)
    # inline-размер: ~15см x 9см (5486400 x 3200400 EMU)
    cx, cy = 5486400, 3200400
    return ('<w:p><w:r><w:drawing>'
            '<wp:inline distT="0" distB="0" distL="0" distR="0">'
            '<wp:extent cx="%d" cy="%d"/>'
            '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
            '<wp:docPr id="%d" name="Chart %d"/><wp:cNvGraphicFramePr/>'
            '<a:graphic xmlns:a="%s"><a:graphicData '
            'uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            'xmlns:r="%s" r:id="%s"/></a:graphicData></a:graphic>'
            '</wp:inline></w:drawing></w:r></w:p>'
            % (cx, cy, sid, sid, _A, _R, rid))


# --------------------------------------------------------------------------
# Колонтитулы
# --------------------------------------------------------------------------
def _hf_xml(node, tag, flow, ctx, owner):
    """header/footer часть: поток абзацев (как тело: b, span, style, списки,
    таблицы); <page/> -> поле номера страницы. По центру и без отступа
    первой строки, если не задано иное (стиль тега _W_TAG_DEFAULTS)."""
    flow.budget.stress(1)
    items = flow.blocks(node)
    flow.apply_container(node, items)
    hf_ctx = dict(ctx, part=tag, doc_part=owner, page_field=True)
    body = "".join(_w_blocks_xml(items, flow, hf_ctx))
    root = "hdr" if tag == "header" else "ftr"
    return (_DECL + '<w:%s%s>%s</w:%s>'
            % (root, _w_ns_attrs(), body or "<w:p/>", root))


# --------------------------------------------------------------------------
# Служебные части: styles, settings, fontTable
# --------------------------------------------------------------------------
def _wml_fonts(name, theme_slot):
    """w:rFonts: ЛЮБОЕ имя шрифта как есть (шрифт не вшивается — Office
    подставит свой, наш рендер — свой Serif/Sans); нет имени — шрифт темы."""
    if name:
        n = xml_attr(name)            # значение атрибута: и кавычки тоже
        return '<w:rFonts w:ascii="%s" w:hAnsi="%s" w:cs="%s"/>' % (n, n, n)
    return ('<w:rFonts w:asciiTheme="%s" w:hAnsiTheme="%s"/>'
            % (theme_slot, theme_slot))


def _styles_xml(theme, ds=None):
    """styles.xml — ТОЛЬКО из оформления документа DocStyle (прежде числа
    были зашиты здесь). DocStyle.default() даёт прежнюю строку побайтно."""
    ds = ds or DocStyle.default()
    heads = ""
    for tag, sid in _HEADING.items():
        size = ds.heading_sizes.get(int(tag[1]), ds.font_size)
        color = ('w:val="%s"' % ds.heading_color if ds.heading_color
                 else wml_color_attrs(theme, "accent1"))
        heads += ('<w:style w:type="paragraph" w:styleId="%s"><w:name w:val="%s"/>'
                  '<w:basedOn w:val="Normal"/><w:pPr><w:keepNext/>'
                  '<w:spacing w:before="240" w:after="60"/></w:pPr>'
                  '<w:rPr>%s%s<w:sz w:val="%d"/><w:color %s/></w:rPr></w:style>'
                  % (sid, sid, _wml_fonts(ds.heading_font, "majorHAnsi"),
                     "<w:b/>" if ds.heading_bold else "",
                     ds.half_points(size), color))
    if ds.line_pt:
        line = 'w:line="%d" w:lineRule="exact"' % ds.twips(ds.line_pt)
    else:
        line = 'w:line="259" w:lineRule="auto"'
    indent = ('<w:ind w:firstLine="%d"/>' % ds.twips(ds.first_indent)
              if ds.first_indent else "")
    spacing = ('<w:spacing w:val="%d"/>' % ds.twips(ds.spacing_pt)
               if ds.spacing_pt else "")
    return (_DECL + '<w:styles xmlns:w="%s">'
            '<w:docDefaults><w:rPrDefault><w:rPr>'
            '%s%s<w:sz w:val="%d"/></w:rPr></w:rPrDefault>'
            '<w:pPrDefault><w:pPr><w:spacing w:after="%d" %s/>%s'
            '</w:pPr></w:pPrDefault></w:docDefaults>'
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
            '<w:name w:val="Normal"/></w:style>%s</w:styles>'
            % (_W, _wml_fonts(ds.font, "minorHAnsi"), spacing, ds.half_points(ds.font_size),
               ds.twips(ds.space_after), line, indent, heads))


def _settings_xml(even_odd=False):
    even = '<w:evenAndOddHeaders/>' if even_odd else ''
    return (_DECL + '<w:settings xmlns:w="%s"><w:defaultTabStop w:val="708"/>%s'
            '<w:compat><w:compatSetting w:name="compatibilityMode" '
            'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/>'
            '</w:compat></w:settings>' % (_W, even))


def _fonttable_xml():
    return (_DECL + '<w:fonts xmlns:w="%s">'
            '<w:font w:name="Calibri"><w:charset w:val="00"/>'
            '<w:family w:val="swiss"/><w:pitch w:val="variable"/></w:font>'
            '<w:font w:name="Consolas"><w:charset w:val="00"/>'
            '<w:family w:val="modern"/><w:pitch w:val="fixed"/></w:font>'
            '</w:fonts>' % _W)


# --------------------------------------------------------------------------
# Секции и сборка документа
# --------------------------------------------------------------------------
def _w_relation(ctx, kind, part, mode=None):
    owner, pkg = ctx["doc_part"], ctx["pkg"]
    target = part if mode == "External" else part_target(owner, part)
    return pkg.add_rel(owner, pkg.next_rid(owner), kind, target, mode)


def _w_drawing_id(ctx):
    ctx["drawing_seq"][0] += 1
    return ctx["drawing_seq"][0]


def _w_context(pkg, owner, flow, text_width, *, images=None, objects=None,
               blobs=None, strict=False, numbering=None, drawing_start=0, chart_start=0):
    return {"pkg": pkg, "doc_part": owner, "flow": flow, "text_width": text_width,
            "numbering": numbering or _WNumbering(),
            "chart_seq": [chart_start], "drawing_seq": [drawing_start],
            "images": images, "objects": objects, "blobs": blobs or {},
            "strict": strict, "part": "body"}


def _w_container(root):
    container, chain = root, []
    while True:
        inner = _w_first(container, "html", "document", "body", "article")
        if inner is None:
            return container, chain
        container = inner
        chain.append(inner)


def _w_page_size(size, ds):
    if ds.page:
        return ds.twips(ds.page[0]), ds.twips(ds.page[1]), ""
    return PAGE_SIZES.get(size, PAGE_SIZES["A4"])


def _sectpr(size, refs, title_page, ds):
    """Прямые отношения секции. Пропуск ссылки сохраняет наследование Word."""
    w, h, orient = _w_page_size(size, ds)
    links = "".join('<w:%sReference w:type="%s" r:id="%s"/>' % (tag, variant, rid)
                    for (tag, variant), rid in sorted(refs.items()))
    top, right, bottom, left = (ds.twips(m) for m in ds.margins)
    title = "<w:titlePg/>" if title_page else ""
    return ('<w:sectPr>%s<w:pgSz w:w="%d" w:h="%d"%s/>'
            '<w:pgMar w:top="%d" w:right="%d" w:bottom="%d" w:left="%d" '
            'w:header="720" w:footer="720" w:gutter="0"/>%s</w:sectPr>'
            % (links, w, h, orient, top, right, bottom, left, title))


_W_HEADER_TYPES = ("default", "first", "even")


def _w_headers(children, flow):
    headers = {}
    for child in children:
        flow.budget.stress(1)
        if child.tag not in ("header", "footer"):
            continue
        variant = child.attrs.get("type", "default")
        key = child.tag, variant
        if variant not in _W_HEADER_TYPES:
            raise MalformedError("<%s> type must be default, first or even" % child.tag)
        if key in headers:
            raise MalformedError("duplicate %s of type %s in one section" % key)
        headers[key] = child, flow
    return headers


def _w_sections(container, flow):
    sections = []
    section, content = None, []
    for child in container.children:
        flow.budget.stress(1)
        if child.tag == "section":
            if section is not None or any(
                    n.tag not in flow.skip if n.is_element() else (n.text or "").strip()
                    for n in content):
                sections.append((section, content))
            section, content = child, list(child.children)
        else:
            content.append(child)
    sections.append((section, content))
    return sections


def _w_section_headers(headers, counters, ctx):
    refs = {}
    for (kind, variant), (node, flow) in headers.items():
        counters[kind] += 1
        part, content_type, relation = part_spec("docx." + kind, n=counters[kind])
        ctx["pkg"].add_part(part, content_type, _hf_xml(node, kind, flow, ctx, part))
        refs[kind, variant] = _w_relation(ctx, relation, part)
    return refs


def _w_first_page(section, container, headers, skip_first=False):
    explicit = section.attrs.get("first-page") if section is not None else None
    if explicit is None:
        explicit = container.attrs.get("first-page")
    if explicit is not None:
        if explicit not in ("true", "false"):
            raise MalformedError("first-page must be true or false")
        return explicit == "true"
    return skip_first or any(variant == "first" for _, variant in headers)


def _w_body_xml(root, container, chain, flow, ctx, ds):
    """Секции с собственной полосой набора и каталогом частей колонтитулов."""
    budget = flow.budget
    all_headers = _w_headers(container.children, flow)
    section_defs = _w_sections(container, flow)
    default_kind = {"top": "header", "bottom": "footer"}.get(ds.page_numbers)
    counters = {"header": 0, "footer": 0}
    flows = []
    for index, (section, children) in enumerate(section_defs):
        size = section.attrs.get("size", "A4") if section is not None else "A4"
        headers = dict(all_headers) if index == 0 else {}
        if section is not None:
            headers.update(_w_headers(children, flow))
        if index == 0 and default_kind and (default_kind, "default") not in headers:
            fallback = parse_tree("<%s><page/></%s>" % (default_kind, default_kind), budget)
            headers[default_kind, "default"] = (_w_first(fallback, default_kind),
                                                _w_flow(fallback, budget, ds.font_size))
        author = container if section is None else section
        wrapper = type(root)("element", tag="_sec", children=children)
        flow.styles[id(wrapper)] = flow.style(author)
        items = flow.blocks(wrapper)
        del flow.styles[id(wrapper)]
        if section is not None:
            flow.apply_container(section, items)
        title = _w_first_page(section, container, headers,
                              index == 0 and bool(default_kind and ds.page_number_skip_first))
        flows.append((size, items, headers, title))
    everything = [it for _size, items, _headers, _title in flows for it in items]
    for node in reversed(chain):
        flow.apply_container(node, everything)

    body, even = [], False
    for index, (size, items, headers, title) in enumerate(flows):
        page_width = _w_page_size(size, ds)[0] / 20.0
        width = max(1.0, page_width - ds.margins[1] - ds.margins[3])
        section_ctx = dict(ctx, text_width=width)
        refs = _w_section_headers(headers, counters, section_ctx)
        even = even or any(variant == "even" for _, variant in refs)
        body.extend(_w_blocks_xml(items, flow, section_ctx))
        sect = _sectpr(size, refs, title, ds)
        body.append(sect if index == len(flows) - 1 else
                    '<w:p><w:pPr>%s</w:pPr></w:p>' % sect)
    return "".join(body), even


def _write_docx(html, serotonin=None, images=None, strict=False,
                objects=None, docstyle=None, profile=None,
                profile_overrides=None):
    # (прежде публичный export_docx; публично — create(to="docx", …))
    """Псевдо-HTML -> байты .docx (rich: фигуры, колонтитулы, секции).

    profile — именованный профиль оформления, например "gost-7.32",
      "gost-2.105-eskd", "gost-r-7.0.97": режим ГОСТ при наличии microdocx
      рядом (без неё — UnsupportedError). Все возможности писателя
      (колонтитулы, фигуры, диаграммы) остаются.
    docstyle — готовое оформление (DocStyle); важнее profile.
    Ни того ни другого — прежнее поведение (оформление по умолчанию).
    """
    if not isinstance(html, str):
        raise MalformedError("html must be str")
    if docstyle is not None:
        ds = docstyle
    elif profile:
        ds = DocStyle.from_named_profile(profile, profile_overrides)
    else:
        ds = DocStyle.default()
    budget = serotonin
    if budget is None:
        budget = Budget(DEFAULT, None)
    budget.stress(1)
    budget.stress(len(html) >> 8)
    if ds.eskd_frame:
        warnings_of(budget).add(MISSING_PART, "docx", profile or "page layout",
                                "the ESKD frame and title block are supported in PDF")
    _mem_base = budget.memory_live   # транзакция: живая память на входе
    root = parse_tree(html, budget)

    # корень: document/body/article, в том числе внутри <html> (прежде
    # <html><body>… давал пустой документ); цепочка обёрток — контейнеры,
    # их свойства бокса действуют на абзацы (ir_boxes)
    container, chain = _w_container(root)

    theme_node = _w_first(container, "theme") or _w_first(root, "theme")
    theme = (parse_theme(theme_node.attrs, budget, strict)
             if theme_node is not None else Theme())

    pkg = Package(budget)
    doc_part, doc_ct, doc_rt = part_spec("docx.document")
    thm_part, thm_rt = add_theme(pkg, theme, root="word", n=1)

    # поток по правилам CSS (ir_boxes): роли, наследование, геометрия
    flow = _w_flow(root, budget, ds.font_size)

    ctx = _w_context(pkg, doc_part, flow, 0.0, images=images, objects=objects,
                     blobs=collect_blobs(root, budget, strict), strict=strict)
    body, even = _w_body_xml(root, container, chain, flow, ctx, ds)

    pkg.add_part(doc_part, doc_ct, _DECL +
                 '<w:document%s><w:body>%s</w:body></w:document>'
                 % (_w_ns_attrs(), body))

    for kind, payload in (("styles", _styles_xml(theme, ds)),
                          ("settings", _settings_xml(even)),
                          ("fontTable", _fonttable_xml()),
                          ("numbering", ctx["numbering"].xml())):
        part, content_type, relation = part_spec("docx." + kind)
        pkg.add_part(part, content_type, payload)
        _w_relation(ctx, relation, part)
    _w_relation(ctx, thm_rt, thm_part)
    pkg.add_rel("", "rId1", doc_rt, doc_part)
    _result = pkg.to_bytes()
    budget.settle(_mem_base, len(_result))   # отпустить внутренние буферы
    return _result

# ---- ooxml_wml_roles ----
_WML_HEADING_NAME = re.compile(r"heading\s*([1-9])$", re.IGNORECASE)


def wml_outline_level(value):
    """Явный уровень w:outlineLvl. Уровень 9 означает основной текст."""
    try:
        level = short_int(value)
    except (ValueError, TypeError):
        return None
    return level if 0 <= level <= 9 else None


def wml_heading_name(name):
    """Номер заголовка по встроенному имени, если нет явного уровня."""
    name = (name or "").strip()
    match = _WML_HEADING_NAME.fullmatch(name)
    if match:
        return int(match.group(1))
    return 1 if name.casefold() == "title" else 0

# ---- ooxml_text_edit ----
def ooxml_text_matches(text, spans, breaks, old, budget, remaining, *, boundary_error=None):
    budget.stress(1)
    ends = [span[1] for span in spans]
    cursor = 0
    matches = []
    budget.stress(1 + len(text) // 64)
    while remaining is None or len(matches) < remaining:
        start = text.find(old, cursor)
        if start < 0:
            break
        budget.stress(1)
        stop = start + len(old)
        first = bisect.bisect_right(ends, start)
        last = bisect.bisect_left(ends, stop)
        split = bisect.bisect_right(breaks, start)
        if ((split < len(breaks) and breaks[split] < stop)
                or any(span[3] for span in spans[first:last + 1])):
            raise UnsupportedError(boundary_error)
        matches.append((first, last, start - spans[first][0], stop - spans[last][0]))
        cursor = stop
    return matches


def ooxml_apply_text_match(spans, match, new):
    first, last, begin, end = match
    for index in range(first, last + 1):
        node = spans[index][2]
        value = text_of(node, collapse=False)
        head = value[:begin] + new if index == first else ""
        tail = value[end:] if index == last else ""
        txt = XmlNode("text", text=xml_escape(head + tail))
        txt.parent = node
        for old_child in node.children:
            old_child.parent = None
        node.children[:] = [txt]
        node.set("xml:space", "preserve")


def ooxml_replace_paragraphs(editor, parts, project, old, new, count, boundary_error):
    """Проверить все диапазоны до первой записи, затем применить в обратном порядке."""
    budget = editor._budget
    plans, made = [], 0
    for name in parts:
        tree = editor._read_tree(name)
        edits = []
        for text, spans, breaks in project(tree, budget):
            matches = ooxml_text_matches(text, spans, breaks, old, budget,
                                         count - made if count else None,
                                         boundary_error=boundary_error)
            if matches:
                edits.append((spans, matches))
                made += len(matches)
            if count and made >= count:
                break
        if edits:
            plans.append((name, tree, edits))
        if count and made >= count:
            break
    budget.stress(1 + made * (1 + len(new) // 64))
    for name, tree, edits in plans:
        for spans, matches in edits:
            for match in reversed(matches):
                ooxml_apply_text_match(spans, match, new)
        editor._trees[name] = tree
    return made

# ---- ooxml_wml_edit ----
# Обёртки, внутри которых находится видимый текст уже выбранного абзаца.
_WORD_INLINE = frozenset(("r", "sdt", "sdtContent", "ins", "moveTo", "smartTag", "customXml"))
# Типы, отличающие текст и поле от отдельного объекта или управляющего знака.
_WORD_INLINE_MARKS = {"tab": "\t", "br": "\n", "cr": "\n",
                      "noBreakHyphen": "\u2011", "softHyphen": "\u00ad"}


class _WordField:
    __slots__ = ("node", "instruction", "cached", "code_nodes", "result_nodes")

    def __init__(self, node, *, simple=False):
        self.node = node
        self.instruction = [w_attr(node, "instr") or ""] if simple else []
        self.cached = simple
        self.code_nodes = [] if simple else [node]
        self.result_nodes = []


def _word_part(editor, role):
    package = editor._pkg
    owner = package.main_document()
    return _related_word_part(package, owner, role)


def _related_word_part(package, owner, role, rid=None):
    for key, kind, target, mode in package.rels_of(owner):
        if (rid is None or key == rid) and kind.endswith("/" + role) and mode != "External":
            name = resolve_part_target(owner, target)
            if package.has_part(name):
                return name
    return None


def _word_tree(editor, name):
    """Чтение для планирования операции без пометки части изменённой."""
    return editor._read_tree(name)


def _word_body_tree(editor):
    if editor.format != "docx":
        raise UnsupportedError("this operation requires a Word document")
    owner = editor._pkg.main_document()
    tree = _word_tree(editor, owner)
    doc = tree.first_ns(NS["w"], "document")
    body = doc.first_ns(NS["w"], "body") if doc is not None else None
    if body is None:
        raise MalformedError("the document has no Word body")
    return owner, tree, body


def _word_tokens(node, budget):
    """Исходные текстовые узлы и границы их адресуемых областей."""
    budget.stress(1)
    for child in node.elements():
        budget.stress(1)
        if child.ns() != NS["w"]:
            yield "barrier", child
            continue
        name = child.local()
        if name in _WORD_INLINE or name in ("hyperlink", "fldSimple"):
            if name not in _WORD_INLINE:
                yield name, child
            with DescendScope(budget):
                yield from _word_tokens(child, budget)
            if name not in _WORD_INLINE:
                yield "end-" + name, child
        elif name in ("t", "instrText", "fldChar") or name in _WORD_INLINE_MARKS:
            yield name, child
        elif name not in ("pPr", "rPr", "sdtPr", "proofErr", "bookmarkStart", "bookmarkEnd",
                          "commentRangeStart", "commentRangeEnd", "lastRenderedPageBreak"):
            yield "barrier", child


def _word_projection(paragraph, budget, stack):
    """Видимый текст и координаты узлов. Поля и ссылки дают границы диапазона."""
    pieces, spans, breaks, fields = [], [], [], []
    position = 0
    for name, node in _word_tokens(paragraph, budget):
        if name == "fldChar":
            role = w_attr(node, "fldCharType")
            breaks.append(position)
            if role == "begin":
                stack.append(_WordField(node))
            elif stack and stack[-1].node.local() == "fldChar":
                stack[-1].code_nodes.append(node)
                if role == "separate":
                    stack[-1].cached = True
                elif role == "end":
                    fields.append(stack.pop())
        elif name == "fldSimple":
            breaks.append(position)
            stack.append(_WordField(node, simple=True))
        elif name == "end-fldSimple":
            breaks.append(position)
            if stack and stack[-1].node is node:
                fields.append(stack.pop())
        elif name == "instrText":
            if stack:
                stack[-1].instruction.append(text_of(node, collapse=False))
                stack[-1].code_nodes.append(node)
        elif name == "t":
            if stack and not stack[-1].cached:
                continue
            if stack:
                stack[-1].result_nodes.append(node)
            value = text_of(node, collapse=False)
            if value:
                pieces.append(value)
                spans.append((position, position + len(value), node, bool(stack)))
                position += len(value)
        elif name in _WORD_INLINE_MARKS:
            if stack and stack[-1].cached:
                stack[-1].result_nodes.append(node)
            pieces.append(_WORD_INLINE_MARKS[name])
            spans.append((position, position + 1, None, True))
            position += 1
        else:
            breaks.append(position)
    return "".join(pieces), spans, breaks, fields


def _replace_word_text(editor, old, new, count):
    if not old:
        raise MalformedError("give the text to replace")
    pkg, budget = editor._pkg, editor._budget
    owner = pkg.main_document()
    parts = [owner]
    for rid, kind, _target, _mode in pkg.rels_of(owner):
        role = kind.rsplit("/", 1)[-1]
        if role in ("header", "footer"):
            related = _related_word_part(pkg, owner, role, rid)
            if related and related not in parts:
                parts.append(related)
    return ooxml_replace_paragraphs(editor, parts, _word_paragraphs, old, new, count,
                                    "the match spans or belongs to a hyperlink, field or inline object")


def _word_paragraphs(tree, budget):
    budget.stress(1)
    stack = []
    for paragraph in tree.iter_ns(NS["w"], "p"):
        text, spans, breaks, _fields = _word_projection(paragraph, budget, stack)
        yield text, spans, breaks


def _word_number(value, default=0):
    try:
        return short_int(value)
    except (TypeError, ValueError):
        return default


def _word_styles(editor):
    """Роли вставки из стилей того документа, который правится."""
    part = _word_part(editor, "styles")
    if not part:
        return {}, {}, None, DocStyle.default().font_size
    tree = _word_tree(editor, part)
    root = tree.first_element()
    if root is None:
        raise MalformedError("could not read Word styles")
    outline, bases, names, sizes = {}, {}, {}, {}
    levels, preferred, built_in = {}, {}, {}
    table_style, default_para = None, None
    budget = editor._budget
    for style in root.find_all_ns(NS["w"], "style"):
        budget.stress(1)
        sid = w_attr(style, "styleId")
        kind = w_attr(style, "type") or "paragraph"
        is_default = w_attr(style, "default") in ("1", "true", "on")
        if not sid:
            continue
        if kind == "table":
            if table_style is None or sid == "TableGrid" or is_default:
                table_style = sid
            continue
        if kind != "paragraph":
            continue
        ppr = style.first_ns(NS["w"], "pPr")
        direct = ppr.first_ns(NS["w"], "outlineLvl") if ppr is not None else None
        explicit = wml_outline_level(w_attr(direct, "val"))
        if explicit is not None:
            outline[sid] = explicit
        names[sid] = w_attr(style.first_ns(NS["w"], "name"), "val") or sid
        rpr = style.first_ns(NS["w"], "rPr")
        size = rpr.first_ns(NS["w"], "sz") if rpr is not None else None
        sizes[sid] = _word_number(w_attr(size, "val"))
        if is_default and default_para is None:
            default_para = sid
        bases[sid] = w_attr(style.first_ns(NS["w"], "basedOn"), "val")
    for sid in bases:
        budget.stress(1)
        parent, visited, named_level = sid, set(), 0
        while parent in bases and parent not in visited:
            budget.stress(1)
            if parent in outline:
                levels[sid] = outline[parent]
                break
            named_level = named_level or wml_heading_name(names[parent])
            visited.add(parent)
            parent = bases.get(parent)
        level = levels.setdefault(sid, named_level - 1 if named_level else 9)
        if level < 6:
            role = "h%d" % (level + 1)
            preferred.setdefault(role, sid)
            if names[sid].strip().casefold().startswith("heading") and wml_heading_name(names[sid]) == level + 1:
                built_in.setdefault(role, sid)
    preferred.update(built_in)
    visited = set()
    while default_para in bases and default_para not in visited:
        budget.stress(1)
        if sizes[default_para] > 0:
            return levels, preferred, table_style, sizes[default_para] / 2.0
        visited.add(default_para)
        default_para = bases[default_para]
    defaults = root.first_ns(NS["w"], "docDefaults")
    size = defaults.find_ns(NS["w"], "sz") if defaults is not None else None
    half_points = _word_number(w_attr(size, "val"))
    font = half_points / 2.0 if half_points > 0 else DocStyle.default().font_size
    return levels, preferred, table_style, font


def _word_heading_level(node, levels):
    ppr = node.first_ns(NS["w"], "pPr")
    if ppr is None:
        return 9
    outline = wml_outline_level(w_attr(ppr.first_ns(NS["w"], "outlineLvl"), "val"))
    if outline is not None:
        return outline
    style = w_attr(ppr.first_ns(NS["w"], "pStyle"), "val")
    if style in levels:
        return levels[style]
    named = wml_heading_name(style)
    return named - 1 if named else 9


def _word_section_end(node):
    if node.matches(NS["w"], "sectPr"):
        return node
    if node.matches(NS["w"], "p"):
        ppr = node.first_ns(NS["w"], "pPr")
        return ppr.first_ns(NS["w"], "sectPr") if ppr is not None else None
    return None


def _word_section_at(body, position):
    for block in body.children[position:]:
        section = _word_section_end(block)
        if section is not None:
            return section
    return None


def _word_insertion(body, after_heading, after_paragraph, levels, budget):
    budget.stress(1)
    final = body.first_ns(NS["w"], "sectPr")
    if after_heading is None and after_paragraph is None:
        return (body.children.index(final) if final is not None else len(body.children)), final, None
    paragraphs = [p for p in body.elements() if p.matches(NS["w"], "p")]
    if after_paragraph is not None:
        if not 1 <= after_paragraph <= len(paragraphs):
            raise MalformedError("paragraph %d is outside 1..%d" % (after_paragraph, len(paragraphs)))
        anchor = paragraphs[after_paragraph - 1]
        position = body.children.index(anchor)
        own_end = _word_section_end(anchor)
        return position + 1, _word_section_at(body, position), own_end

    headings = {}
    candidates = []
    for index, paragraph in enumerate(paragraphs, 1):
        budget.stress(1)
        level = _word_heading_level(paragraph, levels)
        if level < 9:
            headings[paragraph] = level
            text, _, _, _ = _word_projection(paragraph, budget, [])
            if text.strip() == after_heading.strip():
                candidates.append((index, paragraph))
    if not candidates:
        raise MalformedError("heading %r was not found" % after_heading)
    if len(candidates) > 1:
        shown = ", ".join("after-paragraph:%d" % index for index, _ in candidates[:10])
        raise MalformedError("heading %r matches %d paragraphs; choose %s"
                             % (after_heading, len(candidates), shown))
    _, anchor = candidates[0]
    start = body.children.index(anchor)
    section = _word_section_at(body, start)
    for position in range(start, len(body.children)):
        budget.stress(1)
        node = body.children[position]
        if node is not anchor and headings.get(node, 9) <= headings[anchor]:
            return position, section, None
        end = _word_section_end(node)
        if end is not None:
            if node is end or not any(c.local() != "pPr" for c in node.elements()):
                return position, section, None
            return position + 1, section, end
    return len(body.children), section, None


def _word_text_width(section):
    defaults = DocStyle.default()
    if section is None:
        return 595.3 - defaults.margins[1] - defaults.margins[3]
    size = section.first_ns(NS["w"], "pgSz")
    margins = section.first_ns(NS["w"], "pgMar")
    width = _word_number(w_attr(size, "w"), 11906)
    left = _word_number(w_attr(margins, "left"), defaults.twips(defaults.margins[3]))
    right = _word_number(w_attr(margins, "right"), defaults.twips(defaults.margins[1]))
    gutter = _word_number(w_attr(margins, "gutter"))
    return max(1.0, (width - left - right - gutter) / 20.0)


def _word_nodes(xml, budget):
    return parse("<fragment%s>%s</fragment>" % (_w_ns_attrs(), xml),
                 budget).first_element().elements()


def _word_numbering(editor):
    part = _word_part(editor, "numbering")
    if not part:
        return _WNumbering(), None, None
    tree = _word_tree(editor, part)
    root = tree.first_element()
    abstract = root.find_all_ns(NS["w"], "abstractNum")
    nums = root.find_all_ns(NS["w"], "num")
    start = 1 + max((_word_number(w_attr(n, "abstractNumId")) for n in abstract), default=-1)
    count = 1 + max((_word_number(w_attr(n, "numId")) for n in nums), default=0)
    return _WNumbering(start, count), part, tree


def _word_save_numbering(ctx, tree, budget):
    budget.stress(1)
    numbering = ctx["numbering"]
    if not numbering.trees:
        return []
    xml = numbering.xml()
    if tree is not None:
        return parse(xml, budget).first_element().elements()
    part, content_type, relation = part_spec("docx.numbering")
    ctx["pkg"].add_part(part, content_type, xml)
    _w_relation(ctx, relation, part)
    return []


_WORD_CHART_PART = re.compile(r"word/(?:charts/chart|embeddings/[^/]*?)([0-9]+)\.(?:xml|xlsx)$")


def _word_context_from_package(editor, owner, body_tree, section, flow, staged, styles, *,
                               images=None, objects=None, blobs=None, numbering=None):
    _, headings, table_style, _ = styles
    budget = editor._budget
    drawing = max((_word_number(node.get("id"))
                   for node in body_tree.iter_ns(NS["wp"], "docPr")), default=0)
    chart = 0
    for name in editor._pkg.part_names():
        budget.stress(1)
        m = _WORD_CHART_PART.fullmatch(name)
        if m:
            chart = max(chart, _word_number(m[1]))
    ctx = _w_context(staged, owner, flow, _word_text_width(section),
                     images=images, objects=objects, blobs=blobs, numbering=numbering,
                     drawing_start=drawing, chart_start=chart)
    ctx.update(heading_styles=headings, table_style=table_style)
    return ctx


def _word_markup_text(html, markdown, budget):
    budget.stress(1)
    if (html is None) == (markdown is None):
        raise MalformedError("give exactly one of html or markdown")
    if not isinstance(html if html is not None else markdown, str):
        raise MalformedError("Word markup must be text")
    return html if html is not None else md_to_html(markdown, budget=budget)


def _word_check_complete(budget, since):
    budget.stress(1)
    for warning in budget.warnings.items:
        if warning.code == MISSING_PART and warning.count > since.get(id(warning), 0):
            raise UnsupportedError(str(warning))


def _insert_word_markup(editor, *, html=None, markdown=None, after_heading=None, after_paragraph=None,
                        images=None, objects=None):
    budget = editor._budget
    budget.stress(1)
    if after_heading is not None and after_paragraph is not None:
        raise MalformedError("choose one insertion address")
    owner, tree, body = _word_body_tree(editor)
    styles = _word_styles(editor)
    at, section, transfer_break = _word_insertion(body, after_heading, after_paragraph, styles[0], budget)
    mark = budget.memory_live
    try:
        since = {id(warning): warning.count for warning in budget.warnings.items
                 if warning.code == MISSING_PART}
        source = _word_markup_text(html, markdown, budget)
        root = parse_tree(source, budget)
        container, chain = _w_container(root)
        for child in container.children:
            if child.tag in ("section", "header", "footer"):
                raise UnsupportedError("use body markup at an insertion address; edit headers and footers by section")
        flow = _w_flow(root, budget, styles[3])
        items = flow.blocks(container)
        for node in reversed(chain):
            flow.apply_container(node, items)
        package = editor._pkg.new_fragment()
        numbering, num_part, num_tree = _word_numbering(editor)
        ctx = _word_context_from_package(editor, owner, tree, section, flow, package, styles,
                                         images=images, objects=objects, numbering=numbering,
                                         blobs=collect_blobs(root, budget))
        nodes = _word_nodes("".join(_w_blocks_xml(items, flow, ctx)), budget)
        if not nodes:
            raise MalformedError("the fragment contains no document blocks")
        num_nodes = _word_save_numbering(ctx, num_tree, budget)
        separator = _word_nodes("<w:p><w:pPr/></w:p>", budget)[0] if transfer_break else None
        _word_check_complete(budget, since)
        editor._pkg.attach_fragment(package)
    except Exception:  # широкий: вернуть резерв операции и передать исходную ошибку вызывающему
        budget.settle(mark)
        raise
    if transfer_break is not None:
        transfer_break.parent.children.remove(transfer_break)
        ppr = separator.first("w:pPr")
        adopt_xml_nodes(ppr, [transfer_break])
        nodes.append(separator)
    adopt_xml_nodes(body, nodes, at)
    editor._trees[owner] = tree
    _word_store_numbering(editor, num_part, num_tree, num_nodes)
    return len(nodes) - bool(transfer_break)


def _word_sections_for_edit(body):
    result = [section for block in body.elements()
              if (section := _word_section_end(block)) is not None]
    if body.first_ns(NS["w"], "sectPr") is None:
        result.append(None)              # последняя секция использует умолчания
    return result


def _word_section_target(body, number, kind, variant):
    if kind not in ("header", "footer") or variant not in _W_HEADER_TYPES:
        raise MalformedError("choose header or footer, and default, first or even")
    sections = _word_sections_for_edit(body)
    if not 1 <= number <= len(sections):
        raise MalformedError("Word section %d is outside 1..%d" % (number, len(sections)))
    return sections, number - 1


def _word_reference(section, kind, variant):
    if section is not None:
        for node in section.elements():
            if node.matches(NS["w"], kind + "Reference") and (w_attr(node, "type") or "default") == variant:
                return node
    return None


def _word_effective_ref(sections, index, kind, variant):
    for section in reversed(sections[:index + 1]):
        own = _word_reference(section, kind, variant)
        if own is not None:
            return own.get_ns(NS["r"], "id")
    return None


def _word_take_new_band(ctx, kind, package):
    n = 1
    budget = package._budget
    while True:
        budget.stress(1)
        result = part_spec("docx." + kind, n=n)
        if not package.has_part(result[0]) and result[0] not in ctx["pkg"]._parts:
            return result
        n += 1


def _word_fragment_writes(ctx, editor, kind, fragment):
    part, content_type, relation = _word_take_new_band(ctx, kind, editor._pkg)
    document = fragment(part)
    ctx["pkg"].add_part(part, content_type, document)
    return _w_relation(ctx, relation, part)


def _word_set_ref(section, kind, variant, rid, budget):
    budget.stress(1)
    tag = kind + "Reference"
    node = _word_nodes('<w:%s w:type="%s" r:id="%s"/>' % (tag, variant, xml_attr(rid)), budget)[0]
    previous = _word_reference(section, kind, variant)
    if previous is not None:
        _, index = previous.detach()
    else:
        other = next((child for child in section.elements()
                      if child.local() not in ("headerReference", "footerReference")
                      or kind == "header" and child.local() == "footerReference"), None)
        index = section.children.index(other) if other is not None else None
    adopt_xml_nodes(section, [node], index)


def _word_require_section(body, sections, index, budget):
    budget.stress(1)
    section = sections[index]
    if section is None:
        section = _word_nodes("<w:sectPr/>", budget)[0]
        adopt_xml_nodes(body, [section])
        sections[index] = section
    return section


def _word_change_band(editor, body, sections, index, kind, variant, ctx, rid):
    """Привязать вариант к одной секции. Зафиксировать прежнюю связь следующей."""
    old = _word_effective_ref(sections, index, kind, variant)
    budget = editor._budget
    successor = index + 1 < len(sections) and _word_reference(
        sections[index + 1], kind, variant) is None
    if successor and not old:
        old = _word_fragment_writes(ctx, editor, kind,
                                   lambda part: _word_empty_band(kind))
    plan = [(index, rid)] + ([(index + 1, old)] if successor else [])
    for position, target in plan:
        section = _word_require_section(body, sections, position, budget)
        _word_set_ref(section, kind, variant, target, budget)
    if variant == "first":
        section = sections[index]
        title = section.first_ns(NS["w"], "titlePg")
        if title is not None:
            prefix = title.tag.partition(":")[0] if ":" in title.tag else "w"
            if title.ns_map().get(prefix) != NS["w"]:
                title.set("xmlns:w", NS["w"])
            title.set(prefix + ":val", "1")
        else:
            node = _word_nodes("<w:titlePg/>", budget)[0]
            later = next((child for child in section.elements()
                          if child.local() in ("textDirection", "bidi", "rtlGutter", "docGrid", "sectPrChange",
                                               "printerSettings", "footnoteColumns")), None)
            adopt_xml_nodes(section, [node], section.children.index(later) if later is not None else None)


def _word_empty_band(kind):
    tag = "hdr" if kind == "header" else "ftr"
    return '<w:%s%s><w:p/></w:%s>' % (tag, _w_ns_attrs(), tag)


def _word_even_setting(editor, ctx):
    budget = editor._budget
    part = _word_part(editor, "settings")
    if not part:
        part, content_type, role = part_spec("docx.settings")
        ctx["pkg"].add_part(part, content_type, _settings_xml(True))
        _w_relation(ctx, role, part)
        return None, None, True
    tree = parse(serialize(_word_tree(editor, part)), budget)
    root = tree.first_ns(NS["w"], "settings")
    if root is None:
        raise MalformedError("could not read Word settings")
    old = root.first_ns(NS["w"], "evenAndOddHeaders")
    if old is not None and (w_attr(old, "val") or "1") in ("1", "true", "on"):
        return None, None, False
    node = _word_nodes("<w:evenAndOddHeaders/>", budget)[0]
    reference = old or root.first_ns(NS["w"], "compat")
    at = root.children.index(reference) if reference is not None else None
    if old is not None:
        old.detach()
    adopt_xml_nodes(root, [node], at)
    return part, tree, True


def _word_preserve_even_bands(editor, body, sections, ctx):
    """При включении чётных вариантов сохранить прежний вид других страниц."""
    budget = editor._budget
    for kind in ("header", "footer"):
        ordinary, even, blank = None, None, None
        for index, section in enumerate(sections):
            budget.stress(1)
            own = _word_reference(section, kind, "default")
            if own is not None:
                ordinary = own.get_ns(NS["r"], "id")
            own = _word_reference(section, kind, "even")
            if own is not None:
                even = own.get_ns(NS["r"], "id")
            if even == ordinary or even == blank and ordinary is None:
                continue
            if ordinary is None and blank is None:
                blank = _word_fragment_writes(ctx, editor, kind,
                                             lambda part: _word_empty_band(kind))
            even = ordinary or blank
            section = _word_require_section(body, sections, index, budget)
            _word_set_ref(section, kind, "even", even, budget)


def _word_store_numbering(editor, num_part, num_tree, num_nodes):
    if num_nodes:
        root = num_tree.first_element()
        first = root.first_ns(NS["w"], "num")
        index = root.children.index(first) if first is not None else None
        adopt_xml_nodes(root, [n for n in num_nodes if n.local() == "abstractNum"], index)
        cleanup = root.first_ns(NS["w"], "numIdMacAtCleanup")
        index = root.children.index(cleanup) if cleanup is not None else None
        adopt_xml_nodes(root, [n for n in num_nodes if n.local() == "num"], index)
        editor._trees[num_part] = num_tree


def _set_word_band(editor, number, kind, variant, *, html=None, markdown=None, images=None, edit_page_style=None):
    budget = editor._budget
    budget.stress(1)
    owner, original, _ = _word_body_tree(editor)
    mark = budget.memory_live
    try:
        # Связи секций готовятся на отдельном дереве: при отказе редактор
        # остаётся пригодным для следующей операции.
        tree = parse(serialize(original), budget)
        body = tree.first_element().first_ns(NS["w"], "body")
        sections, index = _word_section_target(body, number, kind, variant)
        styles = _word_styles(editor)
        pending = editor._pkg.new_fragment()
        numbered, num_part, num_tree = _word_numbering(editor)
        source = "" if edit_page_style is not None else _word_markup_text(html, markdown, budget)
        root = parse_tree("<%s>%s</%s>" % (kind, source, kind), budget)
        flow = _w_flow(root, budget, styles[3])
        ctx = _word_context_from_package(editor, owner, tree, sections[index], flow, pending, styles,
                                         numbering=numbered, images=images, blobs=collect_blobs(root, budget))
        before = {id(w): w.count for w in budget.warnings.items if w.code == MISSING_PART}
        if edit_page_style is None:
            rid = _word_fragment_writes(ctx, editor, kind,
                                       lambda part: _hf_xml(root.children[0], kind, flow, ctx, part))
        else:
            old = _word_effective_ref(sections, index, kind, variant)
            existing = _related_word_part(editor._pkg, owner, kind, old) if old else None
            if not existing:
                raise MalformedError("no %s %s in Word section %d" % (variant, kind, number))
            rid = _word_fragment_writes(ctx, editor, kind,
                                       lambda part: _word_style_page_part(editor, existing, part, pending,
                                                                          edit_page_style, styles[3]))
        num_nodes = _word_save_numbering(ctx, num_tree, budget)
        settings_part, settings_tree, enabled = (
            _word_even_setting(editor, ctx) if variant == "even" else (None, None, False))
        if enabled:
            _word_preserve_even_bands(editor, body, sections, ctx)
        _word_change_band(editor, body, sections, index, kind, variant, ctx, rid)
        _word_check_complete(budget, before)
        changed = {owner: tree}
        if settings_part:
            changed[settings_part] = settings_tree
        editor._pkg.attach_fragment(pending, changed)
    except Exception:  # широкий: вернуть резерв операции и передать исходную ошибку вызывающему
        budget.settle(mark)
        raise
    _word_store_numbering(editor, num_part, num_tree, num_nodes)


# Порядок дочерних элементов при точечном изменении свойств WordprocessingML.
_WORD_RPR_ORDER = ("rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps",
                   "strike", "dstrike", "outline", "shadow", "emboss", "imprint",
                   "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing",
                   "w", "kern", "position", "sz", "szCs", "highlight", "u", "effect", "bdr",
                   "shd", "fitText", "vertAlign", "rtl", "cs", "em", "lang", "eastAsianLayout",
                   "specVanish", "oMath", "rPrChange")
_WORD_PPR_ORDER = ("pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr",
                   "widowControl", "numPr", "suppressLineNumbers", "pBdr", "shd",
                   "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct",
                   "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
                   "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents",
                   "suppressOverlap", "jc", "textDirection", "textAlignment",
                   "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr", "sectPr",
                   "pPrChange")


def _word_upsert(parent, child, order):
    local = child.local()
    previous = parent.first_ns(NS["w"], local)
    if previous is not None:
        _, at = previous.detach()
    else:
        later = set(order[order.index(local) + 1:])
        successor = next((n for n in parent.elements()
                          if n.ns() == NS["w"] and n.local() in later), None)
        at = parent.children.index(successor) if successor is not None else None
    adopt_xml_nodes(parent, [child], at)


def _word_get_props(node, local, budget):
    budget.stress(1)
    current = node.first_ns(NS["w"], local)
    if current is None:
        current = _word_nodes("<w:%s/>" % local, budget)[0]
        current.self_closing = False
        adopt_xml_nodes(node, [current], 0)
    return current


_WORD_BORDER_ORDER = ("top", "left", "bottom", "right", "between", "bar")

WORD_PROPERTY_ORDER = {
    "rPr": _WORD_RPR_ORDER, "pPr": _WORD_PPR_ORDER, "pBdr": _WORD_BORDER_ORDER,
    "tcPr": tuple(("cnfStyle tcW gridSpan hMerge vMerge tcBorders shd noWrap tcMar textDirection "
                  "tcFitText vAlign hideMark").split()),
    "tblPr": tuple(("tblStyle tblpPr tblOverlap bidiVisual tblStyleRowBandSize "
                  "tblStyleColBandSize tblW jc tblCellSpacing tblInd tblBorders shd tblLayout "
                  "tblCellMar tblLook").split()),
    "sectPr": tuple(("headerReference footerReference footnotePr endnotePr type pgSz pgMar "
                  "paperSrc pgBorders lnNumType pgNumType cols formProt vAlign noEndnote "
                  "titlePg textDirection bidi rtlGutter docGrid").split()),
}



def word_property_child(parent, name, budget):
    """Return a live property node, inserting it in Word's schema order if absent."""
    budget.stress(1)
    budget.stress(1 + len(parent.children))
    kind = parent.local()
    if parent.ns() != NS["w"]:
        raise MalformedError("Word properties require a WordprocessingML element")
    if (kind, name) in (("p", "pPr"), ("r", "rPr"), ("tc", "tcPr")):
        return _word_get_props(parent, name, budget)
    if kind == "pPr" and name == "pBdr":
        order = _WORD_PPR_ORDER
    elif kind == "pBdr" and name in _WORD_BORDER_ORDER:
        order = _WORD_BORDER_ORDER
    else:
        raise MalformedError("w:%s is not a supported property under w:%s" % (name, kind))
    node = parent.first_ns(NS["w"], name)
    if node is None:
        node = _word_nodes("<w:%s/>" % name, budget)[0]
        _word_upsert(parent, node, order)
    return node


def _word_expand_simple_field(field, instruction, budget):
    """Перевести простое поле в ту же форму, что пишет генератор.

    При пересчёте офис может брать оформление команды поля. У простого
    поля разметка оформления есть только у сохранённого результата.
    """
    budget.stress(1)
    node = field.node
    flags = [(key, w_attr(node, key)) for key in ("fldLock", "dirty")]
    markers = _word_nodes("".join(wml_field_markers(instruction, flags=flags)), budget)
    if field.result_nodes:
        first_run = field.result_nodes[0].parent
        old_props = first_run.first_ns(NS["w"], "rPr")
        if old_props is not None:
            decl = "".join(' %s="%s"' % ("xmlns:" + k if k else "xmlns", v)
                           for k, v in old_props.ns_map().items())
            source = "<fragment%s>%s</fragment>" % (decl, serialize(old_props))
            for marker in markers:
                cloned = parse(source, budget).first_element().first_element()
                adopt_xml_nodes(marker, [cloned], 0)
    node.ns_map()
    parent, index = node.detach()
    content, node.children = node.children, []
    adopt_xml_nodes(parent, markers[:-1] + content + markers[-1:], index)
    return markers


def _word_style_page_part(editor, part, new_part, staged, style, base_size):
    budget = editor._budget
    parsed = _word_tree(editor, part)
    tree = parse(serialize(parsed), budget)
    root = parse_tree('<page style="%s"/>' % xml_attr(style), budget)
    page = root.children[0]
    flow = _w_flow(root, budget, base_size)
    rpr = _w_rpr(flow.style(page), None, flow, page, target="PAGE field")
    if not rpr:
        raise MalformedError("give applicable text formatting for the PAGE field")
    fields, stack = [], []
    for paragraph in tree.iter_ns(NS["w"], "p"):
        _text, _spans, _breaks, found = _word_projection(paragraph, budget, stack)
        for field in found:
            instruction = "".join(field.instruction)
            if instruction.strip().upper().split(None, 1)[0:1] == ["PAGE"]:
                fields.append((field, instruction))
    if not fields:
        raise MalformedError("no PAGE field in the selected header or footer")
    runs = {}
    for field, instruction in fields:
        contents = set(field.code_nodes + field.result_nodes)
        for target in field.code_nodes + field.result_nodes:
            run = target.parent
            if run not in runs:
                if any(child not in contents for child in run.elements()
                       if not child.matches(NS["w"], "rPr")):
                    raise UnsupportedError("a PAGE field shares a Word run with other content")
                runs[run] = None
        if field.node.local() == "fldSimple":
            runs.update(dict.fromkeys(_word_expand_simple_field(field, instruction, budget)))
    for run in runs:
        props = _word_get_props(run, "rPr", budget)
        props.self_closing = False
        for node in _word_nodes(rpr, budget)[0].elements():
            _word_upsert(props, node, _WORD_RPR_ORDER)
    for rid, kind, target, mode in editor._pkg.rels_of(part):
        resolved = (target if mode == "External" else
                    part_target(new_part, resolve_part_target(part, target)))
        staged.add_rel(new_part, rid, kind, resolved, mode)
    return serialize(tree)


def _format_word_paragraph_border(editor, index, style):
    budget = editor._budget
    budget.stress(1)
    owner, tree, body = _word_body_tree(editor)
    paragraphs = [p for p in body.elements() if p.matches(NS["w"], "p")]
    if not 1 <= index <= len(paragraphs):
        raise MalformedError("paragraph %d is outside 1..%d" % (index, len(paragraphs)))
    root = parse_tree('<p style="%s"/>' % xml_attr(style), budget)
    paragraph = root.children[0]
    flow = _w_flow(root, budget, _word_styles(editor)[3])
    settings = flow.style(paragraph)
    sides = ("top", "left", "bottom", "right")
    xml = []
    for side in sides:
        source = settings.get("border-" + side, settings.get("border"))
        if source is not None:
            xml.append(_w_border_xml(side, source, flow, paragraph))
    if not any(xml):
        raise MalformedError("give a valid border declaration")
    nodes = _word_nodes("".join(xml), budget)
    ppr = _word_get_props(paragraphs[index - 1], "pPr", budget)
    ppr.self_closing = False
    borders = word_property_child(ppr, "pBdr", budget)
    borders.self_closing = False
    for node in nodes:
        _word_upsert(borders, node, _WORD_BORDER_ORDER)
    editor._trees[owner] = tree

# ---- ooxml_shift ----
_GRID_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def clear_cell_value(cell, keep_formula=False):
    """Clear payload and cached type, retaining formatting, extensions and links."""
    tags = ("v", "is") if keep_formula else ("v", "is", "f")
    keep = []
    for child in cell.children:
        if any(child.matches(_GRID_NS, tag) for tag in tags):
            child.parent = None
        else:
            keep.append(child)
    cell.children = keep
    cell.attrs = [(k, v) for k, v in cell.attrs if k != "t"]


def _sheet_index(value, limit):
    if not value or len(value) > 7 or not value.isascii() or not value.isdecimal():
        raise MalformedError("invalid worksheet index")
    index = int(value)
    if not 1 <= index <= limit:
        raise MalformedError("worksheet index outside 1..%d" % limit)
    return index


class _SheetReferences:
    """One reader of addresses for edits to a sheet's name, lifetime or grid."""
    identity = False

    def _depends(self, owner, area):
        self.b.stress(1)
        if self.identity:
            return owner is not None and owner.casefold() == self.sheet.casefold()
        return (owner is None or owner.casefold() == self.sheet.casefold()) and self._affected(area)

    def _references(self, node, sheet, label):
        self.b.stress(1)
        size = 0
        for child in node.children:
            self.b.stress(1)
            if child.kind != "text":
                self._refuse(label, "unsupported formula content")
            size += len(child.text)
        self.b.stress(size)
        # Joining escaped text and decoding entities both allocate strings.
        reserved = 16 * size
        self.b.charge(reserved)
        try:
            body = unescape(node.text_content())
            if node.get("t", "normal") != "normal" or node.get("ref"):
                raise UnsupportedError("shared, array or range formula")
            if not body:
                raise UnsupportedError("empty formula")
            for owner, area in sheet_references(body, None if self.identity else sheet, self.b):
                if self._depends(owner, area):
                    raise UnsupportedError("dependent reference in " + body[:120])
        except UnsupportedError as exc:
            self._refuse(label, str(exc))
        finally:
            self.b.release(reserved)

    def _location(self, editor, part, node, sheet):
        """Internal links can point into a different sheet from their own ref."""
        self.b.stress(1)
        rid = node.get_ns(NS["r"], "id")
        if rid:
            relations = editor._pkg.rels_of(part)
            self.b.stress(len(relations))
            if any(key == rid and role.endswith("/hyperlink") and mode == "External"
                   for key, role, _, mode in relations):
                return
        location = node.get("location").removeprefix("#")
        label = sheet + " hyperlink"
        try:
            refs = sheet_references(location, None if self.identity else sheet, self.b)
            owner, area = next(refs, (None, None))
            if area is None or next(refs, None) is not None:
                raise UnsupportedError("ambiguous location")
        except UnsupportedError as exc:
            self._refuse(label, str(exc))
        if self._depends(owner, area):
            self._refuse(label, location[:120])

    def _dependencies(self, editor, names, removing=()):
        self.b.stress(1)
        package = editor._pkg
        book = package.current_tree(package.main_document())
        for node in book.iter_ns(_GRID_NS, "definedName"):
            self.b.stress(1)
            local = node.get("localSheetId")
            sheet = None
            if local is not None:
                if not local.isdecimal() or len(local) > 7 or int(local) >= len(names):
                    self._refuse("definedName", "unknown local sheet")
                sheet, origin = names[int(local)]
                if origin in removing or (self.identity and sheet == self.sheet and
                        node.get("name") in ("_xlnm.Print_Area", "_xlnm.Print_Titles")):
                    # Local names disappear with their owner. Print names are
                    # rebuilt from validated ranges on rename.
                    continue
            self._references(node, sheet, "definedName " + node.get("name", ""))
        for part in package.part_names():
            self.b.stress(1)
            if part in removing:
                continue
            kind = package.content_type_of(part) or ""
            if "calcChain" in kind or "pivotCache" in kind:
                self._refuse(part, "cached worksheet addresses")
            if "chart+xml" in kind or "table+xml" in kind:
                tree = package.current_tree(part)
                for node in self._nodes(tree):
                    if node.local() in ("f", "calculatedColumnFormula", "totalsRowFormula"):
                        self._references(node, None, part)

    def _nodes(self, root):
        self.b.stress(1)
        stack = [root]
        while stack:
            node = stack.pop()
            self.b.stress(len(node.children) + 1)
            yield node
            stack.extend(n for n in node.children if n.is_element())

    def _outbound(self, editor, part, node, sheet):
        """Check outbound references even if the host sheet does not change."""
        self.b.stress(1)
        tag = node.local()
        if tag in ("formula", "formula1", "formula2", "f"):
            label = sheet + " " + tag
            if tag == "f" and node.parent is not None and node.parent.matches(_GRID_NS, "c"):
                label = sheet + "!" + node.parent.get("r", "?")
            self._references(node, sheet, label)
        if node.matches(_GRID_NS, "hyperlink") and node.get("location"):
            self._location(editor, part, node, sheet)


class _SheetIdentity(_SheetReferences):
    identity = True

    def __init__(self, budget, sheet, operation):
        self.b = budget
        self.sheet = sheet
        self.operation = operation

    def _refuse(self, owner, reason):
        self.b.stress(1)
        raise UnsupportedError("%s %s: %s (%s)" % (self.operation, self.sheet, owner, reason))

    def check(self, editor, removing=()):
        """Only surviving parts can be left with a dangling sheet reference."""
        self.b.stress(1)
        names = list(editor._sheet_parts())
        self._dependencies(editor, names, removing)
        for name, part in names:
            self.b.stress(1)
            if part in removing:
                continue
            for node in self._nodes(editor._tree(part)):
                self._outbound(editor, part, node, name)


class _SheetShift(_SheetReferences):
    """A plan contains only changed attributes and removed nodes, never a copy of the workbook."""

    def __init__(self, budget, sheet, axis, start, count, delete):
        self.b = budget
        self.sheet = sheet
        self.axis = axis
        self.limit = MAX_ROW if axis == 0 else MAX_COL
        self.operation = ("delete_" if delete else "insert_") + ("cols" if axis else "rows")
        self.start = start
        if type(start) is not int or not 1 <= start <= self.limit:
            raise MalformedError("%s index must be in 1..%d" % (self.operation, self.limit))
        if type(count) is not int or not 0 <= count <= self.limit - start + 1:
            raise MalformedError("%s amount must be a nonnegative integer within the sheet" % self.operation)
        self.stop = start + count if delete else start
        self.delta = -count if delete else count
        self.changes = []
        self.removed = {}
        self.reserved = 0

    def _reserve(self, size):
        self.b.stress(1)
        self.b.charge(size)
        self.reserved += size

    def _change(self, node, key, value):
        self.b.stress(1)
        self._reserve(192 + len(node.attrs) * 16)
        self.changes.append((node, key, value))

    def _remove(self, node):
        self.b.stress(1)
        self._reserve(160)
        self.removed.setdefault(node.parent, set()).add(node)

    def _refuse(self, owner, reason):
        self.b.stress(1)
        raise UnsupportedError("%s on %s at %d: %s (%s)" %
                               (self.operation, self.sheet, self.start, owner, reason))

    def _affected(self, area):
        self.b.stress(1)
        return (area.c2 if self.axis else area.r2) >= self.start

    def _columns(self, ws):
        self.b.stress(1)
        for cols in ws.children:
            if not cols.matches(_GRID_NS, "cols"):
                continue
            self.b.stress(len(cols.children))
            for col in cols.children:
                if not col.matches(_GRID_NS, "col"):
                    continue
                lo = _sheet_index(col.get("min"), MAX_COL)
                hi = _sheet_index(col.get("max"), MAX_COL)
                if hi < lo:
                    self._refuse("col", "reversed column interval")
                if hi < self.start:
                    continue
                if lo >= self.start and hi < self.stop:
                    self._remove(col)
                    continue
                # A cut through a compressed run retains the surviving parts.
                # An insertion inside a run inherits the surrounding properties.
                left = lo if lo < self.start else max(lo, self.stop) + self.delta
                right = max(self.stop - 1, hi) + self.delta
                if right > MAX_COL:
                    self._refuse("col %d:%d" % (lo, hi), "would end at %d" % right)
                self._change(col, "min", str(left))
                self._change(col, "max", str(right))

    def _grid(self, ws, sheet, target):
        self.b.stress(1)
        data = ws.first_ns(_GRID_NS, "sheetData")
        if data is None:
            raise MalformedError("worksheet has no sheetData")
        if self.axis and target:
            self._columns(ws)
        prev = 0
        self.b.stress(len(data.children))
        for row in data.children:
            if not row.matches(_GRID_NS, "row"):
                continue
            r = _sheet_index(row.get("r", str(prev + 1)), MAX_ROW)
            if r <= prev:
                self._refuse(sheet, "rows out of order")
            prev = r
            drop_row = target and not self.axis and self.start <= r < self.stop
            nr = r + self.delta if target and not self.axis and r >= self.stop else r
            if drop_row:
                self._remove(row)
            elif nr > MAX_ROW:
                self._refuse("%s!%d" % (sheet, r), "would become row %d" % nr)
            elif nr != r:
                self._change(row, "r", str(nr))
            prev_col = 0
            self.b.stress(len(row.children))
            dirty_span = False
            for cell in row.children:
                if not cell.matches(_GRID_NS, "c"):
                    continue
                c = prev_col + 1
                ref = cell.get("r")
                if ref:
                    c, actual = parse_cell(ref)
                    if actual != r or c <= prev_col:
                        self._refuse(ref, "cell out of order or wrong row")
                else:
                    check_sheet_position(r, c)
                    ref = num_to_col(c) + str(r)
                prev_col = c
                self.b.stress(len(cell.children))
                formula = cell.first_ns(_GRID_NS, "f")
                if drop_row or (target and self.axis and self.start <= c < self.stop):
                    if formula is not None and formula.get("t", "normal") != "normal":
                        self._refuse(ref, "shared or array formula")
                    if not drop_row:
                        self._remove(cell)
                        dirty_span = True
                    continue
                nc = c + self.delta if target and self.axis and c >= self.stop else c
                if nc > MAX_COL:
                    self._refuse(ref, "would become column %d on row %d" % (nc, nr))
                if formula is not None:
                    if (nr, nc) != (r, c):
                        self._refuse(sheet + "!" + ref, "would move a formula")
                    self._references(formula, sheet, sheet + "!" + ref)
                if (nr, nc) != (r, c):
                    self._change(cell, "r", num_to_col(nc) + str(nr))
                    dirty_span |= c != nc
            if dirty_span and row.get("spans") is not None:
                self._change(row, "spans", None)

    def _drawing(self, editor, part, drawing):
        """Use the cell references stored in the drawing, independent of pixels.

        A fixed-size drawing has one address, a two-cell drawing has two.
        Neither a move nor a shift may silently change a dependent anchor.
        """
        self.b.stress(1)
        rid = drawing.get_ns(NS["r"], "id")
        target = editor._related_parts(part, "drawing").get(rid)
        if not target or not editor._pkg.has_part(target):
            self._refuse("drawing", "missing drawing relationship")
        xdr = NS["xdr"]
        root = editor._tree(target).first_element()
        if root is None or not root.matches(xdr, "wsDr"):
            self._refuse("drawing", "unknown drawing root")
        self.b.stress(1 + len(root.children))
        for anchor in root.elements():
            self.b.stress(1 + len(anchor.children))
            if anchor.matches(xdr, "absoluteAnchor"):
                continue
            if anchor.matches(xdr, "oneCellAnchor"):
                ends = ("from",)
            elif anchor.matches(xdr, "twoCellAnchor"):
                ends = ("from", "to")
            else:
                self._refuse("drawing", "unsupported anchor in " + target)
            points = []
            for end in ends:
                markers = [n for n in anchor.children if n.matches(xdr, end)]
                if len(markers) != 1:
                    self._refuse("drawing", "expected one " + end + " in " + target)
                marker = markers[0]
                self.b.stress(1 + len(marker.children))
                point = []
                for key, limit in (("col", MAX_COL), ("row", MAX_ROW)):
                    fields = [n for n in marker.children if n.matches(xdr, key)]
                    if len(fields) != 1:
                        self._refuse("drawing", "expected one " + key + " in " + target)
                    field = fields[0]
                    if len(field.children) != 1 or field.children[0].kind != "text":
                        self._refuse("drawing", "missing " + key + " in " + target)
                    value = field.children[0].text
                    self.b.stress(1 + len(value))
                    value = value.strip()
                    if not value.isascii() or not value.isdecimal() or len(value) > 7 or int(value) >= limit:
                        self._refuse("drawing", "invalid " + key + " in " + target)
                    point.append(int(value) + 1)
                points.append(point)
            cols, rows = zip(*points)
            area = Range(min(cols), min(rows), max(cols), max(rows), SPEC_RECT)
            if self._affected(area):
                self._refuse("drawing", "%s anchored at %s" % (target, area))

    def _structures(self, editor, part, ws, sheet, target):
        self.b.stress(1)
        # Inspect actual coordinate owners. No rejection for an unrelated filter
        # or merge wholly before the edit.
        for child in ws.children:
            if not child.is_element() or child.matches(_GRID_NS, "sheetData"):
                continue
            for node in self._nodes(child):
                self._outbound(editor, part, node, sheet)
                if not target:
                    continue
                tag = node.local()
                if node.matches(_GRID_NS, "drawing"):
                    self._drawing(editor, part, node)
                elif tag in ("drawing", "legacyDrawing", "objectPr", "oleObject", "pivotTablePart",
                           "rowBreaks", "colBreaks", "controls", "sortState", "extLst"):
                    self._refuse(tag, "cannot move its anchors safely")
                if tag in ("mergeCell", "autoFilter", "hyperlink", "dataValidation",
                           "conditionalFormatting", "protectedRange", "ignoredError"):
                    refs = node.get("ref") or node.get("sqref")
                    if not refs or not refs.strip():
                        self._refuse(tag, "missing range")
                    self.b.stress(len(refs))
                    for ref in refs.split():
                        if self._affected(parse_selector(ref.replace("$", ""))):
                            self._refuse(tag, ref)

    def _plan(self, editor):
        self.b.stress(1)
        names = list(editor._sheet_parts())
        if not any(name == self.sheet for name, part in names):
            raise MalformedError("sheet not found: %r" % self.sheet)
        self._dependencies(editor, names)
        for name, part in names:
            target = name == self.sheet
            ws = editor._tree(part).first_ns(_GRID_NS, "worksheet")
            if ws is None:
                self._refuse(name, "missing worksheet")
            if target:
                try:
                    tables = editor.worksheet_tables(part)
                except MalformedError as error:
                    self._refuse("tablePart", str(error))
                for table in tables:
                    ref = table.get("ref")
                    if not ref or self._affected(parse_selector(ref)):
                        self._refuse(table.get("displayName", "table"), ref or "missing table range")
            self._structures(editor, part, ws, name, target)
            self._grid(ws, name, target)

    def apply(self, editor):
        self.b.stress(1)
        if not self.delta:
            return False
        try:
            self._plan(editor)
            # Charge the final passes before touching the first live node.
            self.b.stress(len(self.changes))
            for parent in self.removed:
                self.b.stress(len(parent.children))
                self._reserve(8 * len(parent.children))
            for parent, items in self.removed.items():
                parent.children = [node for node in parent.children if node not in items]
                for node in items:
                    node.parent = None
            for node, key, value in self.changes:
                if value is None:
                    node.attrs = [(k, v) for k, v in node.attrs if k != key]
                else:
                    node.set(key, value)
            return bool(self.removed or self.changes)
        finally:
            self.b.release(self.reserved)


class _RangeMove(_SheetShift):
    """Check both rectangles against the same dependency owners as a structural edit."""

    def __init__(self, budget, sheet, source, rows, cols):
        budget.stress(1)
        super().__init__(budget, sheet, 0, source[0], 1, False)
        self.operation = "move_range"
        self.source = source
        r, c, rr, cc = source
        self.dest = (r + rows, c + cols, rr + rows, cc + cols)
        check_sheet_position(*self.dest[:2])
        check_sheet_position(*self.dest[2:])
        self.rows, self.cols = rows, cols
        self.moves = []
        self.rewrites = []

    def _affected(self, area):
        self.b.stress(1)
        return any(r <= area.r2 and rr >= area.r1 and c <= area.c2 and cc >= area.c1
                   for r, c, rr, cc in (self.source, self.dest))

    def _grid(self, ws, sheet, target):
        self.b.stress(1)
        data = ws.first_ns(_GRID_NS, "sheetData")
        if data is None:
            return
        if not target:
            for formula in data.iter_ns(_GRID_NS, "f"):
                self._references(formula, sheet, sheet + "!" + formula.parent.get("r","?"))
            return
        rows, cells, affected = {}, {}, set()
        top, left, bottom, right = self.source
        y, x, yy, xx = self.dest
        self._reserve(160 * len(data.children))
        previous = 0
        for row in data.elements():
            self.b.stress(1 + len(row.children))
            if not row.matches(_GRID_NS, "row"):
                continue
            r = _sheet_index(row.get("r"), MAX_ROW)
            if r <= previous:
                self._refuse(sheet, "rows out of order")
            rows[r] = row
            previous = r
            prev_col = 0
            for cell in row.elements():
                if not cell.matches(_GRID_NS, "c"):
                    continue
                addr = cell.get("r")
                if not addr:
                    self._refuse(sheet, "implicit cell address")
                c, actual = parse_cell(addr)
                if actual != r or c <= prev_col:
                    self._refuse(addr, "invalid cell order")
                prev_col = c
                inside = top <= r <= bottom and left <= c <= right
                f = cell.first_ns(_GRID_NS, "f")
                if f is not None:
                    if inside:
                        self._refuse(addr, "would move a formula")
                    self._references(f, sheet, sheet + "!" + addr)
                if not inside and y <= r <= yy and x <= c <= xx:
                    self._refuse(addr, "destination contains a cell outside the source range")
                if not (top <= r <= bottom or y <= r <= yy):
                    continue
                self._reserve(192)
                nr, nc = (r + self.rows, c + self.cols) if inside else (r, c)
                cells.setdefault(nr, []).append((nc, cell))
                if inside:
                    affected.update((r, nr))
                    self.moves.append((cell, num_to_col(nc) + str(nr)))
        if not self.moves:
            return
        prefix = data.tag[:-len("sheetData")]
        new_rows = {}
        for r in affected:
            self.b.stress(1)
            row = rows.get(r)
            if row is None:
                row = XmlNode("elem", prefix + "row", [("r", str(r))])
                new_rows[r] = row
            self.b.stress(len(row.children))
            entries = cells.get(r, [])
            self.b.stress(len(entries) * (1 + len(entries).bit_length()))
            content = [cell for _, cell in sorted(entries, key=lambda pair: pair[0])]
            content.extend(n for n in row.children if not n.matches(_GRID_NS, "c"))
            self.rewrites.append((row, content))
        if new_rows:
            rows.update(new_rows)
            self.b.stress(len(rows) * (1 + len(rows).bit_length()))
            content = [rows[r] for r in sorted(rows)]
            content.extend(n for n in data.children if not n.matches(_GRID_NS, "row"))
            self.rewrites.append((data, content))

    def apply(self, editor):
        self.b.stress(1)
        if not self.rows and not self.cols:
            return False
        try:
            self._plan(editor)
            self.b.stress(len(self.moves) + sum(len(children)+1 for _, children in self.rewrites))
            for cell, address in self.moves:
                cell.set("r", address)
            for parent, children in self.rewrites:
                parent.children = children
                parent.self_closing = not children
                parent.attrs = [(k, v) for k, v in parent.attrs if k != "spans"]
                for node in children:
                    node.parent = parent
                    node.clear_ns_cache()
            return bool(self.moves)
        finally:
            self.b.release(self.reserved)


def sheet_merges(ws, budget, *, validate=False):
    """Sparse rectangles. A merged cell can own formatting without owning a value."""
    budget.stress(1)
    ranges = []
    found = False
    for group in ws.children:
        if not group.matches(_GRID_NS, "mergeCells"):
            continue
        if found:
            raise MalformedError("duplicate mergeCells in worksheet")
        found = True
        for item in group.children:
            budget.stress(1)
            if not item.matches(_GRID_NS, "mergeCell"):
                continue
            ref = item.get("ref", "")
            budget.stress(len(ref))
            ends = ref.split(":")
            if len(ends) not in (1, 2):
                raise MalformedError("invalid merged range " + ref)
            x, y = parse_cell(ends[0])
            xx, yy = parse_cell(ends[-1])
            if x > xx or y > yy:
                raise MalformedError("invalid merged range " + ref)
            area = (y, x, yy, xx)
            if validate:
                check_merge_intersection(ranges, area, budget, allow_repeat=False)
            ranges.append((area, item))
    return ranges


def check_merge_intersection(ranges, area, budget, *, allow_repeat=True):
    budget.stress(1)
    top, left, bottom, right = area
    for old, node in ranges:
        budget.stress(1)
        if allow_repeat and old == area:
            return False
        y, x, yy, xx = old
        if left <= xx and x <= right and top <= yy and y <= bottom:
            raise UnsupportedError("cannot overlap merged range " + node.get("ref", "?"))
    return True


def covered_cell(ranges, row, col, budget, *, writing=False):
    budget.stress(1)
    for (y, x, yy, xx), node in ranges:
        budget.stress(1)
        if y <= row <= yy and x <= col <= xx and (row, col) != (y, x):
            if writing:
                raise UnsupportedError("%s%d is covered by merged range %s; write to %s%d or unmerge first" %
                                       (num_to_col(col), row, node.get("ref"), num_to_col(x), y))
            return True
    return False

# ---- ooxml_edit ----
_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"



def _open_ooxml_editor(data, serotonin=None, strict=False):
    # (прежде публичный open_document; публично — open(data).edit)
    """Байты .pptx/.xlsx/.docx -> Document для правки. §8: своё существо, если
    не дали. serotonin — запас спокойствия, НЕ бюджет."""
    budget = serotonin
    if budget is None:
        budget = Budget(DEFAULT, None)
    pkg = unpack(data, budget)
    fmt = pkg.format()
    if fmt is None:
        raise UnsupportedError("cannot determine document format")
    return OoxmlEditor(pkg, fmt, budget, strict)


class OoxmlEditor:
    """Объект грани «правка» OOXML: пакет + формат. Правки идут в части,
    save() пакует. (Прежде — Document; это имя теперь у единого документа
    семейства core_document.Document, а это — его грань правки.)"""

    __slots__ = ("_pkg", "format", "_budget", "_strict", "_trees", "_shared",
                 "_shared_tree", "_shared_part", "_shared_items", "_shared_dirty", "_resized_sheets")

    def __init__(self, pkg, fmt, budget, strict):
        self._pkg = pkg
        self.format = fmt
        self._budget = budget
        self._strict = strict
        self._trees = pkg.trees
        self._shared = None         # индекс sharedStrings: текст -> idx
        self._shared_tree = None
        self._shared_part = None
        self._shared_items = []
        self._resized_sheets = set()
        self._shared_dirty = False

    # -- доступ к дереву части с кэшем --------------------------------------
    #: Вегетативка: каждая правка и каждый проход по дереву платит (пол
    #: первым, обход — пачкой по числу узлов, §22); кеш дерева — тоже пол.
    def _tree(self, name):
        self._budget.stress(1)
        return self._pkg.current_tree(name)

    def _read_tree(self, part):
        self._budget.stress(1)
        return self._pkg.current_tree(part)

    # -- xlsx: sharedStrings ----------------------------------------------
    def _workbook_parts(self, kind):
        self._budget.stress(1)
        return self._related_parts(self._pkg.main_document(), kind)

    def _related_parts(self, owner, kind):
        self._budget.stress(1)
        relations = self._pkg.rels_of(owner)
        self._budget.stress(1 + len(relations))
        return {rid: resolve_part_target(owner, target)
                for rid, role, target, mode in relations
                if mode != "External" and role.endswith("/" + kind)}

    def table_registry(self, exclude=None):
        """One namespace for all sheets and workbook names, including staged edits."""
        self._budget.stress(1)
        tables = _ExcelTables()
        book = self._tree(self._pkg.main_document())
        for node in book.iter_ns(_S, "definedName"):
            self._budget.stress(1)
            tables.names.add(node.get("name", "").casefold())
        for part in self._pkg.part_names():
            self._budget.stress(1)
            if self._pkg.content_type_of(part) == part_spec("xlsx.table")[1]:
                item = self._tree(part).first_element()
                if item is not exclude:
                    tables.names.update(item.get(attr, "").casefold() for attr in ("name", "displayName"))
                tables.last_id = max(tables.last_id, short_int(item.get("id")))
        return tables

    def worksheet_tables(self, owner):
        self._budget.stress(1)
        ws = self._tree(owner).first_element()
        links = self._related_parts(owner, "table")
        result = []
        for node in ws.iter_ns(_S, "tablePart"):
            self._budget.stress(1)
            part = links.pop(node.get_ns(NS["r"], "id"), None)
            if not part or self._pkg.content_type_of(part) != part_spec("xlsx.table")[1]:
                raise MalformedError("missing or invalid worksheet table relationship")
            result.append(self._tree(part).first_element())
        if links:
            raise MalformedError("worksheet table has no tablePart")
        return result

    def _load_shared(self):
        self._budget.stress(1)
        if self._shared is not None:
            return
        part = next(iter(self._workbook_parts("sharedStrings").values()), None)
        if self._shared_tree is None and part is not None:
            self._shared_tree = self._read_tree(part)
            self._shared_part = part
        if self._shared_tree is None:
            self._shared = {}
            return
        sst = self._shared_tree.first_ns(_S, "sst")
        if sst is None:
            raise MalformedError("shared strings part has no string table")
        self._shared_items = [item for item in sst.elements() if item.matches(_S, "si")]
        plain = {}
        for idx, si in enumerate(self._shared_items):
            self._budget.stress(1)
            children = si.elements()
            if len(children) == 1 and children[0].matches(_S, "t"):
                plain.setdefault(text_of(children[0], collapse=False), idx)
        self._shared = plain

    def _intern_shared(self, text):
        """Новая простая строка занимает следующий физический индекс таблицы."""
        self._budget.stress(1)
        self._load_shared()
        if text in self._shared:
            return self._shared[text]
        if self._shared_tree is None:
            self._create_shared_part()
        sst = self._shared_tree.first_ns(_S, "sst")
        self._budget.charge(len(text))
        si = _sml_node(sst, "si")
        si.children.append(_sml_value_node(si, "t", text, attrs=[("xml:space", "preserve")]))
        idx = self._append_shared_item(si)
        self._shared[text] = idx
        return idx

    def _append_shared_item(self, si):
        self._budget.stress(1)
        sst = self._shared_tree.first_ns(_S, "sst")
        ext = sst.first_ns(_S, "extLst")
        at = sst.children.index(ext) if ext is not None else len(sst.children)
        sst.children.insert(at, si)
        sst.self_closing = False
        idx = len(self._shared_items)
        self._shared_items.append(si)
        self._shared_dirty = True
        # Счётчики необязательны. count включает ссылки всех листов, а не длину SST.
        sst.attrs = [(key, value) for key, value in sst.attrs if key not in ("count", "uniqueCount")]
        return idx

    def _create_shared_part(self):
        self._budget.stress(1)
        name, content_type, role = part_spec("xlsx.sharedStrings")
        source = '<sst xmlns="%s"></sst>' % _S
        owner = self._pkg.main_document()
        staged = self._pkg.new_fragment()
        staged.add_part(name, content_type, source)
        staged.add_rel(owner, staged.next_rid(owner), role, part_target(owner, name))
        tree = parse(source, self._budget)
        self._pkg.attach_fragment(staged)
        self._shared_tree = tree
        self._shared_part = name

    # -- xlsx: правка ячейки ----------------------------------------------
    def set_cell(self, sheet, ref, value, *, formulas=True):
        """Задать значение ячейки. value: число (int/float), строка, или строка
        с ведущим '=' (формула). Структура листа не меняется — только значение.

        sheet — имя листа (как в <sheet name=>). ref — адрес A1."""
        self._budget.stress(1)
        if self.format != "xlsx":
            raise UnsupportedError("set_cell only for xlsx")
        formula_mode = xlsx_formula_mode(formulas, editing=True)
        part = self._sheet_part(sheet)
        tree = self._tree(part)
        col, row = parse_cell(ref)
        ref = "%s%d" % (num_to_col(col), row)
        areas = sheet_merges(tree.first_ns(_S, "worksheet"), self._budget)
        covered_cell(areas, row, col, self._budget, writing=True)
        self._check_cell_value(value, formula_mode, sheet, ref)
        cell = self._find_cell(tree, ref)
        if cell is None:
            cell = self._insert_cell(tree, ref, col, row)
        self._write_cell_value(cell, value)    # ОДНА запись значения (DRY)
        return self

    def get_cell(self, sheet, ref):
        """Прочитать значение ячейки (для проверки/чтения). Возвращает строку,
        число или '=формула'. None, если ячейки нет."""
        self._budget.stress(1)
        if self.format != "xlsx":
            raise UnsupportedError("get_cell only for xlsx")
        tree = self._read_tree(self._sheet_part(sheet))
        col, row = parse_cell(ref)
        areas = sheet_merges(tree.first_ns(_S, "worksheet"), self._budget)
        if covered_cell(areas, row, col, self._budget):
            return None
        cell = self._find_cell(tree, ref)
        if cell is None:
            return None
        f = cell.first_ns(_S, "f")
        if f is not None:
            return "=" + text_of(f, collapse=False)
        if cell.get("t") == "inlineStr":
            inline = cell.first_ns(_S, "is")
            if inline is None:
                return ""
            return "".join(text_of(node, collapse=False) for node, _ in sml_text_nodes(inline, self._budget))
        v = cell.first_ns(_S, "v")
        if v is None:
            return None
        raw = v.text_content()
        if cell.get("t") == "s":
            self._load_shared()
            try:
                index = short_int(raw)
            except ValueError:
                return raw
            if not 0 <= index < len(self._shared_items):
                return raw
            return "".join(text_of(node, collapse=False) for node, _ in
                           sml_text_nodes(self._shared_items[index], self._budget))
        try:
            fv = float(raw)
            return int(fv) if fv == int(fv) else fv
        except ValueError:
            return raw

    def _sheet_parts(self, visible=False):
        self._budget.stress(1)
        wb = self._read_tree(self._pkg.main_document()).first_ns(_S, "workbook")
        sheets = wb.first_ns(_S, "sheets") if wb is not None else None
        parts = self._workbook_parts("worksheet")
        if sheets is not None:
            for sheet in sheets.find_all_ns(_S, "sheet"):
                self._budget.stress(1)
                if visible and sheet.get("state", "visible") != "visible":
                    continue
                rid = sheet.get_ns(NS["r"], "id")
                if rid in parts:
                    yield sheet.get("name"), parts[rid]

    def first_visible_sheet(self):
        self._budget.stress(1)
        return next((name for name, _ in self._sheet_parts(visible=True)), None)

    def _sheet_part(self, sheet):
        """Имя листа -> часть по отношению книги."""
        for name, part in self._sheet_parts():
            if name == sheet:
                return part
        raise MalformedError("sheet not found: %r" % sheet)

    def _find_cell(self, tree, ref):
        self._budget.stress(1)
        data = _sml_sheet_data(tree)
        cells = list(data.iter_ns(_S, "c")) if data is not None else []
        self._budget.stress(len(cells) // 16)       # обход листа — пачкой
        for c in cells:
            if c.get("r") == ref:
                return c
        return None

    def _insert_cell(self, tree, ref, col, row):
        """Вставить пустую <c> в нужную строку (или создать строку) по порядку."""
        self._budget.stress(1)
        data = _sml_sheet_data(tree)
        if data is None:
            raise MalformedError("worksheet has no sheetData")
        # найти/создать <row r=row>
        target_row = None
        rows = data.find_all_ns(_S, "row")
        self._budget.stress(len(rows) // 16)
        for r in rows:
            if r.get("r") == str(row):
                target_row = r
                break
        if target_row is None:
            target_row = _sml_node(data, "row", [("r", str(row))])
            data.self_closing = False
            # вставить в порядке возрастания r
            inserted = False
            for i, r in enumerate(data.children):
                if r.matches(_S, "row") and short_int(r.get("r")) > row:
                    data.children.insert(i, target_row)
                    inserted = True
                    break
            if not inserted:
                data.children.append(target_row)
        # вставить <c> в порядке колонок
        self._budget.stress(len(target_row.children) // 16)
        cell = _sml_node(target_row, "c", [("r", ref)])
        target_row.self_closing = False
        inserted = False
        for i, c in enumerate(target_row.children):
            if c.matches(_S, "c"):
                cc, _ = parse_cell(c.get("r"))
                if cc > col:
                    target_row.children.insert(i, cell)
                    inserted = True
                    break
        if not inserted:
            target_row.children.append(cell)
        self._resized_sheets.add(tree)
        return cell

    # -- текст: replace_text (все форматы) --------------------------------
    def replace_text(self, old, new, count=0):
        """Заменить текст во всех текстовых узлах документа. Возвращает число
        замен. count>0 — ограничить. Работает по <w:t>/<a:t>/sharedStrings <t>.

        Word ищет в логическом тексте абзаца и записывает замену в прогон
        первого символа. Ссылка или поле ограничивает диапазон. В XLSX
        область поиска — текст ячейки, формат первой позиции сохраняется."""
        self._budget.stress(1)
        if self.format == "docx":
            return _replace_word_text(self, old, new, count)
        if self.format == "xlsx":
            return self._replace_sheet_text(old, new, count)
        if not old:
            raise MalformedError("give the text to replace")
        return ooxml_replace_paragraphs(self, self.slides(), _slide_paragraphs, old, new, count,
                                        "the match crosses a hyperlink boundary or includes a field or line break")

    def _replace_sheet_text(self, old, new, count):
        self._budget.stress(1)
        if not old:
            raise MalformedError("give the text to replace")
        budget = self._budget
        self._load_shared()
        # Один si может быть виден в нескольких ячейках. Совпадения вычисляются
        # один раз, но лимит и результат относятся к позициям в книге.
        shared_matches, shared_edits, retained = {}, {}, set()
        inline_edits = []
        made = 0
        for _, part in self._sheet_parts():
            tree = self._read_tree(part)
            data = _sml_sheet_data(tree)
            if data is None:
                continue
            for cell in data.iter_ns(_S, "c"):
                budget.stress(1)
                kind = cell.get("t")
                remaining = max(0, count - made) if count else None
                if kind == "s":
                    value = cell.first_ns(_S, "v")
                    if value is None:
                        continue
                    try:
                        index = short_int(text_of(value))
                    except ValueError:
                        continue
                    if not 0 <= index < len(self._shared_items):
                        continue
                    if remaining == 0 or cell.first_ns(_S, "f") is not None:
                        retained.add(index)
                        continue
                    if index not in shared_matches:
                        shared_matches[index] = _sml_matches(self._shared_items[index], old, budget, remaining)
                    spans, matches = shared_matches[index]
                    taken = len(matches) if remaining is None else min(remaining, len(matches))
                    if taken:
                        variants = shared_edits.setdefault(index, {})
                        variants.setdefault(taken, []).append((part, tree, cell, value))
                        made += taken
                elif kind == "inlineStr" and remaining != 0 and cell.first_ns(_S, "f") is None:
                    inline = cell.first_ns(_S, "is")
                    if inline is not None:
                        spans, matches = _sml_matches(inline, old, budget, remaining)
                        if matches:
                            inline_edits.append((part, tree, spans, matches))
                            made += len(matches)
        budget.stress(1 + made * (1 + len(new) // 64))
        for index, variants in shared_edits.items():
            spans, matches = shared_matches[index]
            original = self._shared_items[index]
            # Если все ссылки меняются одинаково, правим только si.
            # При частичной замене отдельный si нужен каждому отличному результату.
            for taken, refs in variants.items():
                if len(variants) == 1 and index not in retained:
                    _sml_apply(spans, matches[:taken], new)
                else:
                    clone = parse(serialize(original), budget).first_element()
                    clone.parent = original.parent
                    clone_spans = _sml_spans(clone, budget)[0]
                    _sml_apply(clone_spans, matches[:taken], new)
                    target = str(self._append_shared_item(clone))
                    for part, tree, cell, value in refs:
                        budget.stress(1)
                        _, index_in_cell = value.detach()
                        cell.children.insert(index_in_cell, _sml_value_node(cell, "v", target))
                        self._trees[part] = tree
            self._shared_dirty = True
            self._shared = None
        for part, tree, spans, matches in inline_edits:
            _sml_apply(spans, matches, new)
            self._trees[part] = tree
        return made

    # -- сохранение --------------------------------------------------------
    def save(self):
        """Записать все правки в пакет и запаковать -> байты."""
        self._budget.stress(1)
        if self._shared_dirty and self._shared_tree is not None:
            self._trees[self._shared_part] = self._shared_tree
        for tree in self._resized_sheets:
            self._fix_dimension(tree)
        return self._pkg.to_bytes()

    def _fix_dimension(self, tree):
        """Пересчитать <dimension ref> листа по реально занятым ячейкам. Excel
        верит dimension и вычищает данные за его пределами — поэтому неверный
        dimension (напр. A1 при данных в A2:D9) губит файл. Считаем bbox всех
        <c r=..> и пишем 'A1:D9' (или единую ячейку). Нет ячеек -> 'A1'."""
        self._budget.stress(1)
        ws = tree.first_ns(_S, "worksheet")
        if ws is None:
            return
        sd = ws.first_ns(_S, "sheetData")
        if sd is None:
            return
        min_c = min_r = None
        max_c = max_r = None
        self._budget.stress(len(sd.children) // 8)
        for row in sd.children:
            if not row.matches(_S, "row"):
                continue
            self._budget.stress(len(row.children) // 16)
            for cell in row.children:
                if not cell.matches(_S, "c"):
                    continue
                ref = cell.get("r")
                if not ref:
                    continue
                try:
                    col, r = parse_cell(ref)
                except (MalformedError, ValueError):     # битый адрес — мимо
                    continue
                if min_c is None or col < min_c:
                    min_c = col
                if max_c is None or col > max_c:
                    max_c = col
                if min_r is None or r < min_r:
                    min_r = r
                if max_r is None or r > max_r:
                    max_r = r
        if min_c is None:
            ref = "A1"                        # пустой лист
        else:
            tl = "%s%d" % (num_to_col(min_c), min_r)
            br = "%s%d" % (num_to_col(max_c), max_r)
            ref = tl if tl == br else (tl + ":" + br)
        dim = ws.first_ns(_S, "dimension")
        if dim is not None:
            dim.set("ref", ref)
        else:
            # dimension необязателен, но если был — обновили; если не было —
            # добавим первым ребёнком worksheet (перед sheetViews), где ему место
            node = _sml_node(ws, "dimension", [("ref", ref)])
            node.self_closing = True
            props = ws.first_ns(_S, "sheetPr")
            ws.children.insert(ws.children.index(props) + 1 if props is not None else 0, node)


class SheetOrder:
    """Stage local names and book views before inserting, moving or removing a sheet."""

    def __init__(self, workbook, previous, current, budget):
        budget.stress(1)
        budget.stress(len(previous) + len(current))
        self.workbook = workbook
        self.changes = []
        self.default_view = None
        removed = {}
        positions = {node: i for i, node in enumerate(current)}
        visible = [i for i, node in enumerate(current) if node.get("state", "visible") == "visible"]
        if not visible:
            raise MalformedError("the workbook must keep a visible worksheet")
        views = list(workbook.iter_ns(_S, "workbookView"))
        if previous and current[0] is not previous[0] and not views:
            group = workbook.first_ns(_S, "bookViews")
            if group is None:
                group = _sml_node(workbook, "bookViews")
            view = _sml_node(group, "workbookView")
            self.default_view = group, view
            views.append(view)
        for nodes, key in ((workbook.iter_ns(_S, "definedName"), "localSheetId"),
                           (views, "activeTab"), (views, "firstSheet")):
            for node in nodes:
                budget.stress(1)
                raw = node.get(key, None if key == "localSheetId" else "0")
                if raw is None:
                    continue
                if len(raw) > 10 or not raw.isascii() or not raw.isdecimal() or int(raw) >= len(previous):
                    raise MalformedError("invalid sheet index in " + key)
                old = int(raw)
                new = positions.get(previous[old])
                if new is None and key != "localSheetId":
                    budget.stress(len(visible))
                    new = next((i for i in visible if i >= old), visible[-1])
                if new is None:
                    removed.setdefault(node.parent, set()).add(node)
                elif new != old:
                    self.changes.append((node, key, new))
        self.groups = []
        for parent, deleted in removed.items():
            budget.stress(1 + len(parent.children))
            self.groups.append((parent, deleted, [c for c in parent.children if c not in deleted]))

    def apply(self):
        if self.default_view is not None:
            group, view = self.default_view
            if group not in self.workbook.children:
                sheets = self.workbook.first_ns(_S, "sheets")
                self.workbook.children.insert(self.workbook.children.index(sheets), group)
            group.self_closing = False
            group.children.append(view)
        for parent, deleted, retained in self.groups:
            parent.children = retained
            for node in deleted:
                node.parent = None
        for node, key, index in self.changes:
            node.set(key, str(index))


def sheet_formula_prefix(name):
    return "'" + name.replace("'", "''") + "'!"


def _copy_sheet_chart(pkg, staged, source, names, budget):
    budget.stress(1)
    if pkg.rels_of(source):
        raise UnsupportedError("cannot copy a chart with dependent parts")
    tree = parse(serialize(pkg.current_tree(source)), budget)
    if names:
        old, new = map(sheet_formula_prefix, names)
        for node in tree.iter_ns(NS["c"], "f"):
            budget.stress(1)
            formula = text_of(node, collapse=False)
            if formula.startswith(old) and len(node.children) == 1:
                node.children[0].text = xml_escape(new + formula[len(old):])
    n = 1
    while staged.has_part("xl/charts/chart%d.xml" % n):
        budget.stress(1)
        n += 1
    dest = "xl/charts/chart%d.xml" % n
    staged.add_part(dest, pkg.content_type_of(source), to_bytes(tree))
    return dest


def copy_worksheet_links(pkg, staged, source, destination, budget, sheet_names=None):
    """Clone sheet-owned tables and drawings. Media are shared, links retain local IDs."""
    budget.stress(1)
    tables = OoxmlEditor(pkg, "xlsx", budget, False).table_registry()
    used, last_id = tables.names, tables.last_id
    for rid, role, target, mode in pkg.rels_of(source):
        if mode == "External":
            staged.add_rel(destination, rid, role, target, mode)
            continue
        part = resolve_part_target(source, target)
        kind = role.rsplit("/", 1)[-1]
        if kind not in ("drawing", "table", "comments", "vmlDrawing") or not pkg.has_part(part):
            raise UnsupportedError("cannot copy worksheet relationship %s targeting %s" % (role, part))
        n = 1
        spec = "xlsx.printDrawing" if kind == "vmlDrawing" else "xlsx." + kind
        pattern = part_spec(spec, n="%d")[0]
        while staged.has_part(pattern % n):
            budget.stress(1)
            n += 1
        new = pattern % n
        tree = parse(serialize(pkg.current_tree(part)), budget)
        if kind == "table":
            last_id += 1
            table = tree.first_element()
            base = table.get("displayName") or "Table"
            n = 1
            while (base[:240] + "_Copy%d" % n).casefold() in used:
                budget.stress(1)
                n += 1
            name = base[:240] + "_Copy%d" % n
            used.add(name.casefold())
            for key in ("name", "displayName"):
                table.set(key, xml_attr(name))
            table.set("id", str(last_id))
        for key, typ, address, how in pkg.rels_of(part):
            if how == "External":
                staged.add_rel(new, key, typ, address, how)
            elif kind == "drawing" and typ.endswith("/chart"):
                chart = _copy_sheet_chart(pkg, staged, resolve_part_target(part, address), sheet_names, budget)
                staged.add_rel(new, key, typ, part_target(new, chart))
            elif typ.endswith("/image"):
                staged.add_rel(new, key, typ, part_target(new, resolve_part_target(part, address)))
            else:
                raise UnsupportedError("cannot copy %s relationship %s" % (kind, typ))
        staged.add_part(new, pkg.content_type_of(part), to_bytes(tree))
        staged.add_rel(destination, rid, role, part_target(destination, new))


def _sml_sheet_data(tree):
    sheet = tree.first_ns(_S, "worksheet")
    return sheet.first_ns(_S, "sheetData") if sheet is not None else None


def _sml_spans(container, budget):
    budget.stress(1)
    spans, pieces, offset = [], [], 0
    for node, _ in sml_text_nodes(container, budget):
        text = text_of(node, collapse=False)
        if text:
            end = offset + len(text)
            spans.append((offset, end, node, False))
            pieces.append(text)
            offset = end
    return spans, pieces


def _sml_matches(container, old, budget, remaining):
    budget.stress(1)
    spans, pieces = _sml_spans(container, budget)
    return spans, ooxml_text_matches("".join(pieces), spans, (), old, budget, remaining)


def _sml_apply(spans, matches, new):
    for match in reversed(matches):
        ooxml_apply_text_match(spans, match, new)


def _check_slide_index(index, size):
    if not 0 <= index < size:
        if not size:
            raise MalformedError("the presentation has no slides")
        raise MalformedError("slide %d is outside 1..%d" % (index + 1, size))


def _slide_link_key(link):
    # Один переход может повторяться в соседних прогонах с другим префиксом
    # r:id или порядком атрибутов. Разные действия и всплывающие подсказки
    # сохраняют отдельные границы.
    attrs = []
    for key, value in link.attrs:
        prefix, _, local = key.rpartition(":")
        if key != "xmlns" and prefix != "xmlns":
            attrs.append((link.ns_map().get(prefix, "") if prefix else "", local, unescape(value)))
    return link.local(), tuple(sorted(attrs)), tuple(serialize(child) for child in link.elements())


def _slide_paragraphs(tree, budget):
    """Абзацы фигур и ячеек DrawingML в порядке слайда."""
    budget.stress(1)
    for paragraph in tree.iter_ns(NS["a"], "p"):
        if paragraph.parent.local() != "txBody" or paragraph.parent.ns() not in (NS["a"], NS["p"]):
            continue
        pieces, spans, breaks = [], [], []
        pos, previous = 0, ()
        for run in paragraph.elements():
            budget.stress(1)
            if run.matches(NS["a"], "br"):
                pieces.append("\n")
                spans.append((pos, pos + 1, None, True))
                pos += 1
                continue
            field = run.matches(NS["a"], "fld")
            if not field and not run.matches(NS["a"], "r"):
                breaks.append(pos)
                continue
            props = run.first_ns(NS["a"], "rPr")
            # Для перехода по щелчку и наведению сохраняем и адрес, и действие.
            links = tuple(_slide_link_key(el) for el in props.elements()
                          if el.ns() == NS["a"] and el.local() in ("hlinkClick", "hlinkMouseOver")
                          ) if props is not None else ()
            if field or links != previous:
                breaks.append(pos)
            previous = links
            node = run.first_ns(NS["a"], "t")
            value = text_of(node, collapse=False) if node is not None else ""
            if value:
                pieces.append(value)
                spans.append((pos, pos + len(value), node, field))
                pos += len(value)
            if field:
                breaks.append(pos)
        yield "".join(pieces), spans, breaks


def _sml_node(parent, name, attrs=None):
    prefix, delimiter, _ = parent.tag.rpartition(":")
    node = XmlNode("elem", prefix + delimiter + name, attrs=attrs)
    node.parent = parent
    return node


def _sml_value_node(parent, name, text, attrs=None):
    node = _sml_node(parent, name, attrs)
    char_data = XmlNode("text", text=xml_escape(text))
    char_data.parent = node
    node.children.append(char_data)
    return node


def _num_str(v):
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return repr(v) if isinstance(v, float) else str(v)


# ============================================================================
# СЛОЙ 3: структурные правки. Гибрид: манипуляция узлами дерева там, где нет
# зависимостей (абзацы, слайды), с осторожностью — там, где есть (строки xlsx
# со сдвигом формул). Философия: если правка тянет пересчёт по всему документу,
# честно очертить границу, а не делать вид, что всё просто.
# ============================================================================

# -- общие операции над узлами дерева ---------------------------------------
def _insert_child(parent, node, index):
    """Вставить node в parent.children на позицию index."""
    node.parent = parent
    parent.children.insert(index, node)


def _index_of_element(parent, target):
    """Индекс target среди ВСЕХ детей parent (не только элементов)."""
    return parent.children.index(target)


def _sml_merge_styles(target, source, sheet, budget):
    """Перенести используемые новым листом стили, сохраняя физические индексы исходной книги."""
    budget.stress(1)
    order = ("numFmts", "fonts", "fills", "borders", "cellStyleXfs", "cellXfs",
             "cellStyles", "dxfs", "tableStyles", "colors", "extLst")
    maps = {}
    for kind, field, reserved in (("numFmts", "numFmtId", 0), ("fonts", "fontId", 1),
                                  ("fills", "fillId", 2), ("borders", "borderId", 1),
                                  ("cellXfs", "s", 1)):
        origin = source.first_ns(_S, kind)
        if origin is None:
            continue
        dest = target.first_ns(_S, kind)
        if dest is None:
            dest = _sml_node(target, kind)
            at = next((target.children.index(el) for el in target.elements()
                       if el.local() in order[order.index(kind)+1:]), len(target.children))
            adopt_xml_nodes(target, [dest], at)
        existing = dest.elements()
        known = {}
        next_id = 164
        for pos, entry in enumerate(existing):
            budget.stress(1)
            if kind == "numFmts":
                fmt_id = short_int(entry.get(field))
                next_id = max(next_id, fmt_id + 1)
                known.setdefault(entry.get("formatCode"), fmt_id)
            else:
                known.setdefault((serialize(entry), tuple(sorted(entry.ns_map().items()))), pos)
        index = maps[field] = {}
        for pos, node in enumerate(origin.elements()):
            budget.stress(1)
            if pos < reserved and pos < len(existing):
                index[pos] = pos
                continue
            if kind == "numFmts":
                old_id = short_int(node.get(field))
                key = node.get("formatCode")
                if key in known:
                    index[old_id] = known[key]
                    continue
                index[old_id] = known[key] = next_id
                node.set(field, str(next_id))
                next_id += 1
            else:
                if kind == "cellXfs":
                    for attr in ("fontId", "fillId", "borderId", "numFmtId"):
                        value = short_int(node.get(attr, "0"))
                        node.set(attr, str(maps.get(attr, {}).get(value, value)))
                    if target.first_ns(_S, "cellStyleXfs") is None:
                        node.attrs = [(k, v) for k, v in node.attrs if k != "xfId"]
                key = (serialize(node), tuple(sorted(node.ns_map().items())))
                if key in known:
                    index[pos] = known[key]
                    continue
                index[pos] = known[key] = len(existing)
            adopt_xml_nodes(dest, [node])
            existing.append(node)
        dest.set("count", str(len(existing)))
    for cell in sheet.iter_ns(_S, "c"):
        budget.stress(1)
        if cell.get("s") is not None:
            cell.set("s", str(maps["s"][short_int(cell.get("s"))]))


class _StructMixin:
    """Структурные правки Document. Подмешивается в Document ниже."""

    # -- docx: абзацы -----------------------------------------------------
    def insert_markup(self, *, html=None, markdown=None, after_heading=None, after_paragraph=None,
                      images=None, objects=None):
        """Вставить блоки в Word. Адрес — заголовок, номер абзаца или конец."""
        return _insert_word_markup(self, html=html, markdown=markdown, after_heading=after_heading,
                                   after_paragraph=after_paragraph, images=images, objects=objects)

    def set_header_footer(self, section, kind, variant, *, html=None, markdown=None, images=None):
        """Задать свой колонтитул секции; пустая разметка даёт пустую часть."""
        _set_word_band(self, section, kind, variant, html=html, markdown=markdown, images=images)
        return self

    def format_page_number(self, section, kind, variant, style):
        """Применить свойства текста к полям PAGE выбранного колонтитула."""
        _set_word_band(self, section, kind, variant, edit_page_style=style)
        return self

    def format_paragraph_border(self, paragraph, style):
        """Задать стороны границы одного абзаца по номеру от 1."""
        _format_word_paragraph_border(self, paragraph, style)
        return self

    def _body(self):
        self._budget.stress(1)
        owner, tree, body = _word_body_tree(self)
        self._trees[owner] = tree
        return body

    def paragraphs(self):
        """Список абзацев <w:p> тела документа (docx)."""
        self._budget.stress(1)
        if self.format != "docx":
            raise UnsupportedError("paragraphs only for docx")
        body = self._body()
        self._budget.stress(len(body.children) // 16)
        return [c for c in body.elements() if c.matches(NS["w"], "p")]

    def delete_paragraph(self, index):
        """Удалить абзац по индексу (0-based среди <w:p> тела)."""
        self._budget.stress(1)
        if self.format != "docx":
            raise UnsupportedError("delete_paragraph only for docx")
        paras = self.paragraphs()
        if not (0 <= index < len(paras)):
            raise MalformedError("paragraph %d is outside 1..%d" % (index + 1, len(paras)))
        if _word_section_end(paras[index]) is not None:
            raise UnsupportedError("paragraph %d ends a Word section; edit the text in that paragraph"
                                   % (index + 1))
        paras[index].detach()
        return self

    def insert_paragraph(self, index, text, style=None):
        """Вставить простой текстовый абзац перед позицией index (0-based среди
        <w:p>). style — id стиля (напр. 'Heading1'); None — обычный.

        Генерация фрагмента (гибрид): маленький кусок WML собирается здесь, а не
        через полный генератор — абзац прост и не тянет зависимостей."""
        self._budget.stress(1)
        if self.format != "docx":
            raise UnsupportedError("insert_paragraph only for docx")
        body = self._body()
        paras = self.paragraphs()
        if not 0 <= index <= len(paras):
            raise MalformedError("paragraph insertion point %d is outside 1..%d"
                                 % (index + 1, len(paras) + 1))
        ppr = ('<w:pPr><w:pStyle w:val="%s"/></w:pPr>' % xml_attr(style)) if style else ""
        frag = ('<w:p>%s<w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>'
                % (ppr, xml_escape(text)))
        target = paras[index] if index < len(paras) else body.first_ns(NS["w"], "sectPr")
        at = _index_of_element(body, target) if target is not None else None
        adopt_xml_nodes(body, _word_nodes(frag, self._budget), at)
        return self

    def move_paragraph(self, from_index, to_index):
        """Переместить абзац с позиции from на позицию to (0-based среди <w:p>)."""
        self._budget.stress(1)
        if self.format != "docx":
            raise UnsupportedError("move_paragraph only for docx")
        paras = self.paragraphs()
        n = len(paras)
        if not (0 <= from_index < n) or not (0 <= to_index < n):
            raise MalformedError("paragraph index out of range")
        if from_index == to_index:
            return self
        node = paras[from_index]
        if _word_section_end(node) is not None:
            raise UnsupportedError("paragraph %d ends a Word section" % (from_index + 1))
        body = self._body()
        node.detach()
        paras2 = self.paragraphs()
        if to_index >= len(paras2):
            anchor = paras2[-1] if paras2 else None
            at = (_index_of_element(body, anchor) + 1 if anchor
                  else len(body.children))
        else:
            at = _index_of_element(body, paras2[to_index])
        _insert_child(body, node, at)
        return self

    # -- pptx: слайды -----------------------------------------------------
    def _presentation_refs(self, owner, role, list_tag, item_tag):
        self._budget.stress(1)
        root = self._read_tree(owner).first_element()
        listing = root.first_ns(NS["p"], list_tag)
        if listing is None:
            return []
        links = self._related_parts(owner, role)
        parts = []
        for element in listing.elements():
            self._budget.stress(1)
            if element.matches(NS["p"], item_tag):
                part = links.get(element.get_ns(NS["r"], "id"))
                if not part or not self._pkg.has_part(part):
                    raise MalformedError("missing %s referenced by %s" % (role, owner))
                parts.append(part)
        return parts

    def _slide_layout(self, owner, selector):
        self._budget.stress(1)
        layouts = []
        for master in self._presentation_refs(owner, "slideMaster", "sldMasterIdLst", "sldMasterId"):
            for part in self._presentation_refs(master, "slideLayout", "sldLayoutIdLst", "sldLayoutId"):
                common = self._read_tree(part).first_element().first_ns(NS["p"], "cSld")
                if common is None:
                    raise MalformedError("layout has no cSld: %s" % part)
                layouts.append((common.get("name", ""), part))
        for index, (_, part) in enumerate(layouts, 1):
            if selector == "#%d" % index:
                return part
        matches = [part for name, part in layouts if name and name.casefold() == selector.casefold()]
        if len(matches) == 1:
            return matches[0]
        choices = ", ".join("#%d %s" % (i, name) for i, (name, _) in enumerate(layouts, 1))
        raise MalformedError("%s slide layout %r; choose a layout by number: %s" % (
            "ambiguous" if matches else "unknown", selector, choices or "(no layouts)"))

    def _slide_text_slots(self, layout):
        self._budget.stress(1)
        slots = {}
        tree = self._read_tree(layout).find_ns(NS["p"], "spTree")
        if tree is None:
            raise MalformedError("layout has no shape tree: %s" % layout)
        for sp in tree.elements():
            self._budget.stress(1)
            if not sp.matches(NS["p"], "sp"):
                continue
            ph = sp.find_ns(NS["p"], "ph")
            if ph is None:
                continue
            kind = ph.get("type", "obj")
            if kind in ("ctrTitle", "title", "subTitle", "obj", "body"):
                role = "title" if kind in ("ctrTitle", "title") else "body"
                idx = ph.get("idx")
                slots.setdefault(role, (kind, short_int(idx) if idx is not None else None))
        return slots.get("title"), slots.get("body")

    def append_slide(self, selector, html, *, images=None):
        """Добавить слайд из разметки по имени или номеру макета исходного пакета."""
        self._budget.stress(1)
        if self.format != "pptx":
            raise UnsupportedError("append_slide requires a PowerPoint presentation")
        pkg, budget = self._pkg, self._budget
        budget.stress(1)
        owner = pkg.main_document()
        layout = self._slide_layout(owner, selector)
        presentation = parse(serialize(self._read_tree(owner)), budget)
        root = presentation.first_element()
        size = root.first_ns(NS["p"], "sldSz")
        dims = ((short_int(size.get("cx")), short_int(size.get("cy"))) if size is not None
                else (9144000, 6858000))
        staged = pkg.new_fragment()
        n = 1
        while staged.has_part(part_spec("pptx.slide", n=n)[0]):
            budget.stress(1)
            n += 1
        part, ct, role = part_spec("pptx.slide", n=n)
        markup = parse_tree(html, budget)
        elements = [c for c in markup.children if c.is_element() or (c.text or "").strip()]
        if any(c.tag in ("slide", "presentation") for c in elements):
            if len(elements) != 1 or elements[0].tag != "slide":
                raise MalformedError("append_slide expects one slide body")
            slide = elements[0]
            if "layout" in slide.attrs:
                raise MalformedError("choose the slide layout in the add-slide address")
        else:
            slide = type(markup)("element", tag="slide", children=markup.children)
            markup.children = [slide]
        xml, _ = _slide_xml(slide, images, collect_blobs(markup, budget, True), staged,
                            part, [0], True, budget, flow=_p_flow(markup, budget),
                            slide_size=dims, slots=self._slide_text_slots(layout))
        staged.add_part(part, ct, xml)
        staged.link_part(part, "slideLayout", layout)
        notes_masters = self._presentation_refs(owner, "notesMaster", "notesMasterIdLst", "notesMasterId")
        _add_slide_notes(staged, part, n, slide, budget, next(iter(notes_masters), None))
        rid = staged.link_part(owner, role, part)
        listing = root.first_ns(NS["p"], "sldIdLst")
        ids = [short_int(el.get("id")) for el in listing.elements()
               if el.matches(NS["p"], "sldId")] if listing is not None else []
        slide_id = max([255] + ids) + 1
        if slide_id >= 2147483648:
            occupied = set(ids)
            slide_id = 256
            while slide_id in occupied:
                budget.stress(1)
                slide_id += 1
        entry = parse('<p:sldId xmlns:p="%s" xmlns:r="%s" id="%d" r:id="%s"/>'
                      % (NS["p"], NS["r"], slide_id, rid), budget).first_element()
        if listing is None:
            listing = parse('<p:sldIdLst xmlns:p="%s"/>' % NS["p"], budget).first_element()
            before = next((i for i, child in enumerate(root.children) if child.is_element()
                           and child.local() not in ("sldMasterIdLst", "notesMasterIdLst", "handoutMasterIdLst")), None)
            adopt_xml_nodes(root, [listing], before)
        adopt_xml_nodes(listing, [entry])
        pkg.attach_fragment(staged, {owner: presentation})
        return len(ids) + 1

    def slides(self):
        """Имена частей слайдов в порядке presentation.xml (pptx)."""
        self._budget.stress(1)
        if self.format != "pptx":
            raise UnsupportedError("slides only for pptx")
        return self._presentation_refs(self._pkg.main_document(), "slide", "sldIdLst", "sldId")

    def delete_slide(self, index):
        """Удалить слайд по индексу (0-based). Убирает p:sldId из presentation.xml.
        Саму часть-слайд оставляем в пакете (на неё больше нет ссылки — Office её
        игнорирует); чистка осиротевших частей — отдельная забота."""
        self._budget.stress(1)
        if self.format != "pptx":
            raise UnsupportedError("delete_slide only for pptx")
        _, entries = self._ordered_slide_entries()
        _check_slide_index(index, len(entries))
        entries[index].detach()
        return self

    def _ordered_slide_entries(self):
        self._budget.stress(1)
        tree = self._tree(self._pkg.main_document())
        listing = tree.first_element().first_ns(NS["p"], "sldIdLst")
        entries = ([el for el in listing.elements() if el.matches(NS["p"], "sldId")]
                   if listing is not None else [])
        self._budget.stress(1 + len(entries))
        return listing, entries

    def move_slide(self, from_index, to_index):
        """Переставить ссылку на слайд, сохраняя идентификатор и связи части."""
        self._budget.stress(1)
        if self.format != "pptx":
            raise UnsupportedError("move_slide only for pptx")
        listing, entries = self._ordered_slide_entries()
        _check_slide_index(from_index, len(entries))
        _check_slide_index(to_index, len(entries))
        if from_index != to_index:
            node = entries[from_index]
            node.detach()
            target = listing.children.index(entries[to_index]) + (from_index < to_index)
            _insert_child(listing, node, target)
        return self

    # -- xlsx: строки (с честной границей) --------------------------------
    def append_sheet(self, name, html, *, images=None, formulas=False):
        """Добавить в конец книги лист из фрагмента разметки с отдельными связями."""
        self._budget.stress(1)
        budget, pkg = self._budget, self._pkg
        if self.format != "xlsx":
            raise UnsupportedError("append_sheet requires an Excel workbook")
        formula_mode = xlsx_formula_mode(formulas, editing=True)
        if (not name.strip() or len(name.encode("utf-16-le")) > 62 or
                name.startswith("'") or name.endswith("'") or
                any(c in "[]:*?/\\" or ord(c) < 32 for c in name)):
            raise MalformedError("invalid worksheet name: %r" % name)
        owner = pkg.main_document()
        workbook = parse(serialize(self._read_tree(owner)), budget)
        sheets = workbook.first_ns(_S, "workbook").first_ns(_S, "sheets")
        if sheets is None:
            raise MalformedError("workbook has no sheets element")
        ids = []
        for current in sheets.elements():
            budget.stress(1)
            if current.matches(_S, "sheet"):
                if current.get("name", "").casefold() == name.casefold():
                    raise MalformedError("sheet name already exists: %r" % name)
                ids.append(short_int(current.get("sheetId")))
        root = parse_tree(html, budget)
        staged = pkg.new_fragment()
        shared, styles = SharedStrings(budget, inline=True), StyleTable(budget)
        # Имена частей независимы от видимых sheetId и порядка листов.
        n = 1
        while pkg.has_part(part_spec("xlsx.worksheet", n=n)[0]) or pkg.has_part(_draw_part_path(n)):
            budget.stress(1)
            n += 1
        tables = self.table_registry()
        chart_seq = [0]
        for part in pkg.part_names():
            budget.stress(1)
            match = re.fullmatch(r"xl/(?:charts/chart|embeddings/Microsoft_Excel_Sheet)([0-9]+)\.(?:xml|xlsx)", part)
            if match:
                chart_seq[0] = max(chart_seq[0], short_int(match.group(1)))
        part, role = _write_sheet_part(root, n, staged, _x_flow(root, budget), shared, styles,
                                       wb_grid_css="", images=images, objects=None,
                                       blobs=collect_blobs(root, budget, True), chart_seq=chart_seq, strict=True, tables=tables,
                                       formula_mode=formula_mode)
        sheet_tree = parse(staged.part(part), budget)
        style_part = next(iter(self._workbook_parts("styles").values()), None)
        merged = None
        if style_part is None:
            style_part, ct, rel = part_spec("xlsx.styles")
            staged.add_part(style_part, ct, styles.xml())
            staged.add_rel(owner, staged.next_rid(owner), rel, part_target(owner, style_part))
        elif styles.has_cell_formats():
            merged = parse(serialize(self._read_tree(style_part)), budget)
            _sml_merge_styles(merged.first_element(), parse(styles.xml(), budget).first_element(), sheet_tree, budget)
        rid = staged.next_rid(owner)
        staged.add_rel(owner, rid, role, part_target(owner, part))
        node = _sml_node(sheets, "sheet", [("name", xml_attr(name)), ("sheetId", str(max(ids, default=0)+1)),
                                           ("xmlns:r", NS["r"]), ("r:id", rid)])
        node.self_closing = True
        adopt_xml_nodes(sheets, [node])
        changed = {part: sheet_tree, owner: workbook}
        if merged is not None:
            changed[style_part] = merged
        pkg.attach_fragment(staged, changed)
        return name

    def move_range(self, sheet, source, rows, cols):
        self._budget.stress(1)
        if self.format != "xlsx" or type(rows) is not int or type(cols) is not int:
            raise UnsupportedError("move_range requires a worksheet and integer offsets")
        plan = _RangeMove(self._budget, sheet, source, rows, cols)
        return plan.apply(self)

    def check_sheet_rename(self, sheet, title):
        self._budget.stress(1)
        if sheet.casefold() != title.casefold():
            _SheetIdentity(self._budget, sheet, "rename sheet").check(self)

    def remove_sheet_parts(self, sheet, incoming):
        """Find private drawings etc. before testing references from survivors."""
        self._budget.stress(1)
        roles = {"drawing", "chart", "image", "table", "comments", "vmlDrawing"}
        plan = self._pkg.owned_parts(self._sheet_part(sheet), incoming, roles)
        _SheetIdentity(self._budget, sheet, "remove sheet").check(self, plan)
        self._pkg.remove_parts(plan)

    def shift_sheet(self, sheet, axis, index, amount, *, delete):
        """Shift existing cells only. Returns whether live sheet nodes changed."""
        self._budget.stress(1)
        if self.format != "xlsx" or axis not in (0, 1):
            raise UnsupportedError("expected an xlsx row or column edit")
        plan = _SheetShift(self._budget, sheet, axis, index, amount, delete)
        tree = self._tree(self._sheet_part(sheet))
        changed = plan.apply(self)
        if changed:
            self._resized_sheets.add(tree)
        return changed

    def delete_row(self, sheet, row):
        """Remove one row and move the following rows up, without rewriting formulas."""
        self._budget.stress(1)
        self.shift_sheet(sheet, 0, row, 1, delete=True)
        return self

    def clear_row(self, sheet, row):
        """Clear values and cached results in place. Keep geometry and relationships."""
        self._budget.stress(1)
        if self.format != "xlsx":
            raise UnsupportedError("clear_row only for xlsx")
        check_sheet_position(row, 1)
        sd = _sml_sheet_data(self._tree(self._sheet_part(sheet)))
        if sd is None:
            raise MalformedError("worksheet has no sheetData")
        self._budget.stress(len(sd.children))
        current = 0
        for item in sd.children:
            if not item.matches(_S, "row"):
                continue
            current = short_int(item.get("r", str(current + 1)))
            if current != row:
                continue
            self._budget.stress(len(item.children))
            for cell in item.children:
                if cell.matches(_S, "c"):
                    self._budget.stress(len(cell.children))
                    formula = cell.first_ns(_S, "f")
                    if formula is not None and formula.get("t", "normal") != "normal":
                        raise UnsupportedError("clear_row: shared or array formula at " + cell.get("r", "?"))
            for cell in item.children:
                if cell.matches(_S, "c"):
                    clear_cell_value(cell)
            break
        return self

    def append_row(self, sheet, values, *, formulas=True):
        """Добавить строку В КОНЕЦ листа. values — список значений (число/текст/
        =формула). Безопасно: конец листа не сдвигает существующие адреса."""
        self._budget.stress(1)
        if self.format != "xlsx":
            raise UnsupportedError("append_row only for xlsx")
        formula_mode = xlsx_formula_mode(formulas, editing=True)
        tree = self._tree(self._sheet_part(sheet))
        sd = _sml_sheet_data(tree)
        if sd is None:
            raise MalformedError("worksheet has no sheetData")
        self._budget.stress(len(sd.children) // 16)
        rows = sd.find_all_ns(_S, "row")
        next_r = 1
        for r in rows:
            try:
                next_r = max(next_r, short_int(r.get("r")) + 1)
            except (TypeError, ValueError):
                pass
        values = list(values)
        check_sheet_position(next_r, max(1, len(values)))
        areas = sheet_merges(tree.first_ns(_S, "worksheet"), self._budget)
        for column, value in enumerate(values, 1):
            covered_cell(areas, next_r, column, self._budget, writing=True)
            self._check_cell_value(value, formula_mode, sheet, "%s%d" % (num_to_col(column), next_r))
        row_node = _sml_node(sd, "row", [("r", str(next_r))])
        sd.self_closing = False
        sd.children.append(row_node)
        self._resized_sheets.add(tree)
        for ci, val in enumerate(values):
            ref = "%s%d" % (num_to_col(ci + 1), next_r)
            cell = self._insert_cell(tree, ref, ci + 1, next_r)
            # переиспользуем set_cell-логику через прямую запись
            self._write_cell_value(cell, val)
        return self

    def _check_cell_value(self, value, formula_mode, sheet, ref):
        self._budget.stress(1)
        if isinstance(value, str) and value.startswith("="):
            self._budget.stress(len(value) >> 8)
            classify_formula(value, formula_mode, sheet + "!" + ref)

    def _write_cell_value(self, cell, value):
        """Записать значение в готовую <c> (общая логика с set_cell)."""
        self._budget.stress(1)
        tag, kind = "v", None
        if isinstance(value, str) and value.startswith("="):
            tag, content = "f", value[1:]
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            content = _num_str(value)
        else:
            kind, content = "s", str(self._intern_shared(str(value)))
        payload = _sml_value_node(cell, tag, content)
        clear_cell_value(cell)
        if kind is not None:
            cell.set("t", kind)
        extensions = cell.first_ns(_S, "extLst")
        index = cell.children.index(extensions) if extensions is not None else len(cell.children)
        cell.children.insert(index, payload)
        cell.self_closing = False


def _mix_struct_methods():
    """Подмешать структурные методы в OoxmlEditor (миксин объявлен ниже
    класса). В функции, а не циклом на уровне модуля: переменная цикла
    верхнего уровня — глобальное имя собранной либы и сталкивается с
    чужими (сборщик поймал _name в microviz)."""
    for name in dir(_StructMixin):
        if not name.startswith("__"):
            setattr(OoxmlEditor, name, getattr(_StructMixin, name))


_mix_struct_methods()

# ---- ooxml_providers ----
class DocxWriter(Writer):
    library = "microooxml"

    def write(self, html, profile, images, objects, organism):
        name, overrides, extras = split_profile(profile)
        self.refuse_extras(extras, ("autoformat",), "docx")
        return _write_docx(html, serotonin=organism, images=images,
                           objects=objects, profile=name,
                           profile_overrides=overrides or None)


class _NoProfileWriter(Writer):
    """Писатель формата без профиля оформления: профиль — ПОНЯТНАЯ ошибка,
    а не молчаливый пропуск (как прежде у диспетчера export)."""

    library = "microooxml"
    fmt = "?"

    def write(self, html, profile, images, objects, organism, **options):
        if profile:
            raise UnsupportedError("styling profiles are supported for "
                                   "docx only, not for %s" % self.fmt)
        return self._export(html, serotonin=organism, images=images,
                            objects=objects, **options)


class PptxWriter(_NoProfileWriter):
    fmt = "pptx"
    _export = staticmethod(_write_pptx)


class XlsxWriter(_NoProfileWriter):
    fmt = "xlsx"
    _export = staticmethod(_write_xlsx)


class OoxmlEdit(EditProvider):
    library = "microooxml"

    def editor(self, document):
        return _open_ooxml_editor(document.bytes, serotonin=document.organism)


REGISTRY.register("writers", "docx", DocxWriter())
REGISTRY.register("writers", "pptx", PptxWriter())
REGISTRY.register("writers", "xlsx", XlsxWriter())
# Без цикла: переменная цикла верхнего уровня — глобальное имя собранной
# либы (for _fmt … перезаписал бы функцию render_fmt._fmt в microviz).
REGISTRY.register("edit", "docx", OoxmlEdit())
REGISTRY.register("edit", "pptx", OoxmlEdit())
REGISTRY.register("edit", "xlsx", OoxmlEdit())

__all__ = ["create", "open", "Document", "Page", "Pages", "Raster", "Limits", "HostMethods", "set_host", "get_host", "MicroError", "MalformedError", "UnsupportedError", "LimitExceededError", "ExtractionError", "ImageError", "ImageMalformedError", "ImageUnsupportedError", "ImageLimitExceededError", "Theme", "Chart"]

