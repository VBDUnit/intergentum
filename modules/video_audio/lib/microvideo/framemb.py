# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Плоское представление описаний макроблоков кадра.

Вместо 8160 отдельных объектов на кадр — несколько массивов, по одному на поле,
индексируемых номером макроблока. Зачем (замеры на 8160 блоках):

    создание объектов    20.8 мс  ->  массивы          1.3 мс   в 16 раз
    чтение полей          8.0 мс  ->                   1.6 мс   в  5 раз
    цикл по элементам    7.63 мс  ->  встроенная сумма 0.18 мс  в 42 раза
    передача в другой процесс: сериализация -> memoryview, копий нет вообще

Главное здесь не «ближе к железу», а то, что с массивами работают встроенные механизмы:
цикл идёт внутри интерпретатора, а не в нашем коде.

РАЗМЕРЫ ФИКСИРОВАНЫ. Стандарт ограничивает всё сверху, поэтому переменной длины по сути
нет и смещения не нужны — только шаг на макроблок (замер по 39177 блокам: коэффициентов
не больше 16 подблоков, партиций не больше 4).

РАЗРЕЖЕННОСТЬ на уровне макроблоков: коэффициенты люмы есть лишь у 30% макроблоков, но
у тех, где есть, заполнено почти всё (15.3 подблока из 16).

ДОСТУП ТОЛЬКО НАПРЯМУЮ. Замер показал, что любая обёртка (метод, свойство) съедает весь
выигрыш и уводит в минус:
    объекты как раньше   6.2 мс
    через методы        18.9 мс   <- ВТРОЕ ХУЖЕ
    массивы напрямую     2.8 мс   <- в 2.2 раза лучше объектов
Поэтому здесь только контейнер с массивами, никаких методов доступа: код читает и пишет
`fm.qp[a]`, а не `fm.get(a, "qp")`.
"""
from array import array
from .mv_types import DecodeError

# --- границы, заданные стандартом ---
N_I4 = 16                # режимы предсказания 4x4
N_I8 = 4                 # режимы предсказания 8x8
from . import layout as _L
_L.require(__name__, "99872e266920")  # штамп раскладки: см. layout.py

N_LUMA_DC = 16           # постоянные составляющие люмы
N_LUMA_BLK = 16          # подблоков люмы в макроблоке
LUMA_BLK_LEN = 16        # коэффициентов в подблоке 4x4
N_CHROMA = 2             # компоненты цветности
CHROMA_DC_LEN = 4
N_CHROMA_AC_BLK = 4      # подблоков цветности на компоненту
MAX_PARTS = _L.MAX_PARTS      # предел стандарта, см. layout.py
PART_FIELDS = _L.PART_FIELDS
BPART_FIELDS = _L.BPART_FIELDS

# направление предсказания: строка <-> число
DIR_TO_INT = {"L0": 0, "L1": 1, "Bi": 2}
INT_TO_DIR = {0: "L0", 1: "L1", 2: "Bi"}

_UNSET = -0x7FFFFFFF      # признак «поле не задано» (не то же, что ноль)

# простые поля: имя -> тип массива. Порядок фиксирован, менять нельзя —
# по нему идёт обмен с другими процессами.
SCALAR_FIELDS = (
    "mb_type", "mx", "my", "qp", "is_intra", "is_i16", "i16mode", "chroma_mode",
    "use_tr8", "cbp_luma", "cbp_chroma", "is_pskip", "is_bdirect", "is_b8x8",
    "is_pcm_done",
)


# commit_mb заполняет ВСЕ поля — волна переносит их все.
WAVE_FIELDS = tuple(n for n, w, _ in _L.FM_FIELDS)


# Скалярные поля: их родитель читает и ПОСЛЕ сборки (проверка полноты
# commit_mb). Партиции и режимы нужны только функциям сборки — в конвейере они
# работают в воркерах, обратно их возвращать незачем (~16 МБ на кадр 1080p).
SCALAR_FIELDS_BACK = tuple(n for n, w, _ in _L.FM_FIELDS if w == 1
                           and n not in ("parts_n", "bparts_n", "mctasks_n"))


class FrameMB:
    """Поля всех макроблоков кадра плоскими массивами.

    Раскладка — layout.FM_FIELDS, единая для обеих сторон границы процессов.
    Два способа собрать контейнер из ОДНОГО описания:
      FrameMB(n)                       — обычные массивы (последовательный режим);
      FrameMB.over_shm(buf, n, max_n)  — виды поверх общей памяти (волна).

    Коэффициенты здесь не хранятся: они в фиксированном слоте (coeffslot).

    Доступ только напрямую — fm.qp[a], без методов-обёрток: замер показал,
    что обёртка съедает весь выигрыш и уводит втрое в минус.
    """

    def __init__(self, n_mb):
        self.n = n_mb
        for name, width, default in _L.FM_FIELDS:
            setattr(self, name, array("i", [default]) * (width * n_mb))

    @classmethod
    def segment_size(cls, max_mb):
        return 4 * max_mb * sum(w for _, w, _ in _L.FM_FIELDS)

    @classmethod
    def over_shm(cls, buf, n_mb, max_mb):
        """Виды поверх общей памяти. Раскладка — от max_mb (у обеих сторон
        одинаковая), видимая часть — от n_mb текущего кадра. Смешать эти два
        числа значит получить съехавшие поля на кадрах меньше максимума."""
        fm = cls.__new__(cls)
        fm.n = n_mb
        off = 0
        for name, width, _ in _L.FM_FIELDS:
            setattr(fm, name, buf[off:off + 4 * width * n_mb].cast("i"))
            off += 4 * width * max_mb
        return fm

    def copy_into(self, other, names=None):
        """Перенести поля в другой контейнер (например, в общую память).
        names — какие именно; по умолчанию все."""
        for name, width, _ in _L.FM_FIELDS:
            if names is not None and name not in names:
                continue
            n = width * self.n
            # Через вид памяти: так работает в любую сторону — массив в общую
            # память и обратно (массиву срез из вида напрямую не присвоить).
            memoryview(getattr(other, name))[:n] = getattr(self, name)[:n]

    def copy_range(self, other, lo, hi, names=None):
        """Перенести поля макроблоков [lo, hi) в другой контейнер.
        names — какие именно; по умолчанию все."""
        for name, width, _ in _L.FM_FIELDS:
            if names is not None and name not in names:
                continue
            a, b = lo * width, hi * width
            memoryview(getattr(other, name))[a:b] = getattr(self, name)[a:b]

    def release(self):
        """Отпустить виды ДО закрытия сегмента — иначе BufferError из деструктора."""
        for name, _, _ in _L.FM_FIELDS:
            v = getattr(self, name, None)
            if isinstance(v, memoryview):
                v.release()
            setattr(self, name, None)


# ---------------------------------------------------------------------------
# ЕДИНСТВЕННОЕ МЕСТО ЗАПИСИ ПОЛЕЙ МАКРОБЛОКА
# ---------------------------------------------------------------------------
# Одно и то же знание о макроблоке могло бы жить в разных местах в
# зависимости от его типа (описание, словарь невязки, сетка) — и перенос поля
# из одного места терял бы его у другого типа.
#
# Здесь каждый тип пишет ВЕСЬ набор полей одним вызовом. Аргументы
# обязательные и БЕЗ значений по умолчанию: забытое поле — TypeError на первом
# же макроблоке любого теста, а не ноль в пикселе через два кадра. Поле,
# которого у данного типа нет, передаётся явным UNSET — отсутствие вызова или
# аргумента запрещено.
#
# Проверки границ — тоже здесь и только здесь: пределы из стандарта.

UNSET = _UNSET
_UNSET16 = array("i", [_UNSET]) * 16
_UNSET4 = array("i", [_UNSET]) * 4


def commit_mb(fm, a, *, mb_type, qp, is_intra, is_i16, i16mode, chroma_mode,
              use_tr8, cbp_luma, cbp_chroma, is_pskip, is_bdirect, is_b8x8,
              is_pcm, i4, i8modes, parts, b_parts, mc_tasks):
    fm.mb_type[a] = mb_type
    fm.qp[a] = qp
    fm.is_intra[a] = is_intra
    fm.is_i16[a] = is_i16
    fm.i16mode[a] = i16mode
    fm.chroma_mode[a] = chroma_mode
    fm.use_tr8[a] = use_tr8
    fm.cbp_luma[a] = cbp_luma
    fm.cbp_chroma[a] = cbp_chroma
    fm.is_pskip[a] = is_pskip
    fm.is_bdirect[a] = is_bdirect
    fm.is_b8x8[a] = is_b8x8
    fm.is_pcm_done[a] = is_pcm
    # Режимы предсказания: None — «у этого макроблока их нет» (межкадровый,
    # 16x16, PCM); пишется явным UNSET, а не остаётся от прошлого кадра.
    if i4 is None:
        fm.i4[a * 16:a * 16 + 16] = _UNSET16
    else:
        fm.i4[a * 16:a * 16 + 16] = array("i", i4)
    if i8modes is None:
        fm.i8modes[a * 4:a * 4 + 4] = _UNSET4
    else:
        fm.i8modes[a * 4:a * 4 + 4] = array("i", i8modes)
    # Партиции P: записи по PART_FIELDS чисел, до MAX_PARTS штук.
    # Проверка предела — ВСЕГДА, не только в регрессии: переполнение молча
    # затёрло бы партиции соседнего макроблока (под-блоки 4x4 — до 16 штук).
    if parts is None:
        fm.parts_n[a] = 0
    else:
        n = len(parts)
        if n > MAX_PARTS:
            raise DecodeError("%d partitions exceed the standard limit %d, macroblock %d"
                             % (n, MAX_PARTS, a))
        base = a * MAX_PARTS * PART_FIELDS
        for i, pt in enumerate(parts):
            o = base + i * PART_FIELDS
            fm.parts[o:o + PART_FIELDS] = array("i", pt)
        fm.parts_n[a] = n
    # Партиции B: явные (b_parts, до 2) и задачи компенсации прямого
    # предсказания (mc_tasks, до 16 — замер по корпусу упёрся ровно в предел).
    # Кортеж из BPART_FIELDS чисел, направление на позиции 4 — числом.
    _put_bparts(fm.bparts, fm.bparts_n, a, b_parts)
    _put_bparts(fm.mctasks, fm.mctasks_n, a, mc_tasks)


def _put_bparts(arr, cnt, a, items):
    if not items:
        cnt[a] = 0
        return
    n = len(items)
    if n > MAX_PARTS:
        raise DecodeError("%d B partitions exceed the standard limit %d, macroblock %d"
                         % (n, MAX_PARTS, a))
    base = a * MAX_PARTS * BPART_FIELDS
    for i, t in enumerate(items):
        if len(t) != BPART_FIELDS:
            raise DecodeError("B partition tuple has %d values, expected %d"
                             % (len(t), BPART_FIELDS))
        o = base + i * BPART_FIELDS
        arr[o:o + BPART_FIELDS] = array("i", (t[0], t[1], t[2], t[3],
                                              DIR_TO_INT[t[4]], t[5], t[6],
                                              t[7], t[8], t[9], t[10]))
    cnt[a] = n
