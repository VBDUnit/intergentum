# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microdocx — упрощённая генерация DOCX из markdown и HTML. Чистый stdlib.

OOXML (ZIP + XML) без внешних библиотек и БЕЗ встраивания шрифтов: документ
рендерится системным шрифтом получателя. Поэтому либа лёгкая — в отличие от
micropdf, которому приходится нести ~326 КБ глифов.

Конвейер: markdown -> HTML-IR -> дерево -> блоки -> OOXML. Блоки те же, что у
PDF-бэкенда («узкая талия»): заголовки, абзацы, списки, таблицы, разделители,
картинки. Таблицы — с явными ширинами колонок (авто ломается в части
рендереров). Выравнивание и разрывы страниц — через w:pPr; размер листа и
поля — через sectPr.

Картинки — только готовые блобы: jpeg_image, png_image, svg_image (кладутся в
word/media как есть). Либа НЕ кодирует и НЕ декодирует изображения; raw_image
(сырые пиксели) не поддержан — это не файловый блоб.

Гомеостаз: одно существо (Budget) на весь конвейер; эмиссия сама списывает.

Публично: export, export_html, export_docx, md_to_html, jpeg_image, png_image,
svg_image, IMAGE_BACKENDS, image_backends, get_profile, Rule + ядро.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from itertools import groupby
import array
import io
import json
import math
import math as _math
import posixpath
import re
import struct
import struct as _struct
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
        if to != "xlsx" or not isinstance(formulas, bool):
            raise UnsupportedError("formulas requires XLSX output and a boolean")
        options["formula_mode"] = "checked" if formulas else "text"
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

# ---- style_doc ----
# TOML-стиль — только если есть tomllib (Python 3.11+); JSON и словарь —
# всегда. Флаг живёт ЗДЕСЬ, где используется: прежде он определялся в
# pdf_fonts, и в microdocx (без модуля шрифтов PDF) стиль текстом TOML
# падал NameError (нашёл pyflakes по всем либам).
try:
    import tomllib
    _HAS_TOML = True
except ImportError:
    _HAS_TOML = False


_MM = 72.0 / 25.4
_PAGE_SIZES = {          # мм
    "A4": (210, 297), "A5": (148, 210), "A3": (297, 420),
    "LETTER": (215.9, 279.4), "LEGAL": (215.9, 355.6),
}

# внешняя схема пресета (мм, line_spacing) - её и пишет человек в JSON/TOML
_PRESETS = {
    "gost-7.32": {
        "page": "A4",
        "margins_mm": {"top": 20, "right": 15, "bottom": 20, "left": 30},
        "font_size": 14,
        "line_spacing": 1.5,
        "first_line_indent_mm": 12.5,     # абзацный отступ (красная строка), ГОСТ
        "headings": {"1": 14, "2": 14, "3": 14},   # ГОСТ: тот же кегль, полужирный
        "heading_indent": True,           # заголовки с абзацного отступа
        "numbering": False,               # опционально; вкл -> строгая 1/1.1/1.1.1
        "page_numbers": True,
        # ГОСТ 7.32-2017 п. 6.3.2: титульный лист ВКЛЮЧАЮТ в общую нумерацию,
        # но номер на нём НЕ проставляют (проверено по тексту стандарта).
        # Номер — внизу по центру, без точки.
        "page_number_skip_first": True,
    },
    # сюда легко добавляются gost-2.105-eskd, gost-r-7.0.97 и пр.
    "gost-2.105-eskd": {
        "page": "A4",
        "margins_mm": {"top": 15, "right": 13, "bottom": 25, "left": 25},
        "font_size": 14,
        "line_spacing": 1.5,
        "first_line_indent_mm": 12.5,
        "headings": {"1": 14, "2": 14, "3": 14},
        "heading_indent": True,
        "numbering": False,
        "page_numbers": False,           # номер листа — в штампе, не внизу
        "frame": True,                   # рамка ЕСКД (20/5/5/5 мм) + осн. надпись
    },
    "gost-r-7.0.97": {
        "page": "A4",
        "margins_mm": {"top": 20, "right": 10, "bottom": 20, "left": 30},
        "font_size": 14,
        "line_spacing": 1.5,
        "first_line_indent_mm": 12.5,     # абзацный отступ 1,25 см
        "headings": {"1": 14, "2": 14, "3": 14},   # можно до 16, полужирный
        "heading_indent": True,           # заголовки с абзацного отступа
        "numbering": False,
        "page_numbers": True,
        "page_number_pos": "top",         # посередине ВЕРХНЕГО поля
        "page_number_skip_first": True,   # первую страницу не нумеруют
        "font_family": "sans",            # ОРД допускает гротеск (Noto ~ Arial)
        "tracking": -0.028,               # уплотнение как в Word (−0.4 пт на кегле 14)
    },
}
_DEFAULT_PRESET = "gost-7.32"


def _merge(base, patch):
    """Рекурсивное слияние словарей: patch поверх base (копия, base не мутируется)."""
    out = dict(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _parse_style_text(s, budget):
    """Разобрать текст стиля: JSON (начинается с '{') или TOML. Гомеостаз: длину
    оплачиваем ДО парса (враждебный конфиг - глубина/гигантские числа)."""
    budget.stress(1)
    budget.stress(len(s) >> 6)
    t = s.lstrip()
    if t[:1] != "{" and not _HAS_TOML:
        raise UnsupportedError("TOML requires Python 3.11+ (tomllib); "
                               "pass JSON or a dict")
    try:
        parsed = json.loads(s) if t[:1] == "{" else tomllib.loads(s)
    except (ValueError, RecursionError) as e:
        # Не имя пресета и не разбираемый текст стиля — битый вход, а не
        # падение разборщика (TOMLDecodeError/JSONDecodeError — ValueError;
        # бездонная вложенность JSON — стена Python, разбор атомарен, §21).
        raise MalformedError(
            "profile: neither a profile name (%s) nor JSON/TOML style text: %s"
            % (", ".join(sorted(_PRESETS)), str(e)[:120]))
    return parsed


def _clamp(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        # Значение стиля пришло не числом — применяется умолчание, которое
        # вызывающий передал явно. Это часть контракта функции.
        return default
    if v != v:                       # nan
        return default
    return lo if v < lo else hi if v > hi else v


def _style_internal(ext):
    """Внешняя схема (мм/line_spacing) -> внутренний вид (пункты), с клампами
    числовых полей (враждебный стиль не задаёт кегль 10^9 / отрицательные поля)."""
    psz = ext.get("page", "A4")
    if isinstance(psz, str):
        wmm, hmm = _PAGE_SIZES.get(psz.upper(), _PAGE_SIZES["A4"])
    elif isinstance(psz, (list, tuple)) and len(psz) == 2:
        wmm = _clamp(psz[0], 10, 2000, 210)
        hmm = _clamp(psz[1], 10, 2000, 297)
    else:
        wmm, hmm = 210, 297
    pw, ph = wmm * _MM, hmm * _MM
    m = ext.get("margins_mm", {}) if isinstance(ext.get("margins_mm"), dict) else {}
    mt = _clamp(m.get("top", 20), 0, hmm - 10, 20) * _MM
    mr = _clamp(m.get("right", 15), 0, wmm - 10, 15) * _MM
    mb = _clamp(m.get("bottom", 20), 0, hmm - 10, 20) * _MM
    ml = _clamp(m.get("left", 30), 0, wmm - 10, 30) * _MM
    fs = _clamp(ext.get("font_size", 14), 4, 72, 14)
    ls = _clamp(ext.get("line_spacing", 1.5), 0.8, 4, 1.5)
    fli = _clamp(ext.get("first_line_indent_mm", 0), 0, 50, 0) * _MM
    hs_ext = ext.get("headings", {}) if isinstance(ext.get("headings"), dict) else {}
    h_sizes = {}
    for k, v in hs_ext.items():
        try:
            lvl = int(k)
        except (TypeError, ValueError):
            continue
        if 1 <= lvl <= 6:
            h_sizes[lvl] = _clamp(v, 4, 96, fs)
    return {
        "page": (pw, ph),
        "margins": (mt, mr, mb, ml),
        "font_size": fs,
        "leading": fs * ls,
        "first_indent": fli,
        "h_sizes": h_sizes or {1: 16, 2: 15, 3: 14},
        "heading_indent": bool(ext.get("heading_indent", False)),
        "numbering": bool(ext.get("numbering", False)),
        "frame": bool(ext.get("frame", False)),
        "page_numbers": bool(ext.get("page_numbers", True)),
        "page_number_pos": ("top" if ext.get("page_number_pos") == "top"
                            else "bottom"),
        "page_number_skip_first": bool(ext.get("page_number_skip_first", False)),
        "tracking": float(ext.get("tracking", 0.0)),   # трекинг в em (уплотн. < 0)
        "font_family": ("sans" if ext.get("font_family") == "sans"
                        else "serif"),   # serif=STIX / sans=Noto (для fonts=None)
    }


def _resolve_style(style, overrides=None, *, budget):
    """style: имя пресета | dict | текст JSON/TOML | путь. overrides: dict-патч.
    Возвращает готовый внутренний стиль для md_to_pdf."""
    budget.stress(1)
    if style is None:
        ext = _PRESETS[_DEFAULT_PRESET]
    elif isinstance(style, dict):
        ext = _merge(_PRESETS[_DEFAULT_PRESET], style)      # dict поверх дефолта
    elif isinstance(style, str):
        if style in _PRESETS:
            ext = _PRESETS[style]
        else:
            s = style
            if ("\n" not in s and len(s) < 260
                    and (s.endswith(".json") or s.endswith(".toml"))):
                # файл читает дверь хоста (либа во внешний мир не ходит)
                try:
                    s = get_host().read_bytes(s).decode("utf-8")
                except (OSError, UnicodeDecodeError) as e:
                    raise MalformedError("profile: style file could not be "
                                         "read: %s" % e)
            parsed = _parse_style_text(s, budget)
            base = _PRESETS.get(parsed.get("preset", _DEFAULT_PRESET),
                                _PRESETS[_DEFAULT_PRESET])
            ext = _merge(base, parsed)
    else:
        ext = _PRESETS[_DEFAULT_PRESET]
    if overrides:
        ext = _merge(ext, overrides)
    return _style_internal(ext)

# ---- docx_images ----
def jpeg_image(data, width, height, channels=3):
    """Картинка для DOCX из ГОТОВЫХ JPEG-байт: кладётся в word/media как есть
    (Word декодирует сам). width/height — натуральный размер в пикселях; на
    странице — при 96 dpi (пиксель = 0,75 pt), если <img> не задаёт свой
    размер. channels: 3=RGB, 1=Gray. (Прежде докстрока говорила «для PDF»
    — скопирована из micropdf.)"""
    w, h, ch = int(width), int(height), int(channels)
    if w <= 0 or h <= 0 or ch not in (1, 3):
        raise MalformedError("bad image dimensions")
    return ("jpeg", bytes(data), w, h, ch)


def svg_image(svg, width, height):
    """Картинка из SVG-блоба (векторная). svg: строка/байты SVG-разметки —
    кладётся как есть, мы её НЕ парсим и НЕ проверяем (валидность и то, что это
    действительно SVG — забота вызывающего). width/height — отображаемый размер
    в pt. Поддержка по форматам: DOCX — да (вставляется векторно); PDF — НЕТ
    (нативного SVG нет, будет UnsupportedError). См. таблицу совместимости в
    докстринге модуля."""
    data = svg.encode("utf-8") if isinstance(svg, str) else bytes(svg)
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        raise MalformedError("bad image dimensions")
    return ("svg", data, w, h, 3)


def png_image(data, width, height):
    """Картинка из готового PNG-блоба. data: байты PNG — кладём как есть, НЕ
    декодируем. width/height — отображаемый размер в pt. Поддержка: DOCX — да;
    PDF — НЕТ (PDF-бэкенд встраивает JPEG через DCTDecode или сырые пиксели через
    raw_image; готовый PNG в PDF не разворачиваем, будет UnsupportedError)."""
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        raise MalformedError("bad image dimensions")
    return ("png", bytes(data), w, h, 3)


# Таблица совместимости блобов с ЭТОЙ либой (§18 канона: честно объявляем).
IMAGE_BACKENDS = {
    "jpeg": ("docx",),
    "png":  ("docx",),
    "svg":  ("docx",),
}


def image_backends(spec_or_kind):
    """Какие бэкенды принимают данный блоб. Спека (кортеж) или строка-kind."""
    kind = spec_or_kind[0] if isinstance(spec_or_kind, tuple) else spec_or_kind
    return IMAGE_BACKENDS.get(kind, ())

# ---- docx_ooxml ----
_PT_DXA = 20.0            # 1 pt = 20 DXA (twip)


def _xml_esc(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _run_props(key):
    """key прогона -> внутренность <w:rPr> (пусто для обычного)."""
    p = []
    if key in ("b", "bi"):
        p.append("<w:b/>")
    if key in ("i", "bi"):
        p.append("<w:i/>")
    if key == "code":
        p.append('<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/>')
    return "".join(p)


def _docx_inline_img(run, images, media, budget):
    """img-run в строке текста -> <w:r><w:drawing> (inline). Регистрирует блоб
    в media. ref не найден или media нет -> пропуск (пустая строка)."""
    budget.stress(1)
    ref = run[1]
    w_pt, h_pt = run[2], run[3]
    spec = (images or {}).get(ref)
    if spec is None or media is None:
        return ""
    ikind = spec[0]
    if ikind not in _DOCX_IMG:
        return ""
    ext, ct = _DOCX_IMG[ikind]
    idx = len(media) + 1
    rid = "rIdImg%d" % idx
    media.append({"rid": rid, "fname": "image%d.%s" % (idx, ext),
                  "data": spec[1], "ct": ct, "ext": ext})
    budget.charge(len(spec[1]))
    budget.release(len(spec[1]))
    cx, cy = int(w_pt * 12700), int(h_pt * 12700)   # pt -> EMU
    return _docx_img_run(rid, cx, cy, idx, "image")


def _docx_run_fragments(runs, budget, images, media, bold):
    """Строчные прогоны с их ссылками для общего писателя WordprocessingML."""
    budget.stress(1)
    for run in runs:
        if _is_img_run(run):
            frag = _docx_inline_img(run[:5], images, media, budget)
            if frag:
                yield (run[5] if len(run) > 5 else None), frag
            continue
        text, key = run[:2]
        link = run[2] if len(run) > 2 else None
        budget.stress(1)
        rpr = _run_props("bi" if bold and key == "i" else "b" if bold and key == "r" else key)
        rpr_xml = "<w:rPr>%s</w:rPr>" % rpr if rpr else ""
        # разбить по \n на сегменты с <w:br/> между ними
        parts = text.split("\n")
        pieces = []
        for k, seg in enumerate(parts):
            if k:
                pieces.append("<w:br/>")
            if seg:
                pieces.append('<w:t xml:space="preserve">%s</w:t>' % _xml_esc(seg))
        yield link, "<w:r>%s%s</w:r>" % (rpr_xml, "".join(pieces))


def _docx_emit_runs(runs, budget, images=None, media=None, links=None, *, bold=False):
    def relationship(link):
        href = link.attrs["href"]
        if href.startswith("#"):
            warnings_of(budget).add(IGNORED, "docx", "<a>", "internal hyperlink needs a Word bookmark")
            return None
        return links.setdefault(href, "rIdLink%d" % (len(links) + 1))

    return wml_linked_runs(_docx_run_fragments(runs, budget, images, media, bold), relationship)


def _ppr(bstyle, extra=""):
    """Свойства абзаца из bstyle ({align,page_break}) + доп. XML."""
    p = []
    if bstyle:
        if bstyle.get("page_break"):
            p.append("<w:pageBreakBefore/>")
        al = bstyle.get("align")
        if al in ("center", "right", "justify"):
            jc = {"center": "center", "right": "right", "justify": "both"}[al]
            p.append('<w:jc w:val="%s"/>' % jc)
    p.append(extra)
    body = "".join(x for x in p if x)
    return "<w:pPr>%s</w:pPr>" % body if body else ""


def _docx_emit_block(blk, budget, avail_dxa=9000, images=None, media=None, links=None):
    """Один блок вёрстки -> XML (абзац/таблица/картинка)."""
    budget.stress(1)
    kind = blk[0]
    if kind == "p":
        runs = blk[1]
        bstyle = blk[2] if len(blk) > 2 else None
        return "<w:p>%s%s</w:p>" % (_ppr(bstyle), _docx_emit_runs(runs, budget, images, media, links))
    if kind == "h":
        lvl = blk[1]
        runs = blk[2]
        bstyle = blk[3] if len(blk) > 3 else None
        style = '<w:pStyle w:val="Heading%d"/>' % lvl
        return "<w:p>%s%s</w:p>" % (_ppr(bstyle, style), _docx_emit_runs(runs, budget, images, media, links))
    if kind == "li":
        _, indent, marker, runs = blk
        ordered = marker not in ("-", "*", "+") and marker.rstrip(".").isdigit()
        num_id = 2 if ordered else 1
        npr = ('<w:numPr><w:ilvl w:val="%d"/><w:numId w:val="%d"/></w:numPr>'
               % (indent, num_id))
        return "<w:p>%s%s</w:p>" % (_ppr(None, npr), _docx_emit_runs(runs, budget, images, media, links))
    if kind == "hr":
        return ('<w:p><w:pPr><w:pBdr>'
                '<w:bottom w:val="single" w:sz="6" w:space="1" w:color="auto"/>'
                '</w:pBdr></w:pPr></w:p>')
    if kind == "table":
        return _docx_emit_table(blk, budget, avail_dxa, images, media, links)
    if kind == "img":
        return _docx_emit_img(blk, images, media, budget)
    if kind == "page_new":
        # разрыв страницы (секции со своим размером страницы не поддержаны)
        return '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    if kind == "abs":
        # absolute-бокс: пока разложить внутренний flow в поток (надпись text-box не поддержана)
        inner = blk[5]
        return "".join(_docx_emit_block(ib, budget, avail_dxa, images, media, links)
                       for ib in inner)
    return ""


# форматы блобов, которые DOCX кладёт в media КАК ЕСТЬ (без кодирования):
_DOCX_IMG = {
    "jpeg": ("jpeg", "image/jpeg"),
    "png":  ("png", "image/png"),
    "svg":  ("svg", "image/svg+xml"),
}


def _docx_emit_img(blk, images, media, budget):
    """Картинка -> <w:drawing> с блобом в media. Только готовые блобы
    (jpeg/png/svg); raw (сырые пиксели) в docx не поддержан — UnsupportedError.
    Если ref не найден в images — заглушка [alt]."""
    budget.stress(1)
    ref = blk[1]
    alt = blk[2] if len(blk) > 2 else ""
    spec = (images or {}).get(ref)
    if spec is None or media is None:
        return ('<w:p><w:r><w:t xml:space="preserve">[%s]</w:t></w:r></w:p>'
                % _xml_esc(alt or "image"))
    ikind = spec[0]
    if ikind not in _DOCX_IMG:
        raise UnsupportedError(
            "%s image not supported in DOCX (use jpeg_image/png_image/svg_image "
            "blob)" % ikind)
    ext, ct = _DOCX_IMG[ikind]
    idx = len(media) + 1
    rid = "rIdImg%d" % idx
    media.append({"rid": rid, "fname": "image%d.%s" % (idx, ext),
                  "data": spec[1], "ct": ct, "ext": ext})
    budget.charge(len(spec[1]))
    budget.release(len(spec[1]))
    w_pt, h_pt = spec[2], spec[3]
    cx, cy = int(w_pt * 12700), int(h_pt * 12700)     # pt -> EMU (914400/72)
    return _docx_drawing(rid, cx, cy, idx, _xml_esc(alt or "image"))


def _docx_img_run(rid, cx, cy, pid, name):
    """Картинка как RUN (<w:r><w:drawing>...) — для вставки В СТРОКУ текста."""
    return (
        '<w:r><w:drawing>'
        '<wp:inline distT="0" distB="0" distL="0" distR="0">'
        '<wp:extent cx="%d" cy="%d"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        '<wp:docPr id="%d" name="%s"/>'
        '<wp:cNvGraphicFramePr>'
        '<a:graphicFrameLocks xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" noChangeAspect="1"/>'
        '</wp:cNvGraphicFramePr>'
        '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:nvPicPr><pic:cNvPr id="%d" name="%s"/><pic:cNvPicPr/></pic:nvPicPr>'
        '<pic:blipFill>'
        '<a:blip r:embed="%s"/>'
        '<a:stretch><a:fillRect/></a:stretch>'
        '</pic:blipFill>'
        '<pic:spPr>'
        '<a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        '</pic:spPr>'
        '</pic:pic>'
        '</a:graphicData></a:graphic>'
        '</wp:inline>'
        '</w:drawing></w:r>'
        % (cx, cy, pid, name, pid, name, rid, cx, cy))


def _docx_drawing(rid, cx, cy, pid, name):
    """Картинка как БЛОК: run-картинка в своём <w:p> (отдельная строка)."""
    return "<w:p>%s</w:p>" % _docx_img_run(rid, cx, cy, pid, name)


def _docx_emit_table(blk, budget, avail_dxa=9000, images=None, media=None, links=None):
    """Таблица с ЯВНЫМИ ширинами колонок (tblGrid + ширина каждой ячейки в DXA).
    Авто-ширина ломается в части рендереров (skill docx) — задаём точные DXA,
    в сумме = доступная ширина страницы."""
    budget.stress(1)
    _, aligns, header, body = blk
    jc = {"l": "left", "c": "center", "r": "right"}
    rows = [(header, True)] + [(r, False) for r in body]
    ncol = max((len(r) for r, _ in rows), default=0)
    if ncol == 0:
        return ""
    # равномерное распределение; последняя колонка добирает остаток (точная сумма)
    col_w = int(avail_dxa) // ncol
    widths = [col_w] * (ncol - 1) + [int(avail_dxa) - col_w * (ncol - 1)]
    grid = "".join('<w:gridCol w:w="%d"/>' % wdt for wdt in widths)
    out = ['<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/>'
           '<w:tblW w:w="%d" w:type="dxa"/>' % int(avail_dxa),
           '<w:tblLayout w:type="fixed"/>'
           '<w:tblBorders>'
           '<w:top w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
           '<w:left w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
           '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
           '<w:right w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
           '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
           '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
           '</w:tblBorders></w:tblPr>',
           '<w:tblGrid>%s</w:tblGrid>' % grid]
    for cells, is_header in rows:
        budget.stress(1)
        out.append("<w:tr>")
        for ci in range(ncol):
            budget.stress(1)         # ячейка — своя единица (§20/§1), не через run
            runs = cells[ci] if ci < len(cells) else ()
            al = jc.get(aligns[ci] if ci < len(aligns) else "l", "left")
            run = _docx_emit_runs(runs, budget, images, media, links, bold=is_header)
            out.append('<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/></w:tcPr>'
                       '<w:p><w:pPr><w:jc w:val="%s"/></w:pPr>%s</w:p></w:tc>'
                       % (widths[ci], al, run))
        out.append("</w:tr>")
    out.append("</w:tbl>")
    # после таблицы — пустой абзац (иначе Word ругается, если таблица последняя)
    out.append("<w:p/>")
    return "".join(out)


# ---- сборка целого документа (файлы OOXML) ----

def _content_types(media=None, pagenum=None):
    exts = ('<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>')
    if pagenum is not None:              # колонтитул с номером страницы
        kind = "header" if pagenum[0].startswith("header") else "footer"
        exts += ('<Override PartName="/word/%s" ContentType="application/'
                 'vnd.openxmlformats-officedocument.wordprocessingml.%s+xml"/>'
                 % (pagenum[0], kind))
    seen = set()
    for m in (media or []):
        if m["ext"] not in seen:
            seen.add(m["ext"])
            exts += '<Default Extension="%s" ContentType="%s"/>' % (m["ext"], m["ct"])
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '%s'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
            '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
            '</Types>' % exts)


def _rels_root():
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>')


def _rels_document(media=None, pagenum=None, links=None):
    img_rels = ""
    IMG = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
    for m in (media or []):
        img_rels += ('<Relationship Id="%s" Type="%s" Target="media/%s"/>'
                     % (m["rid"], IMG, m["fname"]))
    link_rels = "".join(
        '<Relationship Id="%s" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        'Target="%s" TargetMode="External"/>' % (rid, _xml_esc(href))
        for href, rid in (links or {}).items())
    if pagenum is not None:              # колонтитул с номером страницы
        kind = "header" if pagenum[0].startswith("header") else "footer"
        img_rels += ('<Relationship Id="%s" Type="http://schemas.openxmlformats'
                     '.org/officeDocument/2006/relationships/%s" Target="%s"/>'
                     % (_PAGENUM_RID, kind, pagenum[0]))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
            '%s%s</Relationships>' % (img_rels, link_rels))


def office_font(font_family):
    """Семейство профиля ГОСТ -> имя шрифта Office в документе DOCX.
    ОДНО место этого знания: его берут и писатель microdocx, и
    docx_profile (профиль для режима ГОСТ в microooxml)."""
    return "Times New Roman" if font_family == "serif" else "Arial"


#: Идентификатор связи колонтитула с номером страницы (свой — не пересекается
#: с номерами картинок rId3…).
_PAGENUM_RID = "rIdPgNum"


def _page_number_part(st):
    """Колонтитул с номером страницы по профилю -> (часть, xml) или None.

    ОДНО место: его берут секция (ссылка, titlePg), типы содержимого и
    связи. Прежде писатель microdocx номеров НЕ ставил вовсе, хотя ГОСТ
    7.32 и Р 7.0.97 их требуют (номер — внизу / вверху по центру)."""
    if not st.get("page_numbers"):
        return None
    top = st.get("page_number_pos") == "top"
    tag, part = ("hdr", "header1.xml") if top else ("ftr", "footer1.xml")
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:%s xmlns:w="http://schemas.openxmlformats.org/'
           'wordprocessingml/2006/main"><w:p><w:pPr><w:jc w:val="center"/>'
           '<w:ind w:firstLine="0"/></w:pPr>'
           # составное поле с запасённым значением — одно представление в
           # семействе (core_helpers.wml_page_field)
           '%s</w:p></w:%s>' % (tag, wml_page_field(), tag))
    return part, xml


def _styles_xml(st):
    """styles.xml: Normal + Heading1..6. Шрифт, кегль, ИНТЕРЛИНЬЯЖ и
    АБЗАЦНЫЙ ОТСТУП — из стиля документа (прежде только шрифт и кегль:
    полуторный интервал и отступ 12,5 мм ГОСТ в DOCX не доходили)."""
    fs_half = int(round(st.get("font_size", 14.0) * 2))
    font = office_font(st.get("font_family", "serif"))
    ppr = ""
    leading = st.get("leading")
    if leading:
        ppr += ('<w:spacing w:after="0" w:line="%d" w:lineRule="exact"/>'
                % int(round(leading * _PT_DXA)))
    indent = st.get("first_indent")
    if indent:
        ppr += '<w:ind w:firstLine="%d"/>' % int(round(indent * _PT_DXA))
    ppr_default = ("<w:pPrDefault><w:pPr>%s</w:pPr></w:pPrDefault>" % ppr
                   if ppr else "")
    h_sizes = st.get("h_sizes", {})
    heads = []
    for lvl in range(1, 7):
        hs = h_sizes.get(lvl, st.get("font_size", 14.0))
        heads.append(
            '<w:style w:type="paragraph" w:styleId="Heading%d"><w:name w:val="heading %d"/>'
            '<w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/>'
            '<w:outlineLvl w:val="%d"/></w:pPr>'
            '<w:rPr><w:b/><w:sz w:val="%d"/><w:szCs w:val="%d"/></w:rPr></w:style>'
            % (lvl, lvl, lvl - 1, int(round(hs * 2)), int(round(hs * 2))))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:docDefaults><w:rPrDefault><w:rPr>'
            '<w:rFonts w:ascii="%s" w:hAnsi="%s"/><w:sz w:val="%d"/><w:szCs w:val="%d"/>'
            '</w:rPr></w:rPrDefault>%s</w:docDefaults>'
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
            '<w:name w:val="Normal"/></w:style>'
            '%s</w:styles>'
            % (font, font, fs_half, fs_half, ppr_default, "".join(heads)))


def _numbering_xml():
    """numbering.xml: bullet (numId=1) и decimal (numId=2), по 3 уровня."""
    def lvls(fmt, text_fn):
        s = []
        for il in range(3):
            ind = 720 * (il + 1)
            s.append('<w:lvl w:ilvl="%d"><w:start w:val="1"/><w:numFmt w:val="%s"/>'
                     '<w:lvlText w:val="%s"/><w:lvlJc w:val="left"/>'
                     '<w:pPr><w:ind w:left="%d" w:hanging="360"/></w:pPr></w:lvl>'
                     % (il, fmt, text_fn(il), ind))
        return "".join(s)
    # «•» самим Юникодом: U+F0B7 — код шрифта Symbol, и без rFonts Symbol
    # у уровня Word рисует на его месте пустой квадрат
    bullet = lvls("bullet", lambda il: "\u2022")
    decimal = lvls("decimal", lambda il: "%%%d." % (il + 1))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:abstractNum w:abstractNumId="0">%s</w:abstractNum>'
            '<w:abstractNum w:abstractNumId="1">%s</w:abstractNum>'
            '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
            '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
            '</w:numbering>' % (bullet, decimal))


def _document_xml(blocks, st, budget, images=None, media=None, links=None):
    budget.stress(1)
    pw, ph = st.get("page", (595.28, 841.89))
    mt, mr, mb, ml = st.get("margins", (56.7, 42.5, 56.7, 56.7))
    avail_dxa = int((pw - ml - mr) * _PT_DXA)     # доступная ширина для таблиц
    body = []
    for blk in blocks:
        body.append(_docx_emit_block(blk, budget, avail_dxa, images, media, links))
    # секция: размер страницы и поля из стиля (pt -> DXA)
    # номер страницы (если профиль велит): ссылка на колонтитул — ПЕРВОЙ в
    # sectPr (схема CT_SectPr), titlePg (§17.6.18) — после pgMar: у первой
    # страницы свой колонтитул, не задан — пуст (номера на титульном нет)
    ref = title = ""
    pagenum = _page_number_part(st)
    if pagenum is not None:
        kind = "header" if pagenum[0].startswith("header") else "footer"
        ref = ('<w:%sReference w:type="default" r:id="%s"/>'
               % (kind, _PAGENUM_RID))
        if st.get("page_number_skip_first"):
            title = "<w:titlePg/>"
    sect = ('<w:sectPr>%s'
            '<w:pgSz w:w="%d" w:h="%d"/>'
            '<w:pgMar w:top="%d" w:right="%d" w:bottom="%d" w:left="%d" '
            'w:header="720" w:footer="720" w:gutter="0"/>%s'
            '</w:sectPr>'
            % (ref, int(pw * _PT_DXA), int(ph * _PT_DXA),
               int(mt * _PT_DXA), int(mr * _PT_DXA),
               int(mb * _PT_DXA), int(ml * _PT_DXA), title))
    # namespaces: w (основной) + wp/r для картинок (a/pic объявлены инлайн в drawing)
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
            '<w:body>%s%s</w:body></w:document>'
            % ("".join(body), sect))


def _gost_write_docx(blocks, st, budget, fonts=None, images=None,
                     stamp=None):
    """Блоки вёрстки -> DOCX (bytes). Чистый stdlib (zipfile). Картинки —
    ГОТОВЫЕ блобы (jpeg/png/svg) из images, кладутся в word/media как есть.
    (Прежде export_docx — то же имя, что у писателя microooxml ooxml_wml:
    скрытый дубль имени между либами.)"""
    budget.stress(1)
    import io as _io
    media = []                       # накопитель картинок-блобов (заполнит emit)
    links = {}
    doc_xml = _document_xml(blocks, st, budget, images, media, links)
    pagenum = _page_number_part(st)      # колонтитул с номером (по профилю)
    files = {
        "[Content_Types].xml": _content_types(media, pagenum),
        "_rels/.rels": _rels_root(),
        "word/_rels/document.xml.rels": _rels_document(media, pagenum, links),
        "word/styles.xml": _styles_xml(st),
        "word/numbering.xml": _numbering_xml(),
        "word/document.xml": doc_xml,
    }
    if pagenum is not None:
        files["word/" + pagenum[0]] = pagenum[1]
    buf = _io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            budget.stress(1)
            z.writestr(name, data.encode("utf-8"))
        for m in media:              # блобы картинок — как есть, без кодирования
            budget.stress(1)
            z.writestr("word/media/" + m["fname"], m["data"])
    return buf.getvalue()


def _export_docx_backend(blocks, st, budget, fonts, images, stamp):
    """Обёртка под реестр _EXPORTERS (сигнатура как у pdf-бэкенда)."""
    budget.stress(1)
    return _gost_write_docx(blocks, st, budget, fonts, images, stamp)

# ---- docx_export ----
# реестр бэкендов этой либы: только DOCX (pdf живёт в micropdf)
_EXPORTERS = {"docx": _export_docx_backend}


# Прежний export(md) УДАЛЁН: он был «пошлина + md_to_html с профилем +
# export_html» — то же делает единый вход create. Заодно он МОЛЧА принимал и
# выбрасывал fonts/stamp; писатель create честно отказывает (refuse_extras).


def docx_profile(style="gost-7.32", overrides=None):
    """Профиль оформления ГОСТ -> СЛОВАРЬ для режима «ГОСТ» в microooxml
    (microooxml.create(to="docx", …, profile=…) берёт эту либу рядом и
    строит из словаря своё оформление DocStyle).

    Контракт — ДАННЫЕ, не объекты: microdocx не знает microooxml, microooxml
    не импортирует microdocx статически. Схема словаря — ooxml_docstyle.
    Умолчания по тегам у ГОСТ-профилей общие (заголовки жирные, em —
    курсив; проверено) — писатель microooxml делает то же сам; суть
    профиля — данные оформления листа и текста.
    """
    budget = Budget(DEFAULT, None)
    budget.stress(1)
    profile = get_profile(style) if isinstance(style, str) else get_profile("")
    page = (profile.page_style()
            if (isinstance(style, str) and style in PROFILES) else style)
    st = _resolve_style(page, overrides, budget=budget)
    font = office_font(st.get("font_family", "serif"))
    numbers = st.get("page_numbers")
    return {
        "font": font,
        "heading_font": font,
        "font_size": st.get("font_size"),
        "spacing_pt": st["tracking"] * st["font_size"],
        "line_pt": st.get("leading"),
        "space_after": 0.0,                    # ГОСТ: без интервала после
        "first_indent": st.get("first_indent"),
        "heading_sizes": dict(st.get("h_sizes") or {}),
        "heading_bold": True,
        "heading_color": "000000",             # ГОСТ: чёрные заголовки
        "page": st.get("page"),
        "margins": st.get("margins"),          # (верх, право, низ, лево)
        "eskd_frame": st["frame"],
        "page_numbers": (st.get("page_number_pos") or "bottom")
        if numbers else None,
        "page_number_skip_first": bool(st.get("page_number_skip_first")),
    }


def _gost_docx_from_html(html, fmt="docx", style="gost-7.32", overrides=None,
                         limits=DEFAULT, serotonin_mult=None, fonts=None,
                         images=None, stamp=None, budget=None, profile=None):
    """Сгенерировать DOCX по ГОСТ из нашего HTML-IR — реализация писателя
    microdocx (docx_providers.GostDocxWriter; публично — create(to="docx",
    …)). Прежде — публичный export_html.
    budget — существо документа; profile — профиль IR."""
    if budget is None:                     # вход: существо рождается здесь
        budget = Budget(limits, serotonin_mult)
    budget.stress(1)                       # пол — до проверок аргументов
    if not isinstance(html, str):
        raise MalformedError("html must be str")
    if fmt not in _EXPORTERS:
        raise UnsupportedError("unsupported export format: %r" % fmt)
    budget.stress(len(html) >> 8)
    if profile is None:
        profile = get_profile(style) if isinstance(style, str) else get_profile("")
    root = parse_tree(html, budget)
    blocks = tree_to_blocks(root, budget, "docx", profile.tag_defaults())
    page = (profile.page_style()
            if (isinstance(style, str) and style in PROFILES) else style)
    st = _resolve_style(page, overrides, budget=budget)
    return _EXPORTERS[fmt](blocks, st, budget, fonts, images, stamp)

# ---- docx_providers ----
#: Профиль по умолчанию — ГОСТ 7.32 (как у прежнего export).
_DOCX_DEFAULT_PROFILE = "gost-7.32"


class GostDocxWriter(Writer):
    library = "microdocx"

    def write(self, html, profile, images, objects, organism):
        fmt = "docx (microdocx, ГОСТ)"
        self.refuse_objects(objects, fmt)
        name, overrides, extras = split_profile(profile)
        # штамп ЕСКД и свой шрифт писатель docx НЕ рисует — прежде молча
        # принимал и выбрасывал; теперь честная ошибка
        self.refuse_extras(extras, ("autoformat",), fmt)
        style = name or _DOCX_DEFAULT_PROFILE
        return _gost_docx_from_html(html, fmt="docx", style=style,
                           overrides=overrides or None, images=images,
                           budget=organism, profile=ir_profile_of(style))


REGISTRY.register("writers", "docx", GostDocxWriter())

__all__ = ["create", "open", "Document", "Page", "Pages", "Raster", "Limits", "HostMethods", "set_host", "get_host", "MicroError", "MalformedError", "UnsupportedError", "LimitExceededError", "ExtractionError", "ImageError", "ImageMalformedError", "ImageUnsupportedError", "ImageLimitExceededError", "jpeg_image", "png_image", "svg_image", "docx_profile"]

