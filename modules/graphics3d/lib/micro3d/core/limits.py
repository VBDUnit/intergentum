# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.limits — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from .errors import (EffortExhaustedError, MalformedError, MemoryExceededError, UnsupportedError, GeometryCoreError)


# ─────────────────────────────────────────────────────────────────────────────
# 2. ВЕГЕТАТИВНОЕ ЯДРО
# ─────────────────────────────────────────────────────────────────────────────

_INF = float("inf")


def _ceil_pos(x):
    """
    Округлить величину опасности ВВЕРХ до неотрицательного int (§3: грубо и в
    сторону опасности; §7: серотонин никогда не растёт).
      • inf/NaN → паника защиты учёта (§14: float-вычисление сорвалось);
      • x <= 0 → 0 (отрицательное не вычитаем — это подняло бы серотонин);
      • дробное → вверх (ceil), в опасную сторону.
    float даже в чудовищном случае даёт «300 нулей» — конечный int, не bigint;
    палим ровно бесконечность и NaN, как договорено.
    """
    if x != x or x == _INF or x == -_INF:
        raise EffortExhaustedError("danger estimate failed (inf/NaN)")
    if x <= 0:
        return 0
    xi = int(x)
    return xi + 1 if x > xi else xi


class Limits:
    """
    Калибровочные параметры существа (caller-owned). DEFAULT — пресет, НЕ кап.
    Множитель поднимает ОБА гормона (канон §17 + дрейф §27).

    База ПЛОСКАЯ и щедрая — НЕ растёт с размером входа (урок документов: база от
    размера входа отключает защиту там, где она нужнее). Проходимость честных
    гигантов берётся из дешевизны операций, не из большого запаса.
    """

    __slots__ = ("serotonin", "cortisol", "multiplier", "max_bits",
                 "buf_reserve_coeff", "buf_reserve_ref_px", "buf_reserve_floor")

    def __init__(self, serotonin=50_000_000, cortisol=(1 << 31),
                 multiplier=1.0, max_bits=20_000,
                 buf_reserve_coeff=450_000.0, buf_reserve_ref_px=1_000_000,
                 buf_reserve_floor=3_000_000.0):
        # serotonin : плоский запас «единиц усилия» при multiplier=1
        # cortisol  : потолок пика живой памяти в БАЙТАХ при multiplier=1 (2 GiB)
        # multiplier: 0..1000, ответственность берёт вызывающий
        # max_bits  : предел разрядности int перед арифметикой (защита УЧЁТА, §14)
        # (сенсибилизация больше НЕ в Limits — она в Homeostasis.SENS_BASE/SENS_DIV)
        # buf_reserve_coeff/ref_px : ЛОГ-РЕЗЕРВ буфер-холста (§4.0½) — резерв
        #   серотонина ОТДЕЛЬНОГО существа рендер/SSAA-задачи растёт как
        #   coeff·ln(px/ref) от числа пикселей буфера. НЕ для графа/декода (там
        #   база плоская). Стоимость буфера заряжается ЛИНЕЙНО → линейная цена
        #   большого буфера пробивает лог-резерв эмерджентно (4K×64 → гибель; 4K×8 гасит
        #   кортизол кадра раньше). ×10 к прежним 300 000 / 45 000 — решение Дмитрия 2026-10-27
        #   по замеру: кадр 480×360 с площадной лампой честно стоит 323 тыс. единиц (~50 с),
        #   заряд пропорционален времени (2–9 тыс. единиц/с), батчи — уже по строке.
        self.serotonin = int(serotonin)          # СЕРОТОНИН ЦЕЛЫЙ (§2)
        self.cortisol = int(cortisol)
        self.multiplier = float(multiplier)      # дробь только тут; в баланс не течёт
        self.max_bits = int(max_bits)
        self.buf_reserve_coeff = float(buf_reserve_coeff)
        self.buf_reserve_ref_px = int(buf_reserve_ref_px)
        self.buf_reserve_floor = float(buf_reserve_floor)


DEFAULT = Limits()


class _Block:
    """Identity and charged size of one piece of a result. No process or budget."""
    __slots__ = ("size",)

    def __init__(self, size):
        self.size = size


class Homeostasis:
    """
    Тревожное животное, а не бухгалтер. Грубая пугливая оценка, округлённая в
    сторону опасности. Списал-чек-списал-чек; никогда не суммировать в одно
    число заранее и не возвращать сдачу. Бояться ДО действия.

    Серотонин — интеграл работы, ТОЛЬКО ВНИЗ, новое существо на новую задачу.
    Кортизол — пик одновременно живой памяти, ходит в ОБЕ стороны (charge/release,
    оседлан на scope()).

    Три оси страха в одном числе серотонина (НЕ расщеплять на счётчики):
      частота   — пол-в-единицу за любую операцию;
      величина  — собственный вес операции;
      упорство  — сенсибилизация, растущая с номером операции (float, O(1)).
    """

    # A host bridge can declare exceptions raised by its own resource accounting.
    interruption_errors = ()

    __slots__ = ("_sero", "_cortisol_ceiling", "_cortisol_live",
                 "_max_bits", "_ops", "_depth", "_lim", "_totals",
                 "_issued", "_references", "_pending", "_undo", "_level")

    #: сенсибилизация: капля упорства = int(pow(SENS_BASE, ops / SENS_DIV)).
    #: Выведено методом канона (§10/§11/§19-A): база мала → капля растёт плавными
    #: мелкими ступеньками; делитель задаёт, где поток сам себя топит (пустой флуд
    #: выгорает к ~17 млн операций — положе для 3D с само-вооружённостью §20).
    #: Считаем СТРОГО на float, int() на выходе (§14: Decimal запрещён — bigint-бомба).
    SENS_BASE = 1.1
    SENS_DIV = 1_100_000

    def __init__(self, limits=None):
        L = limits if limits is not None else DEFAULT
        self._lim = L                          # ссылка на калибровку (для порождения буфер-существ)
        m = L.multiplier if L.multiplier > 0.0 else 0.0
        mm = m if m > 0.0 else 1.0
        # СЕРОТОНИН — ЦЕЛОЕ (канон §2). Множитель приземляем в int ОДИН раз при
        # рождении; дальше дробь в баланс не течёт (§3: считаем грубо, храним целым).
        self._sero = int(L.serotonin * mm)
        # множитель поднимает ОБА гормона (§27)
        self._cortisol_ceiling = int(L.cortisol * mm)
        self._cortisol_live = 0
        self._max_bits = int(L.max_bits)
        self._ops = 0
        self._depth = 0
        self._issued = {}
        self._references = {}
        self._pending = []
        self._undo = []
        self._level = 0
        self._totals = None                    # суммы величин за задачу (fear_total), лениво

    @staticmethod
    def _log_reserve(L, base_px):
        """Лог-резерв серотонина под буфер `base_px` пикселей (§13/§4.0½), ДО множителя.
        floor + coeff·ln(px/ref) — растёт ЛОГАРИФМически. Логарифм неустраним (float),
        но влияет ТОЛЬКО на стартовый запас: считаем во float, округляем ВВЕРХ до int
        один раз при рождении буфер-существа — дальше баланс целый (§14 это законно:
        float как временный вычислитель, результат приземляется в int)."""
        ref = L.buf_reserve_ref_px
        px = base_px if base_px > ref else ref
        return L.buf_reserve_floor + L.buf_reserve_coeff * math.log(px / ref)

    @classmethod
    def for_buffer(cls, limits, base_px):
        """
        Свежее существо для БУФЕР-задачи (рендер/SSAA-супербуфер), §8 «новое
        существо на задачу». Серотонин = ЛОГ-резерв от числа пикселей буфера
        (§13): малому буферу хватит на честный ×16, большому лог-резерв мал →
        линейная стоимость буфера его пробьёт. Существо СЦЕНЫ не трогаем (иначе
        подлили бы ему серотонин — нарушение §7 «только вниз»).
        """
        L = limits if limits is not None else DEFAULT
        h = cls(L)
        h.bits_cost(base_px, 30)                       # px из ручек качества — гейтим (§14)
        m = L.multiplier if L.multiplier > 0.0 else 1.0
        h._sero = _ceil_pos(cls._log_reserve(L, base_px) * m)   # ВВЕРХ до int (§3)
        return h

    # ——— серотонин (ЦЕЛОЕ, канон §2) ——————————————————————————————————————————
    #
    # Три раздельных метода вместо одного перегруженного stress — прямое следствие
    # Правила 3 (§3): «списывай и проверяй после каждой капли, складывать нельзя».
    #   stress()          — обязательный минимум за любую операцию: пол-в-единицу
    #                       (§1) + упорство (§2). Аргумента нет. Две капли, два чека.
    #   stress_amount(x)  — капля ВЕЛИЧИНЫ работы. x считается во float (грубо, §3),
    #                       округляется ВВЕРХ в опасную сторону, вычитается из целого.
    #   bits_cost(n, K)   — плата за РАЗРЯДНОСТЬ (§14): max(bit_length(n)−K, 0) до
    #                       арифметики над n. Ставится ЯВНОЙ строкой у каждого места,
    #                       где n может прийти большим; K — плавный сдвиг под смысл
    #                       места (НЕ порог: пока биты в норме — плата ноль).

    def _panic_sero(self, why):
        raise EffortExhaustedError("effort exhausted: " + why)

    def stress(self):
        """
        Обязательный минимум за ЛЮБУЮ операцию (§1 пол-в-единицу + §2 упорство).
        Две раздельные капли с проверкой после каждой (§3). Без аргумента —
        величину работы списывает отдельно stress_amount.
        """
        # §1: пол-в-единицу — чистый int, за сам факт обращения
        self._sero -= 1
        if self._sero <= 0:
            self._panic_sero("too much work")
        # §2: упорство. Капля = int(pow(base, ops/div)) — СТРОГО float, int на выходе
        # (§14/§19-D: Decimal запрещён, показатель в млн разнёс бы произвольную точность
        # в bigint-бомбу). Страж inf/NaN — на случай чужой задранной калибровки.
        self._ops += 1
        p = pow(self.SENS_BASE, self._ops / self.SENS_DIV)
        if p != p or p == float("inf"):        # NaN / inf — существо и так при смерти
            self._panic_sero("persistence: the counter went to infinity")
        self._sero -= int(p)
        if self._sero <= 0:
            self._panic_sero("persistence / looping")
        return self._sero

    def stress_amount(self, cost):
        """
        Капля ВЕЛИЧИНЫ работы (§3, отдельно от пола/упорства). cost — грубая прикидка
        (может быть float: n/1024, n**2 и т.п.). Округляем ВВЕРХ в опасную сторону
        (§3, §126) и вычитаем из целого баланса. Страж inf/NaN (§14): float в
        чудовищном случае даёт «300 нулей» — не bigint, но inf/NaN палим.
        Отрицательное/меньшее нуля → 0 (§7: серотонин НИКОГДА не прибавляем).
        """
        c = _ceil_pos(cost)                    # inf/NaN → паника; <0 → 0; дробь → вверх
        if c:
            self._sero -= c
            if self._sero <= 0:
                self._panic_sero("the operation is too large")
        return self._sero

    def bits_cost(self, n, k):
        """
        Плата за РАЗРЯДНОСТЬ числа n (§14): max(bit_length(n) − k, 0), списать, чек.
        Ставится ПЕРЕД арифметикой над n (умножением, парсингом). bit_length почти
        бесплатен. k — плавный сдвиг под смысл места (до k бит — даром, шире — плавно
        кусает). При абсурдной ширине — отказ (последний рубеж защиты УЧЁТА, §21 п.2).
        НЕ порог данных: это защита самого счёта от bigint-бомбы, а не кап размера.
        """
        if not isinstance(n, int):
            n = int(n)
        bl = n.bit_length()
        if bl > self._max_bits:
            self._panic_sero("int width beyond reason (accounting guard)")
        # ЭКСПОНЕНТА от превышения, а не линия (канон §6 «2^(аргумент − порог)», §14 «биты
        # можно возвести в квадрат или куб»). Линейная плата bl−k была СЛИШКОМ МЯГКОЙ: 4000-битное
        # число стоило ~4000 из 50 млн, выживало гейт и валило float-арифметику ниже по течению —
        # учёт сам становился бомбой. Поймано трижды в разных местах (`linear_array(…, 2**4000)`,
        # вход `armed`, `for_buffer` → `px / ref` OverflowError) — лечится ЗДЕСЬ, один раз, а не
        # заплаткой в каждой точке. Куба мало: при множителе ×1000 (запас 5·10¹⁰) он пропустил бы
        # ~3700 бит. Экспонента гасит гиганта на гейте при ЛЮБОМ множителе; честное значение (не
        # шире нормы k) по-прежнему стоит 0, k+10 — ~10³, k+20 — ~10⁶ (в миллион раз за нормой).
        # Всё, что выжило гейт, заведомо уже ~k+36 бит — float-арифметика над ним безопасна.
        over = bl - k
        if over > 0:
            # Показатель ограничен 200: в Python `2.0 ** 1100` не даёт inf, а БРОСАЕТ OverflowError
            # (проверено). 2²⁰⁰ ≈ 10⁶⁰ убивает любой запас даже при множителе ×1000 (5·10¹⁰), а
            # честное превышение нормы не доходит и до 26 бит.
            toll = _ceil_pos(2.0 ** min(over, 200) - 1.0)
            self._sero -= toll
            if self._sero <= 0:
                self._panic_sero("number too wide (accounting guard)")
        return n

    def strangeness(self, value, point):
        """
        Страх величины ЗА её нормой (канон §10: точка P — тяжело-честное × 10, выводится под место;
        перенос из microimg — одна мысль, одна формула). Ниже точки и на ней — даром (такие заряды
        стоят на частых вызовах); за ней — 10⁷·100^(v/P − 1): 1.1 P — ~1.6·10⁷, 1.5 P — 10⁸,
        2 P — 10⁹ (смерть при обычном запасе). Только заряд, не порог: существо гибнет, потому что
        заряд его осушил. Гигантский int — без float (§14), NaN/inf — смерть.
        """
        if isinstance(value, int) and not isinstance(value, bool):
            vf = float(value) if value.bit_length() <= 1000 else _INF
        else:
            vf = float(value)
        x = vf / float(point) - 1.0
        if x <= 0.0:                                    # норма (NaN сюда не попадает)
            return self._sero
        e = 1e7 * pow(100.0, x) if x < 140.0 else _INF  # pow бросает за ~1e308 — не даём
        if not (e < self._sero):                        # ≥ остатка, inf, NaN — всё
            self._panic_sero("value beyond the fear point (%r at point %r)" % (value, point))
        return self.stress_amount(e)

    def fear_total(self, kind, amount, point):
        """
        Страх величины, СУММИРОВАННОЙ за всю задачу (§6 упорство): работа, пришедшая кусками,
        каждый ниже своей точки (шрифт, где каждый глиф чуть ниже страха), — странна суммой.
        Сумма — только вход `strangeness` (как глубина — вход экспоненты): заряжает, не отказывает.
        """
        if amount < 0:
            raise GeometryCoreError("fear_total of negative value (forgotten clamp?)")
        t = self._totals
        if t is None:
            t = self._totals = {}
        v = t.get(kind, 0) + amount
        t[kind] = v
        return self.strangeness(v, point)

    def bit_gate(self, value):
        """
        СОВМЕСТИМОСТЬ: старое имя. Плата за разрядность со сдвигом 64 (типичные
        размеры/индексы влезают в 64 бита даром, шире — плавно жжёт). Новый код
        зовёт bits_cost(n, k) со своим осмысленным k; bit_gate оставлен, чтобы не
        трогать полторы сотни существующих мест разом.
        """
        if isinstance(value, int):
            return self.bits_cost(value, 64)
        return value

    def charge_str_to_int(self, s):
        """
        Длину строки-числа заряжаем ДО int() — питон-специфика: парс длинных
        чисел квадратичен (§14). Возвращает int либо поднимает MalformedError.
        Реестр int-перевода #1: n = длина строки-числа. Норма — единицы-десятки
        символов (координата, атрибут); за сотни символов число уже абсурдно.
        Стена max_bits — последний рубеж (§21 п.2). Величина парса ~ n (даже
        квадратичность парса ловится тем, что длинная строка сама дорога).
        """
        n = len(s)
        if n > self._max_bits:
            self._panic_sero("numeric string of absurd length (accounting guard)")
        self.stress()                          # §1 пол + §2 упорство
        self.stress_amount(n)                  # §3 величина: длина строки (парс ~ n)
        try:
            return int(s)
        except (ValueError, TypeError):
            raise MalformedError("not a number")

    # ——— упорство по глубине (вложенность → экспонента) ————————————————————————

    def descend(self):
        """
        Контекст-менеджер вложенности (граф/рекурсия/тесселяция). Заряд растёт
        ЭКСПОНЕНТОЙ глубины — ДО входа в ребёнка (канон §15). Кольца и циклы
        дохнут на экспоненте сами, без счётчика глубины с порогом.
        """
        return _Descent(self)

    @property
    def depth(self):
        return self._depth

    # ——— кортизол (пик живой памяти) ——————————————————————————————————————————

    def charge(self, nbytes):
        """Поднять живой кортизол на nbytes ПЕРЕД аллокацией. Отказ при пробое."""
        nbytes = int(nbytes)
        if nbytes < 0:
            nbytes = 0
        new_live = self._cortisol_live + nbytes
        if new_live > self._cortisol_ceiling:
            raise MemoryExceededError(
                "memory exceeded: peak memory over the ceiling (%d > %d bytes)" % (new_live, self._cortisol_ceiling))
        self._cortisol_live = new_live
        return nbytes

    def release(self, nbytes):
        """Отпустить живой кортизол (память освобождена). В обе стороны."""
        nbytes = int(nbytes)
        self._cortisol_live -= nbytes
        if self._cortisol_live < 0:
            self._cortisol_live = 0

    def transaction(self):
        """Keep allocations on success only. Never undo work, fear or the peak."""
        return _CortisolScope(self, temporary=False)

    def _retain(self, blocks, previous=(), *, prepaid=0, borrow=(), cache=False):
        """Issue a detached result. The first block identifies its private allocation.

        Shared blocks have separate lifetimes. A clone borrows foreign storage
        without transferring its cost. Never subtract an input owned by another
        process. Defer retirements until commit so abort never needs a charge.
        """
        added = None
        if blocks and blocks[0] not in self._issued:
            added = blocks[0]
            paid = blocks
            if borrow:
                paid = tuple(b for b in blocks if b not in borrow or b in self._references)
            size = sum(b.size for b in paid if b not in self._references)
            if size > prepaid:
                self.charge(size - prepaid)
            self._issued[added] = paid
            for b in paid:
                self._references[b] = self._references.get(b, 0) + 1
        old = previous[0] if previous and previous != blocks else None
        if self._level:
            keep = blocks[0] if blocks else None
            if keep is not None or old is not None:
                transfer = (blocks, previous, prepaid) if cache else None
                self._pending.append((added, old, keep, transfer))
        elif old is not None:
            self._retire(old)

    @_contextlib.contextmanager
    def _evaluation(self):
        """Scratch for rebuilding a persistent cache, inside its transaction.

        A nested evaluation can replace a live dependency. Transfer these
        reservations to the parent after freeing intermediate representations.
        A failed transfer still aborts the enclosing transaction and restores
        all dependent caches. Plain scope() never exports allocations.
        """
        assert self._level
        start = len(self._pending)
        with self.scope():
            yield
            transfers = [item[3] for item in self._pending[start:] if item[3] is not None]
        for blocks, previous, prepaid in transfers:
            self._retain(blocks, previous, prepaid=prepaid, cache=True)

    def _on_rollback(self, restore):
        """Attach a non-allocating restoration to the current reservation."""
        if self._level:
            self._undo.append(restore)

    def _retire(self, key, *, rollback=False):
        freed = 0
        for b in self._issued.pop(key, ()):
            count = self._references[b] - 1
            if count:
                self._references[b] = count
            else:
                del self._references[b]
                freed += b.size
        if freed and not rollback:
            self.release(freed)

    def scope(self):
        """Контекст транзитной памяти: всё, что заряжено внутри, отпускается на выходе."""
        return _CortisolScope(self)

    @property
    def live_bytes(self):
        return self._cortisol_live

    # ——— заряженные аллокаторы — ЕДИНСТВЕННЫЙ санкционированный способ ———————————

    _ITEMSIZE = {"b": 1, "B": 1, "h": 2, "H": 2, "i": 4, "I": 4,
                 "l": 4, "L": 4, "q": 8, "Q": 8, "f": 4, "d": 8}

    def alloc_array(self, typecode, count, fill=0):
        """
        Выделить array.array под кортизолом (память) и серотонином (работа). Это
        единственный санкционированный способ получить геометрический буфер —
        аллокация проходит через существо, а не мимо.
        """
        if count < 0:
            raise MalformedError("negative buffer size")
        isz = self._ITEMSIZE.get(typecode)
        if isz is None:
            raise UnsupportedError("unknown typecode: %r" % (typecode,))
        # Реестр int-перевода #2: count = число элементов буфера. Норма — тысячи
        # (вершины примитива) до ~десятков млн (крупный меш); буфер в миллиард
        # (30 бит) элементов уже подозрителен. bits_cost со сдвигом 30: до миллиарда
        # даром, шире — плавно жжёт (§14). Величина заполнения ~ count/1024 (§22 батч).
        self.bits_cost(count, 30)        # разрядность размера — ДО арифметики count*isz
        nbytes = count * isz
        self.charge(nbytes)              # пик памяти — ДО аллокации (кортизол)
        self.stress()                    # §1 пол + §2 упорство
        self.stress_amount(count / 1024.0)  # §3 величина: работа на заполнение (батч)
        try:
            return _array.array(typecode, [fill]) * count if count else _array.array(typecode)
        except (OverflowError, MemoryError):
            # перевели бы голый MemoryError в нашу различимую панику
            self.release(nbytes)
            raise MemoryExceededError("allocation failed")


class _Descent:
    __slots__ = ("_h",)

    def __init__(self, h):
        self._h = h

    def __enter__(self):
        h = self._h
        # Реестр int-перевода #3: экспонента ГЛУБИНЫ (§15). 2**depth целочисленно →
        # 1<<depth (чистый int, быстрее float). Норма вложенности — единицы-десятки;
        # за ~100 уровней уже кольцо/бездна. Сдвиг депта на разумный максимум, чтобы
        # до него молчать, дальше — экспонента выжигает (кольцо гибнет эмерджентно).
        d = h._depth + 1
        h.stress()                             # §1 пол + §2 упорство
        if d > 60:
            # 1<<d за 60 бит — уже мегатонны; сначала оплати саму глубину линейно,
            # это добьёт до смерти раньше, чем сдвиг сконструирует гигантский int
            h.stress_amount(d)
            h._panic_sero("nesting beyond reason (ring/abyss, §15)")
        h.stress_amount(1 << d)                # §15 экспонента глубины, целым
        h._depth = d
        return h

    def __exit__(self, *exc):
        self._h._depth -= 1
        return False


class _CortisolScope:
    __slots__ = ("_h", "_mark", "_first", "_temporary", "_actions")

    def __init__(self, h, temporary=True):
        self._h = h
        self._temporary = temporary

    def __enter__(self):
        h = self._h
        self._mark = h._cortisol_live
        self._first = len(h._pending)
        self._actions = len(h._undo)
        h._level += 1
        return h

    def __exit__(self, kind, value, tb):
        h = self._h
        h._level -= 1
        if kind is not None:
            while len(h._undo) > self._actions:
                h._undo.pop()()
        if not h._level:
            h._undo.clear()
        if self._temporary or kind is not None:
            while len(h._pending) > self._first:
                added = h._pending.pop()[0]
                if added is not None:
                    h._retire(added, rollback=True)
            delta = h._cortisol_live - self._mark
            if delta > 0:
                h.release(delta)
        elif not h._level:
            # A later link in the same transaction can take ownership back.
            retire = {}
            for _, old, keep, _ in h._pending:
                if old is not None:
                    retire[old] = None
                if keep is not None:
                    retire.pop(keep, None)
            h._pending.clear()
            for old in retire:
                h._retire(old)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# 3. 3D-МАТЕМАТИКА (stdlib math; для ясности — классы, не плоские буферы.
#    Горячие пути позже перейдут на array/memoryview.)
#    Конвенция: Mat4 row-major, точка-столбец p=(x,y,z,1), out = M·p.
#    Трансляция в M[3],M[7],M[11]. TRS = T·R·S (scale→rotate→translate).
# ─────────────────────────────────────────────────────────────────────────────

class Representation(_enum.IntEnum):
    """
    Три ЛИЦА одного тела (CAD_ЭПИК §11). НЕ дублируем классы — одно тело, три представления.
    MESH — треугольный Mesh (дискретно, потеря информации; для рендера/экспорта/совместимости).
    POLY — half-edge PolyMesh (дефолт; богаче — n-угольные грани, топология).
    CAD  — аналитическое: параметры + точные поверхности (to_quadrics). Старший формат:
           мир A ⊃ мир B (A→B тесселяцией всегда, B→A никогда). Дерево построения CAD хранится
           параметрически (`CADBody`, `.m3d`).
    """
    MESH = 0
    POLY = 1
    CAD = 2


def _builder_h(h, limits=None):
    """
    Существо для построителя. Передали — берём его (процесс объемлющий, §8: одно
    существо сквозь все под-операции). Не передали — публичный вызов сам по себе
    ПРОЦЕСС, рождаем своё (§8, §20: слой вооружён сам, а не надеется на вызывающего) —
    с лимитами вызывающего, если он их дал (`limits=` у декодеров и загрузки текстур).
    """
    return h if h is not None else Homeostasis(limits)


# ─────────────────────────────────────────────────────────────────────────────
# ПРИМИТИВЫ ВРАЩЕНИЕМ (Этап 4 / заход C). Семь стандартных фигур.
# Каждая знает СВОЙ профиль и типы его вершин — группы сглаживания выпадают сами
# (SMOOTHING_micro3d.md §3, §9). Сектор достаётся всем бесплатно.
# «Построитель — глагол, примитив — существительное»: у объекта есть параметры,
# у него можно спросить радиус, ему можно поменять сектор.
# ─────────────────────────────────────────────────────────────────────────────

def _chk_seg(h, name, v, lo=3):
    """
    Проверить и ЗАРЯДИТЬ параметр детализации ДО того, как из него построят список точек.
    Канон §7: бояться надо уже на этапе подготовки — иначе беда материализуется в
    профиле раньше, чем построитель успеет испугаться (проверено: height_segs=1e7
    убивал процесс OOM до единого треугольника).
    """
    if not isinstance(v, int) or v < lo:
        raise MalformedError("%s: >= %d, integer" % (name, lo))
    h.bits_cost(v, 30)                       # число от вызывающего (§14)
    h.stress()
    h.stress_amount(v / 8.0)   # работа: точка профиля
    # ИЗМЕРЕНО: питоновская точка (tuple из 3 float + слот списка) = 169 байт.
    # Округляем в сторону опасности до 256 (канон §4: перебдеть дёшево, недобдеть — нет).
    # Заряд ДО создания списка: иначе 1e7 точек убивают процесс OOM, не дав испугаться.
    h.charge(v * 256)
    return v


def armed(size_of=None, quad=0.0, bytes_per=256, *, pass_h=False):
    """Вооружить ПРЯМОЙ ВХОД в операцию (канон §20: каждый слой сам, не надеясь на вызывающего).

    Одна конструкция на все входы одного характера — вместо копии страха в каждой функции
    (правило «один механизм»). Существо — ТОЛЬКО по ключевому слову `h=` (keyword-only):
    ни один позиционный вызов не задет, а у функций, где `h` значит шаг/высоту, декоратор не
    ставится.
      §1/§2  пол + упорство — всегда, даже если размер не оценён;
      §3     величина n/16 (и quad·n², если работа квадратична) — раздельно, чек после каждой;
      §14    разрядность n — через общий `bits_cost` ядра ДО арифметики (экспоненциальный
             гейт гасит гиганта на месте; своей заплатки здесь нет — один механизм);
      §16    кортизол n·bytes_per ДО работы.
    `size_of(*args, **kw) -> int` — грубый размер входа. Его ошибка НЕ глотается: тихий
    `continue` запрещён (регламент п.6) — сломанная оценка обязана быть видна.
    """
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrap(*a, h=None, **kw):
            h = _builder_h(h)
            h.stress()
            if size_of is not None:
                n = int(size_of(*a, **kw))
                if n > 0:
                    h.bits_cost(n, 30)             # §14 общий гейт ядра — ДО арифметики над n
                    h.stress_amount(n / 16.0)
                    if quad:
                        h.stress_amount(n * n * quad)
                    h.charge(n * bytes_per)
            # Variable work inside a batched operation shares the same budget.
            if pass_h:
                return fn(*a, h=h, **kw)
            return fn(*a, **kw)
        wrap._veg_armed = True
        return wrap
    return deco
