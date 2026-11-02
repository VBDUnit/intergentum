# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""h264dec — декодер H.264/AVC: чистый Python и необязательное ядро Rust.

Поддержано: профили Baseline / Main / High в 4:2:0, 8 бит, прогрессивная
развёртка; I-, P-, B-кадры; CAVLC и CABAC; преобразование 8x8 и матрицы
квантования; взвешенное предсказание (явное и неявное); прямое предсказание
(пространственное и временное); несколько слайсов на кадр; DPB со скользящим
окном и MMCO; разрывы frame_num; деблокинг.

Не поддержано (честный UnsupportedError при разборе, до работы с пикселями):
interlace (поля, MBAFF, PAFF), FMO / несколько групп слайсов, SP/SI-слайсы,
4:2:2 / 4:4:4, больше 8 бит.

Публичный API: sniff / probe (метаданные без декода), iter_pictures (кадры по
одному), decode_frame (все кадры), decode_frame_parallel (куски между IDR в
процессах), release_picture, native_core.

Вегетативная защита. Одно существо (Homeostasis) на задачу протянуто сквозь все
слои: разбор потока, NAL, SPS/PPS, слайс, макроблок, деблокинг. Серотонин —
работа, только вниз; иссяк — SerotoninBurnout. Кортизол — пик одновременно
живой памяти, заряжается ДО выделения; упёрся в потолок — CortisolBurnout.
Рычаг хозяина — multiplier 0..1000: поднимает оба гормона.

Параллельность — две оси, они перемножаются: ось A — куски потока между
IDR-кадрами декодируются в разных процессах (decode_frame_parallel); ось B —
волна внутри кадра: строки макроблоков собираются и фильтруются в процессах
(wave.py), разбор идёт в родителе.

Внешний мир — только через дверь хоста (host.py): ядро Rust, процессы, общая
память.
"""

import struct
from array import array as _array

# Предел числа 32-битных значений в записи коэффициентов ОДНОГО макроблока,
# которую отдаёт нативное ядро (формат: номер блока + длина + значения).
# Считается из стандарта, а не из замера:
#   яркость      max(16 x (2+16), 4 x (2+64)) = 288
#   пост. ярк.   2 + 16                        =  18
#   пост. цв.    2 x (2+4)                     =  12
#   перем. цв.   8 x (2+16)                    = 144
# Ядро само оценивает «16 блоков на макроблок» — это типичный случай x264
# (в среднем 1.3 блока), а не предел: на батарее JM в среднем 19, максимум 26,
# и буфер переполнялся на первом же кадре.
_COEFF_INTS_PER_MB_MAX = 288 + 18 + 12 + 144
from .host import get_host
from .mv_types import DecodeError as _MvDecodeError, ArgumentError as _MvArgumentError
from . import layout as _L
_L.require(__name__, "99872e266920")  # штамп раскладки: см. layout.py
from . import coeffslot as _CS
from . import framemb as _FM          # слот коэффициентов: раскладка и приёмник
_array_i = type(_array("i"))
from enum import Enum
from dataclasses import dataclass, field

__all__ = [
    # исключения
    "H264Error", "MalformedError", "UnsupportedError",
    "LimitExceededError", "Burnout", "SerotoninBurnout", "CortisolBurnout",
    "DecodeError",
    # лимиты
    "Limits", "DEFAULT",
    # вегетативка
    "Homeostasis",
    # значения
    "NalUnitType", "Nal", "SPS", "PPS", "H264Info",
    # API
    "sniff", "probe",
    "decode_frame", "iter_pictures", "release_picture", "reorder_depth", "matrix_of",
    "Picture",
]

# ============================================================================
# Исключения: наследники общей ошибки microvideo
# ============================================================================

class H264Error(_MvDecodeError):
    """Базовое исключение либы. Наружу не летит ничего, кроме потомков этого."""

class MalformedError(H264Error):
    """Битстрим повреждён / синтаксически невалиден."""

class UnsupportedError(H264Error):
    """Корректный H.264, но вне поддерживаемого подмножества:
    интерлейс, FMO/ASO, 4:2:2/4:4:4, >8 бит, data partitioning, MVC/SVC и т.п."""

class LimitExceededError(H264Error):
    """Превышен заявленный лимит (размер, число NAL, глубина и т.д.)."""

def _rebuild_burnout(cls, msg, attrs):
    """Пересборка паники после pickle, минуя __init__.

    Пикл воссоздаёт исключение как cls(*self.args), а у паники args — это готовое
    сообщение, тогда как __init__ ждёт (гормон, место, операция...). Наивный
    round-trip либо падает TypeError, либо тихо кладёт всё сообщение в поле .where.
    В многопроцессном декоде это значит, что до родителя долетит мусор вместо
    паники, а нужно ровно обратное: отличимый тип с целыми полями.
    """
    e = cls.__new__(cls)
    Exception.__init__(e, msg)
    e.__dict__.update(attrs)
    return e


class Burnout(LimitExceededError):
    """Вегетативная паника: гормон иссяк/улетел. Различимый обрыв, не тихий.

    Паника обязана называть ОПЕРАЦИЮ и ГОРМОН и быть отдельным типом
    от «вход битый» (MalformedError). Вызывающему (агентной системе) нужно
    отличать бомбу от кривого файла — это разные ситуации с разной реакцией.
    Раздельный диагноз: выгорел серотонин → зациклили/перемололи; улетел
    кортизол → memory-бомба.
    """
    def __init__(self, hormone, where, op=0, detail=""):
        self.hormone = hormone
        self.where = where
        self.op = op
        msg = "protection panic: during <%s> %s (operation #%d)" % (
            where, detail or hormone, op)
        super().__init__(msg)

    def __reduce__(self):
        # Паника обязана пересекать границу процесса ТЕМ ЖЕ типом и с целыми полями.
        # Работает для любого подкласса: не зависит от сигнатуры его __init__.
        return (_rebuild_burnout, (self.__class__, self.args[0], dict(self.__dict__)))


class SerotoninBurnout(Burnout):
    """Серотонин иссяк: перемололи/зациклили. Память ни при чём."""

    def __init__(self, where, op=0):
        super().__init__("serotonin", where, op, "serotonin exhausted")


class CortisolBurnout(Burnout):
    """Кортизол упёрся в потолок: memory-бомба. Останавливаемся ДО выделения."""

    def __init__(self, where, want, ceiling, op=0):
        self.want = want
        self.ceiling = ceiling
        super().__init__(
            "cortisol", where, op,
            "cortisol at ceiling (requested %d B, tolerated %d B)" % (want, ceiling))


class DecodeError(H264Error):
    """Сбой на этапе реконструкции."""


class NativeCoreError(H264Error):
    """Сбой нативного ядра: неожиданный код возврата или режим 'native' без ядра."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


# ============================================================================
# Лимиты
# ============================================================================

@dataclass(frozen=True)
class Limits:
    """Жёсткие потолки — последний рубеж ПОСЛЕ вегетативки, а не вместо неё.

    Вегетативка душит мягко и рано (грубые пугливые оценки); эти числа — явная
    стена на случай, если формула что-то пропустила. Консервативны под реальный
    телефонный/регистраторный контент, не под теоретический максимум стандарта.
    """
    max_input_bytes: int = 1 << 31           # 2 ГиБ потока на один probe/decode
    max_nal_units: int = 1 << 20             # млн NAL — защита от «суп из старт-кодов»
    max_nal_bytes: int = 1 << 28             # 256 МиБ на один NAL
    max_width: int = 16384                   # уровень 6.2 H.264 ~ 8K; берём с запасом
    max_height: int = 16384
    max_mbs: int = (16384 // 16) * (16384 // 16)
    max_ref_frames: int = 32                 # max_num_ref_frames стандарта = 16; запас
    max_poc_cycle: int = 256                 # num_ref_frames_in_pic_order_cnt_cycle
    max_eg_leading_zeros: int = 31           # ue(v): >31 нулей = практически всегда бомба

    # ---- вегетативная калибровка ----
    # ГОРМОНЫ ЦЕЛЫЕ. Чтобы самый дешёвый атом (пиксель) стоил целую 1, вся
    # серотониновая шкала поднята множителем serotonin_scale. Отношения между налогами
    # сохранены → калибровка НЕ переезжает (точка смерти в макроблоках инвариантна к
    # масштабу: в base/цена_MB множитель сокращается). Формулы, дающие дробь (накрутка,
    # биты), считаются на float и оборачиваются в int() при списании — та же форма, что
    # задаёт для накрутки: int(pow(float, float)).
    #
    # Калибровка — под задачу АГЕНТА: процесс = задача над видео (разобрать,
    # извлечь кадры, проанализировать), а не воспроизведение.
    #   тяжело-честное: ВЕСЬ ФИЛЬМ за сессию, 2 ч 4K30 = 216 тыс. кадров x 32 400 MB
    #                   ~ 7e9 макроблоков; крупных операций ~2e7 (замер: 56-98 на кадр);
    #   точка (x10):    ~7e10 MB / ~2e8 операций — здесь серотонин обязан НАЧАТЬ кусаться.
    # Прежняя калибровка («30 с 720p», 3.2M MB) была выведена честно, но под задачу
    # «разобрать клип» — для фильма на три порядка мала: сессия выгорала на 3 тыс.
    # кадрах 1080p (1.8 мин). Лечится ФОРМУЛОЙ — атом дешевле, база —
    # константа модальности; не множителем по умолчанию и не удушением честного.
    #
    # Цена макроблока (шкала 500 000 = единица): разбор 500 + сборка 500 + худшая
    # компенсация 768 + фильтрация 500 + аванс заявленного 1 000 ~ 3.3e3 (0.0066 ед.).
    # Кадр 1080p ~ 53 ед. атомов + полы операций ~56-98 ед.; кадр 4K ~ 270 ед.
    # Фильм 2 ч 4K30 ~ 5.8e7 ед. = ~10% базы; смерть — около x10 от честного.
    # Атомы оплачиваются ПАЧКАМИ на строку макроблоков, упорство — на пачке.
    # База ПЛОСКАЯ: не зависит от размера входа; заявленный размер только ТРАТИТ
    # страх, никогда не покупает терпимость.
    serotonin_scale: int = 500_000           # множитель шкалы: самый дешёвый атом = 1
    serotonin_base: int = 300_000_000_000_000  # 6e8 единиц x scale
    mb_tax: int = 500                        # атом: макроблок (разбор; сборка — ещё столько же)
    mb_declared_tax: int = 1_000             # аванс за ЗАЯВЛЕННЫЕ MB слайса
    deblock_tax: int = 500                   # второй проход по кадру
    byte_tax: int = 50                       # байты NAL/RBSP: 2 ГиБ → 100k·scale (влезает)
    px_tax: int = 1                          # пиксель вывода = 1 (самый дешёвый атом)

    # Сенсибилизация. НЕ 1.001^op: при 1e6 операций это OverflowError, а декодер
    # делает миллионы. Степенная с порогом, строго float, O(1):
    #   sens = ((op - sens_floor) / sens_scale) ** sens_pow
    # при 30M → ~1e-6 (в точке кусает линейка, не она); при 1e9 → по ~1 за списание;
    # при 1e10 → мгновенная смерть. Зло молотит миллиарды, честный декод — миллионы.
    # Упорство: честный фильм ~2e7 крупных операций (замер после пачек);
    # накрутка ровно 0 до 2e7, ~1 ед. на операцию к 2e8 (x10), флуд пустых операций
    # гибнет около 3.5e8 — на упорстве, а не на исчерпании базы.
    sens_floor: float = 2e7                  # ниже порога накрутка ровно 0 (и не считается)
    sens_scale: float = 2e8
    sens_pow: float = 4.0

    # Кортизол: пик ОДНОВРЕМЕННО живой памяти в байтах. Намеренно труслив.
    # Контакт-лист 64×1080p (Picture+BGR) ≈ 600 МиБ — влезает свободно.
    cortisol_ceiling: int = 1536 << 20       # 1.5 ГиБ
    latch_min: int = 8 << 20                 # «крупное» освобождение: тормошение памяти
    multiplier_max: float = 1000.0           # публичный рычаг

DEFAULT = Limits()


# ============================================================================
# Вегетативная система (серотонин / кортизол)
# ============================================================================

class Homeostasis:
    """Существо на одну задачу (probe/decode целиком).

    Это НЕ бухгалтерия и НЕ бюджет. Это тревожное животное: оценки нарочно грубые
    и пугливые, округляем в сторону опасности; списал — сразу щупай пульс, и НЕ
    складывай несколько страхов в одно число. Ложная тревога —
    копеечная цена входа; пропущенная настоящая опасность — единственный грех.

    Оба гормона ЦЕЛОЧИСЛЕННЫЕ. Формулы, дающие дробь (накрутка, биты),
    считаются на float и оборачиваются в int() при списании: int(pow(float, float)).
    Серотониновая шкала поднята
    множителем serotonin_scale, чтобы самый дешёвый атом (пиксель) стоил целую 1;
    «минимум единица» в этой шкале = serotonin_scale (поле _unit). Целые
    гормоны делятся на воркеров без потерь (параллелизм).

    Серотонин — интегральная работа, ТОЛЬКО вниз; иссяк → SerotoninBurnout.
    Кортизол — пик ОДНОВРЕМЕННО живой памяти в БАЙТАХ (не масштабируется); ходит в
    обе стороны; упёрся в потолок → CortisolBurnout, ДО настоящего выделения.

    Множитель поднимает ОБА гормона — и запас серотонина, и потолок
    кортизола. Это рычаг, которым честный пользователь берёт на себя
    ответственность за ненормально тяжёлую работу; по умолчанию библиотека честно
    ОТКАЖЕТ в запредельном, и это задокументировано.

    Единицы: макроблок/байт/пиксель — АТОМ, стоит ≪ 1, заряжается грубо
    и пачкой. «Операция» с полом-в-единицу и накруткой за упорство — крупная:
    вход в API, NAL, слайс, кадр. Вешать накрутку на атом нельзя.

    Калибровка живёт в Limits и выведена из сценариев, а не скопирована
    из графики. Числа — форма под H.264, не истина.
    """
    __slots__ = ("serotonin", "cortisol", "cortisol_peak", "cortisol_ceiling",
                 "op", "limits", "observer", "_unit",
                 "_sens_floor", "_sens_scale", "_sens_pow", "_churn")

    def __init__(self, limits=DEFAULT, observer=None, multiplier=1.0):
        m = float(multiplier)
        if not (0.0 <= m <= limits.multiplier_max):
            raise LimitExceededError(
                "multiplier outside 0..%g" % limits.multiplier_max)
        # база ПЛОСКАЯ и не выводится из размера входа НИКАК —
        # поэтому размер сюда и не передаётся. Заявленный/фактический размер только
        # ТРАТИТ страх (за байты платят при разборе) и никогда не даёт бюджет: иначе
        # большой вход отключал бы защиту ровно там, где она нужнее.
        self.serotonin = int(limits.serotonin_base * m)   # гормон ЦЕЛЫЙ
        self.cortisol = 0
        self.cortisol_peak = 0
        self.cortisol_ceiling = int(limits.cortisol_ceiling * m)
        self.op = 0
        self.limits = limits
        self.observer = observer         # тест-наблюдатель: callback(event, **kw)
        # «Минимум единица» правила 1 в масштабированной шкале = serotonin_scale, НЕ 1.
        # Иначе пол-в-единицу утонет под налогами и наплыв пустышек пройдёт мимо чутья.
        self._unit = limits.serotonin_scale
        self._sens_floor = limits.sens_floor
        self._sens_scale = limits.sens_scale
        self._sens_pow = limits.sens_pow
        self._churn = 0                  # крупных освобождений, ещё не оплаченных

    # --- серотонин: кровит и щупает пульс -------------------------------------

    def _bleed(self, k, where):
        """Одна капля: списал — сразу чек. Гормон ЦЕЛЫЙ: формула может дать дробь,
        но из серотонина уходит int.
        Капля <1 округляется вниз в ноль и не списывается — потеря ничтожна и в
        безопасную сторону. Отрицательное не вычитаем никогда."""
        k = int(k)
        if k >= 1:
            self.serotonin -= k
            if self.serotonin <= 0:
                if self.observer:
                    self.observer("burnout", hormone="serotonin",
                                  where=where, op=self.op)
                raise SerotoninBurnout(where, self.op)

    def _pulse(self, where):
        """Накрутка за упорство. ОТДЕЛЬНОЕ списание — не
        суммируем с телом операции.

        Строго float, O(1). Пример-основание 1.001^op — не закон:
        при миллионе операций оно переполняет float, а декодер их делает миллионы
        Степенная с порогом: до порога ровно ноль и даже не
        считается; сотня миллионов ей безразлична; миллиарды выжигают всё.
        """
        self.op += 1
        n = self.op - self._sens_floor
        if n <= 0.0:
            return
        # Формула строго на float, O(1): int(pow(float,float)). Результат
        # масштабируем на _unit (накрутка в той же шкале, что налоги) и списываем целым.
        sens = (n / self._sens_scale) ** self._sens_pow
        if not (sens < 1e300):           # дешёвый страж бесконечности
            if self.observer:
                self.observer("burnout", hormone="serotonin",
                              where=where, op=self.op)
            raise SerotoninBurnout(where, self.op)
        self._bleed(int(sens * self._unit), where)

    def touch(self, where="op", cost=1.0):
        """КРУПНАЯ операция: минимум единица даже за ничто, потом
        накрутка за упорство. Страшно не действие — страшно, что тебя попросили.
        На атом (макроблок/пиксель/байт) это вешать НЕЛЬЗЯ — для них tax()."""
        self._bleed(cost * self._unit if cost > 1.0 else self._unit, where)
        self._pulse(where)

    def tax(self, units, rate, where="bulk"):
        """Атомы: макроблоки, байты, пиксели. Каждый стоит ≪ «единицы», заряд грубый
        и пачкой, проверка на границе предсказуемого куска, а не внутри горячего
        цикла. units обязан быть уже гейтнут по битам. rate — целый
        (масштабированный) налог за атом."""
        if units > 0:
            self._bleed(units * rate, where)
        self._pulse(where)

    def fear_declared(self, units, rate, where="declared"):
        """Верь ХУДШЕМУ, что вход о себе заявил. Заявленный размер тратит
        страх авансом — ДО того, как заявленное материализуется, — и никогда не
        покупает терпимость."""
        self._bleed(self._unit, where)              # «тебя попросили» (минимум единица)
        self.fear_bits(units, where=where)          # биты до арифметики
        if units > 0:
            self._bleed(units * rate, where)
        self._pulse(where)

    def fear_bits(self, value, slack=4, where="value"):
        """Битовый гейт ДО арифметики над длинным значением. bit_length почти
        бесплатен (длина лежит в объекте), а произведение двух гигантских int —
        уже бомба, ещё до единого пикселя. Стена здесь законна: операция
        атомарна и непрозрачна, внутрь неё каплей не влезешь."""
        bl = int(value).bit_length()
        cap = 32 + slack
        if bl > cap:
            if self.observer:
                self.observer("fear_bits", value_bits=bl, cap=cap, where=where)
            raise MalformedError(
                "absurdly long value (%d bits): probable bomb" % bl)
        self._bleed(max(0, bl - 16) * (self._unit // 4), where)

    def fear_dims(self, w, h, where="dims"):
        """Заявленный холст. Пиксель дёшев, мегапиксели — нет. Тратит, не покупает."""
        self.fear_bits(w, where=where)
        self.fear_bits(h, where=where)
        area = int(w) * int(h)
        if area > 0:
            self._bleed(area * self.limits.px_tax, where)
        self._pulse(where)

    # --- кортизол: пик одновременно живой памяти -------------------

    def charge(self, nbytes, where="alloc"):
        """Тревога ПЕРЕД захватом памяти: упёрлись в потолок — паника до
        настоящего выделения (выделение крупного куска уже дёргает рантайм/ОС).
        Потолок — не «сколько в машине есть», а сколько зверь готов вытерпеть; он
        намеренно труслив. Без потолка кортизол вырождается в монотонный серотонин
        и теряет смысл."""
        self.fear_bits(nbytes, where=where)
        if self._churn:
            # Тормошение памяти: каждое крупное освобождение с прошлого заряда —
            # единица серотонина и шаг упорства. Платится здесь, перед новым
            # захватом, а не в release: освобождение идёт и на путях уборки,
            # где паника потеряла бы настоящую причину.
            k, self._churn = self._churn, 0
            self._bleed(k * self._unit, "memory-churn")
            self._pulse("memory-churn")
        n = int(nbytes)
        if n <= 0:
            self._pulse(where)
            return 0
        want = self.cortisol + n
        if want > self.cortisol_ceiling:
            if self.observer:
                self.observer("burnout", hormone="cortisol",
                              where=where, op=self.op, want=want)
            raise CortisolBurnout(where, want, self.cortisol_ceiling, self.op)
        self.cortisol = want
        if want > self.cortisol_peak:
            self.cortisol_peak = want
        self._bleed(self._unit, where)   # внимание к крупному куску не бесплатно (мин. 1)
        self._pulse(where)
        return n

    def release(self, nbytes):
        """Память отпущена: кортизол вниз ровно на отпущенное (пик не трогаем —
        он память о худшем). Частое тормошение КРУПНОЙ памятью тревожит не
        кортизолом, а серотонином: осадок в кортизоле копился бы на честной
        долгой сессии (буфер кадра 720p — 9 МБ, осадок 0.5% — потолок через
        десятки минут видео) и у существа-моста ложился бы хозяину живой
        памятью. Крупное освобождение лишь отмечается; плата — при следующем
        заряде."""
        n = int(nbytes)
        if n <= 0:
            return
        if n >= self.limits.latch_min:
            self._churn += 1
        self.cortisol -= n
        if self.cortisol < 0:
            self.cortisol = 0

    def scope(self, nbytes, where="scope"):
        """Транзитная память: заряд ДО выделения, возврат на выходе.
        Кадр за кадром берут буфер и отпускают — живёт пик, а не сумма."""
        return _CortisolScope(self, nbytes, where)


class _CortisolScope:
    """Область видимости транзитной памяти: charge на входе, release на выходе."""
    __slots__ = ("h", "n", "where")

    def __init__(self, h, n, where):
        self.h = h
        self.n = int(n)
        self.where = where

    def __enter__(self):
        self.h.charge(self.n, self.where)
        return self

    def __exit__(self, exc_type, exc, tb):
        self.h.release(self.n)
        return False


# ============================================================================
# bitio: RBSP-деэмуляция + Exp-Golomb битридер
# ============================================================================

def ebsp_to_rbsp(data, homeo):
    """EBSP → RBSP: убрать emulation_prevention_three_byte.

    Внутри NAL запрещены последовательности 00 00 00/01/02; кодер вставляет
    00 00 03 чтобы их разбить. Здесь снимаем эти 0x03 (тот, что идёт после двух
    нулей). Стандартный счётчик-нулей алгоритм.

    homeo ОБЯЗАТЕЛЕН: слой вооружается сам и не верит вызывающему на слово.
    """
    homeo.touch("ebsp-to-rbsp")          # правило 1: минимум единица за просьбу
    n = len(data)
    # цикл предсказуемый, размер известен — платим целиком авансом, чек один
    # раз, а байтовый цикл бежит без проверок. Байт — атом, стоит ≪ 1.
    homeo.tax(n, homeo.limits.byte_tax, "ebsp-bytes")
    # Пик здесь — bytearray И его копия в bytes() одновременно. Округляем в
    # сторону опасности: боимся сразу за оба, заряд ДО роста буфера.
    homeo.charge(2 * n, "rbsp-buffer")
    try:
        out = bytearray()
        zeros = 0
        for b in data:
            if zeros >= 2 and b == 0x03:
                zeros = 0
                continue                 # дропаем emulation_prevention байт
            out.append(b)
            zeros = zeros + 1 if b == 0 else 0
        return bytes(out)
    finally:
        homeo.release(2 * n)             # буфера умерли; за то, что осталось жить
                                         # у вызывающего, платит его собственный scope


class BitReader:
    """MSB-first битридер над RBSP. Exp-Golomb ue/se/te, u(n), флаги.

    Все длинные значения проходят через вегетативный fear_bits ДО использования
    как размер/счётчик (это делает вызывающий парсер, не сам ридер — ридер лишь
    режет абсурдные runs нулей в ue по лимиту)."""
    __slots__ = ("data", "nbits", "pos", "lim")

    def __init__(self, data, limits=DEFAULT):
        self.data = data
        self.nbits = len(data) * 8
        self.pos = 0
        self.lim = limits

    def _need(self, n):
        if self.pos + n > self.nbits:
            raise MalformedError("read past the end of RBSP")

    def u1(self):
        self._need(1)
        byte = self.data[self.pos >> 3]
        bit = (byte >> (7 - (self.pos & 7))) & 1
        self.pos += 1
        return bit

    flag = u1

    def u(self, n):
        """Беззнаковое n-битное (u(n)). n до 32 — обычные поля заголовков."""
        if n == 0:
            return 0
        if n > 32:
            # u(n) с n>32 в заголовках H.264 не встречается; защита.
            raise MalformedError("u(%d): suspiciously wide field" % n)
        self._need(n)
        v = 0
        pos = self.pos
        data = self.data
        for _ in range(n):
            byte = data[pos >> 3]
            v = (v << 1) | ((byte >> (7 - (pos & 7))) & 1)
            pos += 1
        self.pos = pos
        return v

    def ue(self):
        """Exp-Golomb беззнаковое. Считаем leading-zeros, потом info-биты.
        Run нулей капится лимитом — длинный run = бомба."""
        lz = 0
        cap = self.lim.max_eg_leading_zeros
        while True:
            self._need(1)
            byte = self.data[self.pos >> 3]
            bit = (byte >> (7 - (self.pos & 7))) & 1
            self.pos += 1
            if bit:
                break
            lz += 1
            if lz > cap:
                raise MalformedError(
                    "Exp-Golomb: %d leading zeros exceed the limit %d (bomb)" % (lz, cap))
        if lz == 0:
            return 0
        info = self.u(lz)
        return (1 << lz) - 1 + info

    def se(self):
        """Exp-Golomb знаковое: маппинг k → (-1)^(k+1)·⌈k/2⌉."""
        k = self.ue()
        if k & 1:
            return (k + 1) >> 1
        return -(k >> 1)

    def te(self, rng):
        """Truncated Exp-Golomb (te(v)) в диапазоне [0, rng]."""
        if rng == 1:
            return 1 - self.u1()
        return self.ue()

    def byte_aligned(self):
        return (self.pos & 7) == 0

    def more_rbsp_data(self):
        """Есть ли ещё значащие данные до rbsp_stop_one_bit + выравнивания.

        Ищем последний установленный бит в потоке (это stop-бит). Если текущая
        позиция строго до него — данные есть."""
        if self.pos >= self.nbits:
            return False
        # позиция последней единицы
        last = -1
        # быстро: идём по байтам с конца
        data = self.data
        nbytes = len(data)
        for bi in range(nbytes - 1, -1, -1):
            b = data[bi]
            if b:
                # позиция старшей установленной единицы в байте bi
                for k in range(8):
                    if (b >> k) & 1:
                        last = bi * 8 + (7 - k)
                        break
                break
        if last < 0:
            return False
        return self.pos < last


# ============================================================================
# NAL: типы, границы, AVCC-конфиг
# ============================================================================

class NalUnitType(Enum):
    UNSPECIFIED0 = 0
    SLICE_NON_IDR = 1          # VCL
    SLICE_PART_A = 2           # data partitioning — Unsupported
    SLICE_PART_B = 3
    SLICE_PART_C = 4
    SLICE_IDR = 5              # VCL
    SEI = 6
    SPS = 7
    PPS = 8
    AUD = 9
    END_SEQ = 10
    END_STREAM = 11
    FILLER = 12
    SPS_EXT = 13
    PREFIX = 14                # SVC/MVC prefix — Unsupported
    SUBSET_SPS = 15            # scalable/multiview — Unsupported
    DPS = 16
    SLICE_AUX = 19
    SLICE_EXT = 20             # SVC/MVC ext — Unsupported

    @classmethod
    def of(cls, n):
        try:
            return cls(n)
        except ValueError:
            return None


_VCL_TYPES = frozenset({1, 5})                     # обычный + IDR слайс
_UNSUPPORTED_NAL = frozenset({2, 3, 4, 14, 15, 20})  # партиции, SVC/MVC


@dataclass(frozen=True)
class Nal:
    """Один NAL-юнит: тип + ref_idc + сырой payload (EBSP, ДО деэмуляции)."""
    __slots__ = ("nal_ref_idc", "nal_unit_type", "ebsp")
    nal_ref_idc: int
    nal_unit_type: int
    ebsp: bytes

    def rbsp(self, homeo):
        """EBSP→RBSP. homeo ОБЯЗАТЕЛЕН: деэмуляция — это O(n) работа и
        аллокация, слой платит за себя сам."""
        return ebsp_to_rbsp(self.ebsp, homeo)

    @property
    def is_vcl(self):
        return self.nal_unit_type in _VCL_TYPES


def _iter_annexb(data, h, limits):
    """Итерируем NAL по Annex-B старт-кодам (00 00 01 / 00 00 00 01)."""
    n = len(data)
    i = 0
    # скан — предсказуемый ровный цикл известного размера. Списываем его вес
    # целиком наперёд одной грубой прикидкой и чекаем ОДИН раз, а сам байтовый
    # цикл бежит без проверок (его вес уже оплачен). Капля на байт убила бы скорость.
    h.tax(n, limits.byte_tax, "annexb-scan")
    # найти первый старт-код
    starts = []
    # сканируем позиции старт-кодов
    count = 0
    # Поиск стартовых кодов — встроенным bytes.find, а не питоновским циклом по
    # каждому байту. Семантика та же: после найденного кода поиск продолжается
    # с позиции за ним (i += 3), без перекрытий. Раньше скан 13 МБ демо-ролика
    # стоил ~0.6 с на машине исполнителя ДО первого кадра — задержка старта.
    find = getattr(data, "find", None)
    if find is None:                  # memoryview и прочее без .find
        data = bytes(data)
        find = data.find
    SC = b"\x00\x00\x01"
    while True:
        j = find(SC, i)
        if j < 0 or j + 2 >= n:
            break
        starts.append(j + 3)
        count += 1
        if count > limits.max_nal_units:
            raise LimitExceededError("too many NAL units (>%d)" % limits.max_nal_units)
        h.touch("nal")                # крупная операция: минимум 1 + упорство
        i = j + 3
    if not starts:
        return
    # границы payload: от starts[k] до начала следующего старт-кода (минус хвостовые 0)
    for k, s in enumerate(starts):
        if k + 1 < len(starts):
            # конец = позиция перед следующим старт-кодом; срезаем его 00(00)01
            nxt = starts[k + 1]
            e = nxt - 3
            # убрать ведущий 0 четырёхбайтного старт-кода и хвостовые нули
            while e > s and data[e - 1] == 0:
                e -= 1
        else:
            e = n
        if e <= s:
            continue
        yield from _emit_nal(data, s, e, h, limits)


def _emit_nal(data, s, e, h, limits):
    length = e - s
    if length < 1:
        return
    if length > limits.max_nal_bytes:
        raise LimitExceededError("NAL of %d B exceeds the limit %d" % (length, limits.max_nal_bytes))
    h.tax(length, limits.byte_tax, "nal-bytes")   # байт — атом, ≪1
    hdr = data[s]
    if hdr & 0x80:
        raise MalformedError("forbidden_zero_bit set in NAL header")
    nal_ref_idc = (hdr >> 5) & 0x03
    nal_type = hdr & 0x1f
    ebsp = bytes(data[s + 1:e])
    yield Nal(nal_ref_idc, nal_type, ebsp)




def parse_avcc(config, h=None, limits=DEFAULT):
    """Парс AVCDecoderConfigurationRecord (бокс avcC из MP4/MOV).

    Возвращает (sps_list, pps_list, length_size). SPS/PPS лежат вне потока."""
    if h is None:
        h = Homeostasis(limits)
    h.touch("parse_avcc")                # правило 1
    h.tax(len(config), limits.byte_tax, "avcc-bytes")
    if len(config) < 7:
        raise MalformedError("avcC too short")
    ver = config[0]
    if ver != 1:
        raise UnsupportedError("avcC version %d is not supported" % ver)
    length_size = (config[4] & 0x03) + 1
    num_sps = config[5] & 0x1f
    off = 6
    sps_list = []
    pps_list = []

    def _read_set(off, out):
        if off + 2 > len(config):
            raise MalformedError("avcC: truncated at parameter set length")
        ln = struct.unpack_from(">H", config, off)[0]
        off += 2
        if off + ln > len(config):
            raise MalformedError("avcC: parameter set past the end")
        nal = config[off:off + ln]
        off += ln
        if nal:
            hdr = nal[0]
            out.append(Nal((hdr >> 5) & 3, hdr & 0x1f, bytes(nal[1:])))
        h.touch("avcc-nal")
        return off

    for _ in range(num_sps):
        off = _read_set(off, sps_list)
    if off >= len(config):
        raise MalformedError("avcC: PPS count missing")
    num_pps = config[off]
    off += 1
    for _ in range(num_pps):
        off = _read_set(off, pps_list)
    return sps_list, pps_list, length_size


# ============================================================================
# SPS / PPS
# ============================================================================

# профили, у которых в SPS есть «high»-ветка (chroma/bit_depth/scaling)
_HIGH_PROFILES = frozenset({100, 110, 122, 244, 44, 83, 86, 118, 128,
                            138, 139, 134, 135})

_PROFILE_NAMES = {
    66: "Baseline", 77: "Main", 88: "Extended", 100: "High",
    110: "High 10", 122: "High 4:2:2", 244: "High 4:4:4 Predictive",
    44: "CAVLC 4:4:4", 83: "Scalable Baseline", 86: "Scalable High",
    118: "Multiview High", 128: "Stereo High", 138: "Multiview Depth High",
}


@dataclass(frozen=True)
class SPS:
    sps_id: int
    profile_idc: int
    level_idc: int
    constraint_flags: int
    chroma_format_idc: int
    bit_depth_luma: int
    bit_depth_chroma: int
    width_mbs: int
    height_map_units: int
    frame_mbs_only: int
    crop_left: int
    crop_right: int
    crop_top: int
    crop_bottom: int
    max_num_ref_frames: int
    poc_type: int
    log2_max_frame_num: int
    fps: float                 # из VUI timing_info; 0.0 если нет
    full_range: int            # video_full_range_flag; -1 если не задан
    matrix_coeffs: int         # -1 если не задан
    has_scaling_matrix: bool
    gaps_in_frame_num_allowed: int = 0
    log2_max_poc_lsb: int = 4          # для poc_type==0 (slice header)
    delta_poc_always_zero: int = 0     # для poc_type==1
    direct_8x8_inference: int = 1      # для B temporal/spatial direct геометрии
    scaling_mats: object = None        # dict{idx:матрица_в_растре} или None (flat)
    transform_bypass: int = 0          # qpprime_y_zero_transform_bypass_flag (lossless)
    # Точные значения для microvideo: частота дробью (29.97 = 30000/1001, не
    # float) и соотношение сторон точки (таблица E-1). 0 — не задано в VUI.
    fps_num: int = 0
    fps_den: int = 0
    sar_w: int = 0
    sar_h: int = 0
    # VUI bitstream_restriction (E.2.1); -1 — не задано в потоке.
    max_num_reorder_frames: int = -1
    max_dec_frame_buffering: int = -1

    @property
    def coded_width(self):
        return self.width_mbs * 16

    @property
    def coded_height(self):
        return self.height_map_units * 16 * (2 - self.frame_mbs_only)

    @property
    def crop_units(self):
        # 4:2:0 → (2, 2*(2-frame_mbs_only)); монохром(0) → (1, 2-..)
        if self.chroma_format_idc == 1:
            cx = 2
        elif self.chroma_format_idc == 2:
            cx = 2
        else:
            cx = 1
        cy = (2 - self.frame_mbs_only)
        if self.chroma_format_idc in (1,):
            cy *= 2
        return cx, cy

    @property
    def display_width(self):
        cx, _ = self.crop_units
        return self.coded_width - cx * (self.crop_left + self.crop_right)

    @property
    def display_height(self):
        _, cy = self.crop_units
        return self.coded_height - cy * (self.crop_top + self.crop_bottom)

    @property
    def profile_name(self):
        cf = self.constraint_flags
        set1 = (cf >> 6) & 1
        set3 = (cf >> 4) & 1
        set4 = (cf >> 3) & 1
        set5 = (cf >> 2) & 1
        p = self.profile_idc
        if p == 66 and set1:
            return "Constrained Baseline"
        if p == 100:
            if set4 and set5:
                return "Constrained High"
            if set4:
                return "Progressive High"
        if p == 110:
            if set3:
                return "High 10 Intra"
            if set4:
                return "Progressive High 10"
        return _PROFILE_NAMES.get(p, "profile %d" % p)


@dataclass(frozen=True)
class PPS:
    pps_id: int
    sps_id: int
    entropy_coding_mode: int   # 0 CAVLC, 1 CABAC
    num_slice_groups: int
    weighted_pred: int
    weighted_bipred_idc: int
    transform_8x8_mode: int
    deblock_control_present: int
    num_ref_idx_l0: int = 1      # num_ref_idx_l0_default_active_minus1 + 1
    num_ref_idx_l1: int = 1      # num_ref_idx_l1_default_active_minus1 + 1
    redundant_pic_cnt_present: int = 0
    pic_init_qp: int = 26
    bottom_field_poc_present: int = 0
    chroma_qp_offset: int = 0
    second_chroma_qp_offset: int = 0
    constrained_intra: int = 0
    pic_scaling_present: int = 0
    scaling_mats: object = None        # dict{idx:матрица} PPS-выведенные, или None
    sps_scaling_mats: object = None    # SPS-матрицы (fall-back база), или None


# ── Scaling matrices (High profile, 7.3.2.1.1.1 + Table 7-2/7-3/7-4) ──────
# Default-матрицы (Table 7-3/7-4), в РАСТРЕ. Значения предписаны стандартом
# (ITU-T H.264 Table 7-3 Default_4x4_Intra/Inter, Table 7-4 Default_8x8_*).
_DEFAULT_4x4_INTRA = (6, 13, 20, 28, 13, 20, 28, 32,
                      20, 28, 32, 37, 28, 32, 37, 42)
_DEFAULT_4x4_INTER = (10, 14, 20, 24, 14, 20, 24, 27,
                      20, 24, 27, 30, 24, 27, 30, 34)
_DEFAULT_8x8_INTRA = (
    6, 10, 13, 16, 18, 23, 25, 27, 10, 11, 16, 18, 23, 25, 27, 29,
    13, 16, 18, 23, 25, 27, 29, 31, 16, 18, 23, 25, 27, 29, 31, 33,
    18, 23, 25, 27, 29, 31, 33, 36, 23, 25, 27, 29, 31, 33, 36, 38,
    25, 27, 29, 31, 33, 36, 38, 40, 27, 29, 31, 33, 36, 38, 40, 42)
_DEFAULT_8x8_INTER = (
    9, 13, 15, 17, 19, 21, 22, 24, 13, 13, 17, 19, 21, 22, 24, 25,
    15, 17, 19, 21, 22, 24, 25, 27, 17, 19, 21, 22, 24, 25, 27, 28,
    19, 21, 22, 24, 25, 27, 28, 30, 21, 22, 24, 25, 27, 28, 30, 32,
    22, 24, 25, 27, 28, 30, 32, 33, 24, 25, 27, 28, 30, 32, 33, 35)
_FLAT_4x4 = (16,) * 16
_FLAT_8x8 = (16,) * 64

# zigzag4x4 (scan_idx → raster) — для дельта-цикла scaling_list 4x4.
_ZZ4 = (0, 1, 4, 8, 5, 2, 3, 6, 9, 12, 13, 10, 7, 11, 14, 15)

# zigzag8x8 (scan_idx → raster, row*8+col). Порядок обхода 8x8 из 8.5.6
# (Table 8-12, zig-zag scan для frame-кодирования), значения предписаны стандартом.
_ZIGZAG8_SCAN = (
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63)


# CAVLC 8x8 scan: суб-блок i8 коэф k (0..15) → raster-позиция _CAVLC8_SCAN[16*i8+k].
# Порядок из 8.5.6 (8x8 zig-zag), развёрнутый под CAVLC-интерливинг 4 суб-блоков
# по 16 коэффициентов. Наша idct8 row-major, поэтому таблица хранится
# в НЕтранспонированной форме (двойная транспозиция scan+idct сокращается).
_CAVLC8_SCAN = (
    0, 9, 17, 18, 12, 40, 27, 7, 35, 57, 29, 30, 58, 38, 53, 47,
    1, 2, 24, 11, 19, 48, 20, 14, 42, 50, 22, 37, 59, 31, 60, 55,
    8, 3, 32, 4, 26, 41, 13, 21, 49, 43, 15, 44, 52, 39, 61, 62,
    16, 10, 25, 5, 33, 34, 6, 28, 56, 36, 23, 51, 45, 46, 54, 63)


def _parse_scaling_list(br, size, default_mat, fallback_mat):
    """Прочитать один scaling_list. Возвращает матрицу в РАСТРЕ.
    size: 16 или 64. present-флаг читается СНАРУЖИ; сюда заходим при present=1.
    Дельта-цикл: nextScale=0 на j=0 → вся матрица = default;
    на j>0 → константный хвост. Записываем в скан-порядке."""
    zz = _ZZ4 if size == 16 else _ZIGZAG8_SCAN
    mat = [0] * size
    last = 8
    nxt = 8
    use_default = False
    for j in range(size):
        if nxt != 0:
            delta = br.se()
            nxt = (last + delta + 256) % 256
            if j == 0 and nxt == 0:
                use_default = True
                break
        val = last if nxt == 0 else nxt
        mat[zz[j]] = val
        last = val
    if use_default:
        return tuple(default_mat)
    return tuple(mat)


def _parse_scaling_matrices(br, chroma, is_sps, sps_mats, transform8x8):
    """Прочитать scaling_matrix (SPS или PPS) с fall-back (Table 7-2).
    Возвращает dict {список_idx: матрица_в_растре} для 4x4 (0..5) и 8x8 (6,7[,..]).

    fall-back:
      Правило A (SPS всегда; PPS если нет SPS-матриц): absent i∈{0,3,6,7}→Default,
        i∈{1,2,4,5}→предыдущий ВЫВЕДЕННЫЙ (i-1) каскадом.
      Правило B (PPS когда sps_mats задан): i∈{0,3,6,7}→одноимённый SPS-список.
    sps_mats: dict SPS-матриц (для правила B в PPS) или None.
    """
    fallback_sps = (not is_sps) and (sps_mats is not None)
    # опорные fall-back для «первых в группе» (Y-списки):
    #   [0]=4x4 IntraY, [1]=4x4 InterY, [2]=8x8 IntraY, [3]=8x8 InterY
    if fallback_sps:
        fb = (sps_mats[0], sps_mats[3], sps_mats[6], sps_mats[7])
    else:
        fb = (_DEFAULT_4x4_INTRA, _DEFAULT_4x4_INTER,
              _DEFAULT_8x8_INTRA, _DEFAULT_8x8_INTER)

    mats = {}
    # default для каждого 4x4-списка (по типу intra/inter):
    dflt4 = (_DEFAULT_4x4_INTRA, _DEFAULT_4x4_INTRA, _DEFAULT_4x4_INTRA,
             _DEFAULT_4x4_INTER, _DEFAULT_4x4_INTER, _DEFAULT_4x4_INTER)
    # число 8x8-списков: 4:2:0 → 2 (Intra Y, Inter Y); 4:4:4 → 6
    n8 = 2 if chroma != 3 else 6

    def derive(i, size, default_for_i, fallback_for_i):
        present = br.u1()
        if present:
            mats[i] = _parse_scaling_list(br, size, default_for_i, fallback_for_i)
        else:
            mats[i] = fallback_for_i

    # 4x4-списки 0..5: каскад по выведенным
    derive(0, 16, _DEFAULT_4x4_INTRA, fb[0])            # Intra Y
    derive(1, 16, _DEFAULT_4x4_INTRA, mats[0])          # Intra Cb (предыдущий=0)
    derive(2, 16, _DEFAULT_4x4_INTRA, mats[1])          # Intra Cr (предыдущий=1)
    derive(3, 16, _DEFAULT_4x4_INTER, fb[1])            # Inter Y
    derive(4, 16, _DEFAULT_4x4_INTER, mats[3])          # Inter Cb (предыдущий=3)
    derive(5, 16, _DEFAULT_4x4_INTER, mats[4])          # Inter Cr (предыдущий=4)

    # 8x8-списки: SPS всегда; PPS только при transform_8x8_mode
    if is_sps or transform8x8:
        derive(6, 64, _DEFAULT_8x8_INTRA, fb[2])        # Intra Y
        derive(7, 64, _DEFAULT_8x8_INTER, fb[3])        # Inter Y
        if chroma == 3:                                 # 4:4:4: +Cb/Cr 8x8
            derive(8, 64, _DEFAULT_8x8_INTRA, mats[6])
            derive(9, 64, _DEFAULT_8x8_INTER, mats[7])
            derive(10, 64, _DEFAULT_8x8_INTRA, mats[8])
            derive(11, 64, _DEFAULT_8x8_INTER, mats[9])
    return mats


# Таблица E-1: aspect_ratio_idc -> соотношение сторон точки (1..16).
_SAR_TABLE = [(0, 0), (1, 1), (12, 11), (10, 11), (16, 11), (40, 33), (24, 11), (20, 11),
              (32, 11), (80, 33), (18, 11), (15, 11), (64, 33), (160, 99), (4, 3), (3, 2), (2, 1)]


def _parse_vui(br, h):
    """VUI — частично: до timing_info + цветовых полей включительно (для probe).

    Дальше (HRD и пр.) не читаем: VUI идёт последним в SPS, ничего за ним мы не
    парсим, так что desync невозможен."""
    fps = 0.0
    full_range = -1
    matrix = -1
    sar = (0, 0)
    fps_frac = (0, 0)
    if br.u1():                                  # aspect_ratio_info_present
        idc = br.u(8)
        if idc == 255:                           # Extended_SAR
            sar = (br.u(16), br.u(16))
        elif 0 < idc < len(_SAR_TABLE):
            sar = _SAR_TABLE[idc]
    if br.u1():                                  # overscan_info_present
        br.u1()
    if br.u1():                                  # video_signal_type_present
        br.u(3)                                  # video_format
        full_range = br.u1()                     # video_full_range_flag
        if br.u1():                              # colour_description_present
            br.u(8)                              # colour_primaries
            br.u(8)                              # transfer_characteristics
            matrix = br.u(8)                     # matrix_coefficients
    if br.u1():                                  # chroma_loc_info_present
        br.ue(); br.ue()
    if br.u1():                                  # timing_info_present
        num_units = br.u(32)
        time_scale = br.u(32)
        br.u1()                                  # fixed_frame_rate_flag
        if num_units > 0:
            fps = time_scale / (2.0 * num_units)
            fps_frac = (time_scale, 2 * num_units)
    reorder = _parse_vui_restriction(br)
    return fps, full_range, matrix, sar, fps_frac, reorder


def _parse_hrd(br):
    """hrd_parameters (E.1.2): только пропустить. cpb_cnt_minus1 по стандарту
    не больше 31 — больше значит битый VUI."""
    cpb_cnt = br.ue() + 1
    if cpb_cnt > 32:
        raise MalformedError("hrd: cpb_cnt %d exceeds 32" % cpb_cnt)
    br.u(4); br.u(4)                             # bit_rate_scale, cpb_size_scale
    for _ in range(cpb_cnt):
        br.ue(); br.ue(); br.u1()                # bit_rate, cpb_size, cbr_flag
    br.u(5); br.u(5); br.u(5); br.u(5)           # длины полей задержек


def _parse_vui_restriction(br):
    """Хвост VUI до bitstream_restriction: (max_num_reorder_frames,
    max_dec_frame_buffering) или (-1, -1). Хвост VUI нужен только для глубины
    перестановки в порядок показа: битый или обрезанный хвост — значит «не
    задано» (тогда глубина берётся из уровня), а не отказ в декоде."""
    try:
        nal_hrd = br.u1()
        if nal_hrd:
            _parse_hrd(br)
        vcl_hrd = br.u1()
        if vcl_hrd:
            _parse_hrd(br)
        if nal_hrd or vcl_hrd:
            br.u1()                              # low_delay_hrd_flag
        br.u1()                                  # pic_struct_present_flag
        if not br.u1():                          # bitstream_restriction_flag
            return (-1, -1)
        br.u1()                                  # motion_vectors_over_pic_boundaries
        br.ue(); br.ue(); br.ue(); br.ue()       # max_bytes/bits, log2_max_mv_length x2
        reorder = br.ue()
        buffering = br.ue()
    except MalformedError:
        return (-1, -1)
    if reorder > 16 or buffering > 16 or reorder > buffering:
        return (-1, -1)                          # вне E.2.1 — не верим
    return (reorder, buffering)


# Таблица A-1: MaxDpbMbs по level_idc (уровень 1b — level_idc 11 с флагом
# constraint_set3 или level_idc 9; ему тот же предел, что уровню 1).
_MAX_DPB_MBS = {9: 396, 10: 396, 11: 900, 12: 2376, 13: 2376, 20: 2376, 21: 4752,
                22: 8100, 30: 8100, 31: 18000, 32: 20480, 40: 32768, 41: 32768,
                42: 34816, 50: 110400, 51: 184320, 52: 184320, 60: 696320,
                61: 696320, 62: 696320}


def reorder_depth(sps):
    """Сколько кадров декодер может держать до выдачи в порядке показа.

    max_num_reorder_frames из VUI, если поток его задал; иначе размер DPB по
    уровню (A.3.1, MaxDpbFrames = MaxDpbMbs / размер кадра, не больше 16) — так
    ведёт себя декодер стандарта, выдающий кадры при заполнении DPB. Поток без
    перестановки (POC = 2 * frame_num, poc_type 2) — ноль."""
    if sps.max_num_reorder_frames >= 0:
        return sps.max_num_reorder_frames
    if sps.poc_type == 2:
        return 0
    mbs = _MAX_DPB_MBS.get(sps.level_idc)
    if mbs is None:
        return 16
    frame_mbs = max(sps.width_mbs * sps.height_map_units * (2 - sps.frame_mbs_only), 1)
    return max(1, min(16, mbs // frame_mbs))


def parse_sps(rbsp, h, limits=DEFAULT):
    """Парс SPS из RBSP. Ранний отказ на экзотике."""
    br = BitReader(rbsp, limits)
    profile_idc = br.u(8)
    constraint = br.u(8)
    level_idc = br.u(8)
    sps_id = br.ue()
    h.fear_bits(sps_id)
    if sps_id > 31:
        raise MalformedError("seq_parameter_set_id out of range")

    chroma = 1
    bd_luma = 8
    bd_chroma = 8
    has_sm = False
    sps_scaling_mats = None
    transform_bypass = 0
    if profile_idc in _HIGH_PROFILES:
        chroma = br.ue()
        if chroma == 3:
            br.u1()                              # separate_colour_plane_flag
        bd_luma = br.ue() + 8
        bd_chroma = br.ue() + 8
        transform_bypass = br.u1()               # qpprime_y_zero_transform_bypass
        if br.u1():                              # seq_scaling_matrix_present
            has_sm = True
            # SPS всегда включает 8x8-списки (transform8x8=True для SPS).
            sps_scaling_mats = _parse_scaling_matrices(
                br, chroma, is_sps=True, sps_mats=None, transform8x8=True)

    # --- ранний детектор неподдержанного ---
    if chroma != 1:
        raise UnsupportedError(
            "chroma_format_idc=%d (only 4:2:0 is supported)" % chroma)
    if bd_luma != 8 or bd_chroma != 8:
        raise UnsupportedError(
            "bit depth %d/%d (only 8 is supported)" % (bd_luma, bd_chroma))

    log2_max_frame_num = br.ue() + 4
    h.fear_bits(log2_max_frame_num)
    poc_type = br.ue()
    log2_max_poc_lsb = 4
    delta_poc_always_zero = 0
    if poc_type > 2:
        raise MalformedError("pic_order_cnt_type=%d" % poc_type)
    if poc_type == 0:
        log2_max_poc_lsb = br.ue() + 4       # log2_max_pic_order_cnt_lsb_minus4
    elif poc_type == 1:
        delta_poc_always_zero = br.u1()      # delta_pic_order_always_zero
        br.se(); br.se()
        n = br.ue()
        h.fear_bits(n)
        if n > limits.max_poc_cycle:
            raise LimitExceededError(
                "num_ref_frames_in_pic_order_cnt_cycle=%d > %d" % (n, limits.max_poc_cycle))
        for _ in range(n):
            br.se()
            h.touch("sps-poc-cycle")

    max_ref = br.ue()
    h.fear_bits(max_ref)
    if max_ref > limits.max_ref_frames:
        raise LimitExceededError("max_num_ref_frames=%d > %d" % (max_ref, limits.max_ref_frames))
    gaps_allowed = br.u1()                       # gaps_in_frame_num_value_allowed_flag

    w_mbs = br.ue() + 1
    h.fear_bits(w_mbs)
    hu = br.ue() + 1
    h.fear_bits(hu)
    frame_mbs_only = br.u1()
    if not frame_mbs_only:
        raise UnsupportedError("interlaced coding (frame_mbs_only_flag=0) is not supported")
    direct_8x8_inference = br.u1()               # direct_8x8_inference_flag (для B direct)

    height_mbs = hu * (2 - frame_mbs_only)
    h.fear_dims(w_mbs * 16, height_mbs * 16)
    total_mbs = w_mbs * height_mbs
    if w_mbs * 16 > limits.max_width or height_mbs * 16 > limits.max_height:
        raise LimitExceededError(
            "size %dx%d exceeds the limit" % (w_mbs * 16, height_mbs * 16))
    if total_mbs > limits.max_mbs:
        raise LimitExceededError("too many macroblocks")

    cl = cr = ct = cb = 0
    if br.u1():                                  # frame_cropping_flag
        cl = br.ue(); cr = br.ue(); ct = br.ue(); cb = br.ue()
        for v in (cl, cr, ct, cb):
            h.fear_bits(v)

    fps = 0.0
    full_range = -1
    matrix = -1
    sar = (0, 0)
    fps_frac = (0, 0)
    reorder = (-1, -1)
    if br.u1():                                  # vui_parameters_present
        fps, full_range, matrix, sar, fps_frac, reorder = _parse_vui(br, h)

    return SPS(
        sps_id=sps_id, profile_idc=profile_idc, level_idc=level_idc,
        constraint_flags=constraint, chroma_format_idc=chroma,
        bit_depth_luma=bd_luma, bit_depth_chroma=bd_chroma,
        width_mbs=w_mbs, height_map_units=hu, frame_mbs_only=frame_mbs_only,
        crop_left=cl, crop_right=cr, crop_top=ct, crop_bottom=cb,
        max_num_ref_frames=max_ref, poc_type=poc_type,
        log2_max_frame_num=log2_max_frame_num, fps=fps,
        full_range=full_range, matrix_coeffs=matrix, has_scaling_matrix=has_sm,
        log2_max_poc_lsb=log2_max_poc_lsb, gaps_in_frame_num_allowed=gaps_allowed, delta_poc_always_zero=delta_poc_always_zero,
        direct_8x8_inference=direct_8x8_inference, scaling_mats=sps_scaling_mats,
        transform_bypass=transform_bypass,
        fps_num=fps_frac[0], fps_den=fps_frac[1], sar_w=sar[0], sar_h=sar[1],
        max_num_reorder_frames=reorder[0], max_dec_frame_buffering=reorder[1])


def parse_pps(rbsp, h, limits=DEFAULT, chroma_format_idc=1, sps_scaling_mats=None):
    """Парс PPS из RBSP. Ранний отказ на FMO.
    sps_scaling_mats: матрицы из SPS (для fall-back правила B в PPS)."""
    br = BitReader(rbsp, limits)
    pps_id = br.ue()
    h.fear_bits(pps_id)
    sps_id = br.ue()
    h.fear_bits(sps_id)
    if pps_id > 255 or sps_id > 31:
        raise MalformedError("pps/sps id out of range")
    entropy = br.u1()
    bottom_field_poc = br.u1()                   # bottom_field_pic_order_in_frame_present
    num_slice_groups = br.ue() + 1
    if num_slice_groups > 1:
        raise UnsupportedError(
            "num_slice_groups=%d (FMO/ASO is not supported)" % num_slice_groups)
    num_ref_l0 = br.ue() + 1                     # num_ref_idx_l0_default_active_minus1
    num_ref_l1 = br.ue() + 1                     # num_ref_idx_l1_default_active_minus1
    h.fear_bits(num_ref_l0)
    weighted_pred = br.u1()
    weighted_bipred = br.u(2)
    pic_init_qp = br.se() + 26                    # pic_init_qp_minus26
    br.se()                                      # pic_init_qs_minus26
    chroma_qp_offset = br.se()                    # chroma_qp_index_offset
    deblock_present = br.u1()                    # deblocking_filter_control_present
    constrained_intra = br.u1()                  # constrained_intra_pred_flag
    redundant_present = br.u1()                  # redundant_pic_cnt_present_flag

    transform_8x8 = 0
    pic_scaling_present = 0
    pps_scaling_mats = None
    second_chroma_qp_offset = chroma_qp_offset
    if br.more_rbsp_data():
        transform_8x8 = br.u1()
        pic_scaling_present = br.u1()            # pic_scaling_matrix_present
        if pic_scaling_present:
            pps_scaling_mats = _parse_scaling_matrices(
                br, chroma_format_idc, is_sps=False,
                sps_mats=sps_scaling_mats, transform8x8=transform_8x8)
        second_chroma_qp_offset = br.se()        # second_chroma_qp_index_offset

    return PPS(
        pps_id=pps_id, sps_id=sps_id, entropy_coding_mode=entropy,
        num_slice_groups=num_slice_groups, weighted_pred=weighted_pred,
        weighted_bipred_idc=weighted_bipred, transform_8x8_mode=transform_8x8,
        deblock_control_present=deblock_present, pic_init_qp=pic_init_qp,
        bottom_field_poc_present=bottom_field_poc, chroma_qp_offset=chroma_qp_offset,
        second_chroma_qp_offset=second_chroma_qp_offset,
        constrained_intra=constrained_intra, pic_scaling_present=pic_scaling_present,
        num_ref_idx_l0=num_ref_l0, num_ref_idx_l1=num_ref_l1,
        redundant_pic_cnt_present=redundant_present,
        scaling_mats=pps_scaling_mats, sps_scaling_mats=sps_scaling_mats)


# ============================================================================
# probe: метаданные без пикселей
# ============================================================================

@dataclass(frozen=True)
class H264Info:
    """Результат probe(): что внутри потока, без декода пикселей."""
    container: str               # 'annexb' | 'avcc'
    width: int                   # отображаемый (с учётом кропа)
    height: int
    coded_width: int
    coded_height: int
    profile: str
    profile_idc: int
    level: float                 # level_idc/10
    chroma: str                  # '4:2:0'
    bit_depth: int
    entropy: str                 # 'CABAC' | 'CAVLC' | 'unknown'
    fps: float                   # 0.0 если не задан в VUI
    num_ref_frames: int
    frame_count: int             # приблизительно (число picture-стартов); -1 если н/д
    slice_count: int
    has_sps: bool
    has_pps: bool
    supported: bool              # пройдёт ли декод (по признакам из заголовков)
    note: str                    # пояснение если supported=False / приблизительности


def sniff(data, limits=DEFAULT, *, homeo=None):
    """Грубо распознать обрамление: Annex-B vs AVCC vs не H.264.

    Возвращает 'h264-annexb' | 'h264-avcc' | None. Без полного парса.

    Списывает единицу серотонина ДО всякой работы, даже когда решение
    — «тут нечего делать». Страшно не само распознавание: страшно, что тебя
    ПОПРОСИЛИ. Если ничегонеделание бесплатно, наплыв из миллионов пустых запросов
    проходит мимо чутья незамеченным. homeo — протянуть общее существо задачи;
    без него заводится своё.
    """
    h = homeo if homeo is not None else Homeostasis(limits)
    h.touch("sniff")                     # ПЕРЕД операцией, до любых расчётов
    if not data or len(data) < 5:
        return None
    b = data
    # Annex-B: где-то в начале старт-код 00 00 01 / 00 00 00 01
    head = b[:64]
    for i in range(len(head) - 3):
        if head[i] == 0 and head[i + 1] == 0:
            if head[i + 2] == 1 or (head[i + 2] == 0 and i + 3 < len(head) and head[i + 3] == 1):
                return "h264-annexb"
    # AVCC-конфиг (avcC): version=1, profile, compat, level, 0xFF|lenSize, 0xE0|numSPS
    if b[0] == 1 and (b[4] & 0xfc) == 0xfc and (b[5] & 0xe0) == 0xe0:
        nsps = b[5] & 0x1f
        if nsps >= 1:
            return "h264-avcc"
    return None


def _first_mb_in_slice(rbsp, limits):
    """Дёшево: прочитать first_mb_in_slice (первый ue) из slice header."""
    try:
        return BitReader(rbsp, limits).ue()
    except H264Error:
        return -1


def probe(data, limits=DEFAULT, *, homeo=None, multiplier=1.0):
    """Осмотреть H.264-поток: размеры, профиль, fps, энтропийку — без пикселей.

    Принимает Annex-B (.h264) или AVCC-конфиг (avcC из контейнера). Для полного
    AVCC-потока (конфиг + access units) используйте контейнерную либу, которая
    отдаст конфиг и юниты отдельно."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise _MvArgumentError("probe() expects a bytes-like object")
    data = bytes(data)
    if len(data) > limits.max_input_bytes:
        raise LimitExceededError("input of %d B exceeds the limit" % len(data))
    h = homeo if homeo is not None else Homeostasis(limits, multiplier=multiplier)
    h.touch("probe")                     # правило 1: вход в API стоит единицу

    kind = sniff(data, limits, homeo=h)  # одно существо, протянутое насквозь
    if kind is None:
        raise UnsupportedError("not H.264 (neither Annex-B nor avcC)")

    sps = None
    pps = None
    frame_count = 0
    slice_count = 0

    if kind == "h264-avcc":
        sps_nals, pps_nals, _ = parse_avcc(data, h, limits)
        for nal in sps_nals:
            if nal.nal_unit_type == 7 and sps is None:
                sps = parse_sps(nal.rbsp(h), h, limits)
        for nal in pps_nals:
            if nal.nal_unit_type == 8 and pps is None:
                cfi = sps.chroma_format_idc if sps else 1
                pps = parse_pps(nal.rbsp(h), h, limits, cfi,
                            sps.scaling_mats if sps else None)
        frame_count = -1                         # без потока кадров не сосчитать
        container = "avcc"
    else:
        container = "annexb"
        for nal in _iter_annexb(data, h, limits):
            t = nal.nal_unit_type
            if t in _UNSUPPORTED_NAL:
                # запомним, но не валим весь probe — отметим в note ниже
                continue
            if t == 7 and sps is None:
                sps = parse_sps(nal.rbsp(h), h, limits)
            elif t == 8 and pps is None:
                cfi = sps.chroma_format_idc if sps else 1
                pps = parse_pps(nal.rbsp(h), h, limits, cfi,
                            sps.scaling_mats if sps else None)
            elif nal.is_vcl:
                slice_count += 1
                if _first_mb_in_slice(nal.rbsp(h), limits) == 0:
                    frame_count += 1
        if slice_count == 0:
            frame_count = -1

    if sps is None:
        raise MalformedError("no SPS: the stream cannot be described")

    entropy = "unknown"
    if pps is not None:
        entropy = "CABAC" if pps.entropy_coding_mode else "CAVLC"

    # Поддерживаемость. SPS/PPS-парсинг уже отсёк экзотику вне класса через
    # UnsupportedError (не-4:2:0, не-8-бит, интерлейс, data-partitioning, SVC/MVC).
    # Если дошли сюда — базовый класс (Baseline/Main/High, CAVLC+CABAC, I/P/B,
    # включая transform_8x8) поддержан и декодируется bit-exact.
    supported = True
    note = ""
    if pps is None:
        note = "no PPS in this fragment (entropy coding unknown)"

    return H264Info(
        container=container,
        width=sps.display_width, height=sps.display_height,
        coded_width=sps.coded_width, coded_height=sps.coded_height,
        profile=sps.profile_name, profile_idc=sps.profile_idc,
        level=sps.level_idc / 10.0, chroma="4:2:0",
        bit_depth=sps.bit_depth_luma, entropy=entropy, fps=sps.fps,
        num_ref_frames=sps.max_num_ref_frames,
        frame_count=frame_count, slice_count=slice_count,
        has_sps=True, has_pps=pps is not None,
        supported=supported, note=note)


# ==========================================================================
# ===== CAVLC-энтропия, трансформ/квант (бывш. h264core) =====
# ==========================================================================

# ============================================================================
# Скан и таблицы квантования
# ============================================================================

# зиг-заг 4x4: scan-позиция -> растровый индекс (0..15, row-major)
ZIGZAG4 = (0, 1, 4, 8, 5, 2, 3, 6, 9, 12, 13, 10, 7, 11, 14, 15)

# То же, но со СДВИГОМ на позицию: для блоков, у которых постоянная
# составляющая разобрана отдельно и в блоке лежат только 15 переменных.
# Разборщик отдаёт их позициями 0..14, а в растре они начинаются с первой.
_Z_AC = ZIGZAG4[1:]

# Постоянные составляющие цветности (4 штуки) идут БЕЗ переупорядочивания:
# преобразование Адамара 2x2 берёт их в порядке разбора.
_Z_DC2 = (0, 1, 2, 3)

# normAdjust4x4[m][class], class: 0={(0,0),(0,2),(2,0),(2,2)} 1={(1,1),(1,3),(3,1),(3,3)} 2=иначе
_V4 = ((10, 16, 13), (11, 18, 14), (13, 20, 16),
       (14, 23, 18), (16, 25, 20), (18, 29, 23))

def _pos_class(i, j):
    if (i & 1) == 0 and (j & 1) == 0:
        return 0
    if (i & 1) == 1 and (j & 1) == 1:
        return 1
    return 2

# LevelScale4x4 (редакция 2005+): weightScale * normAdjust. Flat weightScale=16
# (Main/Baseline/High без scaling matrices) → бит-в-бит со старым 16*normAdjust.
_FLAT16 = (16,) * 16

def _build_levelscale4(weight):
    """LevelScale4x4[m][i*4+j] = weight[i*4+j] * normAdjust4x4[m][class(i,j)].
    weight — 16 элементов в РАСТРЕ (i*4+j)."""
    return tuple(
        tuple(weight[i * 4 + j] * _V4[m][_pos_class(i, j)]
              for i in range(4) for j in range(4))
        for m in range(6)
    )  # [m][i*4+j], i=row, j=col

# Дефолтный (flat) LevelScale — пока scaling matrices не заданы. Идентичен
# прежнему 16*normAdjust (бит-в-бит с Main).
_LEVELSCALE4 = _build_levelscale4(_FLAT16)

# QPc из QPi (Table 8-15), для QPi>=30
_QPC_TAB = (29, 30, 31, 32, 32, 33, 34, 34, 35, 35, 36, 36, 37, 37, 37,
            38, 38, 38, 39, 39, 39, 39)

def qpc_from_qpi(qpi):
    if qpi < 30:
        return qpi
    if qpi > 51:
        qpi = 51
    return _QPC_TAB[qpi - 30]


def dequant_4x4(coeffs, qp, has_dc_external, ls_tab=None):
    """coeffs: список 16 (row-major i*4+j) уровней в РАСТРЕ. Возвращает d[16].
    has_dc_external=True → позиция (0,0) будет заполнена извне (DC от Hadamard).
    ls_tab: предпосчитанный LevelScale4x4[6][16] активного scaling-списка;
    None → flat (_LEVELSCALE4), бит-в-бит с Main/без матриц."""
    m = qp % 6
    s = qp // 6
    ls = (_LEVELSCALE4 if ls_tab is None else ls_tab)[m]
    out = [0] * 16
    for idx in range(16):
        if idx == 0 and has_dc_external:
            continue
        c = coeffs[idx]
        if c == 0:
            continue
        if s >= 4:
            out[idx] = (c * ls[idx]) << (s - 4)
        else:
            out[idx] = (c * ls[idx] + (1 << (3 - s))) >> (4 - s)
    return out


def idct_4x4(d):
    """Обратный целочисленный 4x4 трансформ H.264. d[16] row-major → r[16]."""
    tmp = [0] * 16
    # строки
    for i in range(4):
        o = i * 4
        d0, d1, d2, d3 = d[o], d[o + 1], d[o + 2], d[o + 3]
        e0 = d0 + d2
        e1 = d0 - d2
        e2 = (d1 >> 1) - d3
        e3 = d1 + (d3 >> 1)
        tmp[o] = e0 + e3
        tmp[o + 1] = e1 + e2
        tmp[o + 2] = e1 - e2
        tmp[o + 3] = e0 - e3
    # столбцы
    r = [0] * 16
    for j in range(4):
        f0 = tmp[j]
        f1 = tmp[4 + j]
        f2 = tmp[8 + j]
        f3 = tmp[12 + j]
        g0 = f0 + f2
        g1 = f0 - f2
        g2 = (f1 >> 1) - f3
        g3 = f1 + (f3 >> 1)
        r[j] = (g0 + g3 + 32) >> 6
        r[4 + j] = (g1 + g2 + 32) >> 6
        r[8 + j] = (g1 - g2 + 32) >> 6
        r[12 + j] = (g0 - g3 + 32) >> 6
    return r


# ── 8x8 трансформа (High profile, FRExt) ───────────────────────────────────
# normAdjust8x8: m-таблица LevelScale8x8, 6 позиционных классов.
# Значения предписаны стандартом.
_V8_INIT = ((20, 18, 32, 19, 25, 24), (22, 19, 35, 21, 28, 26),
            (26, 23, 42, 24, 33, 31), (28, 25, 45, 26, 35, 33),
            (32, 28, 51, 30, 40, 38), (36, 32, 58, 34, 46, 43))
_V8_SCAN = (0, 3, 4, 3, 3, 1, 5, 1, 4, 5, 2, 5, 3, 1, 5, 1)  # класс по (i%4,j%4)


def _class8(i, j):
    """Позиционный класс 8x8 (0..5) по (i,j) для normAdjust8x8."""
    x = i * 8 + j
    return _V8_SCAN[((x >> 1) & 12) | (x & 3)]


# normAdjust8x8[m][i*8+j] (row-major). Симметрична (B2 → транспонирование не нужно).
_NORMADJ8 = tuple(
    tuple(_V8_INIT[m][_class8(i, j)] for i in range(8) for j in range(8))
    for m in range(6)
)

_FLAT64 = (16,) * 64


def _build_levelscale8(weight):
    """LevelScale8x8[m][i*8+j] = weight[i*8+j] * normAdjust8x8[m][class(i,j)]. weight — 64 элемента в РАСТРЕ. Flat weight=16 → базовый случай."""
    return tuple(
        tuple(weight[k] * _NORMADJ8[m][k] for k in range(64))
        for m in range(6)
    )


# Дефолтный (flat) LevelScale8x8 — пока scaling matrices 8x8 не заданы.
_LEVELSCALE8 = _build_levelscale8(_FLAT64)


def dequant_8x8(coeffs, qp, ls_tab=None):
    """Деквант 8x8:
      d = ((c * LevelScale8x8[qP%6][k]) << (qP//6) + 32) >> 6
    coeffs: 64 уровня в РАСТРЕ (i*8+j). ls_tab: LevelScale8x8[6][64] или None(flat).
    Первый (+32)>>6 из двух раундов нормировки (второй — в idct_8x8)."""
    m = qp % 6
    s = qp // 6
    ls = (_LEVELSCALE8 if ls_tab is None else ls_tab)[m]
    out = [0] * 64
    for k in range(64):
        c = coeffs[k]
        if c == 0:
            continue
        out[k] = (((c * ls[k]) << s) + 32) >> 6
    return out


def _idct8_1d(p):
    """1D обратная 8-точечная трансформа.
    p[0..7] → o[0..7]. Без сдвигов (нормировка — финальным >>6 снаружи).
    Сдвиги >>1/>>2 арифметические на знаковых (Python floor = арифм. сдвиг)."""
    p0, p1, p2, p3, p4, p5, p6, p7 = p
    # чётная половина
    a0 = p0 + p4
    a1 = p0 - p4
    a2 = p6 - (p2 >> 1)
    a3 = p2 + (p6 >> 1)
    b0 = a0 + a3
    b2 = a1 - a2
    b4 = a1 + a2
    b6 = a0 - a3
    # нечётная половина
    c0 = -p3 + p5 - p7 - (p7 >> 1)
    c1 = p1 + p7 - p3 - (p3 >> 1)
    c2 = -p1 + p7 + p5 + (p5 >> 1)
    c3 = p3 + p5 + p1 + (p1 >> 1)
    b1 = c0 + (c3 >> 2)
    b3 = c1 + (c2 >> 2)
    b5 = c2 - (c1 >> 2)
    b7 = c3 - (c0 >> 2)
    return (b0 + b7, b2 - b5, b4 + b3, b6 + b1,
            b6 - b1, b4 - b3, b2 + b5, b0 - b7)


def idct_8x8(d):
    """Обратный 8x8 трансформ H.264. d[64] row-major → r[64].
    Порядок: строки, затем столбцы. Один финальный (x+32)>>6."""
    tmp = [0] * 64
    # строки
    for i in range(8):
        o = i * 8
        row = _idct8_1d(d[o:o + 8])
        for j in range(8):
            tmp[o + j] = row[j]
    # столбцы + финальная нормировка
    r = [0] * 64
    for j in range(8):
        col = _idct8_1d((tmp[j], tmp[8 + j], tmp[16 + j], tmp[24 + j],
                         tmp[32 + j], tmp[40 + j], tmp[48 + j], tmp[56 + j]))
        for i in range(8):
            r[i * 8 + j] = (col[i] + 32) >> 6
    return r


def hadamard_4x4_dc(dc, qp, ls_tab=None):
    """Обратный Hadamard 4x4 для luma DC (I_16x16) + масштаб. dc[16] row-major.
    ls_tab: LevelScale4x4[6][16] активного luma scaling-списка; None → flat."""
    tmp = [0] * 16
    for i in range(4):
        o = i * 4
        a0, a1, a2, a3 = dc[o], dc[o + 1], dc[o + 2], dc[o + 3]
        e0 = a0 + a2
        e1 = a0 - a2
        e2 = a1 - a3
        e3 = a1 + a3
        tmp[o] = e0 + e3
        tmp[o + 1] = e1 + e2
        tmp[o + 2] = e1 - e2
        tmp[o + 3] = e0 - e3
    f = [0] * 16
    for j in range(4):
        a0 = tmp[j]; a1 = tmp[4 + j]; a2 = tmp[8 + j]; a3 = tmp[12 + j]
        e0 = a0 + a2
        e1 = a0 - a2
        e2 = a1 - a3
        e3 = a1 + a3
        f[j] = e0 + e3
        f[4 + j] = e1 + e2
        f[8 + j] = e1 - e2
        f[12 + j] = e0 - e3
    # масштаб DC (8.5.10)
    m = qp % 6
    s = qp // 6
    ls00 = (_LEVELSCALE4 if ls_tab is None else ls_tab)[m][0]
    out = [0] * 16
    if s >= 6:
        sh = s - 6
        for k in range(16):
            out[k] = (f[k] * ls00) << sh
    else:
        add = 1 << (5 - s)
        sh = 6 - s
        for k in range(16):
            out[k] = (f[k] * ls00 + add) >> sh
    return out


def hadamard_2x2_chroma_dc(dc, qp, ls_tab=None):
    """Обратный 2x2 Hadamard для chroma DC + масштаб. dc[4]: [a b c d] row-major.
    ls_tab: LevelScale4x4[6][16] активного chroma scaling-списка; None → flat.
    DC использует элемент [m][0] (позиция (0,0) матрицы)."""
    a, b, c, d = dc
    e0 = a + b
    e1 = a - b
    e2 = c + d
    e3 = c - d
    f = [e0 + e2, e1 + e3, e0 - e2, e1 - e3]
    m = qp % 6
    s = qp // 6
    ls00 = (_LEVELSCALE4 if ls_tab is None else ls_tab)[m][0]
    out = [0] * 4
    for k in range(4):
        out[k] = ((f[k] * ls00) << s) >> 5
    return out


# ============================================================================
# CAVLC: coeff_token / level / total_zeros / run_before
# ============================================================================

def _mk(table):
    """Из {(bitstr):(a,b)} строим {(len,val):(a,b)} для быстрого декода."""
    d = {}
    for bits, val in table.items():
        d[(len(bits), int(bits, 2))] = val
    return d

def _read_vlc(br, table, maxlen):
    """Читаем биты пока (len,val) не совпадёт с таблицей. table = {(len,val):payload}."""
    v = 0
    for L in range(1, maxlen + 1):
        v = (v << 1) | br.u1()
        pv = table.get((L, v))
        if pv is not None:
            return pv
    raise MalformedError("VLC: code not found (len>%d)" % maxlen)


# coeff_token, столбец 0<=nC<2. payload=(TotalCoeff, TrailingOnes)
_CT_0 = _mk({
    "1": (0, 0),
    "000101": (1, 0), "01": (1, 1),
    "00000111": (2, 0), "000100": (2, 1), "001": (2, 2),
    "000000111": (3, 0), "00000110": (3, 1), "0000101": (3, 2), "00011": (3, 3),
    "0000000111": (4, 0), "000000110": (4, 1), "00000101": (4, 2), "000011": (4, 3),
    "00000000111": (5, 0), "0000000110": (5, 1), "000000101": (5, 2), "0000100": (5, 3),
    "0000000001111": (6, 0), "00000000110": (6, 1), "0000000101": (6, 2), "00000100": (6, 3),
    "0000000001011": (7, 0), "0000000001110": (7, 1), "00000000101": (7, 2), "000000100": (7, 3),
    "0000000001000": (8, 0), "0000000001010": (8, 1), "0000000001101": (8, 2), "0000000100": (8, 3),
    "00000000001111": (9, 0), "00000000001110": (9, 1), "0000000001001": (9, 2), "00000000100": (9, 3),
    "00000000001011": (10, 0), "00000000001010": (10, 1), "00000000001101": (10, 2), "0000000001100": (10, 3),
    "000000000001111": (11, 0), "000000000001110": (11, 1), "00000000001001": (11, 2), "00000000001100": (11, 3),
    "000000000001011": (12, 0), "000000000001010": (12, 1), "000000000001101": (12, 2), "00000000001000": (12, 3),
    "0000000000001111": (13, 0), "000000000000001": (13, 1), "000000000001001": (13, 2), "000000000001100": (13, 3),
    "0000000000001011": (14, 0), "0000000000001110": (14, 1), "0000000000001101": (14, 2), "000000000001000": (14, 3),
    "0000000000000111": (15, 0), "0000000000001010": (15, 1), "0000000000001001": (15, 2), "0000000000001100": (15, 3),
    "0000000000000100": (16, 0), "0000000000000110": (16, 1), "0000000000000101": (16, 2), "0000000000001000": (16, 3),
})

# coeff_token, 2<=nC<4
_CT_2 = _mk({
    "11": (0, 0),
    "001011": (1, 0), "10": (1, 1),
    "000111": (2, 0), "00111": (2, 1), "011": (2, 2),
    "0000111": (3, 0), "001010": (3, 1), "001001": (3, 2), "0101": (3, 3),
    "00000111": (4, 0), "000110": (4, 1), "000101": (4, 2), "0100": (4, 3),
    "00000100": (5, 0), "0000110": (5, 1), "0000101": (5, 2), "00110": (5, 3),
    "000000111": (6, 0), "00000110": (6, 1), "00000101": (6, 2), "001000": (6, 3),
    "00000001111": (7, 0), "000000110": (7, 1), "000000101": (7, 2), "000100": (7, 3),
    "00000001011": (8, 0), "00000001110": (8, 1), "00000001101": (8, 2), "0000100": (8, 3),
    "000000001111": (9, 0), "00000001010": (9, 1), "00000001001": (9, 2), "000000100": (9, 3),
    "000000001011": (10, 0), "000000001110": (10, 1), "000000001101": (10, 2), "00000001100": (10, 3),
    "000000001000": (11, 0), "000000001010": (11, 1), "000000001001": (11, 2), "00000001000": (11, 3),
    "0000000001111": (12, 0), "0000000001110": (12, 1), "0000000001101": (12, 2), "000000001100": (12, 3),
    "0000000001011": (13, 0), "0000000001010": (13, 1), "0000000001001": (13, 2), "0000000001100": (13, 3),
    "0000000000111": (14, 0), "00000000001011": (14, 1), "0000000000110": (14, 2), "0000000001000": (14, 3),
    "00000000001001": (15, 0), "00000000001000": (15, 1), "00000000001010": (15, 2), "0000000000001": (15, 3),
    "00000000000111": (16, 0), "00000000000110": (16, 1), "00000000000101": (16, 2), "00000000000100": (16, 3),
})

# coeff_token, 4<=nC<8
_CT_4 = _mk({
    "1111": (0, 0),
    "001111": (1, 0), "1110": (1, 1),
    "001011": (2, 0), "01111": (2, 1), "1101": (2, 2),
    "001000": (3, 0), "01100": (3, 1), "01110": (3, 2), "1100": (3, 3),
    "0001111": (4, 0), "01010": (4, 1), "01011": (4, 2), "1011": (4, 3),
    "0001011": (5, 0), "01000": (5, 1), "01001": (5, 2), "1010": (5, 3),
    "0001001": (6, 0), "001110": (6, 1), "001101": (6, 2), "1001": (6, 3),
    "0001000": (7, 0), "001010": (7, 1), "001001": (7, 2), "1000": (7, 3),
    "00001111": (8, 0), "0001110": (8, 1), "0001101": (8, 2), "01101": (8, 3),
    "00001011": (9, 0), "00001110": (9, 1), "0001010": (9, 2), "001100": (9, 3),
    "000001111": (10, 0), "00001010": (10, 1), "00001101": (10, 2), "0001100": (10, 3),
    "000001011": (11, 0), "000001110": (11, 1), "00001001": (11, 2), "00001100": (11, 3),
    "000001000": (12, 0), "000001010": (12, 1), "000001101": (12, 2), "00001000": (12, 3),
    "0000001101": (13, 0), "000000111": (13, 1), "000001001": (13, 2), "000001100": (13, 3),
    "0000001001": (14, 0), "0000001100": (14, 1), "0000001011": (14, 2), "0000001010": (14, 3),
    "0000000101": (15, 0), "0000001000": (15, 1), "0000000111": (15, 2), "0000000110": (15, 3),
    "0000000001": (16, 0), "0000000100": (16, 1), "0000000011": (16, 2), "0000000010": (16, 3),
})

# coeff_token, nC>=8 — фикс 6-битный код, декодируем формулой (см. _read_coeff_token)

# coeff_token, nC==-1 (chroma DC 4:2:0), maxNumCoeff=4
_CT_CH = _mk({
    "01": (0, 0),
    "000111": (1, 0), "1": (1, 1),
    "000100": (2, 0), "000110": (2, 1), "001": (2, 2),
    "000011": (3, 0), "0000011": (3, 1), "0000010": (3, 2), "000101": (3, 3),
    "000010": (4, 0), "00000011": (4, 1), "00000010": (4, 2), "0000000": (4, 3),
})


def _read_coeff_token(br, nC):
    if nC >= 8:
        b = br.u(6)
        if b == 3:
            return (0, 0)
        return ((b >> 2) + 1, b & 3)
    if nC == -1:
        return _read_vlc(br, _CT_CH, 8)
    if nC < 2:
        return _read_vlc(br, _CT_0, 16)
    if nC < 4:
        return _read_vlc(br, _CT_2, 14)
    return _read_vlc(br, _CT_4, 10)


# total_zeros для 4x4 (maxNumCoeff=16), Table 9-7/9-8: [TotalCoeff-1] -> {bits: tz}
_TZ_4x4 = [_mk(t) for t in [
    {"1":0,"011":1,"010":2,"0011":3,"0010":4,"00011":5,"00010":6,"000011":7,"000010":8,"0000011":9,"0000010":10,"00000011":11,"00000010":12,"000000011":13,"000000010":14,"000000001":15},
    {"111":0,"110":1,"101":2,"100":3,"011":4,"0101":5,"0100":6,"0011":7,"0010":8,"00011":9,"00010":10,"000011":11,"000010":12,"000001":13,"000000":14},
    {"0101":0,"111":1,"110":2,"101":3,"0100":4,"0011":5,"100":6,"011":7,"0010":8,"00011":9,"00010":10,"000001":11,"00001":12,"000000":13},
    {"00011":0,"111":1,"0101":2,"0100":3,"110":4,"101":5,"100":6,"0011":7,"011":8,"0010":9,"00010":10,"00001":11,"00000":12},
    {"0101":0,"0100":1,"0011":2,"111":3,"110":4,"101":5,"100":6,"011":7,"0010":8,"00001":9,"0001":10,"00000":11},
    {"000001":0,"00001":1,"111":2,"110":3,"101":4,"100":5,"011":6,"010":7,"0001":8,"001":9,"000000":10},
    {"000001":0,"00001":1,"101":2,"100":3,"011":4,"11":5,"010":6,"0001":7,"001":8,"000000":9},
    {"000001":0,"0001":1,"00001":2,"011":3,"11":4,"10":5,"010":6,"001":7,"000000":8},
    {"000001":0,"000000":1,"0001":2,"11":3,"10":4,"001":5,"01":6,"00001":7},
    {"00001":0,"00000":1,"001":2,"11":3,"10":4,"01":5,"0001":6},
    {"0000":0,"0001":1,"001":2,"010":3,"1":4,"011":5},
    {"0000":0,"0001":1,"01":2,"1":3,"001":4},
    {"000":0,"001":1,"1":2,"01":3},
    {"00":0,"01":1,"1":2},
    {"0":0,"1":1},
]]

# total_zeros для chroma DC 4:2:0 (maxNumCoeff=4), Table 9-9(a): [TotalCoeff-1]
_TZ_CHDC = [_mk(t) for t in [
    {"1":0,"01":1,"001":2,"000":3},
    {"1":0,"01":1,"00":2},
    {"1":0,"0":1},
]]

# run_before, Table 9-10: [min(zerosLeft,7)-1] -> {bits: run}
_RB = [_mk(t) for t in [
    {"1":0,"0":1},
    {"1":0,"01":1,"00":2},
    {"11":0,"10":1,"01":2,"00":3},
    {"11":0,"10":1,"01":2,"001":3,"000":4},
    {"11":0,"10":1,"011":2,"010":3,"001":4,"000":5},
    {"11":0,"000":1,"001":2,"011":3,"010":4,"101":5,"100":6},
    {"111":0,"110":1,"101":2,"100":3,"011":4,"010":5,"001":6,"0001":7,"00001":8,"000001":9,"0000001":10,"00000001":11,"000000001":12,"0000000001":13,"00000000001":14},
]]



def residual_block_cavlc(br, nC, max_coeff, sink=None):
    """Декод одного CAVLC residual-блока.

    Без приёмника возвращает (список в порядке обхода, число ненулевых) —
    прежнее поведение. С приёмником список не строится вовсе: числа уходят
    прямо в слот, наружу идёт (None, число ненулевых).
    """
    coeff = None if sink is not None else [0] * max_coeff
    total_coeff, t1s = _read_coeff_token(br, nC)
    # Порченые биты дают кодовые слова, которых стандарт не порождает (для nC>=8
    # coeff_token — 6-битный FLC, и «total_coeff=1, trailing_ones=2» там читается
    # как валидный код). Наружу обязан лететь MalformedError, а не IndexError.
    if total_coeff > max_coeff or t1s > 3 or t1s > total_coeff:
        raise MalformedError(
            "coeff_token: total_coeff=%d trailing_ones=%d (max_coeff=%d, nC=%d)"
            % (total_coeff, t1s, max_coeff, nC))
    if total_coeff == 0:
        return coeff, 0
    # уровни
    levels = [0] * total_coeff
    for i in range(t1s):
        levels[i] = 1 - 2 * br.u1()          # ±1: бит=1 → -1
    suffix_len = 0
    if total_coeff > 10 and t1s < 3:
        suffix_len = 1
    for i in range(t1s, total_coeff):
        # level_prefix: число ведущих нулей до первой 1
        lp = 0
        while br.u1() == 0:
            lp += 1
            if lp > 60:
                raise MalformedError("level_prefix runs away")
        level_suffix_size = suffix_len
        if lp == 14 and suffix_len == 0:
            level_suffix_size = 4
        elif lp >= 15:
            level_suffix_size = lp - 3
        level_suffix = br.u(level_suffix_size) if level_suffix_size > 0 else 0
        level_code = (min(15, lp) << suffix_len) + level_suffix
        if lp >= 15 and suffix_len == 0:
            level_code += 15
        if lp >= 16:
            level_code += (1 << (lp - 3)) - 4096
        if i == t1s and t1s < 3:
            level_code += 2
        if level_code & 1:
            lvl = (-level_code - 1) >> 1
        else:
            lvl = (level_code + 2) >> 1
        levels[i] = lvl
        if suffix_len == 0:
            suffix_len = 1
        if abs(lvl) > (3 << (suffix_len - 1)) and suffix_len < 6:
            suffix_len += 1
    # total_zeros
    if total_coeff < max_coeff:
        if max_coeff == 4:                    # chroma DC 4:2:0
            total_zeros = _read_vlc(br, _TZ_CHDC[total_coeff - 1], 8)
        else:
            total_zeros = _read_vlc(br, _TZ_4x4[total_coeff - 1], 9)
    else:
        total_zeros = 0
    # run_before для каждого коэффициента (последний = остаток zerosLeft)
    run_val = [0] * total_coeff
    zeros_left = total_zeros
    for i in range(total_coeff - 1):
        if zeros_left > 0:
            rb = _read_vlc(br, _RB[min(zeros_left, 7) - 1], 11)
        else:
            rb = 0
        run_val[i] = rb
        zeros_left -= rb
    run_val[total_coeff - 1] = zeros_left
    # раскладка в scan-порядок (индекс 0 = DC). level[0] — высшая частота.
    coeff_num = -1
    if sink is not None:
        for i in range(total_coeff - 1, -1, -1):
            coeff_num += run_val[i] + 1
            if coeff_num < max_coeff:
                sink.put(coeff_num, levels[i])
        return None, total_coeff
    out = coeff                               # уже [0]*max_coeff
    for i in range(total_coeff - 1, -1, -1):
        coeff_num += run_val[i] + 1
        if coeff_num < max_coeff:
            out[coeff_num] = levels[i]
    return out, total_coeff




# экспортируем то, что нужно тесту нижнего уровня
__all_core__ = ["ZIGZAG4", "dequant_4x4", "idct_4x4", "hadamard_4x4_dc",
                "hadamard_2x2_chroma_dc", "residual_block_cavlc",
                "qpc_from_qpi", "_read_coeff_token"]


# ==========================================================================
# ===== сборка I-кадра, intra-предсказание, деблокинг, выход =====
# ==========================================================================

# CBP me(v): codeNum -> coded_block_pattern (Intra_4x4, ChromaArrayType!=0) Table 9-4
_CBP_INTRA = (47,31,15,0,23,27,29,30,7,11,13,14,39,43,45,46,16,3,5,10,12,19,21,
              26,28,35,37,42,44,1,2,4,8,17,18,20,24,6,9,22,25,32,33,34,36,40,38,41)

# порядок 4x4 luma блоков: blkIdx -> (x4,y4) в единицах 4px внутри MB
_BLK4 = ((0,0),(1,0),(0,1),(1,1),(2,0),(3,0),(2,1),(3,1),
         (0,2),(1,2),(0,3),(1,3),(2,2),(3,2),(2,3),(3,3))
# обратная: (x4,y4)->blkIdx
_BLK4_INV = {xy: i for i, xy in enumerate(_BLK4)}


def clip8(v):
    return 0 if v < 0 else (255 if v > 255 else v)


def _clip3(lo, hi, v):
    return lo if v < lo else (hi if v > hi else v)


# --- таблицы in-loop деблокинга (индекс 0..51) ---
_ALPHA = (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
          4, 4, 5, 6, 7, 8, 9, 10, 12, 13, 15, 17, 20, 22, 25, 28,
          32, 36, 40, 45, 50, 56, 63, 71, 80, 90, 101, 113, 127, 144, 162, 182,
          203, 226, 255, 255)
_BETA = (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
         2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 6, 6, 7, 7, 8, 8,
         9, 9, 10, 10, 11, 11, 12, 12, 13, 13, 14, 14, 15, 15, 16, 16,
         17, 17, 18, 18)
# tc0[indexA][bS-1], bS=1..3. Значения из ITU-T H.264, Table 8-17
# (данные стандарта; корректность подтверждена пиксельной сверкой).
_TC0 = (
    (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0),
    (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0),
    (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0),  # 0..16
    (0, 0, 1), (0, 0, 1), (0, 0, 1), (0, 0, 1),             # 17..20
    (0, 1, 1), (0, 1, 1),                                    # 21..22
    (1, 1, 1), (1, 1, 1), (1, 1, 1), (1, 1, 1),             # 23..26
    (1, 1, 2), (1, 1, 2), (1, 1, 2), (1, 1, 2),             # 27..30
    (1, 2, 3), (1, 2, 3),                                    # 31..32
    (2, 2, 3), (2, 2, 4), (2, 3, 4), (2, 3, 4),             # 33..36
    (3, 3, 5), (3, 4, 6), (3, 4, 6),                        # 37..39
    (4, 5, 7), (4, 5, 8), (4, 6, 9),                        # 40..42
    (5, 7, 10), (6, 8, 11), (6, 8, 13), (7, 10, 14),        # 43..46
    (8, 11, 16), (9, 12, 18), (10, 13, 20), (11, 15, 23),   # 47..50
    (13, 17, 25),                                           # 51
)


def _dbf_luma_line(s, alpha, beta, tc0, bS):
    """s = [p3,p2,p1,p0,q0,q1,q2,q3]; вернуть список 8 значений или None."""
    p3, p2, p1, p0, q0, q1, q2, q3 = s
    if abs(p0 - q0) >= alpha or abs(p1 - p0) >= beta or abs(q1 - q0) >= beta:
        return None
    ap = abs(p2 - p0); aq = abs(q2 - q0)
    o = list(s)
    if bS < 4:
        tc = tc0 + (1 if ap < beta else 0) + (1 if aq < beta else 0)
        d = _clip3(-tc, tc, (((q0 - p0) << 2) + (p1 - q1) + 4) >> 3)
        _a = p0 + d; _b = q0 - d          # считаем один раз: выражение в тройном
        o[3] = 0 if _a < 0 else (255 if _a > 255 else _a)   # условии дороже вызова
        o[4] = 0 if _b < 0 else (255 if _b > 255 else _b)
        if ap < beta:
            o[2] = p1 + _clip3(-tc0, tc0, (p2 + ((p0 + q0 + 1) >> 1) - 2 * p1) >> 1)
        if aq < beta:
            o[5] = q1 + _clip3(-tc0, tc0, (q2 + ((p0 + q0 + 1) >> 1) - 2 * q1) >> 1)
    else:
        thr = (alpha >> 2) + 2
        if ap < beta and abs(p0 - q0) < thr:
            o[3] = (p2 + 2 * p1 + 2 * p0 + 2 * q0 + q1 + 4) >> 3
            o[2] = (p2 + p1 + p0 + q0 + 2) >> 2
            o[1] = (2 * p3 + 3 * p2 + p1 + p0 + q0 + 4) >> 3
        else:
            o[3] = (2 * p1 + p0 + q1 + 2) >> 2
        if aq < beta and abs(p0 - q0) < thr:
            o[4] = (q2 + 2 * q1 + 2 * q0 + 2 * p0 + p1 + 4) >> 3
            o[5] = (q2 + q1 + q0 + p0 + 2) >> 2
            o[6] = (2 * q3 + 3 * q2 + q1 + q0 + p0 + 4) >> 3
        else:
            o[4] = (2 * q1 + q0 + p1 + 2) >> 2
    return o


def _dbf_chroma_line(p1, p0, q0, q1, alpha, beta, tc0, bS):
    """вернуть (p0', q0') или None."""
    if abs(p0 - q0) >= alpha or abs(p1 - p0) >= beta or abs(q1 - q0) >= beta:
        return None
    if bS < 4:
        tc = tc0 + 1
        d = _clip3(-tc, tc, (((q0 - p0) << 2) + (p1 - q1) + 4) >> 3)
        _a = p0 + d; _b = q0 - d          # один раз, а не трижды в каждом условии
        return (0 if _a < 0 else (255 if _a > 255 else _a),
                0 if _b < 0 else (255 if _b > 255 else _b))
    return (2 * p1 + p0 + q1 + 2) >> 2, (2 * q1 + q0 + p1 + 2) >> 2


class Picture:
    __slots__ = ("w", "h", "cw", "ch", "Y", "Cb", "Cr", "nbytes", "kept", "holds",
                 "poc", "col_mvL0", "col_mvL1", "col_refL0", "col_refL1", "col_ref_poc",
                 "col_refpocL0")

    def __init__(self, w, h, homeo, planes=None):
        self.w = w; self.h = h
        self.cw = w // 2; self.ch = h // 2
        self.nbytes = w * h + 2 * (self.cw * self.ch)
        # кортизол обязан остановить ДО настоящего выделения — само выделение
        # крупного куска уже дёргает рантайм/ОС. Заряжаем страхом авансом.
        # homeo ОБЯЗАТЕЛЕН: дефолт None означал бы «можно тихо не списать».
        homeo.charge(self.nbytes, "picture")
        self.kept = False            # True пока картинка жива как опорная в DPB
        # Кортизол = ПИК ЖИВЫХ БАЙТ. Картинку могут держать двое: DPB (как
        # опорную) и вызывающий (как выданный кадр). Отпускать её, когда отвалился
        # только один, — значит недосчитать живую память. Считаем не байты, а
        # ДЕРЖАТЕЛЕЙ: их максимум двое, это не бухгалтерия, а область видимости.
        self.holds = 1
        # Волна: плоскости могут быть переданы извне (memoryview на shared_memory
        # для параллельной реконструкции). Если planes=None — обычные bytearray (как
        # было). planes=(Y, Cb, Cr) — готовые буферы нужного размера. Заряд кортизолом
        # (charge) остаётся в любом случае — память живёт, кто бы её ни держал.
        if planes is None:
            self.Y = bytearray(w * h)
            self.Cb = bytearray(self.cw * self.ch)
            self.Cr = bytearray(self.cw * self.ch)
        else:
            self.Y, self.Cb, self.Cr = planes
        self.poc = 0                 # PicOrderCnt (8.2.1) — порядок ВЫВОДА
        # co-located данные для B temporal/spatial direct (заполняются после декода)
        self.col_mvL0 = None         # список (mvx,mvy) по 4x4 или None
        self.col_mvL1 = None
        self.col_refL0 = None        # refIdxL0 по 4x4 (-1 = нет/intra)
        self.col_refL1 = None
        self.col_ref_poc = None      # POC опорных картинок этой картинки (для temporal)
        self.col_refpocL0 = None     # POC опоры L0-вектора по 4x4 (для temporal direct)


class SliceDec:
    """Состояние декода одного I-слайса в кадр."""

    def __init__(self, sps, pps, pic, limits, h, core=None, pipeline=True, stats=None):
        self.sps = sps; self.pps = pps; self.pic = pic
        self.limits = limits; self.h = h
        self.core = core                         # нативное ядро от двери или None
        self.pipeline = pipeline                 # конвейер разбора и волны
        self.stats = stats                       # счётчики откатов ядра (dict) или None
        self.mb_tax = limits.mb_tax              # кэш: горячий цикл по MB
        self.mbW = sps.width_mbs
        self.mbH = (sps.height_map_units) * (2 - sps.frame_mbs_only)
        # per-MB: тип (0=I4x4,1=I16,2=IPCM), intra4x4 modes[16], intra16 mode,
        #         chroma mode, total_coeff luma[16], total_coeff chroma[2][4]
        n = self.mbW * self.mbH
        # Заряд ДО выделения. Реальная память = per-MB таблицы + сетка 4x4.
        # Сетка: n4 = n*16 ячеек. Списков Python-int по n4: ~12 (mvx4/mvy4/refi4/
        # refid4/absmvd×2/L1-дубли) × 8 Б/элемент = ~1536·n; bytearray'ы (nz4/intra4/
        # dec4/mb_skip/...) ~несколько·n. Кортизол намеренно недосчитывает Python-
        # оверхед, но округлять надо В СТОРОНУ ОПАСНОСТИ: заряжаем
        # 1700 Б/MB.
        h.charge(n * 1700, "slice-tables")
        self.mb_avail = bytearray(n)             # 1 если MB декодирован
        # --- сетка 4x4 по всему кадру: нужна и предсказанию векторов, и деблоку
        self.W4 = self.mbW * 4
        self.H4 = self.mbH * 4
        n4 = self.W4 * self.H4
        self.mvx4 = [0] * n4
        self.mvy4 = [0] * n4
        self.refi4 = [-1] * n4                   # индекс в L0; -1 = intra / нет вектора
        self.refid4 = [-1] * n4                  # uid опорной картинки (для bS=1)
        self.nz4 = bytearray(n4)                 # есть ненулевые коэффициенты
        # СЛОТ КОЭФФИЦИЕНТОВ: плоский массив на весь кадр, по 384
        # значения на макроблок. Разборщик пишет числа СРАЗУ сюда, реконструкция
        # читает отсюда же — второго прохода и упаковки в списки нет.
        #
        # Обнуляется РАЗ НА КАДР целиком: проверять «был ли блок» дороже, чем
        # обнулить, а 384 x nmb двухбайтовых значений чистятся за доли
        # миллисекунды одним присваиванием.
        self.coeff = _array("h", bytes(2 * _CS.SLOT * n))
        # Постоянные составляющие яркости при предсказании 16x16 живут ОТДЕЛЬНО:
        # они проходят своё преобразование (Адамара) и в общий слот не ложатся.
        self.coeff_luma_dc = _array("h", bytes(2 * 16 * n))
        # Тип маски — из единой раскладки (layout).
        self.coeff_present = _array(_L.PRESENT_TYPECODE,
                                    bytes(n * _array(_L.PRESENT_TYPECODE).itemsize))
        self.csink = _CS.SlotSink(self.coeff)
        self.dcsink = _CS.SlotSink(self.coeff_luma_dc, stride=16)
        self.intra4 = bytearray(n4)
        self.dec4 = bytearray(n4)                # блок уже декодирован (доступность)
        # --- CABAC P: производное состояние, которое читают соседи ---
        # absMvd по 4x4 (сумма |mvd_x|+|mvd_y| партиции) — для ctxIdxInc mvd (9.3.3.1.1.7).
        self.absmvdx4 = [0] * n4                 # |mvd_x| компоненты по 4x4
        self.absmvdy4 = [0] * n4                 # |mvd_y| компоненты по 4x4
        self.mb_skip = bytearray(n)              # 1 если MB пропущен (для skip-контекста)
        # --- B: второй список (L1) MV/ref + предсказание-флаги ---
        self.mvx4_l1 = [0] * n4                  # MV L1 по 4x4
        self.mvy4_l1 = [0] * n4
        self.refi4_l1 = [-1] * n4                # ref_idx L1 (-1 = не используется)
        self.refid4_l1 = [-1] * n4               # uid опорной L1
        self.absmvdx4_l1 = [0] * n4              # |mvd_x| L1
        self.absmvdy4_l1 = [0] * n4
        self.predfl0 = bytearray(n4)             # partition использует L0 (по 4x4)
        self.predfl1 = bytearray(n4)             # partition использует L1 (по 4x4)
        self.mb_direct = bytearray(n)            # 1 если MB Direct/B_Skip (для ctx)
        self.direct4 = bytearray(n4)             # 1 если 4x4-блок direct (для ref_idx ctx в B_8x8)
        self.list0 = []                          # список опорных картинок L0
        self.list1 = []                          # список опорных картинок L1 (B)
        self.num_ref_l0 = 1
        self.num_ref_l1 = 1
        self.direct_spatial = 1
        self.wp = None                           # таблица весов (weighted prediction)
        # --- принадлежность слайсу. Сосед доступен, только если он в ТОМ ЖЕ слайсе:
        # слайс — это единица независимого декодирования, а не просто кусок кадра.
        self.cur_slice = 0
        self.mb_slice = [-1] * n
        self.mb_intra = bytearray(n)             # для constrained_intra_pred
        self.constrained_intra = pps.constrained_intra
        # параметры деблока берутся из слайса, которому принадлежит MB (7.4.3)
        self.mb_ddf = bytearray(n)
        self.mb_ao = [0] * n
        self.mb_bo = [0] * n
        self.mb_qp = bytearray(n)                # QP_Y макроблока (для деблока)
        # Поля макроблока одним набором (commit_mb). Пока только пишутся —
        # потребители читают по-старому; регрессия сверяет полноту.
        self.fm = _FM.FrameMB(n)
        self.mb_is_i16 = bytearray(n)            # 1 если I_16x16 (все luma-края с невязкой)
        self.i4modes = [None] * n                # list[16] на MB типа I4x4
        # I_8x8: режимы предсказания. Храним per-4x4 (реплика в 4 ячейки) —
        # сосед-4x4 предсказывает свой режим через 4x4-ячейку.
        # i4modes у I_8x8 MB заполняется 8x8-режимом во всех 16 ячейках группы.
        self.mb_tr8 = bytearray(n)               # transform_size_8x8_flag (выведенный)
        self.nz_luma = [None] * n                # list[16] total_coeff по 4x4
        self.nz_cb = [None] * n
        self.nz_cr = [None] * n
        self.qp = pps.pic_init_qp

        # Активные scaling-матрицы: PPS pic_scaling переопределяет SPS.
        # 4x4-списки 0..5 = Intra Y/Cb/Cr, Inter Y/Cb/Cr.
        # Предпосчёт LevelScale4x4[список][6][16]; None → flat (быстрый путь).
        active = None
        if pps.scaling_mats is not None:
            active = pps.scaling_mats
        elif sps.scaling_mats is not None:
            active = sps.scaling_mats
        if active is None:
            self.ls4 = None                       # flat — dequant_4x4 берёт _LEVELSCALE4
            self.ls8 = None                       # flat — dequant_8x8 берёт _LEVELSCALE8
        else:
            self.ls4 = [
                _build_levelscale4(active[i]) if i in active else _LEVELSCALE4
                for i in range(6)
            ]
            # 8x8-списки: 6=Intra Y, 7=Inter Y (4:2:0). Могут отсутствовать
            # (если transform_8x8 выкл в PPS) → flat.
            self.ls8 = [
                _build_levelscale8(active[6 + k]) if (6 + k) in active
                else _LEVELSCALE8
                for k in range(2)
            ]

    def ls4_for(self, is_intra, comp):
        """LevelScale4x4-таблица активного scaling-списка.
        comp: 0=luma, 1=Cb, 2=Cr. Список: intra 0/1/2, inter 3/4/5.
        None → flat (dequant_4x4 сам возьмёт _LEVELSCALE4)."""
        if self.ls4 is None:
            return None
        return self.ls4[(0 if is_intra else 3) + comp]

    def ls8_for(self, is_intra):
        """LevelScale8x8-таблица активного списка (6=IntraY, 7=InterY).
        None → flat (dequant_8x8 берёт _LEVELSCALE8)."""
        if self.ls8 is None:
            return None
        return self.ls8[0 if is_intra else 1]

    # --- геометрия соседей ---
    def mb_addr(self, mx, my):
        return my * self.mbW + mx

    # --- доступность соседей -------------------------------------------------
    # Стандарт: сосед доступен, если он ВНУТРИ картинки, УЖЕ декодирован и лежит В
    # ТОМ ЖЕ СЛАЙСЕ. Раньше мы проверяли только границу картинки — для одного слайса
    # на кадр это то же самое, для нескольких — молча неверные пиксели.

    def avail(self, mx, my, dx=0, dy=0):
        """Общая доступность соседнего MB (для nC CAVLC и предсказания векторов)."""
        nx = mx + dx
        ny = my + dy
        if nx < 0 or ny < 0 or nx >= self.mbW or ny >= self.mbH:
            return False
        a = ny * self.mbW + nx
        return bool(self.mb_avail[a]) and self.mb_slice[a] == self.cur_slice

    def iavail(self, mx, my, dx=0, dy=0):
        """Доступность для INTRA-предсказания. При constrained_intra_pred сосед,
        закодированный inter, считается недоступным (8.3.1.1): intra-макроблок не
        имеет права опираться на пиксели, пришедшие из другого кадра."""
        nx = mx + dx
        ny = my + dy
        if nx < 0 or ny < 0 or nx >= self.mbW or ny >= self.mbH:
            return False
        a = ny * self.mbW + nx
        if not self.mb_avail[a] or self.mb_slice[a] != self.cur_slice:
            return False
        if self.constrained_intra and not self.mb_intra[a]:
            return False
        return True

    # ======================================================================
    # nC для CAVLC: по total_coeff соседних 4x4 (левый A, верхний B)
    # ======================================================================
    def _nc_luma(self, mx, my, blk):
        bx, by = _BLK4[blk]
        nA = self._nz_luma_at(mx, my, bx - 1, by)
        nB = self._nz_luma_at(mx, my, bx, by - 1)
        return self._combine_nc(nA, nB)

    def _combine_nc(self, nA, nB):
        aA = nA is not None
        aB = nB is not None
        if aA and aB:
            return (nA + nB + 1) >> 1
        if aA:
            return nA
        if aB:
            return nB
        return 0

    def _nz_luma_at(self, mx, my, bx, by):
        """total_coeff блока (bx,by) в 4px-координатах относительно MB (mx,my);
        bx/by могут быть -1 (уходим в соседний MB). None если недоступно."""
        if 0 <= bx < 4 and 0 <= by < 4:
            arr = self.nz_luma[self.mb_addr(mx, my)]
            return arr[_BLK4_INV[(bx, by)]] if arr is not None else 0
        if bx < 0:                               # левый MB
            if not self.avail(mx, my, -1, 0):    # nC: constrained_intra не влияет (9.2.1)
                return None
            arr = self.nz_luma[self.mb_addr(mx - 1, my)]
            return arr[_BLK4_INV[(3, by)]] if arr is not None else 0
        if by < 0:                               # верхний MB
            if not self.avail(mx, my, 0, -1):
                return None
            arr = self.nz_luma[self.mb_addr(mx, my - 1)]
            return arr[_BLK4_INV[(bx, 3)]] if arr is not None else 0
        return None

    def _nc_chroma(self, mx, my, comp, idx):
        # chroma 4x4 внутри 8x8: idx 0..3 в порядке (0,0)(1,0)(0,1)(1,1)
        cx = idx & 1
        cy = idx >> 1
        nzarr = self.nz_cb if comp == 0 else self.nz_cr
        nA = self._nz_chroma_at(mx, my, cx - 1, cy, nzarr)
        nB = self._nz_chroma_at(mx, my, cx, cy - 1, nzarr)
        return self._combine_nc(nA, nB)

    def _nz_chroma_at(self, mx, my, cx, cy, nzarr):
        if 0 <= cx < 2 and 0 <= cy < 2:
            arr = nzarr[self.mb_addr(mx, my)]
            return arr[cy * 2 + cx] if arr is not None else 0
        if cx < 0:
            if not self.avail(mx, my, -1, 0):    # nC: constrained_intra не влияет (9.2.1)
                return None
            arr = nzarr[self.mb_addr(mx - 1, my)]
            return arr[cy * 2 + 1] if arr is not None else 0
        if cy < 0:
            if not self.avail(mx, my, 0, -1):
                return None
            arr = nzarr[self.mb_addr(mx, my - 1)]
            return arr[1 * 2 + cx] if arr is not None else 0
        return None

    # ======================================================================
    # intra 4x4 предсказание
    # ======================================================================
    def _pred4_mode(self, mx, my, blk):
        """predIntra4x4PredMode = min(A,B), с учётом доступности."""
        bx, by = _BLK4[blk]
        mA = self._i4mode_at(mx, my, bx - 1, by)
        mB = self._i4mode_at(mx, my, bx, by - 1)
        if mA is None or mB is None:
            return 2                              # DC
        return min(mA, mB)

    def _pred8_mode(self, mx, my, b8):
        """predIntra8x8PredMode = min(A,B) соседних блоков, через per-4x4-ячейки. b8: индекс 8x8 (0..3). Левый/верхний сосед — 4x4-ячейка,
        граничащая с этим 8x8-блоком."""
        bx8 = (b8 & 1) * 2; by8 = (b8 >> 1) * 2
        mA = self._i4mode_at(mx, my, bx8 - 1, by8)      # слева
        mB = self._i4mode_at(mx, my, bx8, by8 - 1)      # сверху
        if mA is None or mB is None:
            return 2                              # DC
        return min(mA, mB)

    def _i4mode_at(self, mx, my, bx, by):
        if 0 <= bx < 4 and 0 <= by < 4:
            a = self.mb_addr(mx, my)
            modes = self.i4modes[a]
            if modes is None:
                return 2                          # I16 сосед → трактуем DC(=2)? 
            return modes[_BLK4_INV[(bx, by)]]
        if bx < 0:
            if not self.iavail(mx, my, -1, 0):   # constrained_intra: inter-сосед = нет
                return None
            modes = self.i4modes[self.mb_addr(mx - 1, my)]
            return 2 if modes is None else modes[_BLK4_INV[(3, by)]]
        if by < 0:
            if not self.iavail(mx, my, 0, -1):
                return None
            modes = self.i4modes[self.mb_addr(mx, my - 1)]
            return 2 if modes is None else modes[_BLK4_INV[(bx, 3)]]
        return None

    def _gather4(self, x0, y0):
        """Собрать соседей для 4x4 блока с левым-верхним углом (x0,y0) в luma.
        Возвращает (top[8], left[4], corner, availTop, availLeft, availCorner,
        availTopRight)."""
        w = self.pic.w; hgt = self.pic.h
        Y = self.pic.Y
        mby = (y0 // 16) * 16
        mx = x0 // 16; my = y0 // 16
        # top: если сэмплы лежат в MB выше — спрашиваем доступность того MB
        availTop = (y0 % 16 != 0) or self.iavail(mx, my, 0, -1)
        top = [0] * 8
        if availTop:
            base = (y0 - 1) * w
            for i in range(4):
                top[i] = Y[base + x0 + i]
        # top-right (x0+4..x0+7): доступен, если 4x4-блок, содержащий (x0+4,y0-1),
        # уже декодирован и в кадре
        availTR = False
        if availTop:
            trx = x0 + 4                          # столбец сэмпла top-right
            if trx < w:                           # в кадре по горизонтали
                if (y0 - 1) < mby:                # строка выше текущего MB
                    # bx==3 -> сэмплы top-right лежат уже в ПРАВОМ-верхнем MB
                    availTR = (self.iavail(mx, my, 1, -1) if (x0 % 16) == 12
                               else self.iavail(mx, my, 0, -1))
                else:                             # та же MB-строка: текущий MB или правый
                    bx = (x0 % 16) // 4
                    by = (y0 % 16) // 4           # by>0 гарантировано (y0-1>=mby)
                    if bx < 3:                    # top-right блок в текущем MB
                        availTR = _BLK4_INV[(bx + 1, by - 1)] < _BLK4_INV[(bx, by)]
                    else:                         # правый MB, та же строка → не декодирован
                        availTR = False
        if availTR:
            base = (y0 - 1) * w
            for i in range(4, 8):
                top[i] = Y[base + x0 + i]
        elif availTop:
            for i in range(4, 8):
                top[i] = top[3]                   # реплика p[3,-1]
        # left
        availLeft = (x0 % 16 != 0) or self.iavail(mx, my, -1, 0)
        left = [0] * 4
        if availLeft:
            for j in range(4):
                left[j] = Y[(y0 + j) * w + x0 - 1]
        # corner: сэмпл (x0-1, y0-1) лежит в верхне-ЛЕВОМ MB, если блок в углу MB.
        # "availTop and availLeft" тут неверно — это другие два макроблока.
        lx = (x0 % 16) == 0
        ty = (y0 % 16) == 0
        if lx and ty:
            availCorner = self.iavail(mx, my, -1, -1)
        elif lx:
            availCorner = self.iavail(mx, my, -1, 0)
        elif ty:
            availCorner = self.iavail(mx, my, 0, -1)
        else:
            availCorner = True                    # внутри текущего MB
        corner = Y[(y0 - 1) * w + x0 - 1] if availCorner else 0
        return top, left, corner, availTop, availLeft, availCorner, availTR

    def _gather8(self, x0, y0, blk8):
        """Собрать НЕфильтрованные опоры для 8x8 intra-блока (левый-верх (x0,y0)).
        Возвращает (top[16], left[8], corner, aT, aL, aC).
        top[0..7]=над блоком, top[8..15]=top-right; при недоступности top-right
        реплицируется из top[7]. blk8: индекс 8x8 (0..3) — для blk3
        (правый-нижний) top-right ПРИНУДИТЕЛЬНО недоступен."""
        w = self.pic.w
        Y = self.pic.Y
        mx = x0 // 16; my = y0 // 16
        mby = my * 16
        # top
        aT = (y0 % 16 != 0) or self.iavail(mx, my, 0, -1)
        top = [0] * 16
        if aT:
            base = (y0 - 1) * w
            for i in range(8):
                top[i] = Y[base + x0 + i]
        # top-right (top[8..15]): столбцы x0+8..x0+15
        aTR = False
        if aT and blk8 != 3:                      # blk3 → top-right всегда недоступен
            trx = x0 + 8
            if trx < w:
                if (y0 - 1) < mby:                # строка выше текущего MB
                    # 8x8 blk0 (x0%16==0): top-right в текущем-верхнем MB (bx=8..15)
                    #   → доступен если верхний MB доступен
                    # 8x8 blk1 (x0%16==8): top-right в верхне-ПРАВОМ MB
                    if (x0 % 16) == 0:
                        aTR = self.iavail(mx, my, 0, -1)
                    else:                         # x0%16==8
                        aTR = self.iavail(mx, my, 1, -1)
                else:                             # та же MB-строка (blk2, x0%16==0, y0%16==8)
                    # top-right сэмплы в blk1 (правее-выше), уже декодирован
                    aTR = (x0 % 16) == 0
        if aTR:
            base = (y0 - 1) * w
            for i in range(8, 16):
                top[i] = Y[base + x0 + i]
        elif aT:
            for i in range(8, 16):
                top[i] = top[7]                   # реплика
        # left
        aL = (x0 % 16 != 0) or self.iavail(mx, my, -1, 0)
        left = [0] * 8
        if aL:
            for j in range(8):
                left[j] = Y[(y0 + j) * w + x0 - 1]
        # corner
        lx = (x0 % 16) == 0
        ty = (y0 % 16) == 0
        if lx and ty:
            aC = self.iavail(mx, my, -1, -1)
        elif lx:
            aC = self.iavail(mx, my, -1, 0)
        elif ty:
            aC = self.iavail(mx, my, 0, -1)
        else:
            aC = True
        corner = Y[(y0 - 1) * w + x0 - 1] if aC else 0
        return top, left, corner, aT, aL, aC

    def _intra4(self, mode, top, left, corner, aT, aL, aC):
        p = [0] * 16
        t = top; l = left; c = corner
        tp = lambda i: c if i < 0 else t[i]   # p[i,-1]; i=-1 → угол
        lp = lambda i: c if i < 0 else l[i]   # p[-1,i]; i=-1 → угол
        if mode == 0:                             # vertical
            for y in range(4):
                for x in range(4):
                    p[y * 4 + x] = t[x]
        elif mode == 1:                           # horizontal
            for y in range(4):
                for x in range(4):
                    p[y * 4 + x] = l[y]
        elif mode == 2:                           # DC
            if aT and aL:
                v = (t[0] + t[1] + t[2] + t[3] + l[0] + l[1] + l[2] + l[3] + 4) >> 3
            elif aT:
                v = (t[0] + t[1] + t[2] + t[3] + 2) >> 2
            elif aL:
                v = (l[0] + l[1] + l[2] + l[3] + 2) >> 2
            else:
                v = 128
            for i in range(16):
                p[i] = v
        elif mode == 3:                           # diagonal down-left
            for y in range(4):
                for x in range(4):
                    if x == 3 and y == 3:
                        p[y*4+x] = (t[6] + 3*t[7] + 2) >> 2
                    else:
                        k = x + y
                        p[y*4+x] = (t[k] + 2*t[k+1] + t[k+2] + 2) >> 2
        elif mode == 4:                           # diagonal down-right
            for y in range(4):
                for x in range(4):
                    if x > y:
                        k = x - y
                        p[y*4+x] = (tp(k-2) + 2*t[k-1] + t[k] + 2) >> 2
                    elif x < y:
                        k = y - x
                        p[y*4+x] = (lp(k-2) + 2*l[k-1] + l[k] + 2) >> 2
                    else:
                        p[y*4+x] = (t[0] + 2*c + l[0] + 2) >> 2
        elif mode == 5:                           # vertical-right
            for y in range(4):
                for x in range(4):
                    z = 2*x - y
                    if z >= 0 and z % 2 == 0:
                        k = x - (y >> 1)
                        p[y*4+x] = (tp(k-1) + t[k] + 1) >> 1
                    elif z >= 0:
                        k = x - (y >> 1)
                        p[y*4+x] = (tp(k-2) + 2*t[k-1] + t[k] + 2) >> 2
                    elif z == -1:
                        p[y*4+x] = (l[0] + 2*c + t[0] + 2) >> 2
                    else:
                        p[y*4+x] = (l[y-1] + 2*l[y-2] + lp(y-3) + 2) >> 2
        elif mode == 6:                           # horizontal-down
            for y in range(4):
                for x in range(4):
                    z = 2*y - x
                    if z >= 0 and z % 2 == 0:
                        k = y - (x >> 1)
                        p[y*4+x] = (lp(k-1) + l[k] + 1) >> 1
                    elif z >= 0:
                        k = y - (x >> 1)
                        p[y*4+x] = (lp(k-2) + 2*l[k-1] + l[k] + 2) >> 2
                    elif z == -1:
                        p[y*4+x] = (l[0] + 2*c + t[0] + 2) >> 2
                    else:
                        p[y*4+x] = (t[x-1] + 2*t[x-2] + tp(x-3) + 2) >> 2
        elif mode == 7:                           # vertical-left
            for y in range(4):
                for x in range(4):
                    k = x + (y >> 1)
                    if y % 2 == 0:
                        p[y*4+x] = (t[k] + t[k+1] + 1) >> 1
                    else:
                        p[y*4+x] = (t[k] + 2*t[k+1] + t[k+2] + 2) >> 2
        elif mode == 8:                           # horizontal-up
            for y in range(4):
                for x in range(4):
                    z = x + 2*y
                    k = y + (x >> 1)
                    if z < 5 and z % 2 == 0:
                        p[y*4+x] = (l[k] + l[k+1] + 1) >> 1
                    elif z < 5:
                        p[y*4+x] = (l[k] + 2*l[k+1] + l[k+2] + 2) >> 2
                    elif z == 5:
                        p[y*4+x] = (l[2] + 3*l[3] + 2) >> 2
                    else:
                        p[y*4+x] = l[3]
        return p

    @staticmethod
    def _filter_intra8_refs(top, left, corner, aT, aL, aC):
        """Фильтрация опор для Intra_8x8.
        Читает НЕФИЛЬТРОВАННЫЕ значения → пишет в НОВЫЕ массивы (не in-place!).
        top[16], left[8], corner (Z). Возвращает (top', left', corner').
        Все формулы (... + 2) >> 2. Безусловно для всех 9 режимов."""
        t = top; l = left; c = corner
        ft = list(t); fl = list(l); fc = c
        # угол Z (только если доступен)
        if aC:
            if aT and aL:
                fc = (l[0] + 2 * c + t[0] + 2) >> 2
            elif aT:
                fc = (3 * c + t[0] + 2) >> 2
            elif aL:
                fc = (3 * c + l[0] + 2) >> 2
        # верхний ряд A..P (top[0..15])
        if aT:
            # A (первый): Z доступен → Z+2A+B, иначе 3A+B
            if aC:
                ft[0] = (c + 2 * t[0] + t[1] + 2) >> 2
            else:
                ft[0] = (3 * t[0] + t[1] + 2) >> 2
            # середины 1..14
            for i in range(1, 15):
                ft[i] = (t[i - 1] + 2 * t[i] + t[i + 1] + 2) >> 2
            # P (последний, top[15]): O + 3P
            ft[15] = (t[14] + 3 * t[15] + 2) >> 2
        # левый столбец Q..X (left[0..7])
        if aL:
            # Q (первый): Z доступен → Z+2Q+R, иначе 3Q+R
            if aC:
                fl[0] = (c + 2 * l[0] + l[1] + 2) >> 2
            else:
                fl[0] = (3 * l[0] + l[1] + 2) >> 2
            # середины 1..6
            for i in range(1, 7):
                fl[i] = (l[i - 1] + 2 * l[i] + l[i + 1] + 2) >> 2
            # X (последний, left[7]): W + 3X
            fl[7] = (l[6] + 3 * l[7] + 2) >> 2
        return ft, fl, fc

    def _intra8(self, mode, top, left, corner, aT, aL, aC):
        """Intra_8x8 предсказание. 9 режимов = те же что 4x4,
        БЕЗ Plane, диапазоны опор 16 верхних / 8 левых. Опоры УЖЕ отфильтрованы.
        top[16], left[8], corner. Возвращает 64 пикселя (row-major)."""
        p = [0] * 64
        t = top; l = left; c = corner
        tp = lambda i: c if i < 0 else t[i]
        lp = lambda i: c if i < 0 else l[i]
        if mode == 0:                             # vertical
            for y in range(8):
                for x in range(8):
                    p[y * 8 + x] = t[x]
        elif mode == 1:                           # horizontal
            for y in range(8):
                for x in range(8):
                    p[y * 8 + x] = l[y]
        elif mode == 2:                           # DC
            if aT and aL:
                v = (sum(t[:8]) + sum(l[:8]) + 8) >> 4
            elif aT:
                v = (sum(t[:8]) + 4) >> 3
            elif aL:
                v = (sum(l[:8]) + 4) >> 3
            else:
                v = 128
            for i in range(64):
                p[i] = v
        elif mode == 3:                           # diagonal down-left
            for y in range(8):
                for x in range(8):
                    if x == 7 and y == 7:
                        p[y * 8 + x] = (t[14] + 3 * t[15] + 2) >> 2
                    else:
                        k = x + y
                        p[y * 8 + x] = (t[k] + 2 * t[k + 1] + t[k + 2] + 2) >> 2
        elif mode == 4:                           # diagonal down-right
            for y in range(8):
                for x in range(8):
                    if x > y:
                        k = x - y
                        p[y * 8 + x] = (tp(k - 2) + 2 * t[k - 1] + t[k] + 2) >> 2
                    elif x < y:
                        k = y - x
                        p[y * 8 + x] = (lp(k - 2) + 2 * l[k - 1] + l[k] + 2) >> 2
                    else:
                        p[y * 8 + x] = (t[0] + 2 * c + l[0] + 2) >> 2
        elif mode == 5:                           # vertical-right
            for y in range(8):
                for x in range(8):
                    z = 2 * x - y
                    if z >= 0 and z % 2 == 0:
                        k = x - (y >> 1)
                        p[y * 8 + x] = (tp(k - 1) + t[k] + 1) >> 1
                    elif z >= 0:
                        k = x - (y >> 1)
                        p[y * 8 + x] = (tp(k - 2) + 2 * t[k - 1] + t[k] + 2) >> 2
                    elif z == -1:
                        p[y * 8 + x] = (l[0] + 2 * c + t[0] + 2) >> 2
                    else:
                        # zVR < -1: индекс left зависит от x (iy = y - 2x),
                        # Было ошибочно l[y-1]/l[y-2]/l[y-3].
                        iy = y - 2 * x
                        p[y * 8 + x] = (lp(iy - 1) + 2 * lp(iy - 2)
                                        + lp(iy - 3) + 2) >> 2
        elif mode == 6:                           # horizontal-down
            for y in range(8):
                for x in range(8):
                    z = 2 * y - x
                    if z >= 0 and z % 2 == 0:
                        k = y - (x >> 1)
                        p[y * 8 + x] = (lp(k - 1) + l[k] + 1) >> 1
                    elif z >= 0:
                        k = y - (x >> 1)
                        p[y * 8 + x] = (lp(k - 2) + 2 * l[k - 1] + l[k] + 2) >> 2
                    elif z == -1:
                        p[y * 8 + x] = (l[0] + 2 * c + t[0] + 2) >> 2
                    else:
                        # zHD < -1: индекс top зависит от y (ix = x - 2y),
                        # Симметрично багу режима 5.
                        ix = x - 2 * y
                        p[y * 8 + x] = (tp(ix - 1) + 2 * tp(ix - 2)
                                        + tp(ix - 3) + 2) >> 2
        elif mode == 7:                           # vertical-left
            for y in range(8):
                for x in range(8):
                    k = x + (y >> 1)
                    if y % 2 == 0:
                        p[y * 8 + x] = (t[k] + t[k + 1] + 1) >> 1
                    else:
                        p[y * 8 + x] = (t[k] + 2 * t[k + 1] + t[k + 2] + 2) >> 2
        elif mode == 8:                           # horizontal-up
            for y in range(8):
                for x in range(8):
                    z = x + 2 * y
                    k = y + (x >> 1)
                    if z < 13 and z % 2 == 0:
                        p[y * 8 + x] = (l[k] + l[k + 1] + 1) >> 1
                    elif z < 13:
                        p[y * 8 + x] = (l[k] + 2 * l[k + 1] + l[k + 2] + 2) >> 2
                    elif z == 13:
                        p[y * 8 + x] = (l[6] + 3 * l[7] + 2) >> 2
                    else:
                        p[y * 8 + x] = l[7]
        return p

    # ======================================================================
    # intra 16x16 + chroma предсказание (пишем прямо в блок 16x16/8x8)
    # ======================================================================
    def _intra16(self, mx, my, mode):
        w = self.pic.w; Y = self.pic.Y
        x0 = mx * 16; y0 = my * 16
        aT = self.iavail(mx, my, 0, -1)
        aL = self.iavail(mx, my, -1, 0)
        aC = self.iavail(mx, my, -1, -1)
        # Битый поток может назвать режим, для которого соседей нет. Раньше мы читали
        # Y[-1*w + ...] — в Python это молча заворачивается в конец буфера и даёт
        # мусорные пиксели без единого исключения. Наружу должен лететь MalformedError.
        if (mode == 0 and not aT) or (mode == 1 and not aL) or \
           (mode == 3 and not (aT and aL and aC)):
            raise MalformedError("I_16x16 mode %d without available neighbours" % mode)
        pred = [0] * 256
        if mode == 0:                             # vertical
            row = [Y[(y0-1)*w + x0 + x] for x in range(16)]
            for y in range(16):
                for x in range(16):
                    pred[y*16+x] = row[x]
        elif mode == 1:                           # horizontal
            col = [Y[(y0+y)*w + x0 - 1] for y in range(16)]
            for y in range(16):
                for x in range(16):
                    pred[y*16+x] = col[y]
        elif mode == 2:                           # DC
            s = 0; cnt = 0
            if aT:
                s += sum(Y[(y0-1)*w + x0 + x] for x in range(16)); cnt += 16
            if aL:
                s += sum(Y[(y0+y)*w + x0 - 1] for y in range(16)); cnt += 16
            if cnt == 32:
                v = (s + 16) >> 5
            elif cnt == 16:
                v = (s + 8) >> 4
            else:
                v = 128
            for i in range(256):
                pred[i] = v
        else:                                     # plane
            H = 0; V = 0
            top = lambda x: Y[(y0-1)*w + x0 + x]
            lef = lambda y: Y[(y0+y)*w + x0 - 1]
            corner = Y[(y0-1)*w + x0 - 1]
            for x in range(8):
                a = top(8 + x) if x < 7 else top(15)
                b = corner if x == 7 else top(6 - x)
                H += (x + 1) * (top(8 + x) - (corner if x == 7 else top(6 - x)))
            for y in range(8):
                V += (y + 1) * (lef(8 + y) - (corner if y == 7 else lef(6 - y)))
            b = (5 * H + 32) >> 6
            c = (5 * V + 32) >> 6
            a = 16 * (lef(15) + top(15))
            for y in range(16):
                for x in range(16):
                    pred[y*16+x] = clip8((a + b*(x-7) + c*(y-7) + 16) >> 5)
        return pred

    def _intra_chroma(self, plane, cx0, cy0, cw, mode, aT, aL):
        """Предсказание 8x8 chroma в plane (bytearray) со страйдом cw."""
        pred = [0] * 64
        get = lambda x, y: plane[y * cw + x]
        if mode == 0:                             # DC (по 4x4 квадрантам)
            for by in range(2):
                for bx in range(2):
                    xt = cx0 + bx*4; yt = cy0 + by*4
                    sT = sL = 0; hasT = aT; hasL = aL
                    if aT:
                        sT = sum(get(xt + i, cy0 - 1) for i in range(4))
                    if aL:
                        sL = sum(get(cx0 - 1, yt + j) for j in range(4))
                    # правила выбора (8.3.4)
                    useT = aT; useL = aL
                    if (bx, by) == (0, 0) or (bx, by) == (1, 1):
                        if useT and useL:
                            v = (sT + sL + 4) >> 3
                        elif useT:
                            v = (sT + 2) >> 2
                        elif useL:
                            v = (sL + 2) >> 2
                        else:
                            v = 128
                    elif (bx, by) == (1, 0):
                        if useT:
                            v = (sT + 2) >> 2
                        elif useL:
                            v = (sL + 2) >> 2
                        else:
                            v = 128
                    else:  # (0,1)
                        if useL:
                            v = (sL + 2) >> 2
                        elif useT:
                            v = (sT + 2) >> 2
                        else:
                            v = 128
                    for j in range(4):
                        for i in range(4):
                            pred[(by*4+j)*8 + bx*4+i] = v
        elif mode == 1:                           # horizontal
            for y in range(8):
                v = get(cx0 - 1, cy0 + y)
                for x in range(8):
                    pred[y*8+x] = v
        elif mode == 2:                           # vertical
            for x in range(8):
                v = get(cx0 + x, cy0 - 1)
                for y in range(8):
                    pred[y*8+x] = v
        else:                                     # plane
            corner = get(cx0 - 1, cy0 - 1)
            top = lambda x: get(cx0 + x, cy0 - 1)
            lef = lambda y: get(cx0 - 1, cy0 + y)
            H = 0; V = 0
            for x in range(4):
                H += (x + 1) * (top(4 + x) - (corner if x == 3 else top(2 - x)))
            for y in range(4):
                V += (y + 1) * (lef(4 + y) - (corner if y == 3 else lef(2 - y)))
            b = (17 * H + 16) >> 5
            c = (17 * V + 16) >> 5
            a = 16 * (lef(7) + top(7))
            for y in range(8):
                for x in range(8):
                    pred[y*8+x] = clip8((a + b*(x-3) + c*(y-3) + 16) >> 5)
        return pred


def _chroma_qp(qp, offset):
    qpi = qp + offset
    if qpi < 0:
        qpi = 0
    elif qpi > 51:
        qpi = 51
    return qpc_from_qpi(qpi)


# ============================================================================
# slice header (I) + MB-цикл + реконструкция
# ============================================================================


# ============================================================================
# Межкадровое предсказание — таблицы, MC, DPB, векторы движения
# ============================================================================

# Таблица 9-4, колонка Inter (ChromaArrayType == 1). Intra-колонка той же таблицы
# уже валидирована пиксельно-точно по выходу внешним оракулом — транскрипция верна.
_CBP_INTER = [
    0, 16, 1, 2, 4, 8, 32, 3, 5, 10, 12, 15, 47, 7, 11, 13,
    14, 6, 9, 31, 35, 37, 42, 44, 33, 34, 36, 40, 39, 43, 45, 46,
    17, 18, 20, 24, 19, 21, 26, 28, 23, 27, 29, 30, 22, 25, 38, 41,
]

# Разбиение MB на партиции: mb_type -> (список (px, py, pw, ph), shape)
# shape: 0 = общий медианный предиктор, 1 = 16x8, 2 = 8x16 (направленные спецслучаи)
_P_PARTS = {
    0: ([(0, 0, 16, 16)], 0),
    1: ([(0, 0, 16, 8), (0, 8, 16, 8)], 1),
    2: ([(0, 0, 8, 16), (8, 0, 8, 16)], 2),
}
# sub_mb_type -> список суб-партиций внутри 8x8
_SUB_PARTS = {
    0: [(0, 0, 8, 8)],
    1: [(0, 0, 8, 4), (0, 4, 8, 4)],
    2: [(0, 0, 4, 8), (4, 0, 4, 8)],
    3: [(0, 0, 4, 4), (4, 0, 4, 4), (0, 4, 4, 4), (4, 4, 4, 4)],
}

# shape B-суб (строка) → индекс _SUB_PARTS
_B_SHAPE2IDX = {'8x8': 0, '8x4': 1, '4x8': 2, '4x4': 3}


# ---------------------------------------------------------------------------
# Motion compensation (интерполяция опорной картинки)
#
# Luma — четвертьпиксельная (8.4.2.2.1): полупиксель 6-tap (1,-5,20,20,-5,1),
# четвертьпиксель — округляющее среднее двух ближайших. Промежуточные b1/h1/j1
# НЕ клипуются (точность 1/32); клипуется только итог. Центр j считается 6-tap по
# НЕклипнутым h1 — это принципиально, клип промежуточных даёт другие пиксели.
#
# Chroma — восьмипиксельная билинейка (8.4.2.2.2). Для 4:2:0 вектор хромы численно
# равен люма-вектору, но читается как 1/8 сэмпла хромы.
#
# Сэмплы вне картинки клампятся к краю — это часть стандарта, не наша вольность.
# ---------------------------------------------------------------------------

def _luma_patch(Y, W, H, x0, y0, w, h):
    """Прямоугольник опорной люмы с полем -2..+3, края заклампованы.
    patch[2 + dy][2 + dx] == ref[y0 + dy][x0 + dx]."""
    rows = []
    for dy in range(-2, h + 3):
        sy = y0 + dy
        if sy < 0:
            sy = 0
        elif sy >= H:
            sy = H - 1
        base = sy * W
        row = []
        for dx in range(-2, w + 3):
            sx = x0 + dx
            if sx < 0:
                sx = 0
            elif sx >= W:
                sx = W - 1
            row.append(Y[base + sx])
        rows.append(row)
    return rows


def _tap6(a, b, c, d, e, f):
    """6-tap (1, -5, 20, 20, -5, 1). Результат в 1/32, БЕЗ клипа."""
    return a - 5 * b + 20 * c + 20 * d - 5 * e + f


def _mc_luma(dst, dW, dx0, dy0, Y, W, H, x0, y0, w, h, mvx, mvy):
    """Люма: блок w×h из опорной Y в dst по (dx0,dy0), вектор в 1/4 пикселя."""
    xi = x0 + (mvx >> 2)          # >> на отрицательных = floor, как в стандарте
    yi = y0 + (mvy >> 2)
    xf = mvx & 3                  # & на отрицательных даёт верный остаток
    yf = mvy & 3

    if xf == 0 and yf == 0:                      # целый пиксель — копия с клампом
        if 0 <= xi and 0 <= yi and xi + w <= W and yi + h <= H:
            # Блок целиком внутри кадра — кламп по границам не нужен, копируем
            # строками-срезами вместо поэлементного цикла. Так бывает почти всегда
            # (замер: 99% блоков с целым вектором), а срез быстрее в разы: за него
            # работает сам интерпретатор, а не цикл на каждый пиксель.
            for yy in range(h):
                base = (yi + yy) * W + xi
                drow = (dy0 + yy) * dW + dx0
                dst[drow:drow + w] = Y[base:base + w]
            return
        for yy in range(h):
            sy = yi + yy
            sy = 0 if sy < 0 else (H - 1 if sy >= H else sy)
            base = sy * W
            drow = (dy0 + yy) * dW + dx0
            for xx in range(w):
                sx = xi + xx
                sx = 0 if sx < 0 else (W - 1 if sx >= W else sx)
                dst[drow + xx] = Y[base + sx]
        return

    P = _luma_patch(Y, W, H, xi, yi, w, h)

    def G(dx, dy):
        return P[2 + dy][2 + dx]

    def b1(dx, dy):                              # 6-tap горизонтально (между dx и dx+1)
        r = P[2 + dy]
        i = 2 + dx
        return _tap6(r[i - 2], r[i - 1], r[i], r[i + 1], r[i + 2], r[i + 3])

    def h1(dx, dy):                              # 6-tap вертикально (между dy и dy+1)
        i = 2 + dx
        return _tap6(P[dy][i], P[1 + dy][i], P[2 + dy][i],
                     P[3 + dy][i], P[4 + dy][i], P[5 + dy][i])

    def c5(v):
        v = (v + 16) >> 5
        return 0 if v < 0 else (255 if v > 255 else v)

    def c10(v):
        v = (v + 512) >> 10
        return 0 if v < 0 else (255 if v > 255 else v)

    def j_at(dx, dy):
        return c10(_tap6(h1(dx - 2, dy), h1(dx - 1, dy), h1(dx, dy),
                         h1(dx + 1, dy), h1(dx + 2, dy), h1(dx + 3, dy)))

    for yy in range(h):
        drow = (dy0 + yy) * dW + dx0
        for xx in range(w):
            if yf == 0:                                       # a, b, c
                b = c5(b1(xx, yy))
                if xf == 2:
                    v = b
                elif xf == 1:
                    v = (G(xx, yy) + b + 1) >> 1
                else:
                    v = (G(xx + 1, yy) + b + 1) >> 1
            elif xf == 0:                                     # d, h, n
                hh = c5(h1(xx, yy))
                if yf == 2:
                    v = hh
                elif yf == 1:
                    v = (G(xx, yy) + hh + 1) >> 1
                else:
                    v = (G(xx, yy + 1) + hh + 1) >> 1
            elif xf == 2:                                     # f, j, q
                j = j_at(xx, yy)
                if yf == 2:
                    v = j
                elif yf == 1:
                    v = (c5(b1(xx, yy)) + j + 1) >> 1
                else:
                    v = (j + c5(b1(xx, yy + 1)) + 1) >> 1
            elif yf == 2:                                     # i, k
                j = j_at(xx, yy)
                if xf == 1:
                    v = (c5(h1(xx, yy)) + j + 1) >> 1
                else:
                    v = (j + c5(h1(xx + 1, yy)) + 1) >> 1
            else:                                             # e, g, p, r
                other = c5(h1(xx, yy)) if xf == 1 else c5(h1(xx + 1, yy))
                if yf == 1:
                    v = (c5(b1(xx, yy)) + other + 1) >> 1
                else:
                    v = (other + c5(b1(xx, yy + 1)) + 1) >> 1
            dst[drow + xx] = v


def _mc_chroma(dst, dW, dx0, dy0, C, W, H, x0, y0, w, h, mvx, mvy):
    """Хрома 4:2:0: билинейка на 1/8 сэмпла."""
    xi = x0 + (mvx >> 3)
    yi = y0 + (mvy >> 3)
    xf = mvx & 7
    yf = mvy & 7
    a = (8 - xf) * (8 - yf)
    b = xf * (8 - yf)
    c = (8 - xf) * yf
    d = xf * yf
    for yy in range(h):
        s0 = yi + yy
        s1 = s0 + 1
        s0 = 0 if s0 < 0 else (H - 1 if s0 >= H else s0)
        s1 = 0 if s1 < 0 else (H - 1 if s1 >= H else s1)
        r0 = s0 * W
        r1 = s1 * W
        drow = (dy0 + yy) * dW + dx0
        for xx in range(w):
            t0 = xi + xx
            t1 = t0 + 1
            t0 = 0 if t0 < 0 else (W - 1 if t0 >= W else t0)
            t1 = 0 if t1 < 0 else (W - 1 if t1 >= W else t1)
            dst[drow + xx] = (a * C[r0 + t0] + b * C[r0 + t1] +
                              c * C[r1 + t0] + d * C[r1 + t1] + 32) >> 6


# ---------------------------------------------------------------------------
# Заголовок слайса (общий для I и P)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SliceHeader:
    first_mb: int
    slice_type: int              # 0..9 как в потоке
    stype: int                   # slice_type % 5: 0=P, 1=B, 2=I, 3=SP, 4=SI
    frame_num: int
    idr: bool
    poc_lsb: int
    num_ref_idx_l0: int
    ref_list_mod: tuple          # ((op, val), ...)
    wp: tuple                    # таблица весов или None
    no_output_prior: int
    long_term_ref: int
    adaptive_marking: int
    mmco: tuple                  # ((op, arg1, arg2), ...)
    qp_delta: int
    disable_deblock: int
    alpha_off: int
    beta_off: int
    cabac_init_idc: int = 0
    num_ref_idx_l1: int = 1      # B: активных референсов L1
    ref_list_mod_l1: tuple = ()  # B: модификации списка L1
    direct_spatial: int = 1      # B: direct_spatial_mv_pred_flag
    nal_ref_idc: int = 0         # для POC/маркировки


def _read_pred_weight_table(br, num_ref_l0, h):
    """7.3.3.2. Явное взвешенное предсказание: prediction = (pred*w + rnd) >> logWD + o.

    Кодер применяет его на затуханиях и вспышках, где обычная компенсация движения
    промахивается по яркости. Веса задаются на КАЖДУЮ опорную картинку отдельно.
    """
    lwd = br.ue()
    cwd = br.ue()
    if lwd > 7 or cwd > 7:
        raise MalformedError("log2_weight_denom=%d/%d outside 0..7" % (lwd, cwd))
    lw = []; lo = []; cw = []; co = []
    for _ in range(num_ref_l0):
        h.touch("pred-weight")           # длинный список опорных сам себя топит
        if br.u1():                                  # luma_weight_l0_flag
            wgt = br.se(); off = br.se()
            if not (-128 <= wgt <= 127) or not (-128 <= off <= 127):
                raise MalformedError("luma weight/offset outside -128..127")
        else:
            wgt = 1 << lwd; off = 0
        lw.append(wgt); lo.append(off)
        if br.u1():                                  # chroma_weight_l0_flag
            ws = []; os_ = []
            for _j in range(2):
                a = br.se(); b = br.se()
                if not (-128 <= a <= 127) or not (-128 <= b <= 127):
                    raise MalformedError("chroma weight/offset outside -128..127")
                ws.append(a); os_.append(b)
        else:
            ws = [1 << cwd, 1 << cwd]; os_ = [0, 0]
        cw.append(tuple(ws)); co.append(tuple(os_))
    return (lwd, tuple(lw), tuple(lo), cwd, tuple(cw), tuple(co))


def _read_pred_weight_table_b(br, num_ref_l0, num_ref_l1, h):
    """7.3.3.2 для B: явные веса L0 и L1. Возвращает (wpL0, wpL1), каждый в
    формате _read_pred_weight_table."""
    lwd = br.ue()
    cwd = br.ue()
    if lwd > 7 or cwd > 7:
        raise MalformedError("log2_weight_denom=%d/%d outside 0..7" % (lwd, cwd))

    def read_list(n):
        lw = []; lo = []; cw = []; co = []
        for _ in range(n):
            h.touch("pred-weight-b")
            if br.u1():
                wgt = br.se(); off = br.se()
            else:
                wgt = 1 << lwd; off = 0
            lw.append(wgt); lo.append(off)
            if br.u1():
                ws = []; os_ = []
                for _j in range(2):
                    ws.append(br.se()); os_.append(br.se())
            else:
                ws = [1 << cwd, 1 << cwd]; os_ = [0, 0]
            cw.append(tuple(ws)); co.append(tuple(os_))
        return (lwd, tuple(lw), tuple(lo), cwd, tuple(cw), tuple(co))

    wpL0 = read_list(num_ref_l0)
    wpL1 = read_list(num_ref_l1)
    return (wpL0, wpL1)


def _handle_frame_num_gap(dpb, sps, frame_num, prev_ref_fn, h):
    """8.2.5.2: frame_num прыгнул — значит опорные кадры где-то потерялись.

    Если поток этого не разрешал (gaps_in_frame_num_value_allowed_flag=0) — он битый.
    Если разрешал, за каждый пропущенный номер в DPB заводится «несуществующий» кадр:
    у него нет пикселей, но он занимает место и двигает скользящее окно. Соответствующий
    стандарту поток на такой кадр не сошлётся; если сошлётся — это MalformedError.
    """
    mfn = 1 << sps.log2_max_frame_num
    if frame_num == prev_ref_fn or frame_num == (prev_ref_fn + 1) % mfn:
        return
    if not sps.gaps_in_frame_num_allowed:
        raise MalformedError(
            "frame_num gap (%d after %d) although the stream forbids gaps"
            % (frame_num, prev_ref_fn))
    fn = (prev_ref_fn + 1) % mfn
    guard = 0
    while fn != frame_num:
        h.touch("frame-num-gap")         # накрутка задушит поток фиктивных кадров
        dpb.update_pic_nums(fn)
        dpb.sliding_window()
        dpb.store(None, fn, -1)          # pic=None: пикселей нет, ссылаться нельзя
        fn = (fn + 1) % mfn
        guard += 1
        if guard > mfn:
            raise MalformedError("frame_num gap is inconsistent")


# ---------------------------------------------------------------------------
# СЧЁТЧИКИ ПОКРЫТИЯ: какие возможности стандарта реально исполнились.
#
# Регрессия раньше перечисляла клипы по ИМЕНАМ и не знала, что они задевают.
# Так клип p_tr8 «проверялся», хотя его не существовало, а PCM и матрицы
# квантования не встречались вовсе — и нативное ядро на них ошибалось молча.
#
# Здесь декодер сам сообщает, что он встретил. Считается на уровне заголовка
# слайса — это копейки, горячий путь не трогается. По умолчанию выключено,
# регрессия включает.
# ---------------------------------------------------------------------------
def _count(stats, k):
    """Признак потока — в отчёт вызывающего (stats), если он его просил."""
    if stats is not None:
        stats[k] = stats.get(k, 0) + 1


def _count_slice(stats, sh, sps, pps):
    """Признаки слайса — в отчёт вызывающего: какие возможности потока встретились."""
    # Порядок типов — как в декодере: 0=P, 1=B, 2=I, 3=SP, 4=SI.
    _count(stats, ("P", "B", "I", "SP", "SI")[sh.stype % 5] + " slice")
    _count(stats, "CABAC" if pps.entropy_coding_mode else "CAVLC")
    if sh.idr:
        _count(stats, "IDR")
    if sh.stype % 5 == 1:
        _count(stats, "spatial direct" if sh.direct_spatial else "temporal direct")
    if sh.wp is not None:
        _count(stats, "explicit weighting")
    if sh.stype % 5 == 1 and getattr(pps, "weighted_bipred_idc", 0) == 2:
        _count(stats, "implicit weighting")
    if sh.long_term_ref or any(op in (3, 6) for op, *_ in (sh.mmco or ())):
        _count(stats, "long-term references")
    if sh.mmco:
        _count(stats, "MMCO")
    if sh.ref_list_mod or sh.ref_list_mod_l1:
        _count(stats, "reference list modification")
    if sh.disable_deblock == 1:
        _count(stats, "deblocking off")
    elif sh.disable_deblock == 2:
        _count(stats, "deblocking off at slice edges")
    if getattr(pps, "transform_8x8_mode", 0):
        _count(stats, "8x8 transform")
    if getattr(sps, "scaling_mats", None) or getattr(pps, "scaling_mats", None):
        _count(stats, "scaling matrices")
    if pps.second_chroma_qp_offset != pps.chroma_qp_offset:
        _count(stats, "two chroma qp offsets")
    if not getattr(sps, "direct_8x8_inference", 1):
        _count(stats, "4x4 direct inference")
    if sh.first_mb:
        _count(stats, "several slices per frame")


def _read_slice_header(br, sps, pps, idr, nal_ref_idc, h, limits):
    """7.3.3. Возвращает SliceHeader. Неподдержанное отсекается ЗДЕСЬ:
    бояться и отказывать надо при разборе, до пиксельной работы."""
    first_mb = br.ue()
    h.fear_bits(first_mb)
    slice_type = br.ue()
    if slice_type > 9:
        raise MalformedError("slice_type=%d outside 0..9" % slice_type)
    st = slice_type % 5
    if st in (3, 4):
        raise UnsupportedError("SP/SI slices are not supported")
    br.ue()                                          # pic_parameter_set_id
    frame_num = br.u(sps.log2_max_frame_num)
    if idr:
        br.ue()                                      # idr_pic_id
    poc_lsb = 0
    if sps.poc_type == 0:
        poc_lsb = br.u(sps.log2_max_poc_lsb)
        if pps.bottom_field_poc_present:
            br.se()                                  # delta_pic_order_cnt_bottom
    elif sps.poc_type == 1 and not sps.delta_poc_always_zero:
        br.se()
        if pps.bottom_field_poc_present:
            br.se()
    if pps.redundant_pic_cnt_present:
        br.ue()                                      # redundant_pic_cnt

    num_ref_l0 = pps.num_ref_idx_l0
    num_ref_l1 = getattr(pps, "num_ref_idx_l1", 1)
    mods = []
    mods_l1 = []
    direct_spatial = 1                               # B: direct_spatial_mv_pred_flag
    if st == 1:                                       # B: direct_spatial_mv_pred_flag
        direct_spatial = br.u1()
    if st in (0, 1):                                 # P или B
        if br.u1():                                  # num_ref_idx_active_override_flag
            num_ref_l0 = br.ue() + 1
            h.fear_bits(num_ref_l0)
            if num_ref_l0 > limits.max_ref_frames:
                raise LimitExceededError("num_ref_idx_l0=%d > %d"
                                         % (num_ref_l0, limits.max_ref_frames))
            if st == 1:                              # B: ещё и L1
                num_ref_l1 = br.ue() + 1
                h.fear_bits(num_ref_l1)
                if num_ref_l1 > limits.max_ref_frames:
                    raise LimitExceededError("num_ref_idx_l1=%d > %d"
                                             % (num_ref_l1, limits.max_ref_frames))
        if br.u1():                                  # ref_pic_list_modification_flag_l0
            while True:
                op = br.ue()
                if op == 3:
                    break
                if op > 3:
                    raise MalformedError("modification_of_pic_nums_idc=%d" % op)
                mods.append((op, br.ue()))
                h.touch("ref-list-mod")              # накрутка задушит бесконечный список
        if st == 1:                                  # B: ref_pic_list_modification_flag_l1
            if br.u1():
                while True:
                    op = br.ue()
                    if op == 3:
                        break
                    if op > 3:
                        raise MalformedError("modification_of_pic_nums_idc l1=%d" % op)
                    mods_l1.append((op, br.ue()))
                    h.touch("ref-list-mod-l1")
    wp = None
    if st == 0 and pps.weighted_pred:
        wp = _read_pred_weight_table(br, num_ref_l0, h)
    elif st == 1 and getattr(pps, "weighted_bipred_idc", 0) == 1:
        # explicit weighted bipred: таблица весов для L0 и L1
        wp = _read_pred_weight_table_b(br, num_ref_l0, num_ref_l1, h)

    no_out = ltr = adaptive = 0
    mmco = []
    if nal_ref_idc != 0:
        if idr:
            no_out = br.u1()                         # no_output_of_prior_pics_flag
            ltr = br.u1()                            # long_term_reference_flag
        else:
            adaptive = br.u1()
            if adaptive:
                while True:
                    op = br.ue()
                    if op == 0:
                        break
                    if op > 6:
                        raise MalformedError("memory_management_control_op=%d" % op)
                    a1 = a2 = 0
                    if op in (1, 3):
                        a1 = br.ue()                 # difference_of_pic_nums_minus1
                    elif op == 2:
                        a1 = br.ue()                 # long_term_pic_num
                    elif op == 4:
                        a1 = br.ue()                 # max_long_term_frame_idx_plus1
                    if op in (3, 6):
                        a2 = br.ue()                 # long_term_frame_idx
                    mmco.append((op, a1, a2))
                    h.touch("mmco")                  # список не может расти бесконечно

    # cabac_init_idc (7.3.3): присутствует ТОЛЬКО если CABAC И слайс не I/SI.
    # Без этого P/B-слайсы с CABAC съезжают на 1 ue(v) → ddf читается из мусора.
    if pps.entropy_coding_mode and st not in (2, 4):     # st: 0=P,1=B,2=I,3=SP,4=SI
        cabac_init_idc = br.ue()
        if cabac_init_idc > 2:
            raise MalformedError("cabac_init_idc=%d outside 0..2" % cabac_init_idc)
    else:
        cabac_init_idc = 0

    qp_delta = br.se()
    ddf = 0
    ao = bo = 0
    if pps.deblock_control_present:
        ddf = br.ue()
        if ddf > 2:
            raise MalformedError("disable_deblocking_filter_idc=%d" % ddf)
        if ddf != 1:
            ao = br.se() * 2
            bo = br.se() * 2
    return SliceHeader(first_mb, slice_type, st, frame_num, idr, poc_lsb,
                       num_ref_l0, tuple(mods), wp, no_out, ltr, adaptive,
                       tuple(mmco), qp_delta, ddf, ao, bo, cabac_init_idc,
                       num_ref_l1, tuple(mods_l1), direct_spatial, nal_ref_idc)


# ---------------------------------------------------------------------------
# DPB — буфер опорных картинок.
#
# Кортизол — это ИМЕННО он. Видеокодек устроен как «фон плюс транзит»:
# опорные кадры живут, декодируемый кадр приходит и уходит. Монотонная предоплата
# насчитала бы все кадры фильма и выжгла бы запас на честном ролике; кортизол со
# спадом видит правду — пик равен DPB плюс текущий кадр.
# ---------------------------------------------------------------------------

def release_picture(homeo, pic):
    """Отпустить выданную картинку: кортизол вниз, когда её отпустил ПОСЛЕДНИЙ держатель.

    Кадр из iter_pictures принадлежит вызывающему. Пока он его держит, память жива,
    и кортизол обязан это видеть — даже если DPB картинку уже вытеснил.
    """
    if pic.holds <= 0:
        return
    pic.holds -= 1
    if pic.holds == 0:
        homeo.release(pic.nbytes)


class _Ref:
    """Одна опорная картинка в DPB."""
    __slots__ = ("pic", "frame_num", "wrap", "pic_num", "lt", "lt_idx", "uid")

    def __init__(self, pic, frame_num, uid):
        self.pic = pic
        self.frame_num = frame_num
        self.wrap = frame_num
        self.pic_num = frame_num
        self.lt = False
        self.lt_idx = -1
        self.uid = uid


class _DPB:
    __slots__ = ("cap", "max_frame_num", "refs", "h", "max_lt")

    def __init__(self, sps, homeo):
        self.cap = max(1, sps.max_num_ref_frames)
        self.max_frame_num = 1 << sps.log2_max_frame_num
        self.refs = []
        self.h = homeo
        self.max_lt = -1

    def _drop(self, r):
        self.refs.remove(r)
        if r.pic is None:                    # «несуществующий» кадр из разрыва frame_num
            return
        r.pic.kept = False
        release_picture(self.h, r.pic)       # DPB отпустил; вызывающий мог не отпустить

    def clear(self):
        for r in list(self.refs):
            self._drop(r)
        self.max_lt = -1

    def update_pic_nums(self, frame_num):
        """8.2.4.1: FrameNumWrap / PicNum относительно текущего frame_num."""
        for r in self.refs:
            if r.lt:
                continue
            r.wrap = (r.frame_num - self.max_frame_num
                      if r.frame_num > frame_num else r.frame_num)
            r.pic_num = r.wrap

    def init_list0(self, sh, frame_num):
        """8.2.4.2.1 + 8.2.4.3.1: инициализация и модификация списка L0 для P."""
        st = sorted((r for r in self.refs if not r.lt), key=lambda r: -r.pic_num)
        lt = sorted((r for r in self.refs if r.lt), key=lambda r: r.lt_idx)
        lst = st + lt
        n = sh.num_ref_idx_l0
        if sh.ref_list_mod:
            return self._modify_list0(lst, sh.ref_list_mod, frame_num, n)
        # Без модификаций: обрезаем или дозаполняем до n.
        # По стандарту при недостатке картинок список не может быть длиннее
        # реального числа, но num_ref_idx может это превышать — хвост None
        # (декодер обязан не встретить такой ref_idx в корректном потоке).
        if len(lst) < n:
            lst = lst + [None] * (n - len(lst))
        return lst[:n]

    def _modify_list0(self, lst, mods, frame_num, num_ref):
        """8.2.4.3.1: перестановка списка ссылок. lst — начальный (short desc + long).
        Строим массив длины num_ref, дозаполняя повтором последней доступной
        картинки (как делают референсные декодеры при нехватке), затем применяем
        modification_of_pic_nums_idc со сдвигом."""
        max_pic = self.max_frame_num                 # MaxPicNum для кадров
        # начальный массив длины num_ref: реальные картинки + дозаполнение
        base = list(lst)
        if not base:
            base = [None]
        out = []
        for i in range(num_ref):
            out.append(base[i] if i < len(base) else base[len(base) - 1])
        cur = frame_num
        pred = cur
        refIdx = 0
        for op, val in mods:
            if op == 2:                              # long-term
                pick = next((r for r in self.refs
                             if r.lt and r.lt_idx == val), None)
            else:
                d = val + 1
                if op == 0:
                    pred = (pred - d) % max_pic
                else:
                    pred = (pred + d) % max_pic
                pnum = pred - max_pic if pred > cur else pred
                pick = next((r for r in self.refs
                             if not r.lt and r.pic_num == pnum), None)
            if pick is None:
                # картинки нет — оставляем дефолт на этой позиции
                refIdx += 1
                continue
            # сдвиг: вставить pick на refIdx, сдвинуть остальные вправо,
            # убрать дубликат этого pick далее по списку (8.2.4.3.1)
            for i in range(num_ref - 1, refIdx, -1):
                out[i] = out[i - 1]
            out[refIdx] = pick
            # удалить следующий дубликат pick (nIdx поиск)
            nIdx = refIdx + 1
            for i in range(refIdx + 1, num_ref):
                cand = out[i]
                if cand is not pick:
                    out[nIdx] = cand
                    nIdx += 1
            refIdx += 1
        return out[:num_ref]

    def init_lists_b(self, sh, cur_poc):
        """8.2.4.2.3: списки L0 и L1 для B-слайса по POC.
        L0: сначала опорные с POC < cur (по убыванию POC), потом POC > cur (по
        возрастанию). L1: сначала POC > cur (по возрастанию), потом POC < cur
        (по убыванию). Long-term идут после short-term (по lt_idx)."""
        st = [r for r in self.refs if not r.lt]
        lt = sorted((r for r in self.refs if r.lt), key=lambda r: r.lt_idx)
        # short-term по POC относительно текущего
        before = sorted((r for r in st if r.pic.poc < cur_poc),
                        key=lambda r: -r.pic.poc)   # убывание
        after = sorted((r for r in st if r.pic.poc > cur_poc),
                       key=lambda r: r.pic.poc)     # возрастание
        l0 = before + after + lt
        l1 = after + before + lt
        # если L0==L1 и длина>1, поменять местами первые два в L1 (8.2.4.2.3)
        if len(l1) > 1 and [id(x) for x in l0] == [id(x) for x in l1]:
            l1[0], l1[1] = l1[1], l1[0]
        # применить модификации / обрезать-дозаполнить до num_ref
        n0 = sh.num_ref_idx_l0
        n1 = sh.num_ref_idx_l1
        if sh.ref_list_mod:
            l0 = self._modify_list0(l0, sh.ref_list_mod, sh.frame_num, n0)
        else:
            l0 = self._fit_list(l0, n0)
        if sh.ref_list_mod_l1:
            l1 = self._modify_list0(l1, sh.ref_list_mod_l1, sh.frame_num, n1)
        else:
            l1 = self._fit_list(l1, n1)
        return l0, l1

    def _fit_list(self, lst, n):
        """Обрезать/дозаполнить список до n записей (повтор последней при нехватке)."""
        if not lst:
            return [None] * n
        if len(lst) >= n:
            return lst[:n]
        return lst + [lst[-1]] * (n - len(lst))

    def sliding_window(self):
        """8.2.5.3: место кончилось — выкидываем short-term с наименьшим FrameNumWrap."""
        if len(self.refs) < self.cap:
            return
        st = [r for r in self.refs if not r.lt]
        if not st:
            raise MalformedError("DPB is full of long-term pictures, sliding window impossible")
        self._drop(min(st, key=lambda r: r.wrap))

    def apply_mmco(self, mmco, frame_num):
        """8.2.5.4. Возвращает True, если текущий кадр помечен long-term (MMCO 6)."""
        cur_lt = False
        cur_lt_idx = -1
        for op, a1, a2 in mmco:
            if op == 1:                                   # short-term -> unused
                pnum = frame_num - (a1 + 1)
                r = next((x for x in self.refs if not x.lt and x.pic_num == pnum), None)
                if r is not None:
                    self._drop(r)
            elif op == 2:                                 # long-term -> unused
                r = next((x for x in self.refs if x.lt and x.lt_idx == a1), None)
                if r is not None:
                    self._drop(r)
            elif op == 3:                                 # short-term -> long-term
                pnum = frame_num - (a1 + 1)
                r = next((x for x in self.refs if not x.lt and x.pic_num == pnum), None)
                old = next((x for x in self.refs if x.lt and x.lt_idx == a2), None)
                if old is not None and old is not r:
                    self._drop(old)
                if r is not None:
                    r.lt = True
                    r.lt_idx = a2
            elif op == 4:                                 # max_long_term_frame_idx_plus1
                self.max_lt = a1 - 1
                for x in [x for x in self.refs if x.lt and x.lt_idx > self.max_lt]:
                    self._drop(x)
            elif op == 5:                                 # всё unused
                self.clear()
            elif op == 6:                                 # текущий -> long-term
                old = next((x for x in self.refs if x.lt and x.lt_idx == a2), None)
                if old is not None:
                    self._drop(old)
                cur_lt = True
                cur_lt_idx = a2
        return cur_lt, cur_lt_idx

    def store(self, pic, frame_num, uid, lt=False, lt_idx=-1):
        r = _Ref(pic, frame_num, uid)
        r.lt = lt
        r.lt_idx = lt_idx
        if pic is not None:
            pic.kept = True
            pic.holds += 1                   # теперь картинку держат двое
        self.refs.append(r)
        self.update_pic_nums(frame_num)


# ---------------------------------------------------------------------------
# Предсказание векторов движения (8.4.1.3)
# ---------------------------------------------------------------------------

def _nb4(sd, bx, by):
    """Соседний 4x4 в сетке кадра: (доступен, refIdx, mvx, mvy).

    «Доступен» = блок внутри картинки, уже декодирован И лежит в том же слайсе.
    Intra-сосед доступен, но имеет refIdx = -1 и нулевой вектор — стандарт различает
    эти два случая, и от различия зависит правило «B и C недоступны → берём A».
    """
    if bx < 0 or by < 0 or bx >= sd.W4 or by >= sd.H4:
        return (False, -1, 0, 0)
    i = by * sd.W4 + bx
    if not sd.dec4[i]:
        return (False, -1, 0, 0)
    if sd.mb_slice[(by >> 2) * sd.mbW + (bx >> 2)] != sd.cur_slice:
        return (False, -1, 0, 0)
    return (True, sd.refi4[i], sd.mvx4[i], sd.mvy4[i])


def _median3(a, b, c):
    return a + b + c - min(a, b, c) - max(a, b, c)


def _nb4_list(sd, bx, by, refi_arr, mvx_arr, mvy_arr):
    """Как _nb4, но по переданным массивам (для L1). Возвращает
    (доступен, refIdx, mvx, mvy)."""
    if bx < 0 or by < 0 or bx >= sd.W4 or by >= sd.H4:
        return (False, -1, 0, 0)
    i = by * sd.W4 + bx
    if not sd.dec4[i]:
        return (False, -1, 0, 0)
    if sd.mb_slice[(by >> 2) * sd.mbW + (bx >> 2)] != sd.cur_slice:
        return (False, -1, 0, 0)
    return (True, refi_arr[i], mvx_arr[i], mvy_arr[i])


def _mvp_list(sd, mx, my, px, py, pw, refidx, shape, refi_arr, mvx_arr, mvy_arr):
    """MVP (8.4.1.3) по произвольному списку (для L1). Копия _mvp с массивами."""
    bx = mx * 4 + (px >> 2)
    by = my * 4 + (py >> 2)
    A = _nb4_list(sd, bx - 1, by, refi_arr, mvx_arr, mvy_arr)
    B = _nb4_list(sd, bx, by - 1, refi_arr, mvx_arr, mvy_arr)
    if _c_unavail_geom(px, py, pw):
        C = (False, -1, 0, 0)
    else:
        C = _nb4_list(sd, bx + (pw >> 2), by - 1, refi_arr, mvx_arr, mvy_arr)
    if not C[0]:
        C = _nb4_list(sd, bx - 1, by - 1, refi_arr, mvx_arr, mvy_arr)
    if (not B[0]) and (not C[0]) and A[0]:
        B = A
        C = A
    if shape == 1:
        if py == 0 and B[1] == refidx:
            return B[2], B[3]
        if py == 8 and A[1] == refidx:
            return A[2], A[3]
    elif shape == 2:
        if px == 0 and A[1] == refidx:
            return A[2], A[3]
        if px == 8 and C[1] == refidx:
            return C[2], C[3]
    same = [n for n in (A, B, C) if n[1] == refidx]
    if len(same) == 1:
        return same[0][2], same[0][3]
    return (_median3(A[2], B[2], C[2]), _median3(A[3], B[3], C[3]))


def _c_unavail_geom(px, py, pw):
    """Геометрическое правило доступности верхне-правого соседа C для MVP. px,py — смещение блока внутри MB (пиксели),
    pw — ширина блока. Возвращает True, если C надо заглушить (→ замещение D).

    Z-порядок обхода партиций внутри MB высечен в стандарте, поэтому «декодирован
    ли блок C к моменту предсказания» — чистая функция координат, без рантайм-
    состояния. C пробуется в (px+pw, py-1).
    """
    if py > 0:                                   # строка C внутри текущего MB
        if px < 8:                               # блок в левом столбце квадрантов
            if py == 8:
                if pw == 16:
                    return True                  # нижняя 16x8: C=(16,7) — правый MB
                # иначе C=(8,7) — верхне-правый квадрант, УЖЕ декодирован
            elif px + pw == 8:
                return True                      # C перелез в правый квадрант той же половины — позже
        elif px + pw == 16:
            return True                          # C за правым краем MB — правый MB не декодирован
    return False


def _mvp(sd, mx, my, px, py, pw, refidx, shape):
    """mvpLX для партиции со смещением (px,py) и шириной pw (люма-сэмплы)."""
    bx = mx * 4 + (px >> 2)
    by = my * 4 + (py >> 2)
    A = _nb4(sd, bx - 1, by)
    B = _nb4(sd, bx, by - 1)
    if _c_unavail_geom(px, py, pw):
        C = (False, -1, 0, 0)
    else:
        C = _nb4(sd, bx + (pw >> 2), by - 1)
    if not C[0]:
        C = _nb4(sd, bx - 1, by - 1)                 # C недоступен -> берём D
    if (not B[0]) and (not C[0]) and A[0]:           # 8.4.1.3.1
        B = A
        C = A
    if shape == 1:                                   # 16x8: направленные спецслучаи
        if py == 0 and B[1] == refidx:
            return B[2], B[3]
        if py == 8 and A[1] == refidx:
            return A[2], A[3]
    elif shape == 2:                                 # 8x16
        if px == 0 and A[1] == refidx:
            return A[2], A[3]
        if px == 8 and C[1] == refidx:
            return C[2], C[3]
    same = [n for n in (A, B, C) if n[1] == refidx]
    if len(same) == 1:
        return same[0][2], same[0][3]
    return (_median3(A[2], B[2], C[2]), _median3(A[3], B[3], C[3]))


def _pskip_mv(sd, mx, my):
    """8.4.1.1: вектор P_Skip. Нулевой, если слева/сверху нет данных или сосед
    уже смотрит в опорную 0 нулевым вектором."""
    bx = mx * 4
    by = my * 4
    A = _nb4(sd, bx - 1, by)
    B = _nb4(sd, bx, by - 1)
    if (not A[0]) or (not B[0]) or \
       (A[1] == 0 and A[2] == 0 and A[3] == 0) or \
       (B[1] == 0 and B[2] == 0 and B[3] == 0):
        return 0, 0
    return _mvp(sd, mx, my, 0, 0, 16, 0, 0)


# ---------------------------------------------------------------------------
# Inter-макроблок
# ---------------------------------------------------------------------------

def _store_mv(sd, mx, my, px, py, pw, ph, refidx, refuid, mvx, mvy):
    """Записать вектор партиции во все её 4x4 блоки и пометить их декодированными."""
    W4 = sd.W4
    for yy in range(py >> 2, (py + ph) >> 2):
        row = (my * 4 + yy) * W4 + mx * 4
        for xx in range(px >> 2, (px + pw) >> 2):
            i = row + xx
            sd.mvx4[i] = mvx
            sd.mvy4[i] = mvy
            sd.refi4[i] = refidx
            sd.refid4[i] = refuid
            sd.dec4[i] = 1


def _weight_plane(plane, stride, x0, y0, w, h, wgt, off, logWD):
    """Явное взвешивание предсказания (8.4.2.3.2). Идёт ПОВЕРХ уже посчитанной MC,
    до прибавления невязки. >> на отрицательных в Python = арифметический, как в стандарте.

    Ранний выход при НЕЙТРАЛЬНЫХ весах: если множитель равен единице в своём масштабе,
    а смещение нулевое, результат ТОЧНО равен исходному значению (проверено перебором
    всех 256 значений пикселя для logWD 0..7) — проходить по пикселям незачем.
    На обычных потоках такими оказываются ВСЕ вызовы (замер: high720/main/b_main —
    100%), настоящее взвешивание встречается редко (плавные переходы, затемнения).
    """
    if off == 0 and wgt == (1 << logWD if logWD >= 1 else 1):
        return
    if logWD >= 1:
        rnd = 1 << (logWD - 1)
        for y in range(h):
            base = (y0 + y) * stride + x0
            for x in range(w):
                plane[base + x] = clip8(((plane[base + x] * wgt + rnd) >> logWD) + off)
    else:
        for y in range(h):
            base = (y0 + y) * stride + x0
            for x in range(w):
                plane[base + x] = clip8(plane[base + x] * wgt + off)


def _mc_part(sd, ref_pic, mx, my, px, py, pw, ph, mvx, mvy, refidx):
    """Компенсация движения одной партиции (люма + обе хромы) + взвешивание."""
    # тяжёлая работа MB (6-tap интерполяция) пропорциональна площади
    # партиции. Заряжаем грубо за партицию (пиксели ≪ 1, батч — не капля на пиксель),
    # чтобы MB с многими суб-партициями платил больше, чем плоский 16x16.
    pic = sd.pic
    _mc_luma(pic.Y, pic.w, mx * 16 + px, my * 16 + py,
             ref_pic.Y, ref_pic.w, ref_pic.h,
             mx * 16 + px, my * 16 + py, pw, ph, mvx, mvy)
    cx = mx * 8 + (px >> 1)
    cy = my * 8 + (py >> 1)
    cwid = pw >> 1
    chgt = ph >> 1
    for s, dst in ((ref_pic.Cb, pic.Cb), (ref_pic.Cr, pic.Cr)):
        _mc_chroma(dst, pic.cw, cx, cy, s, ref_pic.cw, ref_pic.ch,
                   cx, cy, cwid, chgt, mvx, mvy)
    wp = sd.wp
    if wp is not None:
        if not isinstance(wp, (tuple, list)) or len(wp) != 6:
            raise MalformedError("weighted prediction table has a wrong shape")
        lwd, lw, lo, cwd, cw, co = wp
        if refidx < 0 or refidx >= len(lw) or refidx >= len(lo) \
                or refidx >= len(cw) or refidx >= len(co):
            raise MalformedError("weighted prediction: refidx=%d outside the weight table" % refidx)
        _weight_plane(pic.Y, pic.w, mx * 16 + px, my * 16 + py, pw, ph,
                      lw[refidx], lo[refidx], lwd)
        _weight_plane(pic.Cb, pic.cw, cx, cy, cwid, chgt, cw[refidx][0], co[refidx][0], cwd)
        _weight_plane(pic.Cr, pic.cw, cx, cy, cwid, chgt, cw[refidx][1], co[refidx][1], cwd)


def _mb_qp_update(sd, br):
    """mb_qp_delta с оборачиванием (7.4.5): QPY = (QPY + delta + 52) % 52."""
    delta = br.se()
    if not (-26 <= delta <= 25):
        raise MalformedError("mb_qp_delta=%d out of range" % delta)
    sd.qp = (sd.qp + delta + 52) % 52




def _parse_inter_residual(sd, br, mx, my, cbp_luma, cbp_chroma):
    """ФАЗА 1: парс невязки inter-MB. Складывает raster-коэффициенты в структуру, НЕ
    трогает пиксели. nz_luma/nz_cb/nz_cr обновляются (сырьё nC для соседей). Возвращает
    dict с полями для фазы 2 (_apply_inter_residual)."""
    a = sd.mb_addr(mx, my)
    Z = ZIGZAG4
    res = {"tr8": sd.mb_tr8[a], "cbp_luma": cbp_luma, "cbp_chroma": cbp_chroma,
           "qp": sd.qp, "luma8": None, "luma4": None, "cdc": None, "cac": None}
    if sd.mb_tr8[a]:                                 # inter 8x8 CAVLC
        for b8 in range(4):
            if not (cbp_luma & (1 << b8)):
                continue
            bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
            tc_total = 0
            base8 = _CS.luma8_off(b8)
            for i4 in range(4):
                sbx = (bx8 >> 2) + (i4 & 1); sby = (by8 >> 2) + (i4 >> 1)
                blk4 = _BLK4_INV[(sbx, sby)]
                nc = sd._nc_luma(mx, my, blk4)
                # СЛОТ: в CAVLC блок 8x8 читается ЧЕТЫРЬМЯ блоками 4x4, и у
                # каждого своя четверть общей таблицы порядка.
                sd.csink.bind(a, base8, _CAVLC8_SCAN[16 * i4:16 * i4 + 16])
                _, tc = residual_block_cavlc(br, nc, 16, sink=sd.csink)
                sd.nz_luma[a][blk4] = tc
                tc_total += tc
            if tc_total:
                sd.coeff_present[a] = 1
    else:
        for blk in range(16):
            if not (cbp_luma & (1 << (blk >> 2))):
                continue
            nc = sd._nc_luma(mx, my, blk)
            sd.csink.bind(a, _CS.luma_off(blk), Z)
            _, tc = residual_block_cavlc(br, nc, 16, sink=sd.csink)
            sd.nz_luma[a][blk] = tc
            if tc:
                sd.coeff_present[a] = 1

    # chroma
    nzarrs = (sd.nz_cb[a], sd.nz_cr[a])
    if cbp_chroma & 3:
        for comp in (0, 1):
            sd.csink.bind(a, _CS.chroma_dc_off(comp), _Z_DC2)
            _, tc = residual_block_cavlc(br, -1, 4, sink=sd.csink)
            if tc:
                sd.coeff_present[a] = 1
    if cbp_chroma == 0:
        return res
    for comp in (0, 1):
        nzarr = nzarrs[comp]
        for cb in range(4):
            if cbp_chroma & 2:
                nc = sd._nc_chroma(mx, my, comp, cb)
                sd.csink.bind(a, _CS.chroma_ac_off(comp, cb), _Z_AC)
                _, tc = residual_block_cavlc(br, nc, 15, sink=sd.csink)
                nzarr[cb] = tc
                if tc:
                    sd.coeff_present[a] = 1
    return res


def _apply_inter_residual(sd, mx, my, res=None):
    """ФАЗА 2: применить спарсенную невязку inter-MB поверх MC-предсказания (уже в
    плоскостях). dequant+idct+add. Все поля — из fm."""
    # Есть ли невязка — по картам блоков из fm, а не по наличию словаря:
    # воркеру словарь больше не передаётся. Нулевые карты — наложение ничего
    # бы не добавило, так что это эквивалентно прежней проверке.
    _a0 = sd.mb_addr(mx, my)
    if not (sd.fm.cbp_luma[_a0] or sd.fm.cbp_chroma[_a0]):
        return
    Z = ZIGZAG4
    a = sd.mb_addr(mx, my)      # адрес макроблока: по нему находим слот
    pic = sd.pic
    w = pic.w
    qp = sd.fm.qp[a]          # качество из единого набора полей
    cbp_luma = sd.fm.cbp_luma[a]; cbp_chroma = sd.fm.cbp_chroma[a]
    if sd.fm.use_tr8[a]:
        ls8 = sd.ls8_for(False)
        # СЛОТ: блоки лежат на своих местах в кадре. Обходим только те, что
        # отмечены картой — пустые пропускаем без чтения.
        for b8 in range(4):
            if not (cbp_luma & (1 << b8)):
                continue
            bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
            x0 = mx * 16 + bx8; y0 = my * 16 + by8
            o = a * _CS.SLOT + _CS.luma8_off(b8)
            d = dequant_8x8(sd.coeff[o:o + 64], qp, ls8)
            r = idct_8x8(d)
            for yy in range(8):
                base = (y0 + yy) * w + x0
                for xx in range(8):
                    pic.Y[base + xx] = clip8(pic.Y[base + xx] + r[yy * 8 + xx])
    else:
        ls4 = sd.ls4_for(False, 0)
        for blk in range(16):
            if not (cbp_luma & (1 << (blk >> 2))):
                continue
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4; y0 = my * 16 + by * 4
            o = a * _CS.SLOT + _CS.luma_off(blk)
            d = dequant_4x4(sd.coeff[o:o + 16], qp, False, ls4)
            r = idct_4x4(d)
            for yy in range(4):
                base = (y0 + yy) * w + x0
                for xx in range(4):
                    pic.Y[base + xx] = clip8(pic.Y[base + xx] + r[yy * 4 + xx])

    if cbp_chroma == 0:
        return
    qpc_comp = (_chroma_qp(qp, sd.pps.chroma_qp_offset),
                _chroma_qp(qp, sd.pps.second_chroma_qp_offset))
    cw = pic.cw
    cx0 = mx * 8; cy0 = my * 8
    planes = (pic.Cb, pic.Cr)
    dc4s = [(0, 0, 0, 0), (0, 0, 0, 0)]
    if cbp_chroma & 3:
        for comp in (0, 1):
            o = a * _CS.SLOT + _CS.chroma_dc_off(comp)
            dc4s[comp] = hadamard_2x2_chroma_dc(
                sd.coeff[o:o + 4], qpc_comp[comp], sd.ls4_for(False, comp + 1))
    for comp in (0, 1):
        plane = planes[comp]
        dc4 = dc4s[comp]
        for cb in range(4):
            bx = cb & 1; by = cb >> 1
            x0 = cx0 + bx * 4; y0 = cy0 + by * 4
            o = a * _CS.SLOT + _CS.chroma_ac_off(comp, cb)
            d = dequant_4x4(sd.coeff[o:o + 16], qpc_comp[comp], True,
                            sd.ls4_for(False, comp + 1))
            d[0] = dc4[by * 2 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                base = (y0 + yy) * cw + x0
                for xx in range(4):
                    plane[base + xx] = clip8(plane[base + xx] + r[yy * 4 + xx])


def _finish_inter_mb(sd, mx, my):
    """Пометить MB как декодированный inter и заполнить сетку nz4 для деблока."""
    a = sd.mb_addr(mx, my)
    W4 = sd.W4
    nz = sd.nz_luma[a]
    if sd.mb_tr8[a]:
        # 8.7.2.1: при transform_8x8 признак «есть ненулевые коэффициенты» относится к
        # БЛОКУ 8x8 ЦЕЛИКОМ. Деблокинг работает по сетке 4x4, поэтому ненулевость
        # 8x8-блока распространяем на все четыре его подблока — иначе bS на границе
        # занижается (долг: inter-tr8 расходился с ffmpeg на Y±1 после деблока).
        nz = list(nz)
        for b8 in range(4):
            bx8 = (b8 & 1) * 2; by8 = (b8 >> 1) * 2
            sub = [_BLK4_INV[(bx8 + (i & 1), by8 + (i >> 1))] for i in range(4)]
            if any(nz[s] for s in sub):
                for s in sub:
                    nz[s] = nz[s] or 1
    for blk in range(16):
        bx, by = _BLK4[blk]
        i = (my * 4 + by) * W4 + mx * 4 + bx
        sd.nz4[i] = 1 if nz[blk] else 0
    sd.mb_qp[a] = sd.qp
    sd.mb_is_i16[a] = 0
    sd.mb_avail[a] = 1
    sd.i4modes[a] = None


def _fill_inter_deblock_grid(sd, mx, my):
    """Заполнить nz4-сетку деблока для inter-MB (CABAC-путь). mvx4/refid4/intra4
    уже выставлены _store_mv/predflags; здесь только nz4 из nz_luma + mb_qp.
    intra4 для inter-MB уже 0 (не трогаем)."""
    a = sd.mb_addr(mx, my)
    W4 = sd.W4
    nz = sd.nz_luma[a] or [0] * 16
    for blk in range(16):
        bx, by = _BLK4[blk]
        i = (my * 4 + by) * W4 + mx * 4 + bx
        sd.nz4[i] = 1 if nz[blk] else 0
        sd.intra4[i] = 0
    sd.mb_qp[a] = sd.qp
    sd.mb_is_i16[a] = 0






def _parse_mb_p(sd, br, mx, my, mb_type):
    """ФАЗА 1 P-макроблока CAVLC. Разбиение, ref, _mvp+дельта→абсолютные mv (в MBData +
    сетку mv4 для соседей), парс невязки. MC и dequant+idct — в _recon_mb_p."""
    a = sd.mb_addr(mx, my)
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_intra[a] = 0
    nrefs = sd.num_ref_l0
    no_sub_less8 = True
    mbd = _MBData()
    mbd.mb_type = mb_type; mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    parts = []

    if mb_type in (3, 4):                            # P_8x8 / P_8x8ref0
        subs = [br.ue() for _ in range(4)]
        for s in subs:
            if s > 3:
                raise MalformedError("sub_mb_type=%d outside 0..3" % s)
        no_sub_less8 = all(len(_SUB_PARTS[s]) == 1 for s in subs)
        if not no_sub_less8:
            _count(sd.stats, "sub-8x8 partitions")
        if mb_type == 4:
            refs = [0, 0, 0, 0]
        else:
            refs = [(br.te(nrefs - 1) if nrefs > 1 else 0) for _ in range(4)]
        for i, ri in enumerate(refs):
            if not (0 <= ri < nrefs):
                raise MalformedError("ref_idx_l0=%d outside 0..%d" % (ri, nrefs - 1))
        for p8 in range(4):
            ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
            ri = refs[p8]
            ref = _get_ref(sd.list0, ri, 'l0')
            if ref is None or ref.pic is None:
                raise MalformedError("ref_idx_l0=%d points to nothing" % ri)
            for (sx, sy, sw, shh) in _SUB_PARTS[subs[p8]]:
                px = ox + sx; py = oy + sy
                pvx, pvy = _mvp(sd, mx, my, px, py, sw, ri, 0)
                mvx = pvx + br.se(); mvy = pvy + br.se()
                _store_mv(sd, mx, my, px, py, sw, shh, ri, ref.uid, mvx, mvy)
                parts.append((px, py, sw, shh, ri, ref.uid, mvx, mvy))
    else:
        pparts, shape = _P_PARTS[mb_type]
        refs = [(br.te(nrefs - 1) if nrefs > 1 else 0) for _ in pparts]
        for ri in refs:
            if not (0 <= ri < nrefs):
                raise MalformedError("ref_idx_l0=%d outside 0..%d" % (ri, nrefs - 1))
        for (px, py, pw, ph), ri in zip(pparts, refs):
            ref = _get_ref(sd.list0, ri, 'l0')
            if ref is None or ref.pic is None:
                raise MalformedError("ref_idx_l0=%d points to nothing" % ri)
            pvx, pvy = _mvp(sd, mx, my, px, py, pw, ri, shape)
            mvx = pvx + br.se(); mvy = pvy + br.se()
            _store_mv(sd, mx, my, px, py, pw, ph, ri, ref.uid, mvx, mvy)
            parts.append((px, py, pw, ph, ri, ref.uid, mvx, mvy))

    cbp_code = br.ue()
    if cbp_code >= len(_CBP_INTER):
        raise MalformedError("coded_block_pattern=%d outside the inter table" % cbp_code)
    cbp = _CBP_INTER[cbp_code]
    cbp_luma = cbp & 15; cbp_chroma = cbp >> 4
    sd.mb_tr8[a] = 0
    if sd.pps.transform_8x8_mode and cbp_luma != 0 and no_sub_less8:
        if br.u1():
            sd.mb_tr8[a] = 1
    if cbp_luma or cbp_chroma:
        _mb_qp_update(sd, br)
    mbd.qp = sd.qp
    mbd.parts = parts
    mbd.res_luma = _parse_inter_residual(sd, br, mx, my, cbp_luma, cbp_chroma)
    _finish_inter_mb(sd, mx, my)
    return mbd


def _recon_mb_p(sd, mbd):
    """ФАЗА 2 P-макроблока: MC по абсолютным mv (пишет предсказание) + невязка поверх."""
    mx = mbd.mx; my = mbd.my
    a = sd.mb_addr(mx, my)
    PF = _FM.PART_FIELDS
    base = a * _FM.MAX_PARTS * PF              # партиции из fm
    if sd.fm.is_pskip[a]:
        px, py, pw, ph, ri, ruid, mvx, mvy = sd.fm.parts[base:base + PF]
        ref = _get_ref(sd.list0, 0, 'l0')
        _mc_part(sd, ref.pic, mx, my, 0, 0, 16, 16, mvx, mvy, 0)
        return
    for _i in range(sd.fm.parts_n[a]):
        o = base + _i * PF
        px, py, pw, ph, ri, ruid, mvx, mvy = sd.fm.parts[o:o + PF]
        ref = _get_ref(sd.list0, ri, 'l0')
        _mc_part(sd, ref.pic, mx, my, px, py, pw, ph, mvx, mvy, ri)
    _apply_inter_residual(sd, mx, my)


def _parse_mb_pskip(sd, mx, my):
    """ФАЗА 1 P_Skip: вектор из предсказания, MC отложен в фазу 2."""
    a = sd.mb_addr(mx, my)
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_intra[a] = 0
    mvx, mvy = _pskip_mv(sd, mx, my)
    ref = _get_ref(sd.list0, 0, 'l0')
    if ref is None or ref.pic is None:
        raise MalformedError("P_Skip refers to a missing reference picture")
    _store_mv(sd, mx, my, 0, 0, 16, 16, 0, ref.uid, mvx, mvy)
    _finish_inter_mb(sd, mx, my)
    mbd = _MBData()
    mbd.mb_type = None; mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    mbd.is_pskip = True
    mbd.parts = [(0, 0, 16, 16, 0, ref.uid, mvx, mvy)]
    mbd.res_luma = None
    return mbd




def _parse_mb_b(sd, br, mx, my, mb_type):
    """ФАЗА 1 B-макроблока CAVLC. Вывод векторов (direct MC отложен через mc_sink) +
    явные партиции (MC отложен в b_parts) + парс коэф. Возвращает _MBData."""
    a = sd.mb_addr(mx, my)
    sd.mb_skip[a] = 0
    sd.mb_intra[a] = 0
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_avail[a] = 1
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4

    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False; mbd.mb_type = mb_type

    shape, preds = _CB._B_MB_TYPE[mb_type]
    if shape == 'Direct':
        sd.mb_direct[a] = 1
        mbd.is_bdirect = True
        mbd.mc_tasks = []
        if sd.direct_spatial:
            _b_spatial_direct_mb(sd, mx, my, (0, 0), 16, 16, mc_sink=mbd.mc_tasks)
        else:
            _b_temporal_direct_mb(sd, mx, my, (0, 0), 16, 16, mc_sink=mbd.mc_tasks)
        cbp_luma, cbp_chroma, tr8_read = _b_cavlc_cbp_tr8(
            sd, br, mx, my, no_sub_less8=sd.sps.direct_8x8_inference)
        if cbp_luma or cbp_chroma:
            _mb_qp_update(sd, br)
        mbd.qp = sd.qp
        mbd.res_luma = _parse_inter_residual(sd, br, mx, my, cbp_luma, cbp_chroma)
        _fill_inter_deblock_grid(sd, mx, my)
        return mbd

    sd.mb_direct[a] = 0
    if shape == '16x16':
        parts = [(0, 0, 16, 16)]; shp = 0
    elif shape == '16x8':
        parts = _B_PARTS_16x8(); shp = 1
    elif shape == '8x16':
        parts = _B_PARTS_8x16(); shp = 2
    else:                                            # B_8x8
        return _parse_mb_b8x8(sd, br, mx, my)

    npart = len(parts)
    useL0 = [p in ('L0', 'Bi') for p in preds]
    useL1 = [p in ('L1', 'Bi') for p in preds]
    riL0 = [0] * npart; riL1 = [0] * npart
    for i in range(npart):
        if useL0[i] and sd.num_ref_l0 > 1:
            riL0[i] = br.te(sd.num_ref_l0 - 1)
        px, py, pw, ph = parts[i]
        for yy in range(py >> 2, (py + ph) >> 2):
            for xx in range(px >> 2, (px + pw) >> 2):
                sd.refi4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = riL0[i] if useL0[i] else -1
    for i in range(npart):
        if useL1[i] and sd.num_ref_l1 > 1:
            riL1[i] = br.te(sd.num_ref_l1 - 1)
        px, py, pw, ph = parts[i]
        for yy in range(py >> 2, (py + ph) >> 2):
            for xx in range(px >> 2, (px + pw) >> 2):
                sd.refi4_l1[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = riL1[i] if useL1[i] else -1
    mvL0 = [(0, 0)] * npart; mvL1 = [(0, 0)] * npart
    for i in range(npart):
        if useL0[i]:
            px, py, pw, ph = parts[i]
            pvx, pvy = _mvp(sd, mx, my, px, py, pw, riL0[i], shp)
            mvL0[i] = (pvx + br.se(), pvy + br.se())
            ref = _get_ref(sd.list0, riL0[i], 'l0')
            if ref is None or ref.pic is None:
                raise MalformedError("B L0 reference is empty")
            _store_mv(sd, mx, my, px, py, pw, ph, riL0[i], ref.uid, mvL0[i][0], mvL0[i][1])
    for i in range(npart):
        if useL1[i]:
            px, py, pw, ph = parts[i]
            pvx, pvy = _mvp_list(sd, mx, my, px, py, pw, riL1[i], shp,
                                 sd.refi4_l1, sd.mvx4_l1, sd.mvy4_l1)
            mvL1[i] = (pvx + br.se(), pvy + br.se())
            ref = _get_ref(sd.list1, riL1[i], 'l1')
            if ref is None or ref.pic is None:
                raise MalformedError("B L1 reference is empty")
            _store_mv_l1(sd, mx, my, px, py, pw, ph, riL1[i], ref.uid, mvL1[i][0], mvL1[i][1])
    b_parts = []
    for i in range(npart):
        px, py, pw, ph = parts[i]
        _set_predflags(sd, mx, my, px, py, pw, ph, useL0[i], useL1[i])
        b_parts.append((px, py, pw, ph, preds[i],
                        mvL0[i][0], mvL0[i][1], riL0[i],
                        mvL1[i][0], mvL1[i][1], riL1[i]))
    mbd.b_parts = b_parts

    cbp_luma, cbp_chroma, _ = _b_cavlc_cbp_tr8(sd, br, mx, my, no_sub_less8=True)
    if cbp_luma or cbp_chroma:
        _mb_qp_update(sd, br)
    mbd.qp = sd.qp
    mbd.res_luma = _parse_inter_residual(sd, br, mx, my, cbp_luma, cbp_chroma)
    _fill_inter_deblock_grid(sd, mx, my)
    return mbd


def _recon_mb_b(sd, mbd):
    """ФАЗА 2 B-макроблока: проиграть MC (direct/b8x8 из mc_tasks, явные из b_parts) +
    невязка поверх."""
    mx = mbd.mx; my = mbd.my
    # партиции B из fm — сначала задачи прямого предсказания, потом
    # явные партиции (порядок исходного прохода сохранён).
    _a = sd.mb_addr(mx, my)
    _BF = _FM.BPART_FIELDS
    for _arr, _cnt in ((sd.fm.mctasks, sd.fm.mctasks_n), (sd.fm.bparts, sd.fm.bparts_n)):
        _base = _a * _FM.MAX_PARTS * _BF
        for _i in range(_cnt[_a]):
            _o = _base + _i * _BF
            px, py, pw, ph, pd, m0x, m0y, r0, m1x, m1y, r1 = _arr[_o:_o + _BF]
            _mc_part_b(sd, mx, my, px, py, pw, ph, _FM.INT_TO_DIR[pd],
                       m0x, m0y, r0, m1x, m1y, r1)
    _apply_inter_residual(sd, mx, my)


def _parse_mb_b8x8(sd, br, mx, my):
    """ФАЗА 1 B_8x8 CAVLC. sub_mb_type, ref, mvd, direct-суб (MC отложен). Явные MC —
    в mc_tasks (в порядке исходного прохода). Возвращает _MBData."""
    a = sd.mb_addr(mx, my)
    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False; mbd.is_b8x8 = True
    mbd.mc_tasks = []
    for yy in range(4):
        for xx in range(4):
            sd.dec4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = 1
    sub_raw = [br.ue() for _ in range(4)]
    for s in sub_raw:
        if s >= len(_CB._B_SUB_MB_TYPE):
            raise MalformedError("B sub_mb_type=%d outside the table" % s)
    sub_info = [_CB._B_SUB_MB_TYPE[s] for s in sub_raw]
    riL0 = [0] * 4; riL1 = [0] * 4
    useL0 = [pred in ('L0', 'Bi') for (_, pred, _) in sub_info]
    useL1 = [pred in ('L1', 'Bi') for (_, pred, _) in sub_info]
    is_direct = [shape == 'Direct' for (shape, _, _) in sub_info]
    for p8 in range(4):
        if (not is_direct[p8]) and useL0[p8] and sd.num_ref_l0 > 1:
            riL0[p8] = br.te(sd.num_ref_l0 - 1)
    for p8 in range(4):
        if (not is_direct[p8]) and useL1[p8] and sd.num_ref_l1 > 1:
            riL1[p8] = br.te(sd.num_ref_l1 - 1)
    for p8 in range(4):
        ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
        for yy in range(oy >> 2, (oy + 8) >> 2):
            for xx in range(ox >> 2, (ox + 8) >> 2):
                idx = (my * 4 + yy) * sd.W4 + mx * 4 + xx
                if not is_direct[p8]:
                    sd.refi4[idx] = riL0[p8] if useL0[p8] else -1
                    sd.refi4_l1[idx] = riL1[p8] if useL1[p8] else -1
    for p8 in range(4):
        if is_direct[p8]:
            ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
            for yy in range(oy >> 2, (oy + 8) >> 2):
                for xx in range(ox >> 2, (ox + 8) >> 2):
                    sd.direct4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = 1
            if sd.direct_spatial:
                _b_spatial_direct_mb(sd, mx, my, (ox, oy), 8, 8, mc_sink=mbd.mc_tasks)
            else:
                _b_temporal_direct_mb(sd, mx, my, (ox, oy), 8, 8, mc_sink=mbd.mc_tasks)
    for p8 in range(4):
        if is_direct[p8]:
            continue
        shape, pred, _cnt = sub_info[p8]
        ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
        for (sx, sy, sw, shh) in _SUB_PARTS[_B_SHAPE2IDX[shape]]:
            px = ox + sx; py = oy + sy
            if useL0[p8]:
                pvx, pvy = _mvp(sd, mx, my, px, py, sw, riL0[p8], 3)
                mvx = pvx + br.se(); mvy = pvy + br.se()
                ref = _get_ref(sd.list0, riL0[p8], 'l0')
                _store_mv(sd, mx, my, px, py, sw, shh, riL0[p8], ref.uid, mvx, mvy)
    for p8 in range(4):
        if is_direct[p8]:
            continue
        shape, pred, _cnt = sub_info[p8]
        ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
        for (sx, sy, sw, shh) in _SUB_PARTS[_B_SHAPE2IDX[shape]]:
            px = ox + sx; py = oy + sy
            if useL1[p8]:
                pvx, pvy = _mvp_list(sd, mx, my, px, py, sw, riL1[p8], 3,
                                     sd.refi4_l1, sd.mvx4_l1, sd.mvy4_l1)
                mvx = pvx + br.se(); mvy = pvy + br.se()
                ref = _get_ref(sd.list1, riL1[p8], 'l1')
                _store_mv_l1(sd, mx, my, px, py, sw, shh, riL1[p8], ref.uid, mvx, mvy)
    for p8 in range(4):
        ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
        if is_direct[p8]:
            continue
        shape, pred, _cnt = sub_info[p8]
        for (sx, sy, sw, shh) in _SUB_PARTS[_B_SHAPE2IDX[shape]]:
            px = ox + sx; py = oy + sy
            i4 = (my * 4 + (py >> 2)) * sd.W4 + mx * 4 + (px >> 2)
            r0 = riL0[p8]; r1 = riL1[p8]
            m0x = sd.mvx4[i4]; m0y = sd.mvy4[i4]
            m1x = sd.mvx4_l1[i4]; m1y = sd.mvy4_l1[i4]
            _set_predflags(sd, mx, my, px, py, sw, shh, useL0[p8], useL1[p8])
            mbd.mc_tasks.append((px, py, sw, shh, pred, m0x, m0y, r0, m1x, m1y, r1))

    infer = sd.sps.direct_8x8_inference
    no_sub_less8 = all(
        (infer == 1) if is_direct[p8] else (sub_info[p8][0] == '8x8')
        for p8 in range(4))
    if not no_sub_less8:
        _count(sd.stats, "sub-8x8 partitions")
    cbp_luma, cbp_chroma, _ = _b_cavlc_cbp_tr8(sd, br, mx, my, no_sub_less8)
    if cbp_luma or cbp_chroma:
        _mb_qp_update(sd, br)
    mbd.qp = sd.qp
    mbd.res_luma = _parse_inter_residual(sd, br, mx, my, cbp_luma, cbp_chroma)
    _fill_inter_deblock_grid(sd, mx, my)
    return mbd


def _b_cavlc_cbp_tr8(sd, br, mx, my, no_sub_less8):
    """CAVLC: прочитать cbp (ue+таблица inter) и transform_size_8x8_flag (u1).
    Возвращает (cbp_luma, cbp_chroma, tr8_read_bool). Ставит sd.mb_tr8[a]."""
    a = sd.mb_addr(mx, my)
    cbp_code = br.ue()
    if cbp_code >= len(_CBP_INTER):
        raise MalformedError("coded_block_pattern=%d outside the inter table" % cbp_code)
    cbp = _CBP_INTER[cbp_code]
    cbp_luma = cbp & 15
    cbp_chroma = cbp >> 4
    sd.mb_tr8[a] = 0
    tr8_read = False
    if sd.pps.transform_8x8_mode and cbp_luma != 0 and no_sub_less8:
        tr8_read = True
        if br.u1():
            sd.mb_tr8[a] = 1
    return cbp_luma, cbp_chroma, tr8_read




def _parse_mb_bskip(sd, mx, my):
    """ФАЗА 1 B_Skip CAVLC: direct-вывод векторов (MC отложен в mc_tasks). Возвращает
    _MBData. Реконструкция (MC) — в _recon_mb_b."""
    a = sd.mb_addr(mx, my)
    sd.mb_skip[a] = 1
    sd.mb_direct[a] = 1
    for yy in range(4):
        for xx in range(4):
            sd.direct4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = 1
    sd.mb_intra[a] = 0
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_avail[a] = 1
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    mbd.is_bdirect = True; mbd.mc_tasks = []
    if sd.direct_spatial:
        _b_spatial_direct_mb(sd, mx, my, (0, 0), 16, 16, mc_sink=mbd.mc_tasks)
    else:
        _b_temporal_direct_mb(sd, mx, my, (0, 0), 16, 16, mc_sink=mbd.mc_tasks)
    # cmap для CABAC (в CAVLC-слайсе не нужен, но безопасно)
    if hasattr(sd, "_cabac_cmap") and sd._cabac_cmap is not None:
        sd._cabac_cmap.start_mb(a)
        sd._cabac_cmap.cbp8[a] = 0
        sd._cabac_cmap.cbpc[a] = 0
    # B_Skip: нет residual. Деблок-сетка.
    _fill_inter_deblock_grid(sd, mx, my)
    mbd.res_luma = None
    return mbd


def _decode_slice_b_cavlc(sd, br, sh, mb_addr, total, ddf0, ao0, bo0):
    """B-слайс CAVLC: mb_skip_run (B_Skip=direct), затем mb_type (ue).
    mb_type < 23 — inter (по _B_MB_TYPE); >= 23 — intra (I, mb_type-23)."""
    # РАСЩЕПЛЕНИЕ ФАЗ (ось B): парс всех MB → реконструкция всех. Типы:
    # B_Skip / B (direct/явные/b8x8) / intra-в-B. Каждый парсится в _MBData, второй
    # проход диспетчеризует реконструкцию по kind. Волны пока нет.
    parsed = _Collector(sd, None)   # конвейер, если включён; иначе накопление
    _billed = mb_addr        # первый неоплаченный макроблок (пачки)
    while mb_addr < total:
        if mb_addr >= _billed:   # строка оплачена целиком — внутри ни одного вызова существа
            _billed = _bill_rows(sd, mb_addr, _billed, total)
        skip = br.ue()
        if skip > total - mb_addr:
            raise MalformedError("mb_skip_run=%d is longer than the rest of the frame" % skip)
        # пробег пропущенных — оплатить целиком ДО внутреннего цикла
        if skip and mb_addr + skip > _billed:
            _billed = _bill_rows(sd, mb_addr + skip - 1, _billed, total)
        for _ in range(skip):
            sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
            mbd = _parse_mb_bskip(sd, mb_addr % sd.mbW, mb_addr // sd.mbW)
            parsed.append(("b", mbd))
            mb_addr += 1
        if mb_addr >= total or not br.more_rbsp_data():
            break
        mb_type = br.ue()
        mx = mb_addr % sd.mbW
        my = mb_addr // sd.mbW
        sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
        if mb_type >= 23:                            # intra в B-слайсе
            mbd = _parse_mb_i(sd, br, mx, my, mb_type - 23)
            parsed.append(("i", mbd))
        else:
            mbd = _parse_mb_b(sd, br, mx, my, mb_type)
            parsed.append(("b", mbd))
        mb_addr += 1
        if not br.more_rbsp_data():
            break
    parsed.finish()
    return mb_addr


def _mark_intra_mb(sd, mx, my):
    """Intra-MB в сетке 4x4: соседям он «доступен, но без вектора» (refIdx = -1)."""
    a = sd.mb_addr(mx, my)
    W4 = sd.W4
    nz = sd.nz_luma[a] or [1] * 16               # I_PCM: коэффициентов нет, но bS=4
    for blk in range(16):
        bx, by = _BLK4[blk]
        i = (my * 4 + by) * W4 + mx * 4 + bx
        sd.intra4[i] = 1
        sd.dec4[i] = 1
        sd.refi4[i] = -1
        sd.refid4[i] = -1
        sd.mvx4[i] = 0
        sd.mvy4[i] = 0
        sd.nz4[i] = 1 if nz[blk] else 0


class _MBData:
    """Сырьё распарсенного макроблока (этап расщепления фаз, ось B).

    Фаза 1 (_parse_mb_*) складывает сюда всё, что вытащено из битстрима; фаза 2
    (_recon_mb_*) строит пиксели ИЗ этого, не касаясь br. Ключевое: qp фиксируется
    здесь на момент парсинга (sd.qp уезжает по ходу кадра — фаза 2 идёт позже и не
    должна брать sd.qp). Метаданные соседей (nz_*, i4modes, mb_intra, сетка 4x4)
    остаются в sd — они сырьё для ПАРСИНГА соседей (фаза 1), не для реконструкции.

    Обычный объект Python: в волну он не передаётся — воркер читает поля из
    общей памяти (framemb).
    """
    __slots__ = (
        "mb_type", "mx", "my", "qp", "is_intra",
        # intra:
        "is_i16", "i16mode", "chroma_mode", "use_tr8", "i4", "i8modes",
        "cbp_luma", "cbp_chroma",
        "coeff_luma", "coeff_luma_dc", "coeff_chroma_dc", "coeff_chroma_ac",
        "pcm_y", "pcm_cb", "pcm_cr",   # I_PCM: сырые пиксели
        # inter (P/B): партиции + невязка. Каждая партиция — геометрия + ref + АБСОЛЮТНЫЙ
        # mv (уже после _mvp+дельта, фаза 2 делает MC по готовому). residual парсится в
        # фазе 1 (nz соседей — сырьё CAVLC), применяется dequant+idct+add в фазе 2.
        "parts",          # list[(px,py,pw,ph, refidx, refuid, mvx,mvy, list='l0'|'l1'|'bi', ...)]
        "res_luma",       # невязка luma: спарсенные raster-коэффициенты по блокам
        "res_chroma",     # невязка chroma
        "is_pskip",       # P_Skip флаг (нет невязки)
        # B-специфика: MC-задачи (для direct и b8x8 MC отложен через mc_sink → фаза 2)
        "b_parts",        # явные партиции B: list[(px,py,pw,ph,pred,m0x,m0y,r0,m1x,m1y,r1)]
        "mc_tasks",       # отложенные MC-задачи (direct/b8x8): list[task для _mc_part_b]
        "is_bdirect", "is_b8x8",
        "is_pcm_done",    # I_PCM CABAC: пиксели уже записаны в parse, recon = no-op
    )

    def __init__(self):
        self.pcm_y = None
        self.i8modes = None
        self.coeff_luma = None
        self.coeff_luma_dc = None
        self.coeff_chroma_dc = None
        self.coeff_chroma_ac = None
        self.parts = None
        self.res_luma = None
        self.res_chroma = None
        self.is_pskip = False
        self.b_parts = None
        self.mc_tasks = None
        self.is_bdirect = False
        self.is_b8x8 = False
        self.is_pcm_done = False


def _decode_mb_i(sd, br, mx, my, mb_type=None):
    # РАСЩЕПЛЕНИЕ ФАЗ (ось B): для чистого I-СЛАЙСА эта функция БОЛЬШЕ НЕ вызывается —
    # там теперь _parse_mb_i + _recon_mb_i (два прохода, см. _decode_slice). Но она
    # ЖИВА и НУЖНА для intra-MB ВНУТРИ P/B-слайсов (вызовы ~4130, ~4797), которые пока
    # не расщеплены. Расщепим их на этапе C (вместе с P/B). До тех пор — это рабочий
    # слитый путь для intra-в-inter. НЕ удалять.
    # стоит ≪ 1. Накрутку за упорство на него вешать нельзя — она
    # висит на крупных операциях (NAL/слайс/кадр). Точка проверки — граница MB,
    # а не внутренности residual/предсказания: там горячий цикл.
    a = sd.mb_addr(mx, my)
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    sd.mb_slice[a] = sd.cur_slice                 # до предсказания: соседи внутри MB
    sd.mb_intra[a] = 1
    pps = sd.pps
    if mb_type is None:                           # в P-слайсе тип уже прочитан
        mb_type = br.ue()

    if mb_type == 25:                            # I_PCM
        while not br.byte_aligned():
            br.u1()
        x0 = mx * 16; y0 = my * 16
        w = sd.pic.w
        for yy in range(16):
            for xx in range(16):
                sd.pic.Y[(y0 + yy) * w + x0 + xx] = br.u(8)
        cw = sd.pic.cw; cx0 = mx * 8; cy0 = my * 8
        for pl in (sd.pic.Cb, sd.pic.Cr):
            for yy in range(8):
                for xx in range(8):
                    pl[(cy0 + yy) * cw + cx0 + xx] = br.u(8)
        sd.i4modes[a] = None
        sd.nz_luma[a] = [16] * 16
        sd.nz_cb[a] = [16] * 4
        sd.nz_cr[a] = [16] * 4
        sd.mb_qp[a] = 0                          # I_PCM → QP_Y=0 в деблоке
        sd.mb_avail[a] = 1
        _mark_intra_mb(sd, mx, my)   # сетка 4x4: intra, без вектора
        return

    if mb_type == 0:                             # I_NxN (I_4x4 или I_8x8)
        # transform_size_8x8_flag (CAVLC: простой u(1) после mb_type, до режимов)
        use_tr8 = False
        if pps.transform_8x8_mode:
            use_tr8 = bool(br.u1())
        sd.mb_tr8[a] = 1 if use_tr8 else 0
        i4 = [0] * 16
        sd.i4modes[a] = i4                        # видно _pred4_mode инкрементально
        if use_tr8:
            i8 = [0] * 4
            for b8 in range(4):
                prev_flag = br.u1()
                pm = sd._pred8_mode(mx, my, b8)
                if prev_flag:
                    mode = pm
                else:
                    rem = br.u(3)
                    mode = rem if rem < pm else rem + 1
                i8[b8] = mode
                bx8 = (b8 & 1) * 2; by8 = (b8 >> 1) * 2
                for dy in range(2):
                    for dx in range(2):
                        i4[_BLK4_INV[(bx8 + dx, by8 + dy)]] = mode
            sd._i8modes = getattr(sd, "_i8modes", {})
            sd._i8modes[a] = i8
        else:
            for blk in range(16):
                prev_flag = br.u1()
                pm = sd._pred4_mode(mx, my, blk)
                if prev_flag:
                    mode = pm
                else:
                    rem = br.u(3)
                    mode = rem if rem < pm else rem + 1
                i4[blk] = mode
        chroma_mode = br.ue()
        cbp_code = br.ue()
        if cbp_code >= len(_CBP_INTRA):          # наружу летит только H264Error
            raise MalformedError("coded_block_pattern=%d outside the intra table" % cbp_code)
        cbp = _CBP_INTRA[cbp_code]
        cbp_luma = cbp & 15
        cbp_chroma = cbp >> 4
        is_i16 = False
        i16mode = 0
    else:                                        # I_16x16 (1..24)
        n = mb_type - 1
        i16mode = n % 4
        cbp_chroma = (n // 4) % 3
        cbp_luma = 15 if n >= 12 else 0
        sd.i4modes[a] = None
        chroma_mode = br.ue()
        is_i16 = True

    if is_i16 or cbp_luma or cbp_chroma:
        dqp = br.se()
        sd.qp = (sd.qp + dqp + 52) % 52

    Z = ZIGZAG4
    # ---- luma ----
    if is_i16:
        pass                                      # обрабатывается ниже
    elif sd.mb_tr8[a]:                            # I_8x8 CAVLC: 4 блока 8x8
        w = sd.pic.w
        ls8 = sd.ls8_for(True)
        for b8 in range(4):
            bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
            x0 = mx * 16 + bx8; y0 = my * 16 + by8
            top, left, corner, aT, aL, aC = sd._gather8(x0, y0, b8)
            ft, fl, fc = SliceDec._filter_intra8_refs(top, left, corner, aT, aL, aC)
            pred = sd._intra8(sd._i8modes[a][b8], ft, fl, fc, aT, aL, aC)
            r = [0] * 64
            if cbp_luma & (1 << b8):
                # 4 суб-4x4: nC берётся из соседей, поэтому nz обновляем СРАЗУ
                # после каждого суб-блока (index = i4x4 + 4*i8x8, 7.4.5.3.3 порядок).
                coeff8 = [0] * 64
                tc_total = 0
                for i4 in range(4):
                    sbx = (bx8 >> 2) + (i4 & 1); sby = (by8 >> 2) + (i4 >> 1)
                    blk4 = _BLK4_INV[(sbx, sby)]
                    nc = sd._nc_luma(mx, my, blk4)
                    # СЛОТ: суб-блок i4 кладётся своей четвертью общей таблицы
                    # порядка — она же задаёт растровую позицию под idct8.
                    sd.csink.bind(a, _CS.luma8_off(b8),
                                  _CAVLC8_SCAN[16 * i4:16 * i4 + 16])
                    _, tc = residual_block_cavlc(br, nc, 16, sink=sd.csink)
                    sd.nz_luma[a][blk4] = tc      # сразу видно следующему суб-блоку
                    tc_total += tc
                if tc_total:
                    sd.coeff_present[a] = 1
                    o8 = a * _CS.SLOT + _CS.luma8_off(b8)
                    d = dequant_8x8(sd.coeff[o8:o8 + 64], sd.qp, ls8)
                    r = idct_8x8(d)
            for yy in range(8):
                for xx in range(8):
                    v = pred[yy * 8 + xx] + r[yy * 8 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)
    else:
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4
            y0 = my * 16 + by * 4
            top, left, corner, aT, aL, aC, aTR = sd._gather4(x0, y0)
            pred = sd._intra4(i4[blk], top, left, corner, aT, aL, aC)
            if cbp_luma & (1 << (blk >> 2)):
                nc = sd._nc_luma(mx, my, blk)
                sd.csink.bind(a, _CS.luma_off(blk), Z)
                _, tc = residual_block_cavlc(br, nc, 16, sink=sd.csink)
                sd.nz_luma[a][blk] = tc
                if tc:
                    sd.coeff_present[a] = 1
                o4 = a * _CS.SLOT + _CS.luma_off(blk)
                d = dequant_4x4(sd.coeff[o4:o4 + 16], sd.qp, False,
                                sd.ls4_for(True, 0))
                r = idct_4x4(d)
            else:
                r = (0,) * 16
            w = sd.pic.w
            for yy in range(4):
                for xx in range(4):
                    v = pred[yy * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)
    if is_i16:
        pred16 = sd._intra16(mx, my, i16mode)
        nc = sd._nc_luma(mx, my, 0)
        # Постоянные составляющие — в свой сегмент (шаг 16 на макроблок).
        sd.dcsink.bind(a, 0, Z)
        residual_block_cavlc(br, nc, 16, sink=sd.dcsink)
        dco = a * 16
        dc_vals = hadamard_4x4_dc(sd.coeff_luma_dc[dco:dco + 16], sd.qp,
                                  sd.ls4_for(True, 0))
        w = sd.pic.w
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4
            y0 = my * 16 + by * 4
            if cbp_luma & (1 << (blk >> 2)):
                nc = sd._nc_luma(mx, my, blk)
                # Переменная часть: позиция 0 занята постоянной составляющей,
                # таблица порядка сдвинута.
                sd.csink.bind(a, _CS.luma_off(blk), _Z_AC)
                _, tc = residual_block_cavlc(br, nc, 15, sink=sd.csink)
                sd.nz_luma[a][blk] = tc
                if tc:
                    sd.coeff_present[a] = 1
            oac = a * _CS.SLOT + _CS.luma_off(blk)
            d = dequant_4x4(sd.coeff[oac:oac + 16], sd.qp, True,
                            sd.ls4_for(True, 0))
            d[0] = dc_vals[by * 4 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred16[(by * 4 + yy) * 16 + bx * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)

    # ---- chroma (порядок по 7.3.5.3.1: Cb DC, Cr DC, затем Cb AC, Cr AC) ----
    qpc = _chroma_qp(sd.qp, pps.chroma_qp_offset)
    qpc_comp = (qpc, _chroma_qp(sd.qp, pps.second_chroma_qp_offset))
    cw = sd.pic.cw
    cx0 = mx * 8; cy0 = my * 8
    aT = sd.iavail(mx, my, 0, -1); aL = sd.iavail(mx, my, -1, 0)
    # chroma: 0=DC, 1=horizontal(нужен левый), 2=vertical(нужен верхний), 3=plane
    if (chroma_mode == 1 and not aL) or (chroma_mode == 2 and not aT) or \
       (chroma_mode == 3 and not (aT and aL and sd.iavail(mx, my, -1, -1))):
        raise MalformedError("chroma intra mode %d without available neighbours" % chroma_mode)
    planes = (sd.pic.Cb, sd.pic.Cr)
    nzarrs = (sd.nz_cb[a], sd.nz_cr[a])
    preds = [sd._intra_chroma(planes[c], cx0, cy0, cw, chroma_mode, aT, aL)
             for c in (0, 1)]
    dc4s = [(0, 0, 0, 0), (0, 0, 0, 0)]
    if cbp_chroma & 3:                            # оба DC подряд
        for comp in (0, 1):
            sd.csink.bind(a, _CS.chroma_dc_off(comp), _Z_DC2)
            _, tc = residual_block_cavlc(br, -1, 4, sink=sd.csink)
            if tc:
                sd.coeff_present[a] = 1
            odc = a * _CS.SLOT + _CS.chroma_dc_off(comp)
            dc4s[comp] = hadamard_2x2_chroma_dc(
                sd.coeff[odc:odc + 4], qpc, sd.ls4_for(True, comp + 1))
    for comp in (0, 1):                           # затем оба AC
        plane = planes[comp]
        nzarr = nzarrs[comp]
        pred = preds[comp]
        dc4 = dc4s[comp]
        for cb in range(4):
            bx = cb & 1; by = cb >> 1
            x0 = cx0 + bx * 4; y0 = cy0 + by * 4
            oac = a * _CS.SLOT + _CS.chroma_ac_off(comp, cb)
            if cbp_chroma & 2:
                nc = sd._nc_chroma(mx, my, comp, cb)
                sd.csink.bind(a, _CS.chroma_ac_off(comp, cb), _Z_AC)
                _, tc = residual_block_cavlc(br, nc, 15, sink=sd.csink)
                nzarr[cb] = tc
                if tc:
                    sd.coeff_present[a] = 1
            d = dequant_4x4(sd.coeff[oac:oac + 16], qpc_comp[comp], True,
                            sd.ls4_for(True, comp + 1))
            d[0] = dc4[by * 2 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred[(by * 4 + yy) * 8 + bx * 4 + xx] + r[yy * 4 + xx]
                    plane[(y0 + yy) * cw + x0 + xx] = clip8(v)

    sd.mb_qp[a] = sd.qp
    sd.mb_is_i16[a] = 1 if is_i16 else 0
    sd.mb_avail[a] = 1
    _mark_intra_mb(sd, mx, my)   # сетка 4x4: intra, без вектора


def _parse_mb_i(sd, br, mx, my, mb_type=None):
    """ФАЗА 1 (парсинг) I-макроблока CAVLC. Вытаскивает сырьё в _MBData, НЕ строит
    пиксели. Метаданные соседей (nz_*, i4modes, mb_intra, mb_slice, сетка 4x4) пишет
    в sd — они нужны ПАРСИНГУ соседей. Возвращает _MBData для фазы 2.

    Точная декомпозиция _decode_mb_i: всё чтение br и вычисление nC/режимов — здесь;
    intra-pred + IDCT + запись пикселей — в _recon_mb_i.
    """
    mbd = _MBData()
    mbd.mb_type = mb_type_out = mb_type
    mbd.mx = mx; mbd.my = my; mbd.is_intra = True
    a = sd.mb_addr(mx, my)
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_intra[a] = 1
    pps = sd.pps
    if mb_type is None:
        mb_type = br.ue()
    mbd.mb_type = mb_type

    if mb_type == 25:                            # I_PCM
        while not br.byte_aligned():
            br.u1()
        pcm_y = [br.u(8) for _ in range(256)]
        pcm_cb = [br.u(8) for _ in range(64)]
        pcm_cr = [br.u(8) for _ in range(64)]
        # Сырые пиксели — в картинку ПРИ РАЗБОРЕ, как делает путь CABAC.
        # Сборка видит is_pcm_done и выходит; так воркеру не нужно получать
        # 384 байта через упаковку — последнее содержимое, что её держало.
        # Безопасно: предсказание более ранних макроблоков читает только
        # соседей сверху и слева, межкадровое — опорные кадры.
        _put_pcm(sd, mx, my, pcm_y, pcm_cb, pcm_cr)
        mbd.is_pcm_done = True
        _count(sd.stats, "PCM in CAVLC")
        _count(sd.stats, "PCM macroblock")
        sd.i4modes[a] = None
        sd.nz_luma[a] = [16] * 16
        sd.nz_cb[a] = [16] * 4
        sd.nz_cr[a] = [16] * 4
        sd.mb_qp[a] = 0
        sd.mb_avail[a] = 1
        _mark_intra_mb(sd, mx, my)
        mbd.qp = sd.qp
        return mbd

    if mb_type == 0:                             # I_NxN
        use_tr8 = False
        if pps.transform_8x8_mode:
            use_tr8 = bool(br.u1())
        sd.mb_tr8[a] = 1 if use_tr8 else 0
        i4 = [0] * 16
        sd.i4modes[a] = i4
        if use_tr8:
            i8 = [0] * 4
            for b8 in range(4):
                prev_flag = br.u1()
                pm = sd._pred8_mode(mx, my, b8)
                if prev_flag:
                    mode = pm
                else:
                    rem = br.u(3)
                    mode = rem if rem < pm else rem + 1
                i8[b8] = mode
                bx8 = (b8 & 1) * 2; by8 = (b8 >> 1) * 2
                for dy in range(2):
                    for dx in range(2):
                        i4[_BLK4_INV[(bx8 + dx, by8 + dy)]] = mode
            sd._i8modes = getattr(sd, "_i8modes", {})
            sd._i8modes[a] = i8
            mbd.i8modes = i8
        else:
            for blk in range(16):
                prev_flag = br.u1()
                pm = sd._pred4_mode(mx, my, blk)
                if prev_flag:
                    mode = pm
                else:
                    rem = br.u(3)
                    mode = rem if rem < pm else rem + 1
                i4[blk] = mode
        chroma_mode = br.ue()
        cbp_code = br.ue()
        if cbp_code >= len(_CBP_INTRA):
            raise MalformedError("coded_block_pattern=%d outside the intra table" % cbp_code)
        cbp = _CBP_INTRA[cbp_code]
        cbp_luma = cbp & 15
        cbp_chroma = cbp >> 4
        is_i16 = False
        i16mode = 0
    else:                                        # I_16x16
        n = mb_type - 1
        i16mode = n % 4
        cbp_chroma = (n // 4) % 3
        cbp_luma = 15 if n >= 12 else 0
        sd.i4modes[a] = None
        chroma_mode = br.ue()
        is_i16 = True
        i4 = None

    if is_i16 or cbp_luma or cbp_chroma:
        dqp = br.se()
        sd.qp = (sd.qp + dqp + 52) % 52

    mbd.use_tr8 = bool(sd.mb_tr8[a])
    mbd.i4 = i4
    mbd.i16mode = i16mode
    mbd.chroma_mode = chroma_mode
    mbd.cbp_luma = cbp_luma
    mbd.cbp_chroma = cbp_chroma
    mbd.is_i16 = is_i16
    mbd.qp = sd.qp                               # ФИКСИРУЕМ qp (sd.qp уедет)

    Z = ZIGZAG4
    # ---- luma: ПАРСИНГ коэффициентов (nz пишем сразу — сырьё соседей) ----
    if is_i16:
        pass                                      # DC+AC ниже
    elif sd.mb_tr8[a]:                            # I_8x8: 4 блока 8x8
        for b8 in range(4):
            bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
            if cbp_luma & (1 << b8):
                for i4x in range(4):
                    sbx = (bx8 >> 2) + (i4x & 1); sby = (by8 >> 2) + (i4x >> 1)
                    blk4 = _BLK4_INV[(sbx, sby)]
                    nc = sd._nc_luma(mx, my, blk4)
                    sd.csink.bind(a, _CS.luma8_off(b8),
                                  _CAVLC8_SCAN[16 * i4x:16 * i4x + 16])
                    _, tc = residual_block_cavlc(br, nc, 16, sink=sd.csink)
                    sd.nz_luma[a][blk4] = tc
                    if tc:
                        sd.coeff_present[a] = 1
    else:                                        # I_4x4: 16 блоков 4x4
        for blk in range(16):
            if cbp_luma & (1 << (blk >> 2)):
                nc = sd._nc_luma(mx, my, blk)
                sd.csink.bind(a, _CS.luma_off(blk), Z)
                _, tc = residual_block_cavlc(br, nc, 16, sink=sd.csink)
                sd.nz_luma[a][blk] = tc
                if tc:
                    sd.coeff_present[a] = 1
    if is_i16:
        nc = sd._nc_luma(mx, my, 0)
        sd.dcsink.bind(a, 0, Z)
        residual_block_cavlc(br, nc, 16, sink=sd.dcsink)
        for blk in range(16):
            if cbp_luma & (1 << (blk >> 2)):
                nc = sd._nc_luma(mx, my, blk)
                sd.csink.bind(a, _CS.luma_off(blk), _Z_AC)
                _, tc = residual_block_cavlc(br, nc, 15, sink=sd.csink)
                sd.nz_luma[a][blk] = tc
                if tc:
                    sd.coeff_present[a] = 1

    # ---- chroma: ПАРСИНГ (порядок Cb DC, Cr DC, затем Cb AC, Cr AC) ----
    aT = sd.iavail(mx, my, 0, -1); aL = sd.iavail(mx, my, -1, 0)
    if (chroma_mode == 1 and not aL) or (chroma_mode == 2 and not aT) or \
       (chroma_mode == 3 and not (aT and aL and sd.iavail(mx, my, -1, -1))):
        raise MalformedError("chroma intra mode %d without available neighbours" % chroma_mode)
    nzarrs = (sd.nz_cb[a], sd.nz_cr[a])
    if cbp_chroma & 3:
        for comp in (0, 1):
            sd.csink.bind(a, _CS.chroma_dc_off(comp), _Z_DC2)
            _, tc = residual_block_cavlc(br, -1, 4, sink=sd.csink)
            if tc:
                sd.coeff_present[a] = 1
    for comp in (0, 1):
        nzarr = nzarrs[comp]
        for cb in range(4):
            if cbp_chroma & 2:
                nc = sd._nc_chroma(mx, my, comp, cb)
                sd.csink.bind(a, _CS.chroma_ac_off(comp, cb), _Z_AC)
                _, tc = residual_block_cavlc(br, nc, 15, sink=sd.csink)
                nzarr[cb] = tc
                if tc:
                    sd.coeff_present[a] = 1

    # метаданные MB для деблока/доступности (нужны соседям в фазе 1)
    sd.mb_qp[a] = sd.qp
    sd.mb_is_i16[a] = 1 if is_i16 else 0
    sd.mb_avail[a] = 1
    _mark_intra_mb(sd, mx, my)
    return mbd


def _put_pcm(sd, mx, my, py, pcb, pcr):
    """Сырые пиксели PCM-макроблока — прямо в картинку."""
    x0 = mx * 16; y0 = my * 16; w = sd.pic.w
    for yy in range(16):
        row = (y0 + yy) * w + x0
        sd.pic.Y[row:row + 16] = bytes(py[yy * 16:yy * 16 + 16])
    cw = sd.pic.cw; cx0 = mx * 8; cy0 = my * 8
    for pl, src in ((sd.pic.Cb, pcb), (sd.pic.Cr, pcr)):
        for yy in range(8):
            row = (cy0 + yy) * cw + cx0
            pl[row:row + 8] = bytes(src[yy * 8:yy * 8 + 8])


def _recon_mb_i(sd, mbd):
    """ФАЗА 2 (реконструкция) I-макроблока. Строит пиксели из _MBData: intra-pred
    (читает ПИКСЕЛИ соседей — волновая зависимость) + dequant + IDCT + запись в pic.
    Не касается br. qp берёт ИЗ mbd (sd.qp уже уехал)."""
    mx = mbd.mx; my = mbd.my
    a = sd.mb_addr(mx, my)
    pps = sd.pps
    qp = sd.fm.qp[a]          # качество из единого набора полей

    if sd.fm.is_pcm_done[a]:                      # I_PCM: пиксели записаны при разборе
        return

    is_i16 = sd.fm.is_i16[a]
    cbp_luma = sd.fm.cbp_luma[a]
    cbp_chroma = sd.fm.cbp_chroma[a]
    i4 = sd.fm.i4[a * 16:a * 16 + 16]     # режимы из fm

    # ---- luma ----
    if is_i16:
        pred16 = sd._intra16(mx, my, sd.fm.i16mode[a])
        dco = a * 16
        dc_vals = hadamard_4x4_dc(sd.coeff_luma_dc[dco:dco + 16], qp,
                                  sd.ls4_for(True, 0))
        w = sd.pic.w
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4
            y0 = my * 16 + by * 4
            o = a * _CS.SLOT + _CS.luma_off(blk)
            d = dequant_4x4(sd.coeff[o:o + 16], qp, True, sd.ls4_for(True, 0))
            d[0] = dc_vals[by * 4 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred16[(by * 4 + yy) * 16 + bx * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)
    elif sd.fm.use_tr8[a]:                            # I_8x8
        w = sd.pic.w
        ls8 = sd.ls8_for(True)
        for b8 in range(4):
            bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
            x0 = mx * 16 + bx8; y0 = my * 16 + by8
            top, left, corner, aT, aL, aC = sd._gather8(x0, y0, b8)
            ft, fl, fc = SliceDec._filter_intra8_refs(top, left, corner, aT, aL, aC)
            pred = sd._intra8(sd.fm.i8modes[a * 4 + b8], ft, fl, fc, aT, aL, aC)
            r = [0] * 64
            if cbp_luma & (1 << b8):
                o = a * _CS.SLOT + _CS.luma8_off(b8)
                d = dequant_8x8(sd.coeff[o:o + 64], qp, ls8)
                r = idct_8x8(d)
            for yy in range(8):
                for xx in range(8):
                    v = pred[yy * 8 + xx] + r[yy * 8 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)
    else:                                        # I_4x4
        w = sd.pic.w
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4
            y0 = my * 16 + by * 4
            top, left, corner, aT, aL, aC, aTR = sd._gather4(x0, y0)
            pred = sd._intra4(i4[blk], top, left, corner, aT, aL, aC)
            if cbp_luma & (1 << (blk >> 2)):
                o = a * _CS.SLOT + _CS.luma_off(blk)
                d = dequant_4x4(sd.coeff[o:o + 16], qp, False,
                                sd.ls4_for(True, 0))
                r = idct_4x4(d)
            else:
                r = (0,) * 16
            for yy in range(4):
                for xx in range(4):
                    v = pred[yy * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)

    # ---- chroma ----
    qpc = _chroma_qp(qp, pps.chroma_qp_offset)
    qpc_comp = (qpc, _chroma_qp(qp, pps.second_chroma_qp_offset))
    cw = sd.pic.cw
    cx0 = mx * 8; cy0 = my * 8
    aT = sd.iavail(mx, my, 0, -1); aL = sd.iavail(mx, my, -1, 0)
    planes = (sd.pic.Cb, sd.pic.Cr)
    preds = [sd._intra_chroma(planes[c], cx0, cy0, cw, sd.fm.chroma_mode[a], aT, aL)
             for c in (0, 1)]
    dc4s = [(0, 0, 0, 0), (0, 0, 0, 0)]
    if cbp_chroma & 3:
        for comp in (0, 1):
            odc = a * _CS.SLOT + _CS.chroma_dc_off(comp)
            dc4s[comp] = hadamard_2x2_chroma_dc(
                sd.coeff[odc:odc + 4], qpc, sd.ls4_for(True, comp + 1))
    for comp in (0, 1):
        plane = planes[comp]
        pred = preds[comp]
        dc4 = dc4s[comp]
        for cb in range(4):
            bx = cb & 1; by = cb >> 1
            x0 = cx0 + bx * 4; y0 = cy0 + by * 4
            oac = a * _CS.SLOT + _CS.chroma_ac_off(comp, cb)
            d = dequant_4x4(sd.coeff[oac:oac + 16], qpc_comp[comp], True,
                            sd.ls4_for(True, comp + 1))
            d[0] = dc4[by * 2 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred[(by * 4 + yy) * 8 + bx * 4 + xx] + r[yy * 4 + xx]
                    plane[(y0 + yy) * cw + x0 + xx] = clip8(v)


def _start_pipeline(sd):
    """Приёмник разобранных макроблоков.

    ПОТОКОВ ЗДЕСЬ НЕТ И НЕ БУДЕТ. Первая попытка «вернуть конвейер» гоняла
    раздачу в отдельном Python-потоке — и не дала ничего (замер: 0.99x):
    один интерпретатор — один GIL.

    Конвейер здесь — процессы и общая память. Когда включён (sd.pipeline) и есть
    пул волны, воркеры запускаются ДО разбора слайса, а каждый разобранный
    макроблок сразу записывается через commit_mb в общую память и передаётся
    дирижёру: строка разобрана — воркеры её собирают, пока разбор идёт дальше.
    Иначе — прежнее накопление и сборка после разбора.
    """
    pool = getattr(sd, "dirigent", None)
    if pool is None or not sd.pipeline:
        acc = []
        return acc.append, ("seq", acc)
    sd.h.touch("pipeline-open")            # правило 1: открытие конвейера — операция
    co = pool.pipeline_open(sd, keep_in_shm=getattr(sd, "_dbk_shared_buf", False))
    sd._live_pipe = co                    # чтобы закрыть при сбое разбора
    mbw = sd.mbW

    def emit(*args):
        kind, mbd = args[0] if len(args) == 1 else args
        # Поля — в общую память ДО сообщения о готовности: воркер возьмёт
        # макроблок, как только увидит прогресс.
        _commit_from(sd, kind, mbd)
        co.send((kind, mbd, mbd.my * mbw + mbd.mx))
    return emit, ("live", co)


class _Collector:
    """Приёмник разобранных макроблоков с интерфейсом списка: append и finish.

    В накопительном режиме ведёт себя как прежний список, а finish отдаёт всё в
    фазу 2. В конвейере каждый append сразу пишет поля через commit_mb и
    передаёт макроблок дирижёру. Так циклы слайсов не переписываются: меняются
    только строка создания и строка завершения.
    """
    __slots__ = ("sd", "kind", "emit", "st")

    def __init__(self, sd, kind=None):
        self.sd = sd
        self.kind = kind                   # вид по умолчанию для голых описаний
        self.emit, self.st = _start_pipeline(sd)

    def append(self, x):
        k, m = x if isinstance(x, tuple) else (self.kind, x)
        if self.st[0] == "seq":
            self.st[1].append((k, m))
        else:
            self.emit(k, m)

    def finish(self):
        _finish_pipeline(self.sd, self.st)


def _finish_pipeline(sd, st):
    """Завершить слайс: в накоплении — отдать всё в фазу 2; в конвейере —
    дождаться воркеров и вернуть массивы."""
    if st[0] == "seq":
        _do_recon_pass(sd, st[1])
    else:
        sd._live_pipe = None
        sd.dirigent.pipeline_close(st[1])




def _commit_from(sd, kind, m):
    """Собрать поля макроблока оттуда, где они РЕАЛЬНО живут у его типа, и
    записать одним commit_mb.

    Зонд по всему корпусу показал три места хранения одного знания:
      * внутрикадровые — в описании макроблока;
      * межкадровые — в словаре невязки (res_luma), у пропущенных его нет;
      * качество и признак 8x8 — в общих сетках, для всех типов.
    Это единственная функция, которая знает об этой разнородности. Всё, что
    раньше писалось в fm по отдельности в каждом пути, пишется здесь.
    """
    U = _FM.UNSET
    a = sd.mb_addr(m.mx, m.my)
    intra = bool(m.is_intra)
    pcm = bool(m.is_pcm_done)
    if intra and not pcm:
        is_i16 = 1 if m.is_i16 else 0
        i16mode = m.i16mode if m.is_i16 else U
        chroma_mode = m.chroma_mode
        cbl, cbc = m.cbp_luma, m.cbp_chroma
        mb_type = m.mb_type
        i4, i8 = m.i4, m.i8modes          # None у 16x16 — это законно
    else:
        is_i16, i16mode, chroma_mode, mb_type = 0, U, U, U
        i4 = i8 = None
        if pcm:
            cbl, cbc = U, U
        else:
            res = m.res_luma
            cbl, cbc = (res["cbp_luma"], res["cbp_chroma"]) if res else (0, 0)
    # Межкадровый P-макроблок ОБЯЗАН нести партиции: без них компенсация
    # движения не выполнится и в кадре останутся нули. Проверка всегда.
    if kind in ("p", "pc") and not intra:
        parts = m.parts
        if not parts:
            raise DecodeError("P macroblock %d without partitions" % a)
    else:
        parts = None
    # Межкадровый B-макроблок обязан нести хоть одну компенсацию движения —
    # явную партицию или задачу прямого предсказания. Иначе нули в кадре.
    if kind in ("b", "bc") and not intra:
        b_parts, mc_tasks = m.b_parts, m.mc_tasks
        if not b_parts and not mc_tasks:
            raise DecodeError("B macroblock %d without motion compensation" % a)
    else:
        b_parts = mc_tasks = None
    _FM.commit_mb(sd.fm, a, mb_type=mb_type, qp=sd.mb_qp[a],
                  is_intra=1 if intra else 0, is_i16=is_i16, i16mode=i16mode,
                  chroma_mode=chroma_mode, use_tr8=sd.mb_tr8[a],
                  cbp_luma=cbl, cbp_chroma=cbc,
                  is_pskip=1 if m.is_pskip else 0,
                  is_bdirect=1 if m.is_bdirect else 0,
                  is_b8x8=1 if m.is_b8x8 else 0, is_pcm=1 if pcm else 0,
                  i4=i4, i8modes=i8, parts=parts,
                  b_parts=b_parts, mc_tasks=mc_tasks)


def _do_recon_pass(sd, parsed):
    """Фаза 2 (реконструкция) для собранного parsed=[(kind, mbd)]. Единая точка:
    последовательно (дефолт) либо волной через пул воркеров (ось B). deblock — отдельно.
    kind: i/ic/pc/bc/inter-cavlc.

    Пул берётся из sd.dirigent (его ставит iter_pictures при parallel>0). Работает для
    ЛЮБОГО пути парсинга — и CABAC, и CAVLC: сюда стекается фаза 2 всех слайс-функций."""
    for _kind, _m in parsed:
        _commit_from(sd, _kind, _m)
    pool = getattr(sd, "dirigent", None) or getattr(sd, "wave_pool", None)
    if pool is not None and len(parsed) > 1:
        mbw = sd.mbW
        def _gen():
            for kind, mbd in parsed:
                yield kind, mbd, mbd.my * mbw + mbd.mx
        # Если следом фильтрация в том же буфере — кадр из общей памяти не забираем,
        # она отработает по нему и вернёт результат сама (экономия двух копий).
        keep = getattr(sd, "_dbk_shared_buf", False)
        sd.h.touch("wave-dispatch")        # правило 1: отправка работы воркерам — операция
        pool.reconstruct_pipelined(sd, _gen(), prefilled=True, keep_in_shm=keep)
        return
    for kind, mbd in parsed:
        if kind == "i":
            _recon_mb_i(sd, mbd)
        elif kind == "ic":
            _recon_mb_i_cabac(sd, mbd)
        elif kind == "pc":
            _recon_mb_p_cabac(sd, mbd)
        elif kind == "bc":
            _recon_mb_b_cabac(sd, mbd)
        elif kind == "b":
            _recon_mb_b(sd, mbd)
        else:                                    # "p"
            _recon_mb_p(sd, mbd)


def _decode_slice(sd, br, sh):
    """Декод слайса; при сбое разбора закрывает открытый конвейер.

    Если разбор упал на середине слайса, а воркеры уже запущены по конвейеру,
    они ждали бы строк, которых не будет, — вечно. Здесь, в единственной точке
    входа всех путей разбора, конвейер закрывается и исключение идёт дальше.
    """
    sd._live_pipe = None
    try:
        return _decode_slice_inner(sd, br, sh)
    except BaseException as e:
        co = sd._live_pipe
        if co is not None:
            sd._live_pipe = None
            try:
                sd.dirigent.pipeline_close(co)
            except (H264Error, OSError) as e2:
                if hasattr(e, "add_note"):
                    e.add_note("wave pipeline close also failed: %s" % e2)
        raise


def _decode_slice_inner(sd, br, sh):
    """Декод слайса. I — сплошь intra; P — с mb_skip_run и inter-макроблоками."""
    h = sd.h
    h.touch("slice")                     # крупная операция: минимум 1 + упорство
    if getattr(sd.sps, "transform_bypass", 0):
        # qpprime_y_zero_transform_bypass=1 → lossless (при QP'Y=0 трансформ/квант
        # пропускаются, остаток кодируется напрямую). Мы этот режим не реализуем.
        raise UnsupportedError(
            "qpprime_y_zero_transform_bypass=1 (lossless) is not supported")
    sd.qp = sd.pps.pic_init_qp + sh.qp_delta
    if not (0 <= sd.qp <= 51):
        raise MalformedError("SliceQPY=%d outside 0..51" % sd.qp)
    total = sd.mbW * sd.mbH
    # пугаемся ЗАРАНЕЕ, по заявленному размеру работы, ДО того как она
    # материализуется. SPS, объявивший 16384x16384, платит за миллион MB немедленно
    # и умирает раньше, чем враньё станет явью. Заявленное только тратит — не покупает.
    h.fear_declared(total - sh.first_mb, sd.limits.mb_declared_tax, "slice-mbs")
    mb_addr = sh.first_mb
    # Параметры деблока — свойство СЛАЙСА (7.4.3), а фильтр идёт по всему кадру после
    # всех слайсов. Значит каждый MB должен помнить параметры своего слайса.
    ddf0, ao0, bo0 = sh.disable_deblock, sh.alpha_off, sh.beta_off

    if sh.stype == 2:                                    # ---- I-слайс ----
        if sd.pps.entropy_coding_mode:                   # CABAC-путь
            return _decode_slice_i_cabac(sd, br, sh, mb_addr, total, ddf0, ao0, bo0)
        if sd.core is not None and _native_cavlc_ok(sd, sh):
            r = _parse_slice_cavlc_native(sd, br, sh, mb_addr, total,
                                          ddf0, ao0, bo0)
            if r is not None:
                return r
        # РАСЩЕПЛЕНИЕ ФАЗ (ось B): парсинг всех MB → реконструкция всех MB,
        # два ПОСЛЕДОВАТЕЛЬНЫХ прохода (волны пока нет). Порядок реконструкции — тот же
        # растр, что был; фаза 2 читает пиксели соседей, готовые к её моменту.
        parsed = _Collector(sd, 'i')   # конвейер, если включён; иначе накопление
        _billed = mb_addr        # первый неоплаченный макроблок (пачки)
        while mb_addr < total:
            if mb_addr >= _billed:   # строка оплачена целиком — внутри ни одного вызова существа
                _billed = _bill_rows(sd, mb_addr, _billed, total)
            sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
            mbd = _parse_mb_i(sd, br, mb_addr % sd.mbW, mb_addr // sd.mbW)
            parsed.append(mbd)
            mb_addr += 1
            if not br.more_rbsp_data():
                break
        parsed.finish()
        return mb_addr

    # ---- B-слайс ----
    if sh.stype == 1:
        sd._is_b_slice = True                            # для bS деблока (два списка)
        if sd.pps.entropy_coding_mode:                   # CABAC B-путь
            return _decode_slice_b_cabac(sd, br, sh, mb_addr, total, ddf0, ao0, bo0)
        return _decode_slice_b_cavlc(sd, br, sh, mb_addr, total, ddf0, ao0, bo0)

    # ---- P-слайс ----
    if sd.pps.entropy_coding_mode:                       # CABAC P-путь
        return _decode_slice_p_cabac(sd, br, sh, mb_addr, total, ddf0, ao0, bo0)
    if sd.core is not None and _native_cavlc_ok(sd, sh):
        r = _parse_slice_cavlc_native(sd, br, sh, mb_addr, total,
                                      ddf0, ao0, bo0)
        if r is not None:
            return r
    # КОНВЕЙЕР: когда поднята волна, разбор и реконструкция должны ИДТИ ВМЕСТЕ.
    # Иначе воркеры простаивают всё время разбора — именно это и убивало ось B.
    if (getattr(sd, "dirigent", None) is not None
            or getattr(sd, "wave_pool", None) is not None):
        if sd.pipeline:
            return _decode_slice_p_pipelined(sd, br, sh, mb_addr, total,
                                             ddf0, ao0, bo0)
    # РАСЩЕПЛЕНИЕ ФАЗ (ось B): парс всех MB → реконструкция всех MB, два
    # последовательных прохода. Типы смешаны (P_Skip / P / intra-в-P) — каждый парсится
    # в _MBData, второй проход диспетчеризует реконструкцию по типу. Волны пока нет.
    parsed = []                                          # list[(kind, mbd)]
    _billed = mb_addr        # первый неоплаченный макроблок (пачки)
    while mb_addr < total:
        if mb_addr >= _billed:   # строка оплачена целиком — внутри ни одного вызова существа
            _billed = _bill_rows(sd, mb_addr, _billed, total)
        skip = br.ue()                                   # mb_skip_run
        if skip > total - mb_addr:
            raise MalformedError("mb_skip_run=%d is longer than the rest of the frame" % skip)
        # пробег пропущенных — оплатить целиком ДО внутреннего цикла
        if skip and mb_addr + skip > _billed:
            _billed = _bill_rows(sd, mb_addr + skip - 1, _billed, total)
        for _ in range(skip):
            sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
            mbd = _parse_mb_pskip(sd, mb_addr % sd.mbW, mb_addr // sd.mbW)
            parsed.append(("p", mbd))
            mb_addr += 1
        if mb_addr >= total or not br.more_rbsp_data():
            break
        mb_type = br.ue()
        mx = mb_addr % sd.mbW
        my = mb_addr // sd.mbW
        sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
        if mb_type >= 5:                                 # intra внутри P-слайса
            mbd = _parse_mb_i(sd, br, mx, my, mb_type - 5)
            parsed.append(("i", mbd))
        else:
            mbd = _parse_mb_p(sd, br, mx, my, mb_type)
            parsed.append(("p", mbd))
        mb_addr += 1
        if not br.more_rbsp_data():
            break
    _do_recon_pass(sd, parsed)                           # фаза 2 (послед. или волна)
    return mb_addr


def _decode_slice_p_pipelined(sd, br, sh, mb_addr, total, ddf0, ao0, bo0):
    """P-слайс КОНВЕЙЕРОМ: макроблок разобран — сразу уходит в реконструкцию.

    Отличие от обычного пути в одном: нет накопления всего кадра перед фазой 2.
    Воркеры волны начинают работать, не дожидаясь конца разбора.
    """
    emit_raw, emit_state = _start_pipeline(sd)

    def emit(kind, mbd):
        emit_raw((kind, mbd))

    _billed = mb_addr        # первый неоплаченный макроблок (пачки)
    while mb_addr < total:
        if mb_addr >= _billed:   # строка оплачена целиком — внутри ни одного вызова существа
            _billed = _bill_rows(sd, mb_addr, _billed, total)
        skip_run = br.ue()
        if skip_run > total - mb_addr:
            raise MalformedError("mb_skip_run past the slice end")
        # пробег пропущенных — оплатить целиком ДО внутреннего цикла
        if skip_run and mb_addr + skip_run > _billed:
            _billed = _bill_rows(sd, mb_addr + skip_run - 1, _billed, total)
        for _ in range(skip_run):
            mbd = _parse_mb_pskip(sd, mb_addr % sd.mbW, mb_addr // sd.mbW)
            emit("p", mbd)
            mb_addr += 1
        if mb_addr >= total or not br.more_rbsp_data():
            break
        mb_type = br.ue()
        mx = mb_addr % sd.mbW
        my = mb_addr // sd.mbW
        sd.mb_ddf[mb_addr] = ddf0
        sd.mb_ao[mb_addr] = ao0
        sd.mb_bo[mb_addr] = bo0
        if mb_type >= 5:
            emit("i", _parse_mb_i(sd, br, mx, my, mb_type - 5))
        else:
            emit("p", _parse_mb_p(sd, br, mx, my, mb_type))
        mb_addr += 1
        if not br.more_rbsp_data():
            break
    _finish_pipeline(sd, emit_state)
    return mb_addr


def _bs_edge(sd, pi, qi, mb_edge):
    """Сила фильтра bS для пары 4x4 блоков (8.7.2.1).

    I: 3 внутри MB, 4 на границе. P/B: меняется вдоль края по MV/ref/nz.
    Для B учитываются ОБА списка L0/L1."""
    if sd.intra4[pi] or sd.intra4[qi]:
        return 4 if mb_edge else 3
    if sd.nz4[pi] or sd.nz4[qi]:
        return 2
    # движение: сравнение опор и векторов. Для B — по обоим спискам.
    if getattr(sd, "_is_b_slice", False):
        if _bs_mv_differ_b(sd, pi, qi):
            return 1
        return 0
    # P: один список L0
    if sd.refid4[pi] != sd.refid4[qi]:
        return 1
    if abs(sd.mvx4[pi] - sd.mvx4[qi]) >= 4 or abs(sd.mvy4[pi] - sd.mvy4[qi]) >= 4:
        return 1
    return 0


def _bs_mv_differ_b(sd, pi, qi):
    """bS=1 критерий движения для B-слайса.
    Опоры сравниваются по ИДЕНТИЧНОСТИ КАРТИН (uid в DPB), НЕ по (список,индекс),
    с кросс-списочным сопоставлением. Отсутствующий список = -1 (NULL) и честно
    участвует. 8.7.2.1: сравнение опор regardless of list and index.
      ((rp0==rq0)&&(rp1==rq1)) || ((rp0==rq1)&&(rp1==rq0))
    mv сравниваются согласованно с совпавшей перестановкой (прямая L0↔L0,L1↔L1
    или кросс L0↔L1). Порог |Δmv_x|>=4 или |Δmv_y|>=4 (четвертьпиксели)."""
    rp0, rp1 = sd.refid4[pi], sd.refid4_l1[pi]     # uid картин (или -1 = нет списка)
    rq0, rq1 = sd.refid4[qi], sd.refid4_l1[qi]

    pmv0 = (sd.mvx4[pi], sd.mvy4[pi]); pmv1 = (sd.mvx4_l1[pi], sd.mvy4_l1[pi])
    qmv0 = (sd.mvx4[qi], sd.mvy4[qi]); qmv1 = (sd.mvx4_l1[qi], sd.mvy4_l1[qi])

    def big(a, b):
        return abs(a[0] - b[0]) >= 4 or abs(a[1] - b[1]) >= 4

    direct = (rp0 == rq0) and (rp1 == rq1)         # прямая привязка картин
    cross = (rp0 == rq1) and (rp1 == rq0)          # кросс-привязка картин
    if not (direct or cross):
        return True                                # наборы опорных картин различны → bS=1
    # наборы совпали. Проверяем mv по совпавшей перестановке.
    # Если совпали ОБЕ (rp0==rp1 у обоих и т.п.) — bS=1 только если ОБА варианта дают большой Δ.
    if direct and cross:
        d = big(pmv0, qmv0) or big(pmv1, qmv1)
        c = big(pmv0, qmv1) or big(pmv1, qmv0)
        return d and c
    if direct:
        return big(pmv0, qmv0) or big(pmv1, qmv1)
    return big(pmv0, qmv1) or big(pmv1, qmv0)


def _deblock_mb(sd, mx, my):
    """Деблокинг ОДНОГО макроблока (mx,my). Вынесено из _deblock_frame без изменения
    поведения: тот же порядок краёв (сначала вертикальные, потом горизонтальные).

    Зависимости только ВЛЕВО и ВВЕРХ (фильтр читает 4 пикселя по обе стороны границы),
    поэтому по этой функции строится волна: MB(x,y) готов, когда обработаны MB(x-1,y)
    и MB(x,y-1). Параметры фильтра — свойство слайса, берутся у своего MB."""
    pic = sd.pic
    Y = pic.Y; Cb = pic.Cb; Cr = pic.Cr
    w = pic.w; cw = pic.cw
    mbW = sd.mbW; mbH = sd.mbH
    W4 = sd.W4
    off = sd.pps.chroma_qp_offset
    off2 = sd.pps.second_chroma_qp_offset

    def edge_thr(qp_avg):
        ia = _clip3(0, 51, qp_avg + alpha_off)
        ib = _clip3(0, 51, qp_avg + beta_off)
        return _ALPHA[ia], _BETA[ib], _TC0[ia]

    a = my * mbW + mx
    if not sd.mb_avail[a]:
        return
    ddf = sd.mb_ddf[a]
    if ddf == 1:                         # этот слайс просил не фильтровать
        return
    alpha_off = sd.mb_ao[a]; beta_off = sd.mb_bo[a]
    sl = sd.mb_slice[a]
    qpm = sd.mb_qp[a]
    y_mb = my * 16; x_mb = mx * 16
    cy_mb = my * 8; cx_mb = mx * 8
    b4x = mx * 4; b4y = my * 4

    # ===== вертикальные края =====
    tr8 = sd.mb_tr8[a]                        # 8x8-трансформа: edge 1,3 пропуск
    _inner_thr = [None]                       # пороги внутренних краёв: считаем раз
    for edge in range(4):
        if tr8 and edge in (1, 3):
            continue                         # внутренние 8x8-границы x=4,12
        x = x_mb + edge * 4
        if edge == 0:
            if mx == 0:
                continue
            if ddf == 2 and sd.mb_slice[a - 1] != sl:
                continue                 # idc=2: через границу слайса не фильтруем
            qpn = sd.mb_qp[a - 1]
        else:
            qpn = qpm
        # Пороги фильтра зависят только от пары QP. У ВНУТРЕННИХ краёв (1,2,3) сосед
        # тот же макроблок, то есть qpn == qpm и пороги ОДИНАКОВЫ — считаем один раз,
        # а не трижды. Экономит десятки тысяч вычислений на кадр.
        if edge and _inner_thr[0] is not None:
            alpha, beta, tc0row, ca, cb_, ct0row, ca2, cb2, ct0row2 = _inner_thr[0]
        else:
            alpha, beta, tc0row = edge_thr((qpm + qpn + 1) >> 1)
            qcp = _chroma_qp(qpm, off); qcn = _chroma_qp(qpn, off)
            ca, cb_, ct0row = edge_thr_c((qcp + qcn + 1) >> 1, alpha_off, beta_off)
            # Cr: свой оффсет → свои пороги (если second != first)
            if off2 != off:
                qcp2 = _chroma_qp(qpm, off2); qcn2 = _chroma_qp(qpn, off2)
                ca2, cb2, ct0row2 = edge_thr_c((qcp2 + qcn2 + 1) >> 1, alpha_off, beta_off)
            else:
                ca2, cb2, ct0row2 = ca, cb_, ct0row
            if edge:                     # запомнить для остальных внутренних краёв
                _inner_thr[0] = (alpha, beta, tc0row, ca, cb_, ct0row,
                                 ca2, cb2, ct0row2)
        do_chroma = edge in (0, 2)
        cx = cx_mb + (0 if edge == 0 else 4)
        _cch = ((ca, cb_, ct0row), (ca2, cb2, ct0row2))  # [Cb,Cr] пороги

        for seg in range(4):                     # 4 строки на сегмент
            qi = (b4y + seg) * W4 + b4x + edge
            pi = qi - 1
            bS = _bs_edge(sd, pi, qi, edge == 0)
            if bS == 0:
                continue
            if alpha:                            # luma
                tc0 = tc0row[bS - 1] if bS < 4 else 0
                for yy in range(y_mb + seg * 4, y_mb + seg * 4 + 4):
                    base = yy * w + x
                    s = [Y[base - 4], Y[base - 3], Y[base - 2], Y[base - 1],
                         Y[base], Y[base + 1], Y[base + 2], Y[base + 3]]
                    o = _dbf_luma_line(s, alpha, beta, tc0, bS)
                    if o is not None:
                        Y[base - 3] = o[1]; Y[base - 2] = o[2]; Y[base - 1] = o[3]
                        Y[base] = o[4]; Y[base + 1] = o[5]; Y[base + 2] = o[6]
            if do_chroma:
                for pidx, pl in enumerate((Cb, Cr)):   # Cb=off, Cr=off2
                    pca, pcb, pct0row = _cch[pidx]
                    if not pca:
                        continue
                    tc0 = pct0row[bS - 1] if bS < 4 else 0
                    for yy in range(cy_mb + seg * 2, cy_mb + seg * 2 + 2):
                        base = yy * cw + cx
                        res = _dbf_chroma_line(pl[base - 2], pl[base - 1],
                                               pl[base], pl[base + 1],
                                               pca, pcb, tc0, bS)
                        if res is not None:
                            pl[base - 1] = res[0]; pl[base] = res[1]

    # ===== горизонтальные края =====
    for edge in range(4):
        if tr8 and edge in (1, 3):
            continue                         # внутренние 8x8-границы y=4,12
        y = y_mb + edge * 4
        if edge == 0:
            if my == 0:
                continue
            if ddf == 2 and sd.mb_slice[a - mbW] != sl:
                continue
            qpn = sd.mb_qp[a - mbW]
        else:
            qpn = qpm
        # Внутренние края: сосед — тот же макроблок, пороги те же, что уже посчитаны
        # для вертикальных внутренних краёв (условие идентично: qpn == qpm).
        if edge and _inner_thr[0] is not None:
            alpha, beta, tc0row, ca, cb_, ct0row, ca2, cb2, ct0row2 = _inner_thr[0]
        else:
            alpha, beta, tc0row = edge_thr((qpm + qpn + 1) >> 1)
            qcp = _chroma_qp(qpm, off); qcn = _chroma_qp(qpn, off)
            ca, cb_, ct0row = edge_thr_c((qcp + qcn + 1) >> 1, alpha_off, beta_off)
            if off2 != off:
                qcp2 = _chroma_qp(qpm, off2); qcn2 = _chroma_qp(qpn, off2)
                ca2, cb2, ct0row2 = edge_thr_c((qcp2 + qcn2 + 1) >> 1, alpha_off, beta_off)
            else:
                ca2, cb2, ct0row2 = ca, cb_, ct0row
            if edge:
                _inner_thr[0] = (alpha, beta, tc0row, ca, cb_, ct0row,
                                 ca2, cb2, ct0row2)
        do_chroma = edge in (0, 2)
        cy = cy_mb + (0 if edge == 0 else 4)
        _cch = ((ca, cb_, ct0row), (ca2, cb2, ct0row2))

        for seg in range(4):                     # 4 столбца на сегмент
            qi = (b4y + edge) * W4 + b4x + seg
            pi = qi - W4
            bS = _bs_edge(sd, pi, qi, edge == 0)
            if bS == 0:
                continue
            if alpha:
                tc0 = tc0row[bS - 1] if bS < 4 else 0
                for xx in range(x_mb + seg * 4, x_mb + seg * 4 + 4):
                    base = y * w + xx
                    s = [Y[base - 4 * w], Y[base - 3 * w], Y[base - 2 * w],
                         Y[base - w], Y[base], Y[base + w], Y[base + 2 * w],
                         Y[base + 3 * w]]
                    o = _dbf_luma_line(s, alpha, beta, tc0, bS)
                    if o is not None:
                        Y[base - 3 * w] = o[1]; Y[base - 2 * w] = o[2]
                        Y[base - w] = o[3]; Y[base] = o[4]
                        Y[base + w] = o[5]; Y[base + 2 * w] = o[6]
            if do_chroma:
                for pidx, pl in enumerate((Cb, Cr)):
                    pca, pcb, pct0row = _cch[pidx]
                    if not pca:
                        continue
                    tc0 = pct0row[bS - 1] if bS < 4 else 0
                    for xx in range(cx_mb + seg * 2, cx_mb + seg * 2 + 2):
                        base = cy * cw + xx
                        res = _dbf_chroma_line(pl[base - 2 * cw], pl[base - cw],
                                               pl[base], pl[base + cw],
                                               pca, pcb, tc0, bS)
                        if res is not None:
                            pl[base - cw] = res[0]; pl[base] = res[1]




def _deblock_frame(sd):
    """In-loop деблокинг всего кадра, bS 0..4.

    Параметры (disable_deblocking_filter_idc, alpha/beta offsets) — свойство слайса,
    поэтому берутся у каждого MB свои. idc=1 — этот MB не фильтруется вовсе; idc=2 —
    фильтруется, но не через границы слайсов.
    """
    h = sd.h
    h.touch("deblock")                   # крупная операция: целый проход по кадру
    # размер прохода известен заранее — платим целиком авансом, чек один раз,
    # а вложенные циклы по краям бегут без проверок (их вес уже оплачен).
    h.tax(sd.mbW * sd.mbH, sd.limits.deblock_tax, "deblock-mbs")
    pic = sd.pic
    Y = pic.Y; Cb = pic.Cb; Cr = pic.Cr
    w = pic.w; cw = pic.cw
    mbW = sd.mbW; mbH = sd.mbH
    W4 = sd.W4
    off = sd.pps.chroma_qp_offset
    off2 = sd.pps.second_chroma_qp_offset       # Cr: отдельный оффсет (8.7.2.2)

    def edge_thr(qp_avg):
        ia = _clip3(0, 51, qp_avg + alpha_off)
        ib = _clip3(0, 51, qp_avg + beta_off)
        return _ALPHA[ia], _BETA[ib], _TC0[ia]

    for my in range(mbH):
        for mx in range(mbW):
            _deblock_mb(sd, mx, my)
def edge_thr_c(qp_avg, alpha_off, beta_off):
    ia = _clip3(0, 51, qp_avg + alpha_off)
    ib = _clip3(0, 51, qp_avg + beta_off)
    return _ALPHA[ia], _BETA[ib], _TC0[ia]


def matrix_of(sps, unspecified="auto"):
    """Цветовая матрица кадра: (имя, источник).

    Источник "stream" — matrix_coefficients из VUI; "guessed" — поток матрицы не
    задал. Тогда unspecified решает: "auto" — по высоте кадра (выше 576 строк —
    BT.709, как у плееров), "bt601" / "bt709" — как задано (OpenCV и swscale в
    таком случае берут BT.601)."""
    if sps.matrix_coeffs >= 0 and sps.matrix_coeffs != 2:
        return ("bt709" if sps.matrix_coeffs == 1 else "bt601"), "stream"
    if unspecified in ("bt601", "bt709"):
        return unspecified, "guessed"
    return ("bt709" if sps.coded_height > 576 else "bt601"), "guessed"


def _peek_slice_start(nal, h, limits):
    """(first_mb_in_slice, slice_type) из первых байт NAL — без разбора всего слайса.

    Нужно дважды: перемотка отсеивает P-слайсы, не разворачивая их в RBSP; а склейка
    слайсов в кадр обязана узнать first_mb ДО того, как войдёт в область видимости
    RBSP — иначе выдача кадра застрянет внутри неё и кортизол не отпустится.
    """
    rbsp = ebsp_to_rbsp(nal.ebsp[:24], h)
    br = BitReader(rbsp, limits)
    return br.ue(), br.ue()


def _compute_poc(sps, sh, idr, state):
    """PicOrderCnt (8.2.1). state — dict с prev_poc_msb/lsb (poc_type 0) и
    prev_frame_num/offset (poc_type 1,2). Возвращает POC, обновляет state.
    Поддержан poc_type 0 (частый), 1, 2. Только кадры (не поля)."""
    pt = sps.poc_type
    if pt == 0:
        max_lsb = 1 << sps.log2_max_poc_lsb
        lsb = sh.poc_lsb
        if idr:
            prev_msb = 0
            prev_lsb = 0
        else:
            prev_msb = state.get("poc_msb", 0)
            prev_lsb = state.get("poc_lsb", 0)
        # 8-3: вывод PicOrderCntMsb
        if lsb < prev_lsb and (prev_lsb - lsb) >= (max_lsb // 2):
            poc_msb = prev_msb + max_lsb
        elif lsb > prev_lsb and (lsb - prev_lsb) > (max_lsb // 2):
            poc_msb = prev_msb - max_lsb
        else:
            poc_msb = prev_msb
        poc = poc_msb + lsb
        # сохранить для след. картинки (только для reference-картинок; упрощённо
        # обновляем всегда — для non-ref POC не влияет на будущее в типичных потоках)
        if sh.nal_ref_idc if hasattr(sh, "nal_ref_idc") else True:
            state["poc_msb"] = poc_msb
            state["poc_lsb"] = lsb
        return poc
    elif pt == 2:
        # 8.2.1.3: POC = 2*frame_num (для reference) — для кадров без B-как-ref
        if idr:
            state["frame_num_offset"] = 0
            return 0
        prev_off = state.get("frame_num_offset", 0)
        prev_fn = state.get("prev_frame_num", 0)
        max_fn = 1 << sps.log2_max_frame_num
        if prev_fn > sh.frame_num:
            off = prev_off + max_fn
        else:
            off = prev_off
        state["frame_num_offset"] = off
        state["prev_frame_num"] = sh.frame_num
        tmp = off + sh.frame_num
        poc = 2 * tmp - (0 if (sh.nal_ref_idc if hasattr(sh, "nal_ref_idc") else 1) else 1)
        return poc
    else:
        # poc_type 1 — редкий, приближение через frame_num (точный вывод 8.2.1.2 не реализован)
        return sh.frame_num * 2



def iter_pictures(*args, **kwargs):
    """Кадры потока по одному — см. _iter_pictures_impl.

    Обёртка закрывает пулы волны при ЛЮБОМ выходе из перебора: потребитель
    взял первые N кадров и остановился, случилась ошибка, генератор бросили.
    Раньше пул закрывался только при дочитывании потока до конца — и программа,
    взявшая часть кадров, зависала на выходе: живые воркеры держали её.
    """
    pools = []
    try:
        yield from _iter_pictures_impl(*args, _pools=pools, **kwargs)
    finally:
        for pool in pools:
            pool.close()


def _iter_pictures_impl(data, limits=DEFAULT, *, deblock=True, keyframes_only=False,
                        max_frames=0, multiplier=1.0, homeo=None, parallel=0,
                        backend="auto", pipeline=True, stats=None, _pools=None):
    """Генератор (Picture, SliceHeader, SPS, PPS) — кадры по одному, по мере декода.

    Это не сахар, а архитектура. Список всех кадров держал бы в памяти весь фильм;
    здесь одновременно живут только DPB (опорные) и текущий кадр — ровно «фон плюс
    транзит». Кортизол видит правду: пик низкий.

    Кадр может состоять из нескольких слайсов; они склеиваются в одну картинку, и
    новый кадр начинается со слайса с first_mb_in_slice == 0.

    keyframes_only=True — только ключевые кадры (IDR и кадры, все слайсы которых I).
    P-слайсы отсеиваются по slice_type ДО разбора, поэтому перемотка быстрая.
    max_frames>0 — остановиться после N выданных кадров и не декодировать остаток.
    parallel>0 — волна по строкам макроблоков в стольких процессах (через дверь).
    backend — 'auto' | 'python' | 'native' (см. native_core).
    pipeline — разбор и волна идут одновременно (при parallel>0).
    stats — словарь для счётчиков откатов ядра или None.

    Выданная картинка, не попавшая в DPB, принадлежит вызывающему: он обязан
    отпустить её кортизол через release_picture(), когда она больше не нужна.
    """
    h = homeo if homeo is not None else Homeostasis(limits, multiplier=multiplier)
    core = native_core(backend)
    _wave_pool = [None]                  # ленивый персистентный пул волны (parallel)
    _dbk_pool = [None]                   # пул волны деблокинга (отдельная фаза)
    h.touch("iter_pictures")             # вход в API: минимум единица
    sps = None
    pps = None
    dpb = None
    uid = 0
    produced = 0
    prev_ref_fn = 0
    uid2poc = {}                         # uid картинки -> её POC (для temporal direct)
    poc_state = {}                       # состояние для _compute_poc между картинками
    cur = None                           # накапливаемая картинка: dict

    def _discard(cur, h):
        """Бросить недособранный кадр (перемотка): память освободить честно."""
        sd = cur["sd"]
        h.release(sd.mbW * sd.mbH * 1700)
        release_picture(h, cur["pic"])

    def finish(cur):
        """Дособерить картинку: деблок по всему кадру, затем маркировка в DPB."""
        nonlocal uid, prev_ref_fn
        sd = cur["sd"]
        pic = cur["pic"]
        sh0 = cur["sh0"]
        # Сохранить co-located MV/ref для будущих B temporal/spatial direct.
        # Копируем сетку 4x4 (L0 и L1). Для I/P L1 пустой (refi=-1).
        pic.col_mvL0 = (list(sd.mvx4), list(sd.mvy4))
        pic.col_refL0 = list(sd.refi4)
        # POC опоры каждого L0-вектора (резолвим uid -> poc) — для temporal direct.
        _rp = [uid2poc.get(u, 0) if u >= 0 else -1 for u in sd.refid4]
        pic.col_refpocL0 = _rp
        if hasattr(sd, "mvx4_l1"):
            pic.col_mvL1 = (list(sd.mvx4_l1), list(sd.mvy4_l1))
            pic.col_refL1 = list(sd.refi4_l1)
        if deblock:
            # Деблокинг — отдельная фаза: у него обратные зависимости, поэтому
            # он идёт СВОЕЙ волной после реконструкции, а не вместе с ней. Строку y
            # можно фильтровать, когда строка y-1 ушла на 2 макроблока (отступ 1 даёт
            # гонку: фильтр пишет в соседа, и угловая область перезаписывается).
            if _dbk_uses_wave(sd, _dbk_pool, deblock):
                # Волна идёт мимо _deblock_frame, который платит за кадр сам, —
                # родитель платит ДО раздачи воркерам (страх до действия, правило 5).
                sd.h.tax(sd.mbW * sd.mbH, sd.limits.deblock_tax, "deblock-wave")
                _dbk_pool[0].deblock(sd)       # параллельная волна
            elif sd.core is not None:
                _deblock_frame_native(sd)      # нативное ядро
            else:
                _deblock_frame(sd)             # референс, остаётся навсегда
        h.release(sd.mbW * sd.mbH * 1700)             # таблицы слайса умерли
        if cur["ref_idc"] and not keyframes_only:
            uid += 1
            uid2poc[uid] = pic.poc                   # для temporal direct будущих B
            if cur["idr"]:
                lt = bool(sh0.long_term_ref)
                dpb.store(pic, 0, uid, lt, 0 if lt else -1)
                prev_ref_fn = 0
            else:
                if sh0.adaptive_marking:
                    cur_lt, cur_lt_idx = dpb.apply_mmco(sh0.mmco, sh0.frame_num)
                else:
                    cur_lt, cur_lt_idx = False, -1
                    dpb.sliding_window()
                dpb.store(pic, sh0.frame_num, uid, cur_lt, cur_lt_idx)
                prev_ref_fn = sh0.frame_num
        return pic, sh0

    for nal in _iter_annexb(data, h, limits):
        t = nal.nal_unit_type
        # 7.4.1.2.3: SEI/SPS/PPS/AUD начинают новый access unit — значит предыдущий
        # кадр закончен. Дособрать и отдать его ДО того, как тронем SPS: иначе
        # повторный SPS (x264 пишет его перед каждым IDR) снесёт DPB под кадром.
        if t in (6, 7, 8, 9) and cur is not None:
            pic, sh0 = finish(cur)
            cur = None
            yield pic, sh0, sps, pps
            produced += 1
            if max_frames and produced >= max_frames:
                return
        if t == 7:
            new_sps = parse_sps(nal.rbsp(h), h, limits)
            # Повторная ИДЕНТИЧНАЯ SPS — не событие; DPB переживает её.
            if sps is not None and new_sps != sps and dpb is not None:
                dpb.clear()
                dpb = None
            sps = new_sps
        elif t == 8:
            cfi = sps.chroma_format_idc if sps else 1
            pps = parse_pps(nal.rbsp(h), h, limits, cfi,
                            sps.scaling_mats if sps else None)
        elif t in (1, 5):
            if sps is None or pps is None:
                raise MalformedError("VCL NAL before SPS/PPS")
            # отсекать неподдержанное надо УЖЕ при разборе, до пиксельной работы.
            # transform_8x8: CABAC полностью; CAVLC — I-слайсы поддержаны, inter пока нет.
            idr = (t == 5)

            first_mb, stype_raw = _peek_slice_start(nal, h, limits)
            stype = stype_raw % 5

            # Новый кадр? Сперва доделать и ОТДАТЬ предыдущий — и сделать это снаружи
            # области видимости RBSP, чтобы не держать её на время выдачи. Порядок
            # важен: иначе фильтр перемотки выбросит уже декодированный кадр.
            if first_mb == 0 and cur is not None:
                pic, sh0 = finish(cur)
                cur = None
                yield pic, sh0, sps, pps
                produced += 1
                if max_frames and produced >= max_frames:
                    return

            if keyframes_only:
                if stype != 2:           # не-I слайс: этот кадр не ключевой
                    if cur is not None:  # начался как I, продолжился P — бросаем целиком
                        _discard(cur, h)
                        cur = None
                    continue
                if first_mb != 0 and cur is None:
                    continue             # осколок брошенного кадра

            with h.scope(len(nal.ebsp), "rbsp"):
                rbsp = nal.rbsp(h)
                br = BitReader(rbsp, limits)
                sh = _read_slice_header(br, sps, pps, idr, nal.nal_ref_idc, h, limits)
                if stats is not None:
                    _count_slice(stats, sh, sps, pps)
                if sh.first_mb != first_mb:
                    raise MalformedError("first_mb mismatch between peek and parse")
                if first_mb == 0:
                    h.touch("frame")     # крупная операция: кадр
                    if dpb is None:
                        dpb = _DPB(sps, h)
                    if not idr:
                        _handle_frame_num_gap(dpb, sps, sh.frame_num, prev_ref_fn, h)
                    if idr:
                        dpb.clear()
                    pic = Picture(sps.coded_width, sps.coded_height, h)
                    # POC (8.2.1) — для порядка вывода и B temporal direct.
                    # nal_ref_idc пробросим временным атрибутом на sh нельзя (frozen);
                    # передаём флаг через обёртку.
                    class _P:  # лёгкая обёртка для передачи nal_ref_idc в POC
                        nal_ref_idc = nal.nal_ref_idc
                        poc_lsb = sh.poc_lsb
                        frame_num = sh.frame_num
                    pic.poc = _compute_poc(sps, _P, idr, poc_state)
                    sd = SliceDec(sps, pps, pic, limits, h, core, pipeline, stats)
                    # ленивый персистентный пул волны (parallel>0). Создаём при
                    # первом кадре (знаем размеры), крепим на sd, закрываем в finally.
                    if parallel > 0:
                        if _wave_pool[0] is None:
                            from . import wave as _wave
                            # Ширина волны = сколько просили, но не больше строк в кадре
                            # (больше строк занять нечем).
                            rows = (sps.coded_height + 15) // 16
                            n_wave = max(1, min(parallel, rows))
                            h.charge(n_wave * _PROC_BYTES, "wave-workers")
                            _wave_pool[0] = _wave.DirigentPool(
                                max_w=sps.coded_width, max_h=sps.coded_height,
                                workers=n_wave)
                            if _pools is not None:
                                _pools.append(_wave_pool[0])
                            # возврат кортизола — при ЗАКРЫТИИ пула, где бы оно ни
                            # случилось (сессия поднимает пул на каждую группу)
                            _wave_pool[0]._veg = (h, n_wave * _PROC_BYTES)
                            # Деблокинг — своя волна: зависимости у него другие,
                            # поэтому отдельный пул. Воркеров столько же: работа та же
                            # по форме (строки макроблоков), кормить её нечему мешать —
                            # разбор к этому моменту уже закончен.
                            # Фильтрация идёт ТЕМИ ЖЕ процессами: фазы работают по
                            # очереди (сначала собирается весь кадр, потом фильтруется),
                            # поэтому второй пул только занимал бы память и процессы.
                            # Кадр при этом остаётся в общей памяти — копий нет.
                            _dbk_pool[0] = _wave_pool[0]
                        if _wave_pool[0] is not None:
                            sd.dirigent = _wave_pool[0]
                            # фильтрация делит буфер кадра со сборкой
                            sd._dbk_shared_buf = _dbk_uses_wave(sd, _dbk_pool, deblock)
                    cur = {"pic": pic, "sd": sd, "sh0": sh, "idr": idr,
                           "ref_idc": nal.nal_ref_idc, "nslices": 0}
                elif cur is None:
                    raise MalformedError("slice with first_mb=%d without a frame start" % first_mb)
                sd = cur["sd"]
                sd.cur_slice = cur["nslices"]
                cur["nslices"] += 1
                if sh.stype == 0:                    # P: список опорных и веса
                    dpb.update_pic_nums(sh.frame_num)
                    sd.list0 = dpb.init_list0(sh, sh.frame_num)
                    sd.num_ref_l0 = sh.num_ref_idx_l0
                    sd.wp = sh.wp
                elif sh.stype == 1:                  # B: списки L0 и L1 по POC
                    dpb.update_pic_nums(sh.frame_num)
                    l0, l1 = dpb.init_lists_b(sh, pic.poc)
                    sd.list0 = l0
                    sd.list1 = l1
                    sd.num_ref_l0 = sh.num_ref_idx_l0
                    sd.num_ref_l1 = sh.num_ref_idx_l1
                    sd.wp = sh.wp
                    sd.direct_spatial = sh.direct_spatial
                else:
                    sd.wp = None
                try:
                    _decode_slice(sd, br, sh)
                except ValueError as e:
                    # движок автономен и сигналит о синтаксисе вне стандарта через
                    # ValueError (напр. unary-код за диапазоном на усечённом потоке) —
                    # для наружу это битый поток, а не сбой декодера
                    raise MalformedError(str(e))

    if cur is not None:
        if max_frames and produced >= max_frames:
            _discard(cur, h)
            if _wave_pool[0] is not None:
                _wave_pool[0].close()
            return
        pic, sh0 = finish(cur)
        yield pic, sh0, sps, pps
    if _wave_pool[0] is not None:
        _wave_pool[0].close()


def decode_frame(data, limits=DEFAULT, deblock=True, multiplier=1.0, homeo=None,
                 *, keyframes_only=False, max_frames=0):
    """Декод в сырые YCbCr-картинки. Удерживает ВСЕ кадры — кортизол честно растёт.

    Для длинных потоков берите iter_pictures(): он отдаёт кадры по одному.
    Возвращает (sps, pps, [(Picture, disable_deblock, alpha_off, beta_off), ...]).
    """
    h = homeo if homeo is not None else Homeostasis(limits, multiplier=multiplier)
    h.touch("decode_frame")              # вход в API: минимум единица
    out = []
    sps = pps = None
    for pic, sh, sps, pps in iter_pictures(
            data, limits, deblock=deblock, homeo=h,
            keyframes_only=keyframes_only, max_frames=max_frames):
        out.append((pic, sh.disable_deblock, sh.alpha_off, sh.beta_off))
    return sps, pps, out


# ============================================================================
# Существо на границе процессов (параллелизм по IDR-шардам)
#
# H.264-поток естественно режется на самодостаточные куски по IDR-кадрам: IDR по
# определению обнуляет DPB, поэтому отрезок [IDR .. следующий IDR) декодируется, ничего
# не зная о соседях. Это не «расщепить одну оборону», а «разные задачи в разных
# процессах» — и потому законно параллелится.
#
# Существо НЕ пересекает границу процесса как живой объект. Родитель-диспетчер держит
# своё существо, боится на каждой находке шарда, и раздаёт воркерам ДОЛИ бюджета
# (просто числа в Limits, сериализуются). Воркер строит из доли локальное под-существо и
# боится сам. Сумма долей ≤ целого; паника любого воркера = паника задачи
#; кортизольные доли суммируются в потолок, т.к. воркеры одновременны.
# ============================================================================

import dataclasses as _dc


@dataclass(frozen=True)
class _Shard:
    """Один самодостаточный кусок потока: SPS+PPS в голове + отрезок [IDR..IDR)."""
    data: bytes
    index: int
    nbytes: int


def _iter_idr_shards(data, h, limits):
    """Генератор IDR-шардов с ОПЛАТОЙ каждого по ходу.

    Не «прочитать число шардов наперёд, потом делить» — числа шардов в потоке
    нет, они находятся сканированием.
    Поэтому платим за каждый по мере находки: единица за факт, биты+длина, накрутка за номер. Поток из миллиарда IDR умирает на первых тысячах
    находок — раньше, чем родитель успеет наплодить процессы.

    SPS/PPS, встреченные до IDR, подшиваются в голову каждого шарда: воркер должен
    получить самодостаточный поток.
    """
    n = len(data)
    h.tax(n, limits.byte_tax, "idr-scan")        # скан — ровный цикл известного размера
    sps = b""
    pps = b""
    cuts = []                                    # (start_offset, sps, pps)
    i = 0
    count = 0
    while i + 4 < n:
        if data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 1:
            t = data[i + 3] & 0x1f
            if t == 7:                           # SPS
                e = _nal_end(data, i + 3, n)
                sps = data[i:e]
            elif t == 8:                         # PPS
                e = _nal_end(data, i + 3, n)
                pps = data[i:e]
            elif t == 5:                         # IDR-слайс — но граница кадра только
                # при first_mb==0. Кадр с несколькими слайсами имеет тип-5 у КАЖДОГО
                # слайса; резать надо лишь на первом (first_mb==0), иначе шард начнётся
                # с середины кадра и воркер упадёт «слайс без начала кадра».
                e = _nal_end(data, i + 3, n)
                first_mb = _peek_first_mb(data, i + 3, e, h, limits)
                if first_mb == 0:
                    h.touch("idr-shard")         # платим за находку границы
                    if sps and pps:
                        cuts.append((i, sps, pps))
                    count += 1
                    if count > limits.max_nal_units:
                        raise LimitExceededError("too many IDR pictures (>%d)" % limits.max_nal_units)
            i += 3
        else:
            i += 1
    for k, (start, sp, pp) in enumerate(cuts):
        end = cuts[k + 1][0] if k + 1 < len(cuts) else n
        body = sp + pp + data[start:end]
        h.fear_bits(len(body), where="idr-shard-len")     # длина шарда
        h.tax(len(body), limits.byte_tax, "idr-shard-bytes")
        yield _Shard(data=body, index=k, nbytes=len(body))


def _peek_first_mb(data, after_hdr, end, h, limits):
    """first_mb_in_slice из первых байт слайса — без разбора всего слайса. Нужен, чтобы
    отличить настоящую границу кадра (first_mb==0) от продолжающего слайса того же кадра.
    after_hdr указывает на байт заголовка NAL; RBSP слайса идёт со СЛЕДУЮЩЕГО байта."""
    raw = data[after_hdr + 1:min(end, after_hdr + 1 + 24)]
    br = BitReader(ebsp_to_rbsp(raw, h), limits)
    return br.ue()


def _nal_end(data, after_hdr, n):
    """Конец NAL: до следующего старт-кода, срезав хвостовые нули."""
    i = after_hdr
    while i + 2 < n:
        if data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 1:
            e = i
            while e > after_hdr and data[e - 1] == 0:
                e -= 1
            return e
        i += 1
    return n


def _worker_decode_shard(args):
    """Воркер оси A (top-level, picklable для spawn): декодирует один шард со СВОЕЙ долей
    бюджета. Возвращает (index, meta) — кадры уложены в shared_memory:
    pickle кадров дорог (FullHD 3МБ), shared_memory near-zero-copy. Воркер ПИШЕТ
    ПЛОСКОСТИ В ОБЩИЙ БЛОК (имя пришло от родителя, он создатель блока), родителю летят только
    ИМЯ+МЕТАДАННЫЕ (список (w,h,cw,ch,offset)).

    Строит локальное существо из выданной доли. Падать воркеру можно —
    он изолят; паника прилетит родителю через результат пула."""
    # inner_wave: сколько воркеров волны поднять ВНУТРИ этого шарда (оси
    # перемножаются). 0 = только ось A, кадры внутри шарда последовательно.
    (shard_data, index, share_limits_dict, deblock, shm_name, shm_capacity, inner_wave,
     backend) = args
    limits = Limits(**share_limits_dict)
    homeo = Homeostasis(limits, multiplier=1.0)
    s_start = homeo.serotonin
    homeo.touch("worker")                        # воркер сам платит за вход
    shm = get_host().shm_attach(shm_name)
    meta = []
    pos = 0
    try:
        buf = shm.buf
        for pic, _sh, _sps, _pps in iter_pictures(shard_data, limits, deblock=deblock,
                                                  homeo=homeo, parallel=inner_wave,
                                                  backend=backend):
            ysz = pic.w * pic.h
            csz = pic.cw * pic.ch
            need = ysz + 2 * csz
            if pos + need > shm_capacity:
                raise LimitExceededError("shard frames do not fit the shared block")
            buf[pos:pos + ysz] = pic.Y
            buf[pos + ysz:pos + ysz + csz] = pic.Cb
            buf[pos + ysz + csz:pos + need] = pic.Cr
            meta.append((pic.w, pic.h, pic.cw, pic.ch, pos, pic.poc))
            pos += need
            release_picture(homeo, pic)
    finally:
        buf = None                               # освободить экспортированный указатель
        shm.close()                              # уничтожает блок создатель (родитель)
    # Потраченное — вызывающему: он спишет это со своего существа (одно существо на
    # процесс раздачи; доля куска — лишь аванс, а не подарок).
    return index, meta, max(s_start - homeo.serotonin, 0)


def _split_budget(limits, n_shards, shard_sizes):
    """Разрезать бюджет задачи на n_shards долей ПРОПОРЦИОНАЛЬНО размеру шарда.

    Серотонин делится пропорционально работе (прокси — байты шарда). Кортизол —
    потолок делится на N, т.к. воркеры живут одновременно и их память складывается. Округление вниз, но не в ноль (max(.., 1)) — иначе воркер стартует
    выгоревшим. Целые гормоны делятся точно, без дробного долга."""
    total = sum(shard_sizes) or 1
    ceiling_share = max(limits.cortisol_ceiling // n_shards, 1)
    # Серотонин: доля пропорциональна работе куска, с полом (воркер не должен стартовать
    # выгоревшим). НО пол не имеет права раздуть СУММУ выше целого — иначе бюджет растёт
    # с числом шардов, а число шардов задаёт вход (суммарный бюджет с входом НЕ
    # растёт). Поэтому пол выдаём, пока остаток целого позволяет; когда бюджет
    # исчерпан — делим остаток честно поровну (не в ноль, но и не сверх целого).
    base = limits.serotonin_base
    floor = limits.serotonin_scale
    raw = [base * sz // total for sz in shard_sizes]
    left = base
    shares_sero = []
    for k, r in enumerate(raw):
        want = r if r >= floor else floor
        rest_n = len(raw) - k - 1
        # оставить хотя бы по 1 каждому из ещё не наделённых
        cap = max(left - rest_n, 1)
        give = min(want, cap)
        shares_sero.append(give)
        left -= give
    shares = []
    for sero_share in shares_sero:
        d = _dc.asdict(limits)
        d["serotonin_base"] = sero_share
        d["cortisol_ceiling"] = ceiling_share
        shares.append(d)
    return shares


# Сколько пулов процессов держит ОДИН кусок. Раньше было два (сборка и фильтрация
# держали раздельные пулы), теперь фазы обслуживаются ОДНИМИ процессами — они идут по
# очереди, второй пул только занимал бы память и ядра.

# Ширина волны внутри куска по умолчанию: простое предсказуемое число вместо
# эвристик.
_DEFAULT_WAVE = 4


def _dispatch_shards(workers, tasks, n, shards, results, spent_by):
    """Раздача кусков оси A. results[k] — описание кадров куска, spent_by[k] —
    сколько серотонина кусок потратил (списывает вызывающий, в том числе за упавшие)."""
    if workers == 1:
        # один воркер / один шард — не поднимаем пул (нечего параллелить)
        for t in tasks:
            idx, meta, spent = _worker_decode_shard(t)
            results[idx] = meta
            spent_by[idx] = spent
        return
    # Куски между ключевыми кадрами РАЗНОЙ длины, и разрезать их мельче нельзя:
    # внутри куска кадры ссылаются назад, отдельно вторая половина не декодируется.
    # Значит равнять нагрузку можно только ПОРЯДКОМ ЗАПУСКА: сначала самые крупные,
    # короткие затыкают дыры в конце (жадная раскладка по убыванию).
    order = sorted(range(n), key=lambda k: -shards[k].nbytes)
    ordered_tasks = [tasks[k] for k in order]
    # паника воркера прилетит здесь исключением; отказ мира — OSError двери
    try:
        done = get_host().parallel_map(_worker_decode_shard, ordered_tasks, workers)
    except OSError as e:
        raise DecodeError("parallel decode: %s" % e) from e
    for idx, meta, spent in done:
        results[idx] = meta         # idx свой у каждой задачи — порядок цел
        spent_by[idx] = spent


def _close_blocks(blocks):
    """Закрыть и уничтожить блоки общей памяти. Все — даже если какой-то не
    закрылся; первая ошибка двери — наружу после всех."""
    err = None
    for blk, _cap in blocks:
        for op in (blk.close, blk.unlink):
            try:
                op()
            except OSError as e:
                if err is None:
                    err = e
    if err is not None:
        raise DecodeError("shared memory release failed: %s" % err) from err


def _first_sps_pps(data, h, limits):
    """SPS и PPS из заголовков потока — без декода кадров, на существе вызывающего."""
    sps = pps = None
    for nal in _iter_annexb(data, h, limits):
        t = getattr(nal, "nal_unit_type", None)
        if t == 7 and sps is None:
            sps = parse_sps(nal.rbsp(h), h, limits)
        elif t == 8 and pps is None and sps is not None:
            pps = parse_pps(nal.rbsp(h), h, limits, chroma_format_idc=sps.chroma_format_idc,
                            sps_scaling_mats=getattr(sps, "scaling_mats", None))
        if sps is not None and pps is not None:
            break
    return sps, pps


def decode_frame_parallel(data, limits=DEFAULT, *, deblock=True, workers=0,
                          multiplier=1.0, inner_wave=-1, with_order=False, homeo=None,
                          backend="auto"):
    """Параллельный декод по IDR-шардам. Возвращает (sps, pps, [(Y,Cb,Cr,w,h),...])
    в исходном порядке кадров.

    Ось A:
      - кадры воркер→родитель через общую память, НЕ pickle;
      - калибровка: 1 IDR → пул не поднимается;
      - склейка в исходном порядке шардов и POC.
    Замер на 16-ядерной машине (1080p, 595 кадров, 20 IDR): x12.44 bit-exact, плато
    после 20 воркеров (упор в число шардов). Для длинного видео это ОСНОВНОЙ
    инструмент. Ось B (волна/дирижёр) — для случая одного
    IDR / короткого клипа, где A бессильна; у неё потолок ~x7.

    Ускорение упирается в ЧИСЛО IDR-шардов, не в число ядер: поток с одним IDR не
    параллелится (шард один). workers=0 → по числу ядер. Бюджет задачи делится на
    доли, сумма ≤ целого: враждебный вход, выгорающий на 1 процессе, выгорает
    и на N суммарно. Паника любого воркера = паника всей задачи.

    Родитель-диспетчер боится на каждой находке шарда — поток из миллиарда IDR
    убивает диспетчер раньше, чем он наплодит процессы."""
    # одно существо-диспетчер на всю раздачу, протянуто через нарезку.
    # homeo — существо ВЫЗЫВАЮЩЕГО процесса (сессии microvideo): тогда куски делят
    # то, что у него ОСТАЛОСЬ, а потраченное ими списывается с него. Без homeo —
    # своё существо на всю раздачу. Раньше внешнее существо не принималось вовсе:
    # каждый вызов из сессии получал свежую базу — работа кусков была даровой.
    h = homeo if homeo is not None else Homeostasis(limits, multiplier=multiplier)
    h.touch("decode_parallel")

    shards = list(_iter_idr_shards(data, h, limits))     # оплачено по ходу
    if not shards:
        raise MalformedError("no IDR shards for parallel decoding")

    n = len(shards)
    sizes = [s.nbytes for s in shards]
    # множитель уже вложен в существо; для долей берём limits с поднятым базисом
    # Делится ОСТАТОК существа диспетчера, не свежая база: сумма долей не больше
    # того, что у процесса есть. Кортизол — свободная часть потолка.
    scaled = _dc.replace(limits,
                         serotonin_base=max(int(h.serotonin), 1),
                         cortisol_ceiling=max(int(h.cortisol_ceiling - h.cortisol), 1))
    share_dicts = _split_budget(scaled, n, sizes)

    # Сколько исполняющих устройств РЕАЛЬНО есть — спрашиваем у системы, а не выводим
    # из параметра workers: workers говорит «сколько кусков параллелить», это НЕ число
    # ядер. Путать их нельзя — иначе явный запрос «4 куска по 4 волновых» выглядит как
    # переподписка при «всего 4 ядрах» и волну отключают.
    total_cores = max(1, int(get_host().cpu_count()))
    explicit_wave = inner_wave >= 0              # раскладку задали снаружи — уважаем
    if workers <= 0:
        workers = total_cores
    # РАЗДАЧА ЯДЕР МЕЖДУ ОСЯМИ (оси перемножаются, не выбираются).
    # Ось A ограничена числом шардов: больше процессов, чем кусков, ей не нужно.
    # ОСТАТОК ядер не простаивает — он уходит в ось B (волна по строкам) ВНУТРИ
    # каждого шарда. Так на потоке с редкими ключевыми кадрами (4 куска на 16 ядер)
    # занимаются все ядра, а не четверть.
    workers = max(1, min(workers, n))
    if not explicit_wave:
        # ПРОСТАЯ ФИКСИРОВАННАЯ РАСКЛАДКА. Эвристики подбора (пропорция потока,
        # размеры кусков, соседи) подгонялись под конкретные замеры и давали
        # единицы процентов; предсказуемое значение ведёт себя одинаково везде.
        inner_wave = _DEFAULT_WAVE if total_cores > _DEFAULT_WAVE else 0
    # На одном ядре (Raspberry Pi, встройка) не форкаем вообще: накладные съедят выигрыш.
    if total_cores <= 1:
        workers = 1
        inner_wave = 0

    # каждый выданный воркер — это его доля кортизола, живая ОДНОВРЕМЕННО.
    # Диспетчер заряжает суммарный пик пула ДО запуска (доли уже ≤ потолок в сумме).
    for sz, sd in zip(sizes, share_dicts):
        h.touch("dispatch-shard")                # выдача задачи — операция (пр.1+накрутка)

    native_core(backend)                         # режим 'native' без ядра — отказ сразу
    tasks = []
    results = {}
    # РОДИТЕЛЬ создаёт и уничтожает блоки общей памяти (try/finally). Воркер пишет
    # плоскости в общий блок, обратно летят имя+метаданные — не pickle кадров
    # (кадр FullHD — 3 МБ).
    host = get_host()
    blocks = []
    # размер кадра из SPS — для честной оценки ёмкости общих блоков
    sps_w = sps_h = 0
    _sps0, _pps0 = _first_sps_pps(shards[0].data, h, limits)
    if _sps0 is not None:
        sps_w, sps_h = _sps0.coded_width, _sps0.coded_height
    try:
        for k in range(n):
            # Ёмкость блока: (размер кадра 4:2:0) × (оценка числа кадров в шарде).
            # Число кадров сверху оцениваем числом VCL-NAL (слайсов) — кадров не больше.
            body = shards[k].data
            nvcl = 0
            i = 0
            ln = len(body)
            find = body.find
            while True:                   # встроенный поиск, не цикл по байтам
                j = find(b"\x00\x00\x01", i)
                if j < 0 or j + 4 > ln:
                    break
                if body[j + 3] & 0x1f in (1, 5):
                    nvcl += 1
                i = j + 3
            frame_bytes = (sps_w * sps_h * 3) // 2 if sps_w else (1 << 21)
            cap = max((nvcl + 2) * frame_bytes, 1 << 22)
            # ёмкость — по ЗАЯВЛЕННОМУ (кадров x размер из SPS). Кортизол ДО
            # выделения: маленький враждебный файл с тысячами NAL и кадром 16k x 16k
            # иначе заставил бы попросить у системы невообразимое ещё до декода.
            h.charge(cap, "shard-block")
            blk = host.shm_create(cap)
            blocks.append((blk, cap))
            tasks.append((shards[k].data, k, share_dicts[k], deblock, blk.name, cap,
                          inner_wave, backend))
        spent_by = {}
        procs = min(workers, n) if workers > 1 else 0
        h.charge(procs * _PROC_BYTES, "shard-workers")       # до запуска процессов
        failure = None
        try:
            _dispatch_shards(workers, tasks, n, shards, results, spent_by)
        except BaseException as e:
            failure = e
            raise
        finally:
            # Потраченное кусками — с существа диспетчера. Упавший кусок — ВСЯ его
            # доля: сколько он успел, неизвестно, а возвратов нет.
            h.release(procs * _PROC_BYTES)              # процессы завершены
            lost = sum(spent_by.get(k, int(share_dicts[k]["serotonin_base"])) for k in range(n))
            if lost > 0:
                try:
                    h.tax(lost, 1, "shards-spent")
                except Burnout:
                    if failure is None:
                        raise
                    # Существо выгорело на оплате упавших кусков — но наружу обязана
                    # выйти НАСТОЯЩАЯ причина: паника различима, а не маскирует.
                    # Раньше «кончился серотонин при списании кусков» заглушал её.
                    if hasattr(failure, "add_note"):
                        failure.add_note("protection burned out while paying for failed shards")
        # склейка В ИСХОДНОМ ПОРЯДКЕ шардов (воркеры кончают вразнобой)
        out = []
        for k in range(n):
            blk, cap = blocks[k]
            mv = blk.buf
            try:
                for (w, hh, cw, ch, off, poc) in results[k]:
                    ysz = w * hh; csz = cw * ch
                    h.charge(ysz + 2 * csz, "shard-frame-out")   # живая память процесса
                    y = bytes(mv[off:off + ysz])
                    cb = bytes(mv[off + ysz:off + ysz + csz])
                    cr = bytes(mv[off + ysz + csz:off + ysz + 2 * csz])
                    # with_order: номер куска и POC — чтобы вызывающий мог
                    # восстановить ПОРЯДОК ПОКАЗА (кадры идут в порядке
                    # декодирования; куски начинаются с IDR, POC внутри куска).
                    out.append((y, cb, cr, w, hh, k, poc) if with_order
                               else (y, cb, cr, w, hh))
            finally:
                mv = None                        # отпустить указатель до close/unlink
    finally:
        for _blk, _cap in blocks:
            h.release(_cap)                       # блок отпущен — кортизол вниз
        _close_blocks(blocks)

    # sps/pps первого шарда — для совместимости с decode_frame
    # sps/pps — из заголовков (раньше: повторный ДЕКОД первого кадра на свежем,
    # никем не оплаченном существе — только чтобы вернуть заголовки)
    return _sps0, _pps0, out


__all__.append("decode_frame_parallel")


# ============================================================================
# CABAC. _decode_mb_i_cabac воспроизводит реконструкцию _decode_mb_i,
# но синтаксис берёт из арифметического движка (_cabac_engine), а не из BitReader.
# Реконструкция (intra-предсказание, IDCT, деблок-метаданные) — идентична CAVLC.
# ============================================================================
from . import _cabac_engine as _CB


def _cbf_luma_neighbors(sd, cmap, mx, my, blk, is_intra=True):
    """condTermFlag A/B для luma coded_block_flag (9.3.3.1.1.9).
    is_intra: для недоступного соседа condTerm = 1 (intra) или 0 (inter)."""
    bx, by = _BLK4[blk]
    a = sd.mb_addr(mx, my)
    unavail = 1 if is_intra else 0     # значение при недоступном соседе
    # сосед слева
    if bx > 0:
        ca = cmap.luma[a][_BLK4_INV[(bx - 1, by)]] if cmap.luma[a] else 0
    else:
        if sd.avail(mx, my, -1, 0):
            na = sd.mb_addr(mx - 1, my)
            ca = 1 if cmap.is_pcm[na] else (cmap.luma[na][_BLK4_INV[(3, by)]] if cmap.luma[na] else 0)
        else:
            ca = unavail
    # сосед сверху
    if by > 0:
        cb = cmap.luma[a][_BLK4_INV[(bx, by - 1)]] if cmap.luma[a] else 0
    else:
        if sd.avail(mx, my, 0, -1):
            nb = sd.mb_addr(mx, my - 1)
            cb = 1 if cmap.is_pcm[nb] else (cmap.luma[nb][_BLK4_INV[(bx, 3)]] if cmap.luma[nb] else 0)
        else:
            cb = unavail
    return ca, cb


def _cbf_dc_neighbors(sd, cmap, mx, my, which, is_intra=True):
    """condTermFlag для luma DC (cat0) или chroma DC (cat3) — по MB-соседям."""
    unavail = 1 if is_intra else 0
    ca = cb = unavail
    if sd.avail(mx, my, -1, 0):
        na = sd.mb_addr(mx - 1, my)
        arr = cmap.luma_dc if which == 0 else (cmap.cb_dc if which == 1 else cmap.cr_dc)
        ca = 1 if cmap.is_pcm[na] else arr[na]
    if sd.avail(mx, my, 0, -1):
        nb = sd.mb_addr(mx, my - 1)
        arr = cmap.luma_dc if which == 0 else (cmap.cb_dc if which == 1 else cmap.cr_dc)
        cb = 1 if cmap.is_pcm[nb] else arr[nb]
    return ca, cb


def _cbf_cac_neighbors(sd, cmap, mx, my, comp, cb_idx, is_intra=True):
    """condTermFlag для chroma AC (cat4). Соседи по 4x4 chroma-сетке (2x2)."""
    bx, by = cb_idx & 1, cb_idx >> 1
    a = sd.mb_addr(mx, my)
    arr = cmap.cb_ac if comp == 0 else cmap.cr_ac
    unavail = 1 if is_intra else 0
    # слева
    if bx > 0:
        ca = arr[a][by * 2 + (bx - 1)] if arr[a] else 0
    else:
        if sd.avail(mx, my, -1, 0):
            na = sd.mb_addr(mx - 1, my); arrn = cmap.cb_ac if comp == 0 else cmap.cr_ac
            ca = 1 if cmap.is_pcm[na] else (arrn[na][by * 2 + 1] if arrn[na] else 0)
        else:
            ca = unavail
    # сверху
    if by > 0:
        cb = arr[a][(by - 1) * 2 + bx] if arr[a] else 0
    else:
        if sd.avail(mx, my, 0, -1):
            nb = sd.mb_addr(mx, my - 1); arrn = cmap.cb_ac if comp == 0 else cmap.cr_ac
            cb = 1 if cmap.is_pcm[nb] else (arrn[nb][2 + bx] if arrn[nb] else 0)
        else:
            cb = unavail
    return ca, cb


def _tr8_cond(sd, mx, my):
    """condTermFlag A/B для transform_size_8x8_flag: сосед-MB доступен
    и его выведенный transform флаг == 1. Недоступен → 0."""
    ca = 0
    if sd.avail(mx, my, -1, 0):
        ca = 1 if sd.mb_tr8[sd.mb_addr(mx - 1, my)] else 0
    cb = 0
    if sd.avail(mx, my, 0, -1):
        cb = 1 if sd.mb_tr8[sd.mb_addr(mx, my - 1)] else 0
    return ca, cb


def _parse_mb_i_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz, forced_mb_type=None):
    """ФАЗА 1 I-макроблока CABAC: весь синтаксис (mb_type, режимы, cmap, коэффициенты)
    в _MBData. НЕ трогает пиксели. Возвращает (mbd, qpd_nz). Реконструкция — recon."""
    a = sd.mb_addr(mx, my)
    cmap.start_mb(a)
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_intra[a] = 1
    pps = sd.pps
    Z = ZIGZAG4
    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = True

    condA = 1 if (sd.avail(mx, my, -1, 0) and not _mb_is_i4x4(sd, cmap, mx - 1, my)) else 0
    condB = 1 if (sd.avail(mx, my, 0, -1) and not _mb_is_i4x4(sd, cmap, mx, my - 1)) else 0
    ca = 0 if (not sd.avail(mx, my, -1, 0) or _mb_is_i4x4(sd, cmap, mx - 1, my)) else 1
    cb = 0 if (not sd.avail(mx, my, 0, -1) or _mb_is_i4x4(sd, cmap, mx, my - 1)) else 1
    if forced_mb_type is not None:
        mb_type = forced_mb_type
    else:
        mb_type = _CB.decode_mb_type_i(eng, ctx, ca, cb)
    mbd.mb_type = mb_type

    if mb_type == 25:                            # I_PCM
        eng_bytealign_pcm(sd, eng, mx, my)
        cmap.is_pcm[a] = True
        sd.i4modes[a] = None
        sd.nz_luma[a] = [16] * 16
        sd.nz_cb[a] = [16] * 4; sd.nz_cr[a] = [16] * 4
        sd.mb_qp[a] = 0; sd.mb_avail[a] = 1
        _mark_intra_mb(sd, mx, my)
        # I_PCM: пиксели уже записаны eng_bytealign_pcm прямо в pic. recon — no-op.
        mbd.mb_type = 25
        mbd.is_pcm_done = True
        _count(sd.stats, "PCM macroblock")
        return mbd, False

    if mb_type == 0:                             # I_NxN
        use_tr8 = False
        if pps.transform_8x8_mode:
            tca, tcb = _tr8_cond(sd, mx, my)
            use_tr8 = bool(_CB.decode_transform_size_8x8_flag(eng, ctx, tca, tcb))
        sd.mb_tr8[a] = 1 if use_tr8 else 0
        i4 = [0] * 16
        sd.i4modes[a] = i4
        i8modes = None
        if use_tr8:
            i8 = [0] * 4
            for b8 in range(4):
                prev_flag = _CB.decode_prev_intra4x4_flag(eng, ctx)
                pm = sd._pred8_mode(mx, my, b8)
                mode = pm if prev_flag else (lambda rem: rem if rem < pm else rem + 1)(_CB.decode_rem_intra4x4(eng, ctx))
                i8[b8] = mode
                bx8 = (b8 & 1) * 2; by8 = (b8 >> 1) * 2
                for dy in range(2):
                    for dx in range(2):
                        i4[_BLK4_INV[(bx8 + dx, by8 + dy)]] = mode
            sd._i8modes = getattr(sd, "_i8modes", {})
            sd._i8modes[a] = i8
            i8modes = i8
        else:
            for blk in range(16):
                prev_flag = _CB.decode_prev_intra4x4_flag(eng, ctx)
                pm = sd._pred4_mode(mx, my, blk)
                mode = pm if prev_flag else (lambda rem: rem if rem < pm else rem + 1)(_CB.decode_rem_intra4x4(eng, ctx))
                i4[blk] = mode
        cca = 1 if (sd.avail(mx, my, -1, 0) and _chroma_mode_nonzero(sd, mx - 1, my)) else 0
        ccb = 1 if (sd.avail(mx, my, 0, -1) and _chroma_mode_nonzero(sd, mx, my - 1)) else 0
        chroma_mode = _CB.decode_intra_chroma_pred_mode(eng, ctx, cca, ccb)
        sd._chroma_mode = getattr(sd, "_chroma_mode", {})
        sd._chroma_mode[a] = chroma_mode
        cbp_luma = 0
        for b8 in range(4):
            c_a, c_b = _cbp_luma_cond(sd, cmap, mx, my, b8, cbp_luma)
            bit = _CB.decode_cbp_luma_bit(eng, ctx, b8, c_a, c_b)
            cbp_luma |= bit << b8
            cmap.cbp8[a] = cbp_luma
        cbp_chroma = _cbp_chroma_cabac(sd, eng, ctx, cmap, mx, my)
        is_i16 = False; i16mode = 0
    else:                                        # I_16x16
        n = mb_type - 1
        i16mode = n % 4
        cbp_chroma = (n // 4) % 3
        cbp_luma = 15 if n >= 12 else 0
        sd.i4modes[a] = None
        i4 = None; i8modes = None
        cca = 1 if (sd.avail(mx, my, -1, 0) and _chroma_mode_nonzero(sd, mx - 1, my)) else 0
        ccb = 1 if (sd.avail(mx, my, 0, -1) and _chroma_mode_nonzero(sd, mx, my - 1)) else 0
        chroma_mode = _CB.decode_intra_chroma_pred_mode(eng, ctx, cca, ccb)
        sd._chroma_mode = getattr(sd, "_chroma_mode", {})
        sd._chroma_mode[a] = chroma_mode
        is_i16 = True
        cmap.cbp8[a] = cbp_luma
        cmap.cbpc[a] = cbp_chroma

    if is_i16 or cbp_luma or cbp_chroma:
        qpd = _CB.decode_mb_qp_delta(eng, ctx, prev_qpd_nz)
        sd.qp = (sd.qp + qpd + 52) % 52
        qpd_nz = (qpd != 0)
    else:
        qpd_nz = False

    mbd.qp = sd.qp; mbd.use_tr8 = bool(sd.mb_tr8[a]) if mb_type == 0 else False
    mbd.i4 = i4; mbd.i8modes = i8modes; mbd.i16mode = i16mode
    mbd.chroma_mode = chroma_mode; mbd.is_i16 = is_i16
    mbd.cbp_luma = cbp_luma; mbd.cbp_chroma = cbp_chroma

    if is_i16:
        c_a, c_b = _cbf_dc_neighbors(sd, cmap, mx, my, 0)
        # Постоянные составляющие — в свой сегмент (шаг 16 на макроблок).
        sd.dcsink.bind(a, 0, Z)
        if _CB.decode_residual_block(eng, ctx, 0, 16, c_a, c_b, sink=sd.dcsink):
            cmap.luma_dc[a] = 1
        for blk in range(16):
            if cbp_luma & (1 << (blk >> 2)):
                c_a, c_b = _cbf_luma_neighbors(sd, cmap, mx, my, blk)
                # Переменная часть: 15 значений, позиция 0 занята постоянной
                # составляющей — таблица порядка СДВИНУТА на одну позицию.
                sd.csink.bind(a, _CS.luma_off(blk), _Z_AC)
                tc = _CB.decode_residual_block(eng, ctx, 1, 15, c_a, c_b,
                                               sink=sd.csink)
                if tc:
                    cmap.luma[a][blk] = 1
                    sd.nz_luma[a][blk] = tc
                    sd.coeff_present[a] = 1
    elif sd.mb_tr8[a]:                            # I_8x8
        for b8 in range(4):
            if cbp_luma & (1 << b8):
                # СЛОТ: блок 8x8 занимает 64 позиции подряд, порядок обхода
                # у него свой — таблица передаётся приёмнику явно.
                sd.csink.bind(a, _CS.luma8_off(b8), _ZIGZAG8_SCAN)
                tc = _CB.decode_residual_block_8x8(eng, ctx, sink=sd.csink)
                if tc:
                    bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
                    for dy in range(2):
                        for dx in range(2):
                            blk4 = _BLK4_INV[((bx8 >> 2) + dx, (by8 >> 2) + dy)]
                            cmap.luma[a][blk4] = 1
                            sd.nz_luma[a][blk4] = tc
                    sd.coeff_present[a] = 1
    else:                                        # I_4x4
        for blk in range(16):
            if cbp_luma & (1 << (blk >> 2)):
                c_a, c_b = _cbf_luma_neighbors(sd, cmap, mx, my, blk)
                # СЛОТ: разборщик пишет числа сразу на их место в кадре.
                # Ни списка, ни второго прохода по блоку — приёмник сам
                # разворачивает порядок обхода в растровый.
                sd.csink.bind(a, _CS.luma_off(blk), Z)
                tc = _CB.decode_residual_block(eng, ctx, 2, 16, c_a, c_b,
                                               sink=sd.csink)
                if tc:
                    cmap.luma[a][blk] = 1
                    sd.nz_luma[a][blk] = tc
                    sd.coeff_present[a] = 1

    # ---- ПАРС chroma коэффициентов ----
    coeff_chroma_dc = [None, None]
    coeff_chroma_ac = [{}, {}]
    if cbp_chroma & 3:
        for comp in (0, 1):
            c_a, c_b = _cbf_dc_neighbors(sd, cmap, mx, my, 1 + comp)
            # Постоянные составляющие цветности: 4 значения, порядок прямой
            # (преобразование Адамара 2x2 берёт их как есть).
            sd.csink.bind(a, _CS.chroma_dc_off(comp), _Z_DC2)
            if _CB.decode_residual_block(eng, ctx, 3, 4, c_a, c_b,
                                         sink=sd.csink):
                if comp == 0:
                    cmap.cb_dc[a] = 1
                else:
                    cmap.cr_dc[a] = 1
                sd.coeff_present[a] = 1
    if cbp_chroma & 2:
        for comp in (0, 1):
            nzarr = (sd.nz_cb[a], sd.nz_cr[a])[comp]
            for cb in range(4):
                c_a, c_b = _cbf_cac_neighbors(sd, cmap, mx, my, comp, cb)
                # Переменные части: позиция 0 занята постоянной составляющей,
                # поэтому таблица порядка сдвинута — как у яркости при 16x16.
                sd.csink.bind(a, _CS.chroma_ac_off(comp, cb), _Z_AC)
                tc = _CB.decode_residual_block(eng, ctx, 4, 15, c_a, c_b,
                                               sink=sd.csink)
                if tc:
                    if comp == 0:
                        cmap.cb_ac[a][cb] = 1
                    else:
                        cmap.cr_ac[a][cb] = 1
                    nzarr[cb] = tc
                    sd.coeff_present[a] = 1
    mbd.coeff_chroma_dc = coeff_chroma_dc
    mbd.coeff_chroma_ac = coeff_chroma_ac

    sd.mb_qp[a] = sd.qp
    sd.mb_is_i16[a] = 1 if is_i16 else 0
    sd.mb_avail[a] = 1
    _mark_intra_mb(sd, mx, my)
    return mbd, qpd_nz


def _recon_mb_i_cabac(sd, mbd):
    """ФАЗА 2 I-макроблока CABAC: intra-pred + IDCT + запись пикселей из _MBData.
    Идентична пиксельной части _decode_mb_i_cabac, читает коэффициенты из mbd."""
    if sd.fm.is_pcm_done[sd.mb_addr(mbd.mx, mbd.my)]:
        return                                    # I_PCM: пиксели записаны при разборе
    mx = mbd.mx; my = mbd.my
    a = sd.mb_addr(mx, my)
    Z = ZIGZAG4
    qp = sd.fm.qp[a]          # качество из единого набора полей
    is_i16 = sd.fm.is_i16[a]
    cbp_luma = sd.fm.cbp_luma[a]; cbp_chroma = sd.fm.cbp_chroma[a]
    w = sd.pic.w

    # ---- luma ----
    if is_i16:
        pred16 = sd._intra16(mx, my, sd.fm.i16mode[a])
        # Постоянные составляющие — из своего сегмента, шаг 16 на макроблок.
        dco = a * 16
        dc_vals = hadamard_4x4_dc(sd.coeff_luma_dc[dco:dco + 16], qp,
                                  sd.ls4_for(True, 0))
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4; y0 = my * 16 + by * 4
            o = a * _CS.SLOT + _CS.luma_off(blk)
            d = dequant_4x4(sd.coeff[o:o + 16], qp, True, sd.ls4_for(True, 0))
            d[0] = dc_vals[by * 4 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred16[(by * 4 + yy) * 16 + bx * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = (0 if v < 0 else (255 if v > 255 else v))
    elif sd.fm.use_tr8[a]:                             # I_8x8
        ls8 = sd.ls8_for(True)
        for b8 in range(4):
            bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
            x0 = mx * 16 + bx8; y0 = my * 16 + by8
            top, left, corner, aT, aL, aC = sd._gather8(x0, y0, b8)
            ft, fl, fc = SliceDec._filter_intra8_refs(top, left, corner, aT, aL, aC)
            pred = sd._intra8(sd.fm.i8modes[a * 4 + b8], ft, fl, fc, aT, aL, aC)
            r = [0] * 64
            # СЛОТ: блок 8x8 лежит 64 значениями подряд. Пустой отсекаем по
            # счётчику любого из четырёх блоков 4x4, которые он покрывает —
            # разбор проставляет им общее число ненулевых.
            if cbp_luma & (1 << b8):
                o = a * _CS.SLOT + _CS.luma8_off(b8)
                d = dequant_8x8(sd.coeff[o:o + 64], qp, ls8)
                r = idct_8x8(d)
            for yy in range(8):
                for xx in range(8):
                    v = pred[yy * 8 + xx] + r[yy * 8 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = (0 if v < 0 else (255 if v > 255 else v))
    else:                                        # I_4x4
        i4 = sd.fm.i4[a * 16:a * 16 + 16]     # режимы из fm
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4; y0 = my * 16 + by * 4
            top, left, corner, aT, aL, aC, aTR = sd._gather4(x0, y0)
            pred = sd._intra4(i4[blk], top, left, corner, aT, aL, aC)
            # СЛОТ: числа лежат на своём месте в кадре, берём срезом.
            # Пустой блок отсекаем по счётчику ненулевых, который разбор и так
            # ведёт для соседей — лезть в слот незачем.
            if cbp_luma & (1 << (blk >> 2)):
                o = a * _CS.SLOT + _CS.luma_off(blk)
                d = dequant_4x4(sd.coeff[o:o + 16], qp, False,
                                sd.ls4_for(True, 0))
                r = idct_4x4(d)
            else:
                r = (0,) * 16
            for yy in range(4):
                for xx in range(4):
                    v = pred[yy * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)

    # ---- chroma ----
    pps = sd.pps
    qpc_comp = (_chroma_qp(qp, pps.chroma_qp_offset),
                _chroma_qp(qp, pps.second_chroma_qp_offset))
    cw = sd.pic.cw; cx0 = mx * 8; cy0 = my * 8
    aT = sd.iavail(mx, my, 0, -1); aL = sd.iavail(mx, my, -1, 0)
    chroma_mode = sd.fm.chroma_mode[a]
    if (chroma_mode == 1 and not aL) or (chroma_mode == 2 and not aT) or \
       (chroma_mode == 3 and not (aT and aL and sd.iavail(mx, my, -1, -1))):
        raise MalformedError("chroma intra mode %d without neighbours" % chroma_mode)
    planes = (sd.pic.Cb, sd.pic.Cr)
    preds = [sd._intra_chroma(planes[c], cx0, cy0, cw, chroma_mode, aT, aL) for c in (0, 1)]
    dc4s = [(0, 0, 0, 0), (0, 0, 0, 0)]
    if cbp_chroma & 3:
        for comp in (0, 1):
            # Постоянные составляющие — из слота, 4 значения подряд.
            o = a * _CS.SLOT + _CS.chroma_dc_off(comp)
            dc4s[comp] = hadamard_2x2_chroma_dc(sd.coeff[o:o + 4],
                                                qpc_comp[comp],
                                                sd.ls4_for(True, comp + 1))
    for comp in (0, 1):
        plane = planes[comp]; pred = preds[comp]; dc4 = dc4s[comp]
        for cb in range(4):
            bx = cb & 1; by = cb >> 1
            x0 = cx0 + bx * 4; y0 = cy0 + by * 4
            # Переменные части — тоже из слота. Позиция 0 в них не участвует:
            # её занимает постоянная составляющая, которая ставится ниже.
            o = a * _CS.SLOT + _CS.chroma_ac_off(comp, cb)
            d = dequant_4x4(sd.coeff[o:o + 16], qpc_comp[comp], True,
                            sd.ls4_for(True, comp + 1))
            d[0] = dc4[by * 2 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred[(by * 4 + yy) * 8 + bx * 4 + xx] + r[yy * 4 + xx]
                    plane[(y0 + yy) * cw + x0 + xx] = (0 if v < 0 else (255 if v > 255 else v))


def _decode_mb_i_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz, forced_mb_type=None):
    """Декод одного I-макроблока через CABAC. Возвращает (qp_delta_nonzero,).
    Реконструкция идентична _decode_mb_i; синтаксис — из движка eng.
    forced_mb_type: если задан (intra в P-слайсе), mb_type уже прочитан."""
    a = sd.mb_addr(mx, my)
    cmap.start_mb(a)
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_intra[a] = 1
    pps = sd.pps
    Z = ZIGZAG4

    # mb_type: соседи A/B для ctxIdxInc binIdx0 (9.3.3.1.1.3)
    condA = 1 if (sd.avail(mx, my, -1, 0) and not _mb_is_i4x4(sd, cmap, mx - 1, my)) else 0
    condB = 1 if (sd.avail(mx, my, 0, -1) and not _mb_is_i4x4(sd, cmap, mx, my - 1)) else 0
    # condTermFlag = 0 если сосед I_4x4 или недоступен (для offset==3)
    ca = 0 if (not sd.avail(mx, my, -1, 0) or _mb_is_i4x4(sd, cmap, mx - 1, my)) else 1
    cb = 0 if (not sd.avail(mx, my, 0, -1) or _mb_is_i4x4(sd, cmap, mx, my - 1)) else 1
    if forced_mb_type is not None:
        mb_type = forced_mb_type
    else:
        mb_type = _CB.decode_mb_type_i(eng, ctx, ca, cb)

    if mb_type == 25:                            # I_PCM
        eng_bytealign_pcm(sd, eng, mx, my)
        cmap.is_pcm[a] = True
        sd.i4modes[a] = None
        sd.nz_luma[a] = [16] * 16
        sd.nz_cb[a] = [16] * 4; sd.nz_cr[a] = [16] * 4
        sd.mb_qp[a] = 0; sd.mb_avail[a] = 1
        _mark_intra_mb(sd, mx, my)
        return (False,)

    if mb_type == 0:                             # I_NxN (I_4x4 или I_8x8)
        # transform_size_8x8_flag. Определяет: 16 режимов 4x4 или 4 режима 8x8.
        use_tr8 = False
        if pps.transform_8x8_mode:
            tca, tcb = _tr8_cond(sd, mx, my)
            use_tr8 = bool(_CB.decode_transform_size_8x8_flag(eng, ctx, tca, tcb))
        sd.mb_tr8[a] = 1 if use_tr8 else 0
        i4 = [0] * 16
        sd.i4modes[a] = i4
        if use_tr8:
            # 4 режима 8x8; храним режим во всех 4 ячейках 4x4 группы.
            i8 = [0] * 4
            for b8 in range(4):
                prev_flag = _CB.decode_prev_intra4x4_flag(eng, ctx)
                pm = sd._pred8_mode(mx, my, b8)
                if prev_flag:
                    mode = pm
                else:
                    rem = _CB.decode_rem_intra4x4(eng, ctx)
                    mode = rem if rem < pm else rem + 1
                i8[b8] = mode
                # реплика в 4 ячейки 4x4 группы b8
                bx8 = (b8 & 1) * 2; by8 = (b8 >> 1) * 2
                for dy in range(2):
                    for dx in range(2):
                        i4[_BLK4_INV[(bx8 + dx, by8 + dy)]] = mode
            sd._i8modes = getattr(sd, "_i8modes", {})
            sd._i8modes[a] = i8
        else:
            for blk in range(16):
                prev_flag = _CB.decode_prev_intra4x4_flag(eng, ctx)
                pm = sd._pred4_mode(mx, my, blk)
                if prev_flag:
                    mode = pm
                else:
                    rem = _CB.decode_rem_intra4x4(eng, ctx)
                    mode = rem if rem < pm else rem + 1
                i4[blk] = mode
        # intra_chroma_pred_mode: соседи A/B (9.3.3.1.1.8)
        cca = 1 if (sd.avail(mx, my, -1, 0) and _chroma_mode_nonzero(sd, mx - 1, my)) else 0
        ccb = 1 if (sd.avail(mx, my, 0, -1) and _chroma_mode_nonzero(sd, mx, my - 1)) else 0
        chroma_mode = _CB.decode_intra_chroma_pred_mode(eng, ctx, cca, ccb)
        sd._chroma_mode = getattr(sd, "_chroma_mode", {})
        sd._chroma_mode[a] = chroma_mode
        # cbp luma (4 бита по 8x8) + chroma
        cbp_luma = 0
        for b8 in range(4):
            c_a, c_b = _cbp_luma_cond(sd, cmap, mx, my, b8, cbp_luma)
            bit = _CB.decode_cbp_luma_bit(eng, ctx, b8, c_a, c_b)
            cbp_luma |= bit << b8
            cmap.cbp8[a] = cbp_luma
        cbp_chroma = _cbp_chroma_cabac(sd, eng, ctx, cmap, mx, my)
        is_i16 = False
        i16mode = 0
    else:                                        # I_16x16
        n = mb_type - 1
        i16mode = n % 4
        cbp_chroma = (n // 4) % 3
        cbp_luma = 15 if n >= 12 else 0
        sd.i4modes[a] = None
        cca = 1 if (sd.avail(mx, my, -1, 0) and _chroma_mode_nonzero(sd, mx - 1, my)) else 0
        ccb = 1 if (sd.avail(mx, my, 0, -1) and _chroma_mode_nonzero(sd, mx, my - 1)) else 0
        chroma_mode = _CB.decode_intra_chroma_pred_mode(eng, ctx, cca, ccb)
        sd._chroma_mode = getattr(sd, "_chroma_mode", {})
        sd._chroma_mode[a] = chroma_mode
        is_i16 = True
        # Производный cbp I_16x16 ОБЯЗАН быть записан в cmap так же,
        # как распарсенный cbp у I_4x4 — соседи читают его из cmap (cbp luma для
        # _cbp_luma_cond, cbp chroma для _cbp_chroma_cabac). Без этого сосед видит
        # дефолт 0 и берёт неверный ctxIdxInc (bug: MB9 cbp chroma брал ctx77
        # вместо ctx78, т.к. cbpc[MB8]=0 вместо 1).
        cmap.cbp8[a] = cbp_luma
        cmap.cbpc[a] = cbp_chroma

    # mb_qp_delta (для I_16x16 всегда; для I_4x4 если cbp!=0)
    if is_i16 or cbp_luma or cbp_chroma:
        qpd = _CB.decode_mb_qp_delta(eng, ctx, prev_qpd_nz)
        sd.qp = (sd.qp + qpd + 52) % 52
        qpd_nz = (qpd != 0)
    else:
        qpd_nz = False

    # ---- luma ----
    if is_i16:
        pass                                      # обрабатывается ниже
    elif sd.mb_tr8[a]:                            # I_8x8: 4 блока 8x8
        w = sd.pic.w
        ls8 = sd.ls8_for(True)
        for b8 in range(4):
            bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
            x0 = mx * 16 + bx8; y0 = my * 16 + by8
            top, left, corner, aT, aL, aC = sd._gather8(x0, y0, b8)
            ft, fl, fc = SliceDec._filter_intra8_refs(top, left, corner, aT, aL, aC)
            pred = sd._intra8(sd._i8modes[a][b8], ft, fl, fc, aT, aL, aC)
            r = [0] * 64
            if cbp_luma & (1 << b8):              # 1 бит cbp = 1 блок 8x8
                coeffs = _CB.decode_residual_block_8x8(eng, ctx)  # scan-порядок
                # пометить все 4 суб-4x4 как имеющие коэффициенты (deblock bS)
                tc = sum(1 for v in coeffs if v)
                if tc:
                    for dy in range(2):
                        for dx in range(2):
                            blk4 = _BLK4_INV[((bx8 >> 2) + dx, (by8 >> 2) + dy)]
                            cmap.luma[a][blk4] = 1
                            sd.nz_luma[a][blk4] = tc
                    raster = [0] * 64
                    for s in range(64):
                        raster[_ZIGZAG8_SCAN[s]] = coeffs[s]
                    d = dequant_8x8(raster, sd.qp, ls8)
                    r = idct_8x8(d)
            for yy in range(8):
                for xx in range(8):
                    v = pred[yy * 8 + xx] + r[yy * 8 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)
    else:
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4; y0 = my * 16 + by * 4
            top, left, corner, aT, aL, aC, aTR = sd._gather4(x0, y0)
            pred = sd._intra4(i4[blk], top, left, corner, aT, aL, aC)
            raster = [0] * 16
            if cbp_luma & (1 << (blk >> 2)):
                c_a, c_b = _cbf_luma_neighbors(sd, cmap, mx, my, blk)
                coeffs = _CB.decode_residual_block(eng, ctx, 2, 16, c_a, c_b)
                if coeffs:
                    cmap.luma[a][blk] = 1
                    tc = sum(1 for v in coeffs if v)
                    sd.nz_luma[a][blk] = tc
                    for s in range(16):
                        raster[Z[s]] = coeffs[s]
                    d = dequant_4x4(raster, sd.qp, False, sd.ls4_for(True, 0))
                    r = idct_4x4(d)
                else:
                    r = (0,) * 16
            else:
                r = (0,) * 16
            w = sd.pic.w
            for yy in range(4):
                for xx in range(4):
                    v = pred[yy * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)
    if is_i16:
        pred16 = sd._intra16(mx, my, i16mode)
        c_a, c_b = _cbf_dc_neighbors(sd, cmap, mx, my, 0)
        dccoeffs = _CB.decode_residual_block(eng, ctx, 0, 16, c_a, c_b)
        dcr = [0] * 16
        if dccoeffs:
            cmap.luma_dc[a] = 1
            for s in range(16):
                dcr[Z[s]] = dccoeffs[s]
        dc_vals = hadamard_4x4_dc(dcr, sd.qp, sd.ls4_for(True, 0))
        w = sd.pic.w
        for blk in range(16):
            bx, by = _BLK4[blk]
            x0 = mx * 16 + bx * 4; y0 = my * 16 + by * 4
            raster = [0] * 16
            if cbp_luma & (1 << (blk >> 2)):
                c_a, c_b = _cbf_luma_neighbors(sd, cmap, mx, my, blk)
                accoeffs = _CB.decode_residual_block(eng, ctx, 1, 15, c_a, c_b)
                if accoeffs:
                    cmap.luma[a][blk] = 1
                    sd.nz_luma[a][blk] = sum(1 for v in accoeffs if v)
                    for s in range(15):
                        raster[Z[s + 1]] = accoeffs[s]
            d = dequant_4x4(raster, sd.qp, True, sd.ls4_for(True, 0))
            d[0] = dc_vals[by * 4 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred16[(by * 4 + yy) * 16 + bx * 4 + xx] + r[yy * 4 + xx]
                    sd.pic.Y[(y0 + yy) * w + x0 + xx] = clip8(v)

    # ---- chroma ----
    qpc = _chroma_qp(sd.qp, pps.chroma_qp_offset)
    qpc_comp = (qpc, _chroma_qp(sd.qp, pps.second_chroma_qp_offset))
    cw = sd.pic.cw; cx0 = mx * 8; cy0 = my * 8
    aT = sd.iavail(mx, my, 0, -1); aL = sd.iavail(mx, my, -1, 0)
    if (chroma_mode == 1 and not aL) or (chroma_mode == 2 and not aT) or \
       (chroma_mode == 3 and not (aT and aL and sd.iavail(mx, my, -1, -1))):
        raise MalformedError("chroma intra mode %d without neighbours" % chroma_mode)
    planes = (sd.pic.Cb, sd.pic.Cr)
    nzarrs = (sd.nz_cb[a], sd.nz_cr[a])
    preds = [sd._intra_chroma(planes[c], cx0, cy0, cw, chroma_mode, aT, aL) for c in (0, 1)]
    dc4s = [(0, 0, 0, 0), (0, 0, 0, 0)]
    if cbp_chroma & 3:
        for comp in (0, 1):
            c_a, c_b = _cbf_dc_neighbors(sd, cmap, mx, my, 1 + comp)
            dcs = _CB.decode_residual_block(eng, ctx, 3, 4, c_a, c_b)
            if dcs:
                if comp == 0:
                    cmap.cb_dc[a] = 1
                else:
                    cmap.cr_dc[a] = 1
                dc4s[comp] = hadamard_2x2_chroma_dc([dcs[0], dcs[1], dcs[2], dcs[3]], qpc_comp[comp], sd.ls4_for(True, comp + 1))
    for comp in (0, 1):
        plane = planes[comp]; nzarr = nzarrs[comp]; pred = preds[comp]; dc4 = dc4s[comp]
        for cb in range(4):
            bx = cb & 1; by = cb >> 1
            x0 = cx0 + bx * 4; y0 = cy0 + by * 4
            raster = [0] * 16
            if cbp_chroma & 2:
                c_a, c_b = _cbf_cac_neighbors(sd, cmap, mx, my, comp, cb)
                accoeffs = _CB.decode_residual_block(eng, ctx, 4, 15, c_a, c_b)
                if accoeffs:
                    if comp == 0:
                        cmap.cb_ac[a][cb] = 1
                    else:
                        cmap.cr_ac[a][cb] = 1
                    nzarr[cb] = sum(1 for v in accoeffs if v)
                    for s in range(15):
                        raster[Z[s + 1]] = accoeffs[s]
            d = dequant_4x4(raster, qpc_comp[comp], True, sd.ls4_for(True, comp + 1))
            d[0] = dc4[by * 2 + bx]
            r = idct_4x4(d)
            for yy in range(4):
                for xx in range(4):
                    v = pred[(by * 4 + yy) * 8 + bx * 4 + xx] + r[yy * 4 + xx]
                    plane[(y0 + yy) * cw + x0 + xx] = clip8(v)

    sd.mb_qp[a] = sd.qp
    sd.mb_is_i16[a] = 1 if is_i16 else 0
    sd.mb_avail[a] = 1
    _mark_intra_mb(sd, mx, my)
    return (qpd_nz,)


def _mb_is_i4x4(sd, cmap, mx, my):
    if not (0 <= mx < sd.mbW and 0 <= my < sd.mbH):
        return False
    a = sd.mb_addr(mx, my)
    return sd.mb_avail[a] and sd.i4modes[a] is not None


def _chroma_mode_nonzero(sd, mx, my):
    cm = getattr(sd, "_chroma_mode", {})
    a = sd.mb_addr(mx, my)
    return cm.get(a, 0) != 0


def _cbp_luma_cond(sd, cmap, mx, my, b8, cbp_so_far):
    """condTermFlag для cbp luma bit b8 (9.3.3.1.1.4, offset 73).
    8x8-блоки: b8 в raster 2x2 (0=ЛВ,1=ПВ,2=ЛН,3=ПН). Сосед A слева, B сверху.
    condTermFlag=0 если сосед недоступен ИЛИ I_PCM ИЛИ его 8x8 имеет cbp-бит=1.
    Иначе 1. (Инвертированная логика: закодированный сосед -> 0.)"""
    xN = b8 & 1
    yN = b8 >> 1
    # --- сосед слева (A) ---
    if xN > 0:
        # внутри MB: сосед 8x8 = b8-1, его cbp в cbp_so_far
        ca = 0 if (cbp_so_far & (1 << (b8 - 1))) else 1
    else:
        if sd.avail(mx, my, -1, 0):
            na = sd.mb_addr(mx - 1, my)
            if cmap.is_pcm[na]:
                ca = 0
            else:
                # соседний 8x8 в левом MB: тот же yN, xN=1 -> индекс b8+1
                ca = 0 if (cmap.cbp8[na] & (1 << (b8 + 1))) else 1
        else:
            ca = 0
    # --- сосед сверху (B) ---
    if yN > 0:
        cb = 0 if (cbp_so_far & (1 << (b8 - 2))) else 1
    else:
        if sd.avail(mx, my, 0, -1):
            nb = sd.mb_addr(mx, my - 1)
            if cmap.is_pcm[nb]:
                cb = 0
            else:
                # соседний 8x8 в верхнем MB: тот же xN, yN=1 -> индекс b8+2
                cb = 0 if (cmap.cbp8[nb] & (1 << (b8 + 2))) else 1
        else:
            cb = 0
    return ca, cb


def _cbp_chroma_cabac(sd, eng, ctx, cmap, mx, my):
    """cbp chroma через CABAC (TU cMax=2)."""
    a0 = b0 = a1 = b1 = 0
    # binIdx0 соседи
    if sd.avail(mx, my, -1, 0):
        na = sd.mb_addr(mx - 1, my)
        a0 = 1 if (cmap.is_pcm[na] or cmap.cbpc[na] != 0) else 0
    if sd.avail(mx, my, 0, -1):
        nb = sd.mb_addr(mx, my - 1)
        b0 = 1 if (cmap.is_pcm[nb] or cmap.cbpc[nb] != 0) else 0
    if sd.avail(mx, my, -1, 0):
        na = sd.mb_addr(mx - 1, my)
        a1 = 1 if (cmap.is_pcm[na] or cmap.cbpc[na] == 2) else 0
    if sd.avail(mx, my, 0, -1):
        nb = sd.mb_addr(mx, my - 1)
        b1 = 1 if (cmap.is_pcm[nb] or cmap.cbpc[nb] == 2) else 0
    val = _CB.decode_cbp_chroma(eng, ctx, a0, b0, a1, b1)
    cmap.cbpc[sd.mb_addr(mx, my)] = val
    return val


def eng_bytealign_pcm(sd, eng, mx, my):
    """I_PCM в CABAC. После терминирующего бина, определившего
    I_PCM: (1) позиция чтения PCM берётся из состояния арифметики с откатом
    look-ahead codIOffset; (2) читаются сырые байты (256 luma + 2×64 chroma);
    (3) арифметика РЕИНИЦИАЛИЗИРУЕТСЯ (range=510, 9 бит offset заново). Контексты
    НЕ сбрасываются (за это отвечает вызывающий код — ctx живёт)."""
    # После терминирующего бина I_PCM (terminate НЕ ренормализует) битовая
    # позиция eng.bitpos указывает на pcm_alignment_zero_bit; выравниваем ВВЕРХ
    # до байта — там начинаются сырые pcm_sample байты.
    pos = eng.bitpos
    if pos & 7:
        pos = (pos + 7) & ~7                      # pcm_alignment_zero_bit → byte-aligned
    data = eng.data
    x0 = mx * 16; y0 = my * 16
    w = sd.pic.w
    bi = pos >> 3
    for yy in range(16):
        base = (y0 + yy) * w + x0
        for xx in range(16):
            sd.pic.Y[base + xx] = data[bi] if bi < eng.n else 0
            bi += 1
    cw = sd.pic.cw; cx0 = mx * 8; cy0 = my * 8
    for pl in (sd.pic.Cb, sd.pic.Cr):
        for yy in range(8):
            cbase = (cy0 + yy) * cw + cx0
            for xx in range(8):
                pl[cbase + xx] = data[bi] if bi < eng.n else 0
                bi += 1
    # реинициализация арифметики с позиции сразу после PCM-байтов (9.3.1.2)
    eng.bitpos = bi * 8
    eng.range = 510
    eng.offset = 0
    for _ in range(9):
        eng.offset = (eng.offset << 1) | eng._bit()


def _cbp_inter_cabac(sd, eng, ctx, cmap, mx, my):
    """coded_block_pattern для inter-MB через CABAC. Бинаризация идентична I
    (те же ctx-хелперы, condTerm по cbp соседей). Возвращает (cbp_luma, cbp_chroma)."""
    a = sd.mb_addr(mx, my)
    cbp_luma = 0
    for b8 in range(4):
        c_a, c_b = _cbp_luma_cond(sd, cmap, mx, my, b8, cbp_luma)
        bit = _CB.decode_cbp_luma_bit(eng, ctx, b8, c_a, c_b)
        cbp_luma |= bit << b8
        cmap.cbp8[a] = cbp_luma
    cbp_chroma = _cbp_chroma_cabac(sd, eng, ctx, cmap, mx, my)
    return cbp_luma, cbp_chroma


def _parse_inter_residual_cabac(sd, eng, ctx, cmap, mx, my, cbp_luma, cbp_chroma):
    """ФАЗА 1: парс inter-residual CABAC в формат res (совместим с _apply_inter_residual).
    cmap/nz пишутся как в оригинале (condTerm соседей). НЕ трогает пиксели."""
    a = sd.mb_addr(mx, my)
    Z = ZIGZAG4
    res = {"tr8": sd.mb_tr8[a], "cbp_luma": cbp_luma, "cbp_chroma": cbp_chroma,
           "qp": sd.qp, "luma8": None, "luma4": None, "cdc": None, "cac": None}
    if sd.mb_tr8[a]:
        for b8 in range(4):
            if cbp_luma & (1 << b8):
                # СЛОТ: блок 8x8, 64 значения подряд, своя таблица порядка.
                sd.csink.bind(a, _CS.luma8_off(b8), _ZIGZAG8_SCAN)
                tc = _CB.decode_residual_block_8x8(eng, ctx, sink=sd.csink)
                if tc:
                    bx8 = (b8 & 1) * 8; by8 = (b8 >> 1) * 8
                    for dy in range(2):
                        for dx in range(2):
                            blk4 = _BLK4_INV[((bx8 >> 2) + dx, (by8 >> 2) + dy)]
                            cmap.luma[a][blk4] = 1
                            sd.nz_luma[a][blk4] = tc
                    sd.coeff_present[a] = 1
    else:
        for blk in range(16):
            if cbp_luma & (1 << (blk >> 2)):
                c_a, c_b = _cbf_luma_neighbors(sd, cmap, mx, my, blk, is_intra=False)
                sd.csink.bind(a, _CS.luma_off(blk), Z)
                tc = _CB.decode_residual_block(eng, ctx, 2, 16, c_a, c_b,
                                               sink=sd.csink)
                if tc:
                    cmap.luma[a][blk] = 1
                    sd.nz_luma[a][blk] = tc
                    sd.coeff_present[a] = 1
    # chroma
    nzarrs = (sd.nz_cb[a], sd.nz_cr[a])
    if cbp_chroma & 3:
        for comp in (0, 1):
            c_a, c_b = _cbf_dc_neighbors(sd, cmap, mx, my, 1 + comp, is_intra=False)
            sd.csink.bind(a, _CS.chroma_dc_off(comp), _Z_DC2)
            if _CB.decode_residual_block(eng, ctx, 3, 4, c_a, c_b,
                                         sink=sd.csink):
                if comp == 0:
                    cmap.cb_dc[a] = 1
                else:
                    cmap.cr_dc[a] = 1
                sd.coeff_present[a] = 1
    if cbp_chroma & 2:
        for comp in (0, 1):
            nzarr = nzarrs[comp]
            for cbi in range(4):
                c_a, c_b = _cbf_cac_neighbors(sd, cmap, mx, my, comp, cbi, is_intra=False)
                sd.csink.bind(a, _CS.chroma_ac_off(comp, cbi), _Z_AC)
                tc = _CB.decode_residual_block(eng, ctx, 4, 15, c_a, c_b,
                                               sink=sd.csink)
                if tc:
                    if comp == 0:
                        cmap.cb_ac[a][cbi] = 1
                    else:
                        cmap.cr_ac[a][cbi] = 1
                    nzarr[cbi] = tc
                    sd.coeff_present[a] = 1
    return res




def _p_skip_ctx(sd, mx, my):
    a = 0
    if sd.avail(mx, my, -1, 0):
        na = sd.mb_addr(mx - 1, my)
        a = 0 if sd.mb_skip[na] else 1
    b = 0
    if sd.avail(mx, my, 0, -1):
        nb = sd.mb_addr(mx, my - 1)
        b = 0 if sd.mb_skip[nb] else 1
    return a, b


def _p_absmvd_ctx(sd, mx, my, px, py, comp):
    """amvd = |mvd_comp| левого + верхнего соседних 4x4 (для ctxIdxInc mvd,
    9.3.3.1.1.7). comp: 0=x, 1=y. Возвращает сумму."""
    bx = mx * 4 + (px >> 2)
    by = my * 4 + (py >> 2)
    arr = sd.absmvdx4 if comp == 0 else sd.absmvdy4
    tot = 0
    # левый сосед (только тот же слайс — 9.3.3.1.1.7)
    if bx - 1 >= 0 and sd.dec4[by * sd.W4 + (bx - 1)] and \
            sd.mb_slice[(by >> 2) * sd.mbW + ((bx - 1) >> 2)] == sd.cur_slice:
        tot += arr[by * sd.W4 + (bx - 1)]
    # верхний сосед (только тот же слайс)
    if by - 1 >= 0 and sd.dec4[(by - 1) * sd.W4 + bx] and \
            sd.mb_slice[((by - 1) >> 2) * sd.mbW + (bx >> 2)] == sd.cur_slice:
        tot += arr[(by - 1) * sd.W4 + bx]
    return tot


def _chk_ref(ri, list_len, which):
    """Проверить ref_idx из CABAC (decode_ref_idx — unary, не ограничен диапазоном)
    против фактической длины ref-списка. Битый поток может дать ri >= len →
    MalformedError вместо неконтролируемого IndexError (граница безопасности)."""
    if ri < 0 or ri >= list_len:
        raise MalformedError("ref_idx_%s=%d outside the list (len=%d)" % (which, ri, list_len))
    return ri


def _get_ref(rlist, ri, which):
    """Вернуть валидный ref-объект из списка по индексу. Проверяет границы,
    None-элемент (дырка в DPB на битом потоке) и наличие .pic. Любой промах →
    MalformedError, а не AttributeError/IndexError (граница безопасности)."""
    if ri < 0 or ri >= len(rlist):
        raise MalformedError("ref_idx_%s=%d outside the list (len=%d)" % (which, ri, len(rlist)))
    ref = rlist[ri]
    if ref is None or getattr(ref, "pic", None) is None:
        raise MalformedError("ref_idx_%s=%d points to an empty reference" % (which, ri))
    return ref


def _p_refidx_ctx(sd, mx, my, px, py):
    """condTermFlagA/B для ref_idx_l0 (9.3.3.1.1.6): 1 если сосед — inter с
    ref_idx>0, иначе 0. Для соседа ВНУТРИ текущего MB берём refi4 напрямую
    (он уже записан при чтении ref_idx предыдущей партиции); для внешнего —
    через доступность (iavail)."""
    bx = mx * 4 + (px >> 2)
    by = my * 4 + (py >> 2)
    cur_mb = sd.mb_addr(mx, my)

    def nb_ref(nbx, nby):
        # тот же MB? -> refi4 напрямую (внутренний сосед уже имеет ref)
        if 0 <= nbx < sd.W4 and 0 <= nby < sd.H4:
            nmb = (nby >> 2) * sd.mbW + (nbx >> 2)
            # B: сосед-direct (per-4x4 или весь MB) -> condTermFlag=0
            if sd.direct4[nby * sd.W4 + nbx] or sd.mb_direct[nmb]:
                return -1
            if nmb == cur_mb:
                return sd.refi4[nby * sd.W4 + nbx]
            # внешний: доступен только если декодирован И в ТОМ ЖЕ слайсе
            # (9.3.3.1.1.6: сосед из другого слайса недоступен для контекста)
            if sd.dec4[nby * sd.W4 + nbx] and sd.mb_slice[nmb] == sd.cur_slice:
                return sd.refi4[nby * sd.W4 + nbx]
        return -1

    ra = nb_ref(bx - 1, by)
    rb = nb_ref(bx, by - 1)
    a = 1 if ra > 0 else 0
    b = 1 if rb > 0 else 0
    return a, b


def _store_absmvd(sd, mx, my, px, py, pw, ph, ax, ay):
    """Записать |mvd| компоненты партиции во все её 4x4 блоки (для соседей)."""
    W4 = sd.W4
    for yy in range(py >> 2, (py + ph) >> 2):
        row = (my * 4 + yy) * W4 + mx * 4
        for xx in range(px >> 2, (px + pw) >> 2):
            sd.absmvdx4[row + xx] = ax
            sd.absmvdy4[row + xx] = ay


def _parse_mb_p_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz):
    """ФАЗА 1 P-CABAC (не skip). Партиции/ref/mvd (MC отложен; партиции пишутся в fm через commit_mb) + residual.
    Возвращает (mbd, qpd_nz). intra-в-P → делегирует _parse_mb_i_cabac (kind='i')."""
    a = sd.mb_addr(mx, my)
    cmap.start_mb(a)
    sd.mb_skip[a] = 0
    sd.mb_intra[a] = 0
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_avail[a] = 1
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    nrefs = sd.num_ref_l0

    kind, mbt = _CB.decode_mb_type_p(eng, ctx)
    if kind == 'intra':
        mbd, qpd_nz = _parse_mb_i_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz,
                                        forced_mb_type=mbt)
        mbd.is_intra = True
        return mbd, qpd_nz

    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    parts = []
    no_sub_less8 = True
    if mbt in (0, 1, 2):
        pparts, shape = _P_PARTS[mbt]
        refs = []
        for (px, py, pw, ph) in pparts:
            if nrefs > 1:
                ca, cb = _p_refidx_ctx(sd, mx, my, px, py)
                ri = _chk_ref(_CB.decode_ref_idx(eng, ctx, ca, cb), len(sd.list0), 'l0')
            else:
                ri = 0
            if not (0 <= ri < nrefs):
                raise MalformedError("ref_idx_l0=%d outside 0..%d" % (ri, nrefs - 1))
            refs.append(ri)
            for yy in range(py >> 2, (py + ph) >> 2):
                for xx in range(px >> 2, (px + pw) >> 2):
                    sd.refi4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = ri
        for (px, py, pw, ph), ri in zip(pparts, refs):
            ref = _get_ref(sd.list0, ri, 'l0')
            if ref is None or ref.pic is None:
                raise MalformedError("ref_idx_l0=%d points to nothing" % ri)
            pvx, pvy = _mvp(sd, mx, my, px, py, pw, ri, shape)
            ax = _p_absmvd_ctx(sd, mx, my, px, py, 0)
            ay = _p_absmvd_ctx(sd, mx, my, px, py, 1)
            dx = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_X, ax)
            dy = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_Y, ay)
            mvx = pvx + dx; mvy = pvy + dy
            _store_mv(sd, mx, my, px, py, pw, ph, ri, ref.uid, mvx, mvy)
            _store_absmvd(sd, mx, my, px, py, pw, ph, abs(dx), abs(dy))
            parts.append((px, py, pw, ph, ri, ref.uid, mvx, mvy))
    else:                                            # P_8x8
        sub_types = [_CB.decode_sub_mb_type_p(eng, ctx) for _ in range(4)]
        no_sub_less8 = all(len(_SUB_PARTS[st]) == 1 for st in sub_types)
        if not no_sub_less8:
            _count(sd.stats, "sub-8x8 partitions")
        refs = []
        for p8 in range(4):
            ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
            if nrefs > 1:
                ca, cb = _p_refidx_ctx(sd, mx, my, ox, oy)
                ri = _chk_ref(_CB.decode_ref_idx(eng, ctx, ca, cb), len(sd.list0), 'l0')
            else:
                ri = 0
            if not (0 <= ri < nrefs):
                raise MalformedError("ref_idx_l0=%d outside 0..%d" % (ri, nrefs - 1))
            refs.append(ri)
            for yy in range(oy >> 2, (oy + 8) >> 2):
                for xx in range(ox >> 2, (ox + 8) >> 2):
                    sd.refi4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = ri
        for p8 in range(4):
            ox = (p8 & 1) * 8; oy = (p8 >> 1) * 8
            ri = refs[p8]
            ref = _get_ref(sd.list0, ri, 'l0')
            if ref is None or ref.pic is None:
                raise MalformedError("ref_idx_l0=%d points to nothing" % ri)
            for (sx, sy, sw, shh) in _SUB_PARTS[sub_types[p8]]:
                px = ox + sx; py = oy + sy
                pvx, pvy = _mvp(sd, mx, my, px, py, sw, ri, 0)
                ax = _p_absmvd_ctx(sd, mx, my, px, py, 0)
                ay = _p_absmvd_ctx(sd, mx, my, px, py, 1)
                dx = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_X, ax)
                dy = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_Y, ay)
                mvx = pvx + dx; mvy = pvy + dy
                _store_mv(sd, mx, my, px, py, sw, shh, ri, ref.uid, mvx, mvy)
                _store_absmvd(sd, mx, my, px, py, sw, shh, abs(dx), abs(dy))
                parts.append((px, py, sw, shh, ri, ref.uid, mvx, mvy))

    cbp_luma, cbp_chroma = _cbp_inter_cabac(sd, eng, ctx, cmap, mx, my)
    cmap.cbp8[a] = cbp_luma
    cmap.cbpc[a] = cbp_chroma
    sd.mb_tr8[a] = 0
    if (sd.pps.transform_8x8_mode and cbp_luma != 0 and no_sub_less8):
        tca, tcb = _tr8_cond(sd, mx, my)
        if _CB.decode_transform_size_8x8_flag(eng, ctx, tca, tcb):
            sd.mb_tr8[a] = 1
    qpd_nz = False
    res = None
    if cbp_luma or cbp_chroma:
        qpd = _CB.decode_mb_qp_delta(eng, ctx, prev_qpd_nz)
        sd.qp = (sd.qp + qpd + 52) % 52
        qpd_nz = (qpd != 0)
        res = _parse_inter_residual_cabac(sd, eng, ctx, cmap, mx, my, cbp_luma, cbp_chroma)
    mbd.qp = sd.qp
    mbd.parts = parts
    mbd.res_luma = res
    _fill_inter_deblock_grid(sd, mx, my)
    return mbd, qpd_nz


def _recon_mb_p_cabac(sd, mbd):
    """ФАЗА 2 P-CABAC: MC по партициям + невязка поверх."""
    if sd.fm.is_intra[sd.mb_addr(mbd.mx, mbd.my)]:
        _recon_mb_i_cabac(sd, mbd)
        return
    mx = mbd.mx; my = mbd.my
    a = sd.mb_addr(mx, my)
    PF = _FM.PART_FIELDS
    base = a * _FM.MAX_PARTS * PF              # партиции из fm
    for _i in range(sd.fm.parts_n[a]):
        o = base + _i * PF
        px, py, pw, ph, ri, ruid, mvx, mvy = sd.fm.parts[o:o + PF]
        ref = _get_ref(sd.list0, ri, 'l0')
        _mc_part(sd, ref.pic, mx, my, px, py, pw, ph, mvx, mvy, ri)
    _apply_inter_residual(sd, mx, my)      # есть ли невязка — решает по fm


def _parse_mb_pskip_cabac(sd, mx, my):
    """ФАЗА 1 P_Skip CABAC: производный вектор, MC отложен. Возвращает mbd."""
    a = sd.mb_addr(mx, my)
    sd.mb_skip[a] = 1
    sd.mb_intra[a] = 0
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_avail[a] = 1
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4
    ref = _get_ref(sd.list0, 0, 'l0')
    if ref is None or ref.pic is None:
        raise MalformedError("P_Skip without a reference picture")
    mvx, mvy = _pskip_mv(sd, mx, my)
    _store_mv(sd, mx, my, 0, 0, 16, 16, 0, ref.uid, mvx, mvy)
    _store_absmvd(sd, mx, my, 0, 0, 16, 16, 0, 0)
    if hasattr(sd, "_cabac_cmap") and sd._cabac_cmap is not None:
        sd._cabac_cmap.start_mb(a)
        sd._cabac_cmap.cbp8[a] = 0
        sd._cabac_cmap.cbpc[a] = 0
    sd.mb_tr8[a] = 0
    _fill_inter_deblock_grid(sd, mx, my)
    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    mbd.is_pskip = True
    mbd.parts = [(0, 0, 16, 16, 0, ref.uid, mvx, mvy)]
    mbd.res_luma = None
    return mbd






def _div_trunc(a, b):
    """Целое деление с усечением к нулю — так «/» определён в стандарте (5.7).
    Питоновское «//» округляет вниз: при отрицательном делителе (td < 0 —
    опора второго списка раньше опоры первого) результаты расходятся на единицу.
    Ядро делит по стандарту; оба пути обязаны совпадать."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def _implicit_weights(sd, poc_cur, ref0, ref1):
    """8.4.2.3.2: неявные веса (w0,w1) для bi-предсказания по POC-расстояниям.
    Возвращает (w0, w1) для формулы (L0*w0 + L1*w1 + 32) >> 6.
    Формула строго по стандарту:
      w = 32 (дефолт); если не long и td!=0 и dsf в [-64,128]: w0 = 64 - dsf.
    dist_scale_factor = (tb*tx + 32) >> 8  (единый сдвиг на 8, НЕ >>6 потом >>2).
    """
    w0 = 32                                          # дефолт: простое среднее
    if not ref0.lt and not ref1.lt:
        poc0 = ref0.pic.poc
        poc1 = ref1.pic.poc
        td = poc1 - poc0
        td = -128 if td < -128 else (127 if td > 127 else td)
        if td != 0:
            tb = poc_cur - poc0
            tb = -128 if tb < -128 else (127 if tb > 127 else tb)
            tx = _div_trunc(16384 + (abs(td) >> 1), td)
            dsf = (tb * tx + 32) >> 8
            if -64 <= dsf <= 128:
                w0 = 64 - dsf
    return (w0, 64 - w0)


def _mc_part_b(sd, mx, my, px, py, pw, ph, pred, mvxL0, mvyL0, riL0,
               mvxL1, mvyL1, riL1):
    """B-компенсация одной партиции. pred: 'L0'/'L1'/'Bi'.
    Для L0/L1 — прямая MC. Для Bi — усреднение или implicit weighted
    (8.4.2.3.1/8.4.2.3.2 по weighted_bipred_idc)."""
    pic = sd.pic
    if pred == 'L0':
        ref = _get_ref(sd.list0, riL0, 'l0')
        _mc_part(sd, ref.pic, mx, my, px, py, pw, ph, mvxL0, mvyL0, riL0)
        return
    if pred == 'L1':
        ref = _get_ref(sd.list1, riL1, 'l1')
        _mc_part(sd, ref.pic, mx, my, px, py, pw, ph, mvxL1, mvyL1, riL1)
        return
    # Bi
    ref0 = _get_ref(sd.list0, riL0, 'l0'); ref1 = _get_ref(sd.list1, riL1, 'l1')
    # Bi делает ДВЕ интерполяции + усреднение — вдвое тяжелее L0/L1.
    # Заряжаем за двойную площадь партиции (грубо, батч). Временные буферы малы
    # (≤16x16), живут строго внутри — кортизол-scope на них избыточен.
    x0 = mx * 16 + px; y0 = my * 16 + py
    tmpY0 = bytearray(pw * ph); tmpY1 = bytearray(pw * ph)
    _mc_luma(tmpY0, pw, 0, 0, ref0.pic.Y, ref0.pic.w, ref0.pic.h, x0, y0, pw, ph, mvxL0, mvyL0)
    _mc_luma(tmpY1, pw, 0, 0, ref1.pic.Y, ref1.pic.w, ref1.pic.h, x0, y0, pw, ph, mvxL1, mvyL1)
    w = pic.w
    # веса: implicit (idc==2) или простое среднее
    weights = None
    if getattr(sd.pps, "weighted_bipred_idc", 0) == 2:
        weights = _implicit_weights(sd, sd.pic.poc, ref0, ref1)
    if weights is None:
        for yy in range(ph):
            drow = (y0 + yy) * w + x0; srow = yy * pw
            for xx in range(pw):
                pic.Y[drow + xx] = (tmpY0[srow + xx] + tmpY1[srow + xx] + 1) >> 1
    else:
        w0, w1 = weights
        for yy in range(ph):
            drow = (y0 + yy) * w + x0; srow = yy * pw
            for xx in range(pw):
                v = (tmpY0[srow + xx] * w0 + tmpY1[srow + xx] * w1 + 32) >> 6
                pic.Y[drow + xx] = 0 if v < 0 else (255 if v > 255 else v)
    # хрома
    cx = mx * 8 + (px >> 1); cy = my * 8 + (py >> 1)
    cwid = pw >> 1; chgt = ph >> 1
    for s0, s1, dst in ((ref0.pic.Cb, ref1.pic.Cb, pic.Cb),
                        (ref0.pic.Cr, ref1.pic.Cr, pic.Cr)):
        t0 = bytearray(cwid * chgt); t1 = bytearray(cwid * chgt)
        _mc_chroma(t0, cwid, 0, 0, s0, ref0.pic.cw, ref0.pic.ch, cx, cy, cwid, chgt, mvxL0, mvyL0)
        _mc_chroma(t1, cwid, 0, 0, s1, ref1.pic.cw, ref1.pic.ch, cx, cy, cwid, chgt, mvxL1, mvyL1)
        cw = pic.cw
        if weights is None:
            for yy in range(chgt):
                drow = (cy + yy) * cw + cx; srow = yy * cwid
                for xx in range(cwid):
                    dst[drow + xx] = (t0[srow + xx] + t1[srow + xx] + 1) >> 1
        else:
            w0, w1 = weights
            for yy in range(chgt):
                drow = (cy + yy) * cw + cx; srow = yy * cwid
                for xx in range(cwid):
                    v = (t0[srow + xx] * w0 + t1[srow + xx] * w1 + 32) >> 6
                    dst[drow + xx] = 0 if v < 0 else (255 if v > 255 else v)


def _B_PARTS_16x8():
    return [(0, 0, 16, 8), (0, 8, 16, 8)]
def _B_PARTS_8x16():
    return [(0, 0, 8, 16), (8, 0, 8, 16)]


def _store_absmvd_l1(sd, mx, my, px, py, pw, ph, ax, ay):
    W4 = sd.W4
    for yy in range(py >> 2, (py + ph) >> 2):
        row = (my * 4 + yy) * W4 + mx * 4
        for xx in range(px >> 2, (px + pw) >> 2):
            sd.absmvdx4_l1[row + xx] = ax
            sd.absmvdy4_l1[row + xx] = ay


def _p_absmvd_ctx_l1(sd, mx, my, px, py, comp):
    bx = mx * 4 + (px >> 2); by = my * 4 + (py >> 2)
    arr = sd.absmvdx4_l1 if comp == 0 else sd.absmvdy4_l1
    tot = 0
    if bx - 1 >= 0 and sd.dec4[by * sd.W4 + (bx - 1)] and \
            sd.mb_slice[(by >> 2) * sd.mbW + ((bx - 1) >> 2)] == sd.cur_slice:
        tot += arr[by * sd.W4 + (bx - 1)]
    if by - 1 >= 0 and sd.dec4[(by - 1) * sd.W4 + bx] and \
            sd.mb_slice[((by - 1) >> 2) * sd.mbW + (bx >> 2)] == sd.cur_slice:
        tot += arr[(by - 1) * sd.W4 + bx]
    return tot


def _p_refidx_ctx_l1(sd, mx, my, px, py):
    bx = mx * 4 + (px >> 2); by = my * 4 + (py >> 2)
    cur_mb = sd.mb_addr(mx, my)
    def nb_ref(nbx, nby):
        # Для B: сосед-direct/skip даёт condTermFlag=0 даже при ref>0
        #.
        if 0 <= nbx < sd.W4 and 0 <= nby < sd.H4:
            nmb = (nby >> 2) * sd.mbW + (nbx >> 2)
            if sd.direct4[nby * sd.W4 + nbx] or sd.mb_direct[nmb]:
                return -1
            if nmb == cur_mb:
                return sd.refi4_l1[nby * sd.W4 + nbx]
            if sd.dec4[nby * sd.W4 + nbx] and sd.mb_slice[nmb] == sd.cur_slice:
                return sd.refi4_l1[nby * sd.W4 + nbx]
        return -1
    ra = nb_ref(bx - 1, by); rb = nb_ref(bx, by - 1)
    return (1 if ra > 0 else 0), (1 if rb > 0 else 0)




def _b_temporal_direct(sd, mx, my, bx4, by4):
    """Temporal direct (8.4.1.2.3) для одного 4x4-блока (bx4,by4 в сетке кадра).
    Возвращает (refL0, refL1, mvL0, mvL1). refL1 всегда 0 (первая опора L1).
    При direct_8x8_inference вызывающий подаёт угловой блок 8x8.

    Идея: co-located блок в RefPicList1[0] даёт mvCol и опору (POC pocRefCol).
    refIdxL0 = индекс в текущем L0, указывающий на pocRefCol. Масштабируем
    mvCol по временным расстояниям tb/td -> mvL0; mvL1 = mvL0 - mvCol.
    """
    col = sd.list1[0] if sd.list1 else None
    if col is None or col.pic is None or col.pic.col_refL0 is None:
        return 0, 0, (0, 0), (0, 0)
    cpic = col.pic
    pocCol = cpic.poc                       # POC самого co-located кадра (= L1[0])
    ci = by4 * sd.W4 + bx4
    if ci >= len(cpic.col_refL0):
        return 0, 0, (0, 0), (0, 0)
    cref0 = cpic.col_refL0[ci]
    # выбрать источник mvCol: L0 если валиден, иначе L1 (co-located мог быть L1-only)
    if cref0 >= 0 and cpic.col_mvL0 is not None:
        mvCol = (cpic.col_mvL0[0][ci], cpic.col_mvL0[1][ci])
        pocRefCol = cpic.col_refpocL0[ci] if cpic.col_refpocL0 else pocCol
    elif cpic.col_refL1 is not None and cpic.col_refL1[ci] >= 0 and cpic.col_mvL1 is not None:
        mvCol = (cpic.col_mvL1[0][ci], cpic.col_mvL1[1][ci])
        # POC опоры L1 co-located: приблизим через col_ref_poc, иначе pocCol
        pocRefCol = pocCol
    else:
        # co-located intra -> mvCol=0, mvL0=mvL1=0, refIdxL0=0, refIdxL1=0
        return 0, 0, (0, 0), (0, 0)

    # refIdxL0 = минимальный индекс в L0 с POC == pocRefCol
    refIdxL0 = 0
    for k, r in enumerate(sd.list0):
        if r.pic.poc == pocRefCol:
            refIdxL0 = k
            break
    r0 = _get_ref(sd.list0, refIdxL0, 'l0')
    pic0poc = r0.pic.poc

    # масштабирование (8.4.1.2.3): td = pocCol - pic0poc, tb = curPoc - pic0poc
    curPoc = sd.pic.poc
    td = pocCol - pic0poc
    td = -128 if td < -128 else (127 if td > 127 else td)
    tb = curPoc - pic0poc
    tb = -128 if tb < -128 else (127 if tb > 127 else tb)
    if td == 0 or r0.lt:
        # опоры совпали по времени (или long-term) -> mvL0 = mvCol, mvL1 = 0
        return refIdxL0, 0, (mvCol[0], mvCol[1]), (0, 0)
    tx = _div_trunc(16384 + (abs(td) >> 1), td)
    dsf = (tb * tx + 32) >> 6
    dsf = -1024 if dsf < -1024 else (1023 if dsf > 1023 else dsf)
    mvL0x = (dsf * mvCol[0] + 128) >> 8
    mvL0y = (dsf * mvCol[1] + 128) >> 8
    mvL1x = mvL0x - mvCol[0]
    mvL1y = mvL0y - mvCol[1]
    return refIdxL0, 0, (mvL0x, mvL0y), (mvL1x, mvL1y)


def _b_temporal_direct_mb(sd, mx, my, off, w, h, mc_sink=None):
    """Temporal direct для региона (off=(ox,oy), размер w×h) внутри MB: идёт по
    8x8-подблокам, для каждого берёт temporal MV (угловой 4x4 при inference),
    пишет в сетку L0/L1 и делает MC. Используется и для B_Direct_16x16, и для
    direct-суб в B_8x8.

    mc_sink (расщепление фаз): list → MC отложен в него для фазы 2; None → немедленно."""
    ox0, oy0 = off
    for oy in range(oy0, oy0 + h, 8):
        for ox in range(ox0, ox0 + w, 8):
            x8 = (ox >> 3) & 1; y8 = (oy >> 3) & 1
            if sd.sps.direct_8x8_inference:
                bx4 = mx * 4 + (0 if x8 == 0 else 3)
                by4 = my * 4 + (0 if y8 == 0 else 3)
            else:
                bx4 = mx * 4 + (ox >> 2)
                by4 = my * 4 + (oy >> 2)
            refL0, refL1, mvL0, mvL1 = _b_temporal_direct(sd, mx, my, bx4, by4)
            useL0 = refL0 >= 0 and bool(sd.list0)
            useL1 = refL1 >= 0 and bool(sd.list1)
            if not useL0 and not useL1:
                useL0 = useL1 = True; refL0 = refL1 = 0
            if useL0:
                r0 = _get_ref(sd.list0, refL0, 'l0')
                _store_mv(sd, mx, my, ox, oy, 8, 8, refL0, r0.uid, mvL0[0], mvL0[1])
            else:
                _store_mv(sd, mx, my, ox, oy, 8, 8, -1, -1, 0, 0)
            if useL1:
                r1 = _get_ref(sd.list1, refL1, 'l1')
                _store_mv_l1(sd, mx, my, ox, oy, 8, 8, refL1, r1.uid, mvL1[0], mvL1[1])
            else:
                _store_mv_l1(sd, mx, my, ox, oy, 8, 8, -1, -1, 0, 0)
            _store_absmvd(sd, mx, my, ox, oy, 8, 8, 0, 0)
            _store_absmvd_l1(sd, mx, my, ox, oy, 8, 8, 0, 0)
            _set_predflags(sd, mx, my, ox, oy, 8, 8, useL0, useL1)
            pred = 'Bi' if (useL0 and useL1) else ('L0' if useL0 else 'L1')
            task = (ox, oy, 8, 8, pred,
                    mvL0[0], mvL0[1], refL0 if useL0 else 0,
                    mvL1[0], mvL1[1], refL1 if useL1 else 0)
            if mc_sink is None:
                _mc_part_b(sd, mx, my, *task)
            else:
                mc_sink.append(task)


def _b_spatial_direct_base(sd, mx, my):
    """Базовые ref/mv для spatial direct (8.4.1.2.2) из ВНЕШНИХ соседей MB,
    БЕЗ colZeroFlag. Возвращает (refL0, refL1, mvL0, mvL1). Используется для
    B_8x8 direct-суб (ref/mv одинаковы для всех суб MB, colZero — поблочно)."""
    bx = mx * 4; by = my * 4
    refs = [-1, -1]; mvs = [(0, 0), (0, 0)]
    for lst in (0, 1):
        if lst == 0:
            refi, mvx, mvy = sd.refi4, sd.mvx4, sd.mvy4
        else:
            refi, mvx, mvy = sd.refi4_l1, sd.mvx4_l1, sd.mvy4_l1
        A = _nb4_list(sd, bx - 1, by, refi, mvx, mvy)
        B = _nb4_list(sd, bx, by - 1, refi, mvx, mvy)
        C = _nb4_list(sd, bx + 4, by - 1, refi, mvx, mvy)
        if not C[0]:
            C = _nb4_list(sd, bx - 1, by - 1, refi, mvx, mvy)
        cand = [n[1] for n in (A, B, C) if n[0] and n[1] >= 0]
        if cand:
            r = min(cand)
            refs[lst] = r
            mcount = (A[1] == r) + (B[1] == r) + (C[1] == r)
            if mcount > 1:
                mvs[lst] = (_median3(A[2], B[2], C[2]), _median3(A[3], B[3], C[3]))
            elif A[1] == r:
                mvs[lst] = (A[2], A[3])
            elif B[1] == r:
                mvs[lst] = (B[2], B[3])
            else:
                mvs[lst] = (C[2], C[3])
        else:
            refs[lst] = -1
            mvs[lst] = (0, 0)
    if refs[0] < 0 and refs[1] < 0:
        refs = [0, 0]; mvs = [(0, 0), (0, 0)]
    return refs[0], refs[1], mvs[0], mvs[1]


def _b_direct_colzero_cell(sd, cbx, cby, refL0, refL1, mvL0base, mvL1base):
    """colZeroFlag по КОНКРЕТНОМУ co-located 4x4 (cbx,cby в 4x4-координатах кадра).
    Возвращает (mvL0, mvL1) с обнулением при colZeroFlag."""
    col = sd.list1[0] if sd.list1 else None
    outmv0 = list(mvL0base); outmv1 = list(mvL1base)
    if col is None or col.pic is None or col.pic.col_refL0 is None or col.lt:
        return tuple(outmv0), tuple(outmv1)
    cpic = col.pic
    ci = cby * sd.W4 + cbx
    if ci < 0 or ci >= len(cpic.col_refL0):
        return tuple(outmv0), tuple(outmv1)
    cref0 = cpic.col_refL0[ci]
    cmv0 = (cpic.col_mvL0[0][ci], cpic.col_mvL0[1][ci]) if cpic.col_mvL0 else (0, 0)
    colzero = False
    if cref0 == 0 and abs(cmv0[0]) <= 1 and abs(cmv0[1]) <= 1:
        colzero = True
    elif cref0 < 0 and cpic.col_refL1 is not None:
        cref1 = cpic.col_refL1[ci]
        cmv1 = (cpic.col_mvL1[0][ci], cpic.col_mvL1[1][ci]) if cpic.col_mvL1 else (0, 0)
        if cref1 == 0 and abs(cmv1[0]) <= 1 and abs(cmv1[1]) <= 1:
            colzero = True
    if colzero:
        if refL0 <= 0:
            outmv0 = [0, 0]
        if refL1 <= 0:
            outmv1 = [0, 0]
    return tuple(outmv0), tuple(outmv1)


def _direct_store_8x8(sd, mx, my, ox, oy, uL0, uL1, refL0, refL1,
                      d_mvL0base, d_mvL1base):
    """Записать spatial-direct 8x8-квадрант (ox,oy) с colZeroFlag.
    inference=1: весь 8x8 берёт угловой co-located 4x4 (один mv на квадрант).
    inference=0: каждый 4x4 берёт СВОЙ co-located 4x4 (per-4x4, 8.4.1.2.2).
    Возвращает (mvL0, mvL1) последней записанной ячейки (для d_mv/MC-фолбэка)."""
    x8 = ox >> 3; y8 = oy >> 3
    if sd.sps.direct_8x8_inference:
        cbx = mx * 4 + (0 if x8 == 0 else 3)
        cby = my * 4 + (0 if y8 == 0 else 3)
        mvL0, mvL1 = _b_direct_colzero_cell(sd, cbx, cby, refL0, refL1,
                                            d_mvL0base, d_mvL1base)
        r0uid = _get_ref(sd.list0, refL0, 'l0').uid if uL0 else -1
        r1uid = _get_ref(sd.list1, refL1, 'l1').uid if uL1 else -1
        _store_mv(sd, mx, my, ox, oy, 8, 8, refL0 if uL0 else -1, r0uid, mvL0[0], mvL0[1])
        _store_mv_l1(sd, mx, my, ox, oy, 8, 8, refL1 if uL1 else -1, r1uid, mvL1[0], mvL1[1])
        return mvL0, mvL1
    lastmv0 = d_mvL0base; lastmv1 = d_mvL1base
    for sy in range(2):
        for sx in range(2):
            cbx = mx * 4 + (ox >> 2) + sx
            cby = my * 4 + (oy >> 2) + sy
            mvL0, mvL1 = _b_direct_colzero_cell(sd, cbx, cby, refL0, refL1,
                                                d_mvL0base, d_mvL1base)
            r0uid = _get_ref(sd.list0, refL0, 'l0').uid if uL0 else -1
            r1uid = _get_ref(sd.list1, refL1, 'l1').uid if uL1 else -1
            px = ox + sx * 4; py = oy + sy * 4
            _store_mv(sd, mx, my, px, py, 4, 4, refL0 if uL0 else -1, r0uid, mvL0[0], mvL0[1])
            _store_mv_l1(sd, mx, my, px, py, 4, 4, refL1 if uL1 else -1, r1uid, mvL1[0], mvL1[1])
            lastmv0, lastmv1 = mvL0, mvL1
    return lastmv0, lastmv1






def _b_spatial_direct_mb(sd, mx, my, off, w, h, mc_sink=None):
    """Spatial direct (8.4.1.2.2) для региона (off,w,h) поблочно 8x8: base ref/mv
    из внешних соседей MB (один раз), colZeroFlag per-8x8 (угловой colocated 4x4).
    Используется для B_Skip/B_Direct_16x16 — colZero может различаться по 8x8.

    mc_sink (расщепление фаз, ось B): если задан list — MC НЕ выполняется, а задачи
    (args для _mc_part_b) складываются в него для фазы 2. None → немедленный MC (старое
    поведение, CABAC-путь). Логика ВЫВОДА векторов одна и та же в обоих случаях."""
    ox0, oy0 = off
    d_refL0, d_refL1, d_mvL0base, d_mvL1base = _b_spatial_direct_base(sd, mx, my)
    for oy in range(oy0, oy0 + h, 8):
        for ox in range(ox0, ox0 + w, 8):
            refL0, refL1 = d_refL0, d_refL1
            uL0 = refL0 >= 0; uL1 = refL1 >= 0
            if not uL0 and not uL1:
                uL0 = uL1 = True; refL0 = refL1 = 0
            mvL0, mvL1 = _direct_store_8x8(sd, mx, my, ox, oy, uL0, uL1,
                                           refL0, refL1, d_mvL0base, d_mvL1base)
            _store_absmvd(sd, mx, my, ox, oy, 8, 8, 0, 0)
            _store_absmvd_l1(sd, mx, my, ox, oy, 8, 8, 0, 0)
            _set_predflags(sd, mx, my, ox, oy, 8, 8, uL0, uL1)
            pred = 'Bi' if (uL0 and uL1) else ('L0' if uL0 else 'L1')
            if not sd.sps.direct_8x8_inference:
                for sy in range(2):
                    for sx in range(2):
                        px = ox + sx * 4; py = oy + sy * 4
                        gi = (my * 4 + (py >> 2)) * sd.W4 + mx * 4 + (px >> 2)
                        task = (px, py, 4, 4, pred,
                                sd.mvx4[gi], sd.mvy4[gi], refL0 if uL0 else 0,
                                sd.mvx4_l1[gi], sd.mvy4_l1[gi], refL1 if uL1 else 0)
                        if mc_sink is None:
                            _mc_part_b(sd, mx, my, *task)
                        else:
                            mc_sink.append(task)
            else:
                task = (ox, oy, 8, 8, pred,
                        mvL0[0], mvL0[1], refL0 if uL0 else 0,
                        mvL1[0], mvL1[1], refL1 if uL1 else 0)
                if mc_sink is None:
                    _mc_part_b(sd, mx, my, *task)
                else:
                    mc_sink.append(task)


def _parse_mb_bskip_cabac(sd, mx, my):
    """ФАЗА 1 B_Skip CABAC: direct-вывод (MC отложен в mc_tasks). Возвращает mbd."""
    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    mbd.is_bdirect = True; mbd.mc_tasks = []
    _decode_mb_bdirect_cabac(sd, mx, my, skip=True, mc_sink=mbd.mc_tasks)
    mbd.res_luma = None
    return mbd


def _parse_mb_b_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz):
    """ФАЗА 1 B-CABAC (не skip). Возвращает (mbd, qpd_nz). MC отложен."""
    a = sd.mb_addr(mx, my)
    cmap.start_mb(a)
    sd.mb_skip[a] = 0
    sd.mb_intra[a] = 0
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_avail[a] = 1
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4

    ca, cb = _b_direct_ctx(sd, mx, my)
    kind, bmt = _CB.decode_mb_type_b(eng, ctx, ca, cb)
    if kind == 'intra':
        sd.mb_direct[a] = 0
        mbd, qpd_nz = _parse_mb_i_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz,
                                        forced_mb_type=bmt)
        mbd.is_intra = True
        return mbd, qpd_nz

    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    shape, preds = _CB._B_MB_TYPE[bmt]
    if shape == 'Direct':
        sd.mb_direct[a] = 1
        mbd.is_bdirect = True; mbd.mc_tasks = []
        _decode_mb_bdirect_cabac(sd, mx, my, skip=False, mc_sink=mbd.mc_tasks)
        cbp_luma, cbp_chroma = _cbp_inter_cabac(sd, eng, ctx, cmap, mx, my)
        cmap.cbp8[a] = cbp_luma; cmap.cbpc[a] = cbp_chroma
        sd.mb_tr8[a] = 0
        if (sd.pps.transform_8x8_mode and cbp_luma != 0
                and sd.sps.direct_8x8_inference):
            tca, tcb = _tr8_cond(sd, mx, my)
            if _CB.decode_transform_size_8x8_flag(eng, ctx, tca, tcb):
                sd.mb_tr8[a] = 1
        qpd_nz = False; res = None
        if cbp_luma or cbp_chroma:
            qpd = _CB.decode_mb_qp_delta(eng, ctx, prev_qpd_nz)
            sd.qp = (sd.qp + qpd + 52) % 52
            qpd_nz = (qpd != 0)
            res = _parse_inter_residual_cabac(sd, eng, ctx, cmap, mx, my, cbp_luma, cbp_chroma)
        mbd.qp = sd.qp; mbd.res_luma = res
        _fill_inter_deblock_grid(sd, mx, my)
        return mbd, qpd_nz

    sd.mb_direct[a] = 0
    if shape == '16x16':
        parts = [(0, 0, 16, 16)]; shp = 0
    elif shape == '16x8':
        parts = _B_PARTS_16x8(); shp = 1
    elif shape == '8x16':
        parts = _B_PARTS_8x16(); shp = 2
    else:
        return _parse_mb_b8x8_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz)

    npart = len(parts)
    riL0 = [0] * npart; riL1 = [0] * npart
    useL0 = [p in ('L0', 'Bi') for p in preds]
    useL1 = [p in ('L1', 'Bi') for p in preds]
    for i, (px, py, pw, ph) in enumerate(parts):
        if useL0[i] and sd.num_ref_l0 > 1:
            cca, ccb = _p_refidx_ctx(sd, mx, my, px, py)
            riL0[i] = _chk_ref(_CB.decode_ref_idx(eng, ctx, cca, ccb), len(sd.list0), 'l0')
        for yy in range(py >> 2, (py + ph) >> 2):
            for xx in range(px >> 2, (px + pw) >> 2):
                sd.refi4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = riL0[i] if useL0[i] else -1
    for i, (px, py, pw, ph) in enumerate(parts):
        if useL1[i] and sd.num_ref_l1 > 1:
            cca, ccb = _p_refidx_ctx_l1(sd, mx, my, px, py)
            riL1[i] = _chk_ref(_CB.decode_ref_idx(eng, ctx, cca, ccb), len(sd.list1), 'l1')
        for yy in range(py >> 2, (py + ph) >> 2):
            for xx in range(px >> 2, (px + pw) >> 2):
                sd.refi4_l1[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = riL1[i] if useL1[i] else -1
    mvL0 = [(0, 0)] * npart; mvL1 = [(0, 0)] * npart
    for i, (px, py, pw, ph) in enumerate(parts):
        if useL0[i]:
            pvx, pvy = _mvp(sd, mx, my, px, py, pw, riL0[i], shp)
            ax = _p_absmvd_ctx(sd, mx, my, px, py, 0)
            ay = _p_absmvd_ctx(sd, mx, my, px, py, 1)
            dx = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_X, ax)
            dy = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_Y, ay)
            mvL0[i] = (pvx + dx, pvy + dy)
            ref = _get_ref(sd.list0, riL0[i], 'l0')
            _store_mv(sd, mx, my, px, py, pw, ph, riL0[i], ref.uid, mvL0[i][0], mvL0[i][1])
            _store_absmvd(sd, mx, my, px, py, pw, ph, abs(dx), abs(dy))
    for i, (px, py, pw, ph) in enumerate(parts):
        if useL1[i]:
            pvx, pvy = _mvp_list(sd, mx, my, px, py, pw, riL1[i], shp,
                                 sd.refi4_l1, sd.mvx4_l1, sd.mvy4_l1)
            ax = _p_absmvd_ctx_l1(sd, mx, my, px, py, 0)
            ay = _p_absmvd_ctx_l1(sd, mx, my, px, py, 1)
            dx = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_X, ax)
            dy = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_Y, ay)
            mvL1[i] = (pvx + dx, pvy + dy)
            ref = _get_ref(sd.list1, riL1[i], 'l1')
            _store_mv_l1(sd, mx, my, px, py, pw, ph, riL1[i], ref.uid, mvL1[i][0], mvL1[i][1])
            _store_absmvd_l1(sd, mx, my, px, py, pw, ph, abs(dx), abs(dy))
    b_parts = []
    for i, (px, py, pw, ph) in enumerate(parts):
        _set_predflags(sd, mx, my, px, py, pw, ph, useL0[i], useL1[i])
        b_parts.append((px, py, pw, ph, preds[i],
                        mvL0[i][0], mvL0[i][1], riL0[i], mvL1[i][0], mvL1[i][1], riL1[i]))
    mbd.b_parts = b_parts

    cbp_luma, cbp_chroma = _cbp_inter_cabac(sd, eng, ctx, cmap, mx, my)
    cmap.cbp8[a] = cbp_luma; cmap.cbpc[a] = cbp_chroma
    sd.mb_tr8[a] = 0
    if sd.pps.transform_8x8_mode and cbp_luma != 0:
        tca, tcb = _tr8_cond(sd, mx, my)
        if _CB.decode_transform_size_8x8_flag(eng, ctx, tca, tcb):
            sd.mb_tr8[a] = 1
    qpd_nz = False; res = None
    if cbp_luma or cbp_chroma:
        qpd = _CB.decode_mb_qp_delta(eng, ctx, prev_qpd_nz)
        sd.qp = (sd.qp + qpd + 52) % 52
        qpd_nz = (qpd != 0)
        res = _parse_inter_residual_cabac(sd, eng, ctx, cmap, mx, my, cbp_luma, cbp_chroma)
    mbd.qp = sd.qp; mbd.res_luma = res
    _fill_inter_deblock_grid(sd, mx, my)
    return mbd, qpd_nz


def _recon_mb_b_cabac(sd, mbd):
    """ФАЗА 2 B-CABAC: intra→recon_i_cabac; иначе MC (mc_tasks+b_parts) + невязка."""
    if sd.fm.is_intra[sd.mb_addr(mbd.mx, mbd.my)]:
        _recon_mb_i_cabac(sd, mbd)
        return
    mx = mbd.mx; my = mbd.my
    # партиции B из fm — сначала задачи прямого предсказания, потом
    # явные партиции (порядок исходного прохода сохранён).
    _a = sd.mb_addr(mx, my)
    _BF = _FM.BPART_FIELDS
    for _arr, _cnt in ((sd.fm.mctasks, sd.fm.mctasks_n), (sd.fm.bparts, sd.fm.bparts_n)):
        _base = _a * _FM.MAX_PARTS * _BF
        for _i in range(_cnt[_a]):
            _o = _base + _i * _BF
            px, py, pw, ph, pd, m0x, m0y, r0, m1x, m1y, r1 = _arr[_o:_o + _BF]
            _mc_part_b(sd, mx, my, px, py, pw, ph, _FM.INT_TO_DIR[pd],
                       m0x, m0y, r0, m1x, m1y, r1)
    _apply_inter_residual(sd, mx, my)      # есть ли невязка — решает по fm


def _decode_mb_bdirect_cabac(sd, mx, my, skip=False, mc_sink=None):
    """B_Direct_16x16 / B_Skip: spatial direct (8.4.1.2.2). Заполняет
    производное состояние и делает MC.

    mc_sink (расщепление фаз): list → MC отложен для фазы 2; None → немедленный MC."""
    a = sd.mb_addr(mx, my)
    sd.mb_skip[a] = 1 if skip else 0
    sd.mb_direct[a] = 1
    for yy in range(4):
        for xx in range(4):
            sd.direct4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = 1
    sd.mb_intra[a] = 0
    sd.mb_slice[a] = sd.cur_slice
    sd.mb_avail[a] = 1
    sd.nz_luma[a] = [0] * 16
    sd.nz_cb[a] = [0] * 4
    sd.nz_cr[a] = [0] * 4

    if sd.direct_spatial:
        _b_spatial_direct_mb(sd, mx, my, (0, 0), 16, 16, mc_sink=mc_sink)
    else:
        # temporal direct: поблочно 8x8 (direct_8x8_inference берёт угловой 4x4).
        _b_temporal_direct_mb(sd, mx, my, (0, 0), 16, 16, mc_sink=mc_sink)

    if hasattr(sd, "_cabac_cmap") and sd._cabac_cmap is not None:
        sd._cabac_cmap.start_mb(a)
        sd._cabac_cmap.cbp8[a] = 0
        sd._cabac_cmap.cbpc[a] = 0
    if skip:
        # B_Skip: нет residual/qp_delta → mb_qp=текущий QP + деблок-сетка.
        # (B_Direct_16x16 заполняет это в _decode_mb_b_cabac.)
        sd.nz_luma[a] = sd.nz_luma[a] or [0] * 16
        sd.mb_tr8[a] = 0
        _fill_inter_deblock_grid(sd, mx, my)




def _parse_mb_b8x8_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz):
    """ФАЗА 1 B_8x8 CABAC. MC отложен в mc_tasks (в порядке шага 4). Возвращает
    (mbd, qpd_nz). Самая сложная inter-функция: direct-суб + явные суб, L0/L1."""
    a = sd.mb_addr(mx, my)
    mbd = _MBData(); mbd.mx = mx; mbd.my = my; mbd.is_intra = False
    mbd.is_b8x8 = True; mbd.mc_tasks = []
    _SHAPE2IDX = {'8x8': 0, '8x4': 1, '4x8': 2, '4x4': 3}
    sub_raw = [_CB.decode_sub_mb_type_b(eng, ctx) for _ in range(4)]
    sub_info = [_CB._B_SUB_MB_TYPE[s] for s in sub_raw]
    OFF = [(0, 0), (8, 0), (0, 8), (8, 8)]
    useL0_8 = [inf[1] in ('L0', 'Bi') for inf in sub_info]
    useL1_8 = [inf[1] in ('L1', 'Bi') for inf in sub_info]
    is_direct = [inf[1] == 'Direct' for inf in sub_info]
    for p8 in range(4):
        if is_direct[p8]:
            ox, oy = OFF[p8]
            for yy in range(oy >> 2, (oy + 8) >> 2):
                for xx in range(ox >> 2, (ox + 8) >> 2):
                    sd.direct4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = 1
    riL0 = [0] * 4; riL1 = [0] * 4
    for p8 in range(4):
        if is_direct[p8]:
            riL0[p8] = riL1[p8] = 0
            continue
        ox, oy = OFF[p8]
        if useL0_8[p8]:
            if sd.num_ref_l0 > 1:
                cca, ccb = _p_refidx_ctx(sd, mx, my, ox, oy)
                riL0[p8] = _chk_ref(_CB.decode_ref_idx(eng, ctx, cca, ccb), len(sd.list0), 'l0')
            for yy in range(oy >> 2, (oy + 8) >> 2):
                for xx in range(ox >> 2, (ox + 8) >> 2):
                    sd.refi4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = riL0[p8]
        else:
            for yy in range(oy >> 2, (oy + 8) >> 2):
                for xx in range(ox >> 2, (ox + 8) >> 2):
                    sd.refi4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = -1
    for p8 in range(4):
        if is_direct[p8]:
            continue
        ox, oy = OFF[p8]
        if useL1_8[p8]:
            if sd.num_ref_l1 > 1:
                cca, ccb = _p_refidx_ctx_l1(sd, mx, my, ox, oy)
                riL1[p8] = _chk_ref(_CB.decode_ref_idx(eng, ctx, cca, ccb), len(sd.list1), 'l1')
            for yy in range(oy >> 2, (oy + 8) >> 2):
                for xx in range(ox >> 2, (ox + 8) >> 2):
                    sd.refi4_l1[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = riL1[p8]
        else:
            for yy in range(oy >> 2, (oy + 8) >> 2):
                for xx in range(ox >> 2, (ox + 8) >> 2):
                    sd.refi4_l1[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = -1
    for yy in range(4):
        for xx in range(4):
            sd.dec4[(my * 4 + yy) * sd.W4 + mx * 4 + xx] = 1
    has_direct = any(is_direct)
    d_mv = {}
    if has_direct:
        if sd.direct_spatial:
            d_refL0, d_refL1, d_mvL0base, d_mvL1base = _b_spatial_direct_base(sd, mx, my)
        for p8 in range(4):
            if not is_direct[p8]:
                continue
            ox, oy = OFF[p8]
            if sd.direct_spatial:
                refL0, refL1 = d_refL0, d_refL1
                uL0 = refL0 >= 0; uL1 = refL1 >= 0
                if not uL0 and not uL1:
                    uL0 = uL1 = True; refL0 = refL1 = 0
                mvL0, mvL1 = _direct_store_8x8(sd, mx, my, ox, oy, uL0, uL1,
                                               refL0, refL1, d_mvL0base, d_mvL1base)
                _store_absmvd(sd, mx, my, ox, oy, 8, 8, 0, 0)
                _store_absmvd_l1(sd, mx, my, ox, oy, 8, 8, 0, 0)
                _set_predflags(sd, mx, my, ox, oy, 8, 8, uL0, uL1)
                d_mv[p8] = (uL0, uL1, refL0, refL1, mvL0, mvL1)
                continue
            else:
                x8 = (ox >> 3) & 1; y8 = (oy >> 3) & 1
                if sd.sps.direct_8x8_inference:
                    bx4 = mx * 4 + (0 if x8 == 0 else 3)
                    by4 = my * 4 + (0 if y8 == 0 else 3)
                else:
                    bx4 = mx * 4 + (ox >> 2); by4 = my * 4 + (oy >> 2)
                refL0, refL1, mvL0, mvL1 = _b_temporal_direct(sd, mx, my, bx4, by4)
                uL0 = refL0 >= 0 and bool(sd.list0)
                uL1 = refL1 >= 0 and bool(sd.list1)
                if not uL0 and not uL1:
                    uL0 = uL1 = True; refL0 = refL1 = 0
            r0uid = _get_ref(sd.list0, refL0, 'l0').uid if uL0 else -1
            r1uid = _get_ref(sd.list1, refL1, 'l1').uid if uL1 else -1
            _store_mv(sd, mx, my, ox, oy, 8, 8, refL0 if uL0 else -1, r0uid, mvL0[0], mvL0[1])
            _store_mv_l1(sd, mx, my, ox, oy, 8, 8, refL1 if uL1 else -1, r1uid, mvL1[0], mvL1[1])
            _store_absmvd(sd, mx, my, ox, oy, 8, 8, 0, 0)
            _store_absmvd_l1(sd, mx, my, ox, oy, 8, 8, 0, 0)
            _set_predflags(sd, mx, my, ox, oy, 8, 8, uL0, uL1)
            d_mv[p8] = (uL0, uL1, refL0, refL1, mvL0, mvL1)
    mvstore = {}
    for lst in (0, 1):
        for p8 in range(4):
            if is_direct[p8]:
                continue
            use = useL0_8[p8] if lst == 0 else useL1_8[p8]
            if not use:
                continue
            ox, oy = OFF[p8]
            shape = sub_info[p8][0]
            parts = _SUB_PARTS[_SHAPE2IDX[shape]]
            ri = riL0[p8] if lst == 0 else riL1[p8]
            for si, (sx, sy, sw, shh) in enumerate(parts):
                px = ox + sx; py = oy + sy
                if lst == 0:
                    pvx, pvy = _mvp(sd, mx, my, px, py, sw, ri, 0)
                    ax = _p_absmvd_ctx(sd, mx, my, px, py, 0)
                    ay = _p_absmvd_ctx(sd, mx, my, px, py, 1)
                else:
                    pvx, pvy = _mvp_list(sd, mx, my, px, py, sw, ri, 0,
                                         sd.refi4_l1, sd.mvx4_l1, sd.mvy4_l1)
                    ax = _p_absmvd_ctx_l1(sd, mx, my, px, py, 0)
                    ay = _p_absmvd_ctx_l1(sd, mx, my, px, py, 1)
                dx = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_X, ax)
                dy = _CB.decode_mvd(eng, ctx, _CB.CTX_MVD_Y, ay)
                mvx, mvy = pvx + dx, pvy + dy
                mvstore[(p8, si, lst)] = (mvx, mvy)
                if lst == 0:
                    ref = _get_ref(sd.list0, ri, 'l0')
                    _store_mv(sd, mx, my, px, py, sw, shh, ri, ref.uid, mvx, mvy)
                    _store_absmvd(sd, mx, my, px, py, sw, shh, abs(dx), abs(dy))
                else:
                    ref = _get_ref(sd.list1, ri, 'l1')
                    _store_mv_l1(sd, mx, my, px, py, sw, shh, ri, ref.uid, mvx, mvy)
                    _store_absmvd_l1(sd, mx, my, px, py, sw, shh, abs(dx), abs(dy))
    # 4) MC → mc_tasks (в том же порядке, что оригинал)
    for p8 in range(4):
        ox, oy = OFF[p8]
        if is_direct[p8]:
            uL0, uL1, refL0, refL1, mvL0, mvL1 = d_mv[p8]
            pred = 'Bi' if (uL0 and uL1) else ('L0' if uL0 else 'L1')
            if sd.direct_spatial and not sd.sps.direct_8x8_inference:
                for sy in range(2):
                    for sx in range(2):
                        px = ox + sx * 4; py = oy + sy * 4
                        gi = (my * 4 + (py >> 2)) * sd.W4 + mx * 4 + (px >> 2)
                        m0x = sd.mvx4[gi]; m0y = sd.mvy4[gi]
                        m1x = sd.mvx4_l1[gi]; m1y = sd.mvy4_l1[gi]
                        mbd.mc_tasks.append((px, py, 4, 4, pred,
                                             m0x, m0y, refL0 if uL0 else 0,
                                             m1x, m1y, refL1 if uL1 else 0))
            else:
                mbd.mc_tasks.append((ox, oy, 8, 8, pred,
                                     mvL0[0], mvL0[1], refL0 if uL0 else 0,
                                     mvL1[0], mvL1[1], refL1 if uL1 else 0))
            continue
        shape = sub_info[p8][0]
        pred = sub_info[p8][1]
        parts = _SUB_PARTS[_SHAPE2IDX[shape]]
        _set_predflags(sd, mx, my, ox, oy, 8, 8, useL0_8[p8], useL1_8[p8])
        for si, (sx, sy, sw, shh) in enumerate(parts):
            px = ox + sx; py = oy + sy
            m0 = mvstore.get((p8, si, 0), (0, 0))
            m1 = mvstore.get((p8, si, 1), (0, 0))
            mbd.mc_tasks.append((px, py, sw, shh, pred,
                                 m0[0], m0[1], riL0[p8], m1[0], m1[1], riL1[p8]))
    # 5) cbp + residual
    cbp_luma, cbp_chroma = _cbp_inter_cabac(sd, eng, ctx, cmap, mx, my)
    cmap.cbp8[a] = cbp_luma; cmap.cbpc[a] = cbp_chroma
    sd.mb_tr8[a] = 0
    if sd.pps.transform_8x8_mode and cbp_luma != 0:
        infer = sd.sps.direct_8x8_inference
        no_sub_less8 = all(
            (infer == 1) if is_direct[p8] else (sub_info[p8][0] == '8x8')
            for p8 in range(4))
        if not no_sub_less8:
            _count(sd.stats, "sub-8x8 partitions")
        if no_sub_less8:
            tca, tcb = _tr8_cond(sd, mx, my)
            if _CB.decode_transform_size_8x8_flag(eng, ctx, tca, tcb):
                sd.mb_tr8[a] = 1
    qpd_nz = False; res = None
    if cbp_luma or cbp_chroma:
        qpd = _CB.decode_mb_qp_delta(eng, ctx, prev_qpd_nz)
        sd.qp = (sd.qp + qpd + 52) % 52
        qpd_nz = (qpd != 0)
        res = _parse_inter_residual_cabac(sd, eng, ctx, cmap, mx, my, cbp_luma, cbp_chroma)
    mbd.qp = sd.qp; mbd.res_luma = res
    _fill_inter_deblock_grid(sd, mx, my)
    return mbd, qpd_nz




def _b_direct_ctx(sd, mx, my):
    """condTermFlagA/B для B mb_type bin0 (9.3.3.1.1.3): 1 если сосед доступен и
    НЕ Direct (не B_Skip/B_Direct), иначе 0."""
    a = 0
    if sd.avail(mx, my, -1, 0):
        na = sd.mb_addr(mx - 1, my)
        a = 0 if sd.mb_direct[na] else 1
    b = 0
    if sd.avail(mx, my, 0, -1):
        nb = sd.mb_addr(mx, my - 1)
        b = 0 if sd.mb_direct[nb] else 1
    return a, b


def _store_mv_l1(sd, mx, my, px, py, pw, ph, refidx, refuid, mvx, mvy):
    """Записать вектор L1 партиции во все её 4x4 блоки."""
    W4 = sd.W4
    for yy in range(py >> 2, (py + ph) >> 2):
        row = (my * 4 + yy) * W4 + mx * 4
        for xx in range(px >> 2, (px + pw) >> 2):
            i = row + xx
            sd.mvx4_l1[i] = mvx; sd.mvy4_l1[i] = mvy
            sd.refi4_l1[i] = refidx; sd.refid4_l1[i] = refuid
            sd.dec4[i] = 1


def _set_predflags(sd, mx, my, px, py, pw, ph, useL0, useL1):
    """Пометить 4x4 блоки партиции: используют ли L0/L1 (для соседского контекста)."""
    W4 = sd.W4
    for yy in range(py >> 2, (py + ph) >> 2):
        row = (my * 4 + yy) * W4 + mx * 4
        for xx in range(px >> 2, (px + pw) >> 2):
            sd.predfl0[row + xx] = 1 if useL0 else 0
            sd.predfl1[row + xx] = 1 if useL1 else 0
            sd.dec4[row + xx] = 1




def _native_stream_ok(sd, sh=None):
    """Возможности потока, которые нативное ядро НЕ умеет — общее для обоих
    путей разбора (CABAC и CAVLC), одно место вместо двух копий условий.

    Найдено сверкой с эталоном JM (эталонный декодер стандарта). На этих
    потоках ядро не падало, а выдавало НЕВЕРНУЮ картинку — хуже падения.
    Python-путь на всех них верен, поэтому ядро уступает ему работу:
      (матрицы квантования здесь БЫЛИ — ядро их не знало; теперь получает
       таблицы LevelScale от Python, интерфейс ядра версии 2);
      (два разных смещения цветности здесь БЫЛИ — ложный диагноз: ядро с ними
       всегда работало верно; поток chroma2qp ломала ошибка флага 8x8 в B-кадрах
       с частями мельче 8x8, исправленная в самом ядре);
      * direct_8x8_inference = 0 — вывод векторов прямого предсказания
        по блокам 4x4, а не 8x8.
    Пока ядро не научится этому, такие потоки идут чистым Python.
    """
    if not getattr(sd.sps, "direct_8x8_inference", 1):
        return False
    # Временное прямое предсказание в B-слайсе. Найдено счётчиками покрытия:
    # в корпусе не было ни одного такого клипа, путь не проверялся вовсе.
    # Сгенерированный клип b_temporal: Python-путь сходится с ffmpeg, ядро нет.
    return True


def _native_cavlc_ok(sd, sh):
    """Умеет ли ядро разобрать этот CAVLC-слайс.

    Своя проверка, а не общая: та требует CABAC, здесь всё наоборот.
    """
    if sd.pps.entropy_coding_mode:
        return False                      # это CABAC, не сюда
    if getattr(sd.sps, "chroma_format_idc", 1) != 1:
        return False
    return _native_stream_ok(sd, sh)


def _native_parse_ok(sd, sh):
    """Умеет ли ядро разобрать такую конфигурацию слайса.

    Проверяется ДО начала работы: если нет — идём чистым Python-путём, и это не
    ошибка, а штатный отказ (тихий откат запрещён для ошибок ПОСЛЕ начала
    работы, а не для отказа взяться).
    """
    if not sd.pps.entropy_coding_mode:
        return False                      # ядро умеет пока только CABAC
    # преобразование 8x8 поддержано ядром
    if getattr(sd.sps, "chroma_format_idc", 1) != 1:
        return False
    # ПОТОКИ С B-КАДРАМИ: через ядро идут только I и P, а B остаётся на Python.
    # P-слайс в таком потоке служит ОПОРОЙ для будущих B, и часть его состояния
    # (используемая только B-путём) через границу пока не возвращается —
    # проверено: с выключенным P-путём такой поток сходится бит-в-бит.
    # Берёмся лишь там, где путь проверен целиком.
    return _native_stream_ok(sd, sh)


def _parse_slice_cavlc_native(sd, br, sh, mb_addr, total, ddf0, ao0, bo0):
    """Разбор слайса CAVLC нативным ядром. Возвращает новый mb_addr либо None.

    Отличие от CABAC-пути: точка входа задаётся в БИТАХ, а не байтах — у CAVLC
    нет выравнивания перед началом данных слайса.

    Сборка кадра пока идёт на Python: механизм для CAVLC не отлажен.
    """
    from . import native_mbbuild as _NB
    n_mb = sd.mbW * sd.mbH
    n4 = sd.W4 * ((sd.pic.h + 3) // 4)

    u8 = _core_u8
    i32 = _core_i32

    nzl = bytearray(n_mb * 16)
    nzcb = bytearray(n_mb * 4)
    nzcr = bytearray(n_mb * 4)
    i4m = _array("b", bytes(n_mb * 16))
    for a in range(n_mb):
        modes = sd.i4modes[a] if a < len(sd.i4modes) else None
        nz = sd.nz_luma[a] if sd.nz_luma[a] else None
        for k in range(16):
            i4m[a * 16 + k] = modes[k] if modes else -1
            nzl[a * 16 + k] = nz[k] if nz else 0
        for k in range(4):
            nzcb[a * 4 + k] = sd.nz_cb[a][k] if sd.nz_cb[a] else 0
            nzcr[a * 4 + k] = sd.nz_cr[a][k] if sd.nz_cr[a] else 0

    g_avail = u8(sd.mb_avail, n_mb)
    g_intra = u8(sd.mb_intra, n_mb)
    g_slice = i32(sd.mb_slice, n_mb)
    g_qp = u8(sd.mb_qp, n_mb)
    g_tr8 = u8(sd.mb_tr8, n_mb)
    g_i16 = u8(sd.mb_is_i16, n_mb)
    g_skip = u8(sd.mb_skip, n_mb)
    g_dir = u8(getattr(sd, "mb_direct", [0] * n_mb), n_mb)
    mvx = i32(sd.mvx4, n4)
    mvy = i32(sd.mvy4, n4)
    rf0 = i32(sd.refi4, n4)
    mvx1 = i32(getattr(sd, "mvx4_l1", [0] * n4), n4)
    mvy1 = i32(getattr(sd, "mvy4_l1", [0] * n4), n4)
    rf1 = i32(getattr(sd, "refi4_l1", [-1] * n4), n4)
    dec4 = u8(sd.dec4, n4)
    dir4 = u8(getattr(sd, "direct4", [0] * n4), n4)
    gp = [g_avail, g_intra, g_slice, g_qp, g_tr8, g_i16, g_skip, g_dir,
          nzl, nzcb, nzcr, i4m, mvx, mvy, rf0, mvx1, mvy1, rf1, dec4, dir4]

    head = [br.data, len(br.data), br.pos,
            sd.mbW, sd.mbH, sd.W4, sh.stype, sd.qp, sd.cur_slice, mb_addr,
            max(len(sd.list0) if sd.list0 else 1, 1),
            max(len(sd.list1) if sd.list1 else 1, 1),
            1 if sd.pps.transform_8x8_mode else 0,
            1 if sd.pps.constrained_intra else 0]
    # СБОРКА КАДРА В ЯДРЕ: плоскости текущего кадра и опорные картинки
    # передаются буферами, без копии.
    pic = sd.pic
    refs = [r.pic for r in (sd.list0 or []) if getattr(r, "pic", None) is not None]
    n0 = len(refs)
    p0 = (([rp.Y for rp in refs], [rp.Cb for rp in refs], [rp.Cr for rp in refs])
          if n0 else (None, None, None))
    # ЯВНЫЕ веса предсказания: берутся ПО ИНДЕКСУ ОПОРЫ. Без них поток
    # со взвешиванием собирается неверно, а нейтральными они бывают
    # далеко не всегда.
    ew0, ew0n, lwd, cwd = _core_weights(getattr(sd, "wp", None), n0)
    recon_on = (pic.Y, pic.Cb, pic.Cr, pic.cw, pic.ch,
                n0, p0[0], p0[1], p0[2],
                sd.pps.chroma_qp_offset, sd.pps.second_chroma_qp_offset,
                ew0, ew0n, lwd, cwd,
                *_native_scaling(sd))

    dl = _cell_size()
    pl = _cell_size()
    cl = _cell_size()
    mbc = _array("I", [0])
    # Буферы ответа — ТЕКУЩИМ состоянием существа: если ядро на каком-то
    # выходе не напишет состояние, существо пройдёт насквозь, а не умрёт
    # от ноля в буфере (вторая линия; первая — ядро пишет всегда).
    so = _array("q", [_i64(sd.h.serotonin)])
    co = _array("q", [_i64(sd.h.cortisol)])
    core = sd.core
    s0 = _core_enter(sd.h, "parse-cavlc-native")
    rc = core.h264_parse_slice_cavlc(
        *head, *gp,
        None, 0, dl, None, 0, pl, None, 0, cl,
        mbc,
        s0[0], s0[1],
        _i64(sd.h.cortisol_ceiling), int(sd.mb_tax),
        so, co,
        *recon_on)
    # Первая фаза — только оценка размеров (ядро не разбирает): существо
    # проходит насквозь. Через границу — как и все вызовы: правила в одном месте.
    if _core_leave(sd, s0, so, co, rc, "parse-cavlc-native"):
        return None

    # Буферы ответа ядра — кортизол ДО выделения (для заявленного кадра
    # 16k x 16k это ~1.8 ГБ). Отпускаются на ЛЮБОМ выходе — try/finally.
    cl_cap = max(cl[0], sd.mbW * sd.mbH * _COEFF_INTS_PER_MB_MAX)
    _core_nb = 4 * (dl[0] + pl[0] + cl_cap)
    sd.h.charge(_core_nb, "core-out-buffers")
    try:
        desc = _array("i", bytes(4 * dl[0]))
        parts = _array("i", bytes(4 * pl[0]))
        # Предел стандарта, а не оценка ядра — см. пояснение в разборе CABAC.
        coeff = _array("i", bytes(4 * cl_cap))
        dl2 = _cell_size(dl[0])
        pl2 = _cell_size(pl[0])
        cl2 = _cell_size(cl_cap)
        s0 = _core_enter(sd.h, "parse-cavlc-native")
        rc = core.h264_parse_slice_cavlc(
            *head, *gp,
            desc, dl[0], dl2,
            parts, pl[0], pl2,
            coeff, cl_cap, cl2,
            mbc,
            s0[0], s0[1],
            _i64(sd.h.cortisol_ceiling), int(sd.mb_tax),
            so, co,
            *recon_on)
        if _core_leave(sd, s0, so, co, rc, "parse-cavlc-native"):
            return None

        # вернуть сетки в декодер
        def back8(dst, src, n):
            b = bytes(memoryview(src).cast("B")[:n])
            if isinstance(dst, bytearray):
                dst[:n] = b
            else:
                dst[:n] = list(b)

        def back32(dst, src, n):
            a = _array("i")
            a.frombytes(bytes(memoryview(src).cast("B")[:4 * n]))
            dst[:n] = a.tolist() if not isinstance(dst, _array_i) else a

        back8(sd.mb_avail, g_avail, n_mb)
        back8(sd.mb_intra, g_intra, n_mb)
        back32(sd.mb_slice, g_slice, n_mb)
        back8(sd.mb_qp, g_qp, n_mb)
        back8(sd.mb_tr8, g_tr8, n_mb)
        back8(sd.mb_is_i16, g_i16, n_mb)
        back8(sd.mb_skip, g_skip, n_mb)
        sd.mb_ddf[:n_mb] = [ddf0] * n_mb
        sd.mb_ao[:n_mb] = [ao0] * n_mb
        sd.mb_bo[:n_mb] = [bo0] * n_mb
        back32(sd.mvx4, mvx, n4)
        back32(sd.mvy4, mvy, n4)
        back32(sd.refi4, rf0, n4)
        back8(sd.dec4, dec4, n4)
        for a in range(n_mb):
            modes = [i4m[a * 16 + k] for k in range(16)]
            sd.i4modes[a] = None if modes[0] < 0 else modes
            sd.nz_luma[a] = [nzl[a * 16 + k] for k in range(16)]
            sd.nz_cb[a] = [nzcb[a * 4 + k] for k in range(4)]
            sd.nz_cr[a] = [nzcr[a * 4 + k] for k in range(4)]

        def _uid(refidx, list1):
            lst = sd.list1 if list1 else sd.list0
            r = _get_ref(lst, refidx, "l1" if list1 else "l0")
            return r.uid if r is not None else -1

        _tag = {2: "ic", 0: "pc", 1: "bc"}.get(sh.stype, "ic")
        parsed = _NB.build_mb_list(desc, parts, coeff, mbc[0],
                                   ZIGZAG4, _BLK4_INV, _MBData, ref_uid=_uid,
                                   tag=_tag)
    finally:
        sd.h.release(_core_nb)          # буферы ответа отпущены
    # Ядро собрало кадр само, и фаза 2 Python не вызывается — поля всё равно
    # обязаны попасть в fm.
    for _kind, _m in parsed:
        _commit_from(sd, _kind, _m)
    for kind, m in parsed:
        if hasattr(m, "qp"):
            sd.qp = m.qp
        if m.is_intra:
            sd.mb_qp[sd.mb_addr(m.mx, m.my)] = sd.qp
            _mark_intra_mb(sd, m.mx, m.my)
        else:
            if m.parts:
                for (px, py, pw, ph, ri, uid, mvx_, mvy_) in m.parts:
                    for yy in range(py >> 2, (py + ph) >> 2):
                        row = (m.my * 4 + yy) * sd.W4 + m.mx * 4
                        for xx in range(px >> 2, (px + pw) >> 2):
                            sd.refid4[row + xx] = uid
            _finish_inter_mb(sd, m.mx, m.my)
    return mb_addr + mbc[0]



# ═══ ПАЧКИ АТОМОВ ═══════════════════════════
# Работа произвольного размера режется на пачки ФИКСИРОВАННОГО размера — строка
# макроблоков. Плата — одна на пачку и СНАРУЖИ горячего цикла: одно списание и
# один шаг упорства на строку (упорство — на крупной операции, не на атоме).
# Внутри цикла — сравнение двух локальных чисел на макроблок, ни одного вызова
# существа. Платится сразу за разбор И сборку с худшей компенсацией (двунаправленное
# предсказание всего макроблока: яркость + цветность) — страх ДО действия
#, грубо и в сторону опасности; сборка в воркерах волны этим уже
# оплачена родителем. Раньше: ~12 600 вызовов существа на кадр 1080p.
_MC_WORST = 2 * (256 + 128)              # точек компенсации на макроблок в худшем случае

# Цена процесса-воркера в кортизоле: интерпретатор со своими модулями — десятки
# мегабайт. Грубо и в сторону опасности. Кортизол ДО запуска: абсурдное число
# процессов (workers=10**6, тысяча строк кадра 16k) упирается в потолок само, без
# капа; 16-32 честных воркера — 0.5-1 ГБ, проходят.
_PROC_BYTES = 32 << 20


def _bill_rows(sd, last_mb, billed, total):
    """Оплатить макроблоки от billed до конца строки, содержащей last_mb.
    Возвращает новую границу оплаченного."""
    end = ((last_mb // sd.mbW) + 1) * sd.mbW
    if end > total:
        end = total
    n = end - billed
    if n > 0:
        sd.h.tax(n, _mb_row_rate(sd), "mb-row")
    return end


def _mb_row_rate(sd):
    """Ставка за макроблок пачки: разбор + сборка с худшей компенсацией."""
    return 2 * sd.mb_tax + _MC_WORST * sd.limits.px_tax


# ═══ ГРАНИЦА С ЯДРОМ: правила защиты на переходе ═══════════════════════════
# Граница Python <-> Rust — такое же место для правил защиты, как любое другое. Там состояние копируется, и
# любая неаккуратность — тихий возврат или тихая склейка. Все вызовы ядра
# проходят через эти две функции — правила в ОДНОМ месте, не в пяти копиях.
# Коды ядра: -3 — поток не сошёлся (CABAC); -301..-312 — то же в CAVLC с номером
# места разбора; -305 — ЕДИНСТВЕННОЕ «не умею» (PCM в CAVLC). Прежний мост мешал
# их все в один тихий откат — и прятал -305 от регрессии.
_CORE_CANNOT = {-305}


_I64_MAX = (1 << 63) - 1


def _i64(v):
    """Гормон для ядра: 64-битное целое. Существо-мост хозяина может нести
    запас больше 2**63 — ядру уходит потолок, разница остаётся в Python."""
    v = int(v)
    return _I64_MAX if v > _I64_MAX else v


def _core_enter(h, where):
    """Мёртвое существо в ядро не пускается (у ядра смерть — «< 0», у Python —
    «<= 0»: существо с нулём прошло бы в ядро живым). Возвращает гормоны,
    с которыми ядро вошло: (серотонин, кортизол)."""
    if h.serotonin <= 0:
        raise SerotoninBurnout(where, h.op)
    return _i64(h.serotonin), _i64(h.cortisol)


def _core_leave(sd, s0, so, co, rc, where):
    """Состояние из ядра — ВСЕГДА и ДО разбора кода: работа, сделанная до
    ошибки, оплачена. Серотонин принимается, только если не вырос — «только
    вниз» на границе; иначе ошибка ядра, а не тихая накачка.

    Ядро возвращает остаток, а не трату. Трата считается здесь и проходит через
    обычные списания существа: серотонин — _bleed, кортизол — charge / release.
    Так существо-мост хозяина видит цену работы ядра там же, где и цену работы
    Python.

    Возвращает True, если слайс надо отдать Python; паника существа —
    различимым исключением; прочие коды — ошибка ядра.

    Откаты считаются в sd.stats (если вызывающий дал словарь): «core_unsupported»
    — задуманное «не умею», «core_fallbacks» — поток не сошёлся в ядре; на
    корректном потоке второй счётчик обязан оставаться нулём."""
    h = sd.h
    s_in, c_in = s0
    s_new = int(so[0])
    if s_new > s_in:
        raise NativeCoreError("%s: core returned serotonin %d above input %d"
                              % (where, s_new, s_in))
    c_new = int(co[0])
    if c_new < 0:
        c_new = 0
    if c_new > c_in:
        h.charge(c_new - c_in, where)         # потолок выше — ядро уже упёрлось бы
    elif c_new < c_in:
        h.release(c_in - c_new)
    h._bleed(s_in - s_new, where)             # трата ядра — каплей с проверкой
    if rc == 0:
        return False
    if rc == -100:
        raise SerotoninBurnout(where, h.op)
    if rc == -101:
        raise CortisolBurnout(where, h.cortisol, int(h.cortisol_ceiling), h.op)
    stats = sd.stats
    if rc in _CORE_CANNOT:
        if stats is not None:
            stats["core_unsupported"] = stats.get("core_unsupported", 0) + 1
        return True
    if rc == -3 or -399 <= rc <= -301:
        # Поток не сошёлся с синтаксисом в ядре. Python — источник истины — решит
        # сам и выдаст точную ошибку.
        if stats is not None:
            stats["core_fallbacks"] = stats.get("core_fallbacks", 0) + 1
        return True
    raise NativeCoreError("%s: native core returned code %d" % (where, rc), rc)


def _native_scaling(sd):
    """Матрицы квантования для ядра: (указатель, длина) или (None, 0).

    Берутся ТЕ ЖЕ таблицы LevelScale, что использует Python-путь (sd.ls4,
    sd.ls8), — оба пути гарантированно работают с одними числами. Порядок:
    6 списков 4x4 (Intra Y, Cb, Cr, Inter Y, Cb, Cr) x 6 значений qp%6 x 16,
    затем 2 списка 8x8 (Intra Y, Inter Y) x 6 x 64 — ровно 1344 числа.
    Строится один раз на кадр и держится на sd, пока жив буфер.
    """
    if sd.ls4 is None and sd.ls8 is None:
        return (None, 0)
    arr = getattr(sd, "_native_scaling_arr", None)
    if arr is None:
        l4 = sd.ls4 if sd.ls4 is not None else [_LEVELSCALE4] * 6
        l8 = sd.ls8 if sd.ls8 is not None else [_LEVELSCALE8] * 2
        vals = [v for lst in l4 for row in lst for v in row] + \
               [v for lst in l8 for row in lst for v in row]
        if len(vals) != 1344:
            raise DecodeError("scaling tables have %d values, expected 1344" % len(vals))
        arr = _array("i", vals)
        sd._native_scaling_arr = arr
    return (arr, 1344)


def _parse_slice_native(sd, br, sh, mb_addr, total, ddf0, ao0, bo0, slice_type):
    """Разбор слайса нативным ядром. Возвращает новый mb_addr либо None.

    Сетки соседей передаются ИЗМЕНЯЕМЫМИ: ядро их читает (предсказание) и
    пополняет (свой макроблок), а после возврата Python продолжает с ними работать.
    """
    from . import native_mbbuild as _NB
    n_mb = sd.mbW * sd.mbH
    n4 = sd.W4 * ((sd.pic.h + 3) // 4)

    # Перекладывание сеток — МАССОВЫМИ операциями, а не поэлементно.
    # На кадр это 1200 макроблоков и 19200 блоков 4x4 на каждый слайс: поэлементный
    # цикл здесь съедал бы больше времени, чем сам разбор в ядре (замер: 50 мс
    # накладных против 1.4 мс работы).
    u8 = _core_u8
    i32 = _core_i32

    # плоские сетки коэффициентов: у Python они списками на макроблок
    nzl = bytearray(n_mb * 16)
    nzcb = bytearray(n_mb * 4)
    nzcr = bytearray(n_mb * 4)
    i4m = _array("b", bytes(n_mb * 16))
    for a in range(n_mb):
        modes = sd.i4modes[a] if a < len(sd.i4modes) else None
        for k in range(16):
            i4m[a * 16 + k] = modes[k] if modes else -1

    g_avail = u8(sd.mb_avail, n_mb)
    g_intra = u8(sd.mb_intra, n_mb)
    g_slice = i32(sd.mb_slice, n_mb)
    g_qp = u8(sd.mb_qp, n_mb)
    g_tr8 = u8(sd.mb_tr8, n_mb)
    g_i16 = u8(sd.mb_is_i16, n_mb)
    g_skip = u8(sd.mb_skip, n_mb)
    g_dir = u8(getattr(sd, "mb_direct", [0] * n_mb), n_mb)
    mvx = i32(sd.mvx4, n4); mvy = i32(sd.mvy4, n4); rf0 = i32(sd.refi4, n4)
    mvx1 = i32(getattr(sd, "mvx4_l1", [0] * n4), n4)
    mvy1 = i32(getattr(sd, "mvy4_l1", [0] * n4), n4)
    rf1 = i32(getattr(sd, "refi4_l1", [-1] * n4), n4)
    dec4 = u8(sd.dec4, n4)
    dir4 = u8(getattr(sd, "direct4", [0] * n4), n4)

    grids = [g_avail, g_intra, g_slice, g_qp, g_tr8, g_i16, g_skip, g_dir,
             nzl, nzcb, nzcr, i4m, mvx, mvy, rf0, mvx1, mvy1, rf1, dec4, dir4]
    gp = grids

    # СОВМЕЩЁННАЯ картинка — кадр, на который смотрит второй список опор.
    # Её движение нужно для признака нулевого совмещённого блока в прямом
    # предсказании. Ядро само её достать не может: буфером кадров владеет Python.
    col = sd.list1[0] if getattr(sd, "list1", None) else None
    cvalid = 0
    c_r0 = c_x0 = c_y0 = None
    c_has1 = 0
    c_r1 = c_x1 = c_y1 = None
    # Временной режим прямого предсказания: совмещённый кадр нужен ВСЕГДА (как в
    # Python-пути); краткосрочность требует лишь признак нулевого совмещённого
    # блока пространственного режима.
    temporal_mode = (slice_type == 1 and not getattr(sh, "direct_spatial", 1))
    if (col is not None and getattr(col, "pic", None) is not None
            and getattr(col.pic, "col_refL0", None) is not None
            and (temporal_mode or not getattr(col, "lt", False))):
        cpic = col.pic
        cvalid = 1
        c_r0 = i32(cpic.col_refL0, n4)
        c_x0 = i32(cpic.col_mvL0[0], n4) if cpic.col_mvL0 else i32([0] * n4, n4)
        c_y0 = i32(cpic.col_mvL0[1], n4) if cpic.col_mvL0 else i32([0] * n4, n4)
        if getattr(cpic, "col_refL1", None) is not None:
            c_has1 = 1
            c_r1 = i32(cpic.col_refL1, n4)
            c_x1 = i32(cpic.col_mvL1[0], n4) if cpic.col_mvL1 else i32([0] * n4, n4)
            c_y1 = i32(cpic.col_mvL1[1], n4) if cpic.col_mvL1 else i32([0] * n4, n4)
    # Данные временного режима для ядра: POC текущего, совмещённого, опор L0 и
    # их долгосрочность; POC опор совмещённого кадра по блокам 4x4.
    tmp_args = (None, 0, None)
    if temporal_mode and cvalid:
        l0 = sd.list0 or []
        tvals = ([sd.pic.poc, col.pic.poc, len(l0)]
                 + [(r.pic.poc if getattr(r, "pic", None) is not None else 0) for r in l0]
                 + [(1 if getattr(r, "lt", False) else 0) for r in l0])
        t_arr = _array("i", tvals)
        rp = col.pic.col_refpocL0 or [col.pic.poc] * n4
        tmp_args = (t_arr, len(tvals), i32(rp, n4))
    cp = [cvalid, c_r0, c_x0, c_y0, c_has1, c_r1, c_x1, c_y1]

    # СБОРКА КАДРА В ЯДРЕ: плоскости текущего кадра и опорные картинки
    # передаются буферами, без копии.
    pic = sd.pic

    def _mk_refs(lst):
        rps = [r.pic for r in (lst or []) if getattr(r, "pic", None) is not None]
        if not rps:
            return 0, None, None, None
        return (len(rps), [rp.Y for rp in rps], [rp.Cb for rp in rps],
                [rp.Cr for rp in rps])

    n0, a0y, a0cb, a0cr = _mk_refs(sd.list0)
    n1, a1y, a1cb, a1cr = _mk_refs(sd.list1)
    # Таблица НЕЯВНЫХ весов: по паре чисел на каждую пару опор.
    # Веса зависят от временных расстояний между кадрами — ядро их
    # вычислить не может, буфер кадров ему недоступен.
    iw = None
    iw_len = 0
    if getattr(sd.pps, "weighted_bipred_idc", 0) == 2 and n0 and n1:
        vals = []
        l0ok = [r for r in (sd.list0 or []) if getattr(r, "pic", None)]
        l1ok = [r for r in (sd.list1 or []) if getattr(r, "pic", None)]
        for r0 in l0ok:
            for r1 in l1ok:
                w = _implicit_weights(sd, sd.pic.poc, r0, r1)
                vals.extend([w[0], w[1]] if w else [32, 32])
        if vals:
            iw = _array("i", vals)
            iw_len = len(vals)
    # ЯВНЫЕ веса предсказания. Берутся ПО ИНДЕКСУ ОПОРЫ: две записи списка
    # могут указывать на одну картинку, но иметь разные веса.
    _wp = getattr(sd, "wp", None)
    ew0, ew0n, lwd, cwd = _core_weights(_wp, n0)
    ew1, ew1n, _, _ = _core_weights(getattr(sd, "wp1", None) or _wp, n1)

    recon_args = (pic.Y, pic.Cb, pic.Cr, pic.cw, pic.ch,
                  n0, a0y, a0cb, a0cr, n1, a1y, a1cb, a1cr,
                  sd.pps.chroma_qp_offset, sd.pps.second_chroma_qp_offset,
                  iw, iw_len, ew0, ew0n, ew1, ew1n, lwd, cwd,
                  *_native_scaling(sd))

    # фаза 1: размеры
    dl = _cell_size(); pl = _cell_size(); cl = _cell_size()
    mbc = _array("I", [0])
    # насквозь, если ядро на каком-то выходе не напишет состояние (вторая линия)
    so = _array("q", [_i64(sd.h.serotonin)]); co = _array("q", [_i64(sd.h.cortisol)])
    core = sd.core
    idc = getattr(sh, "cabac_init_idc", 0) or 0
    args_head = [br.data, len(br.data), br.pos // 8,
                 sd.mbW, sd.mbH, sd.W4, slice_type, idc, sd.qp,
                 sd.cur_slice, mb_addr,
                 max(len(sd.list0) if sd.list0 else 1, 1),
                 max(len(sd.list1) if sd.list1 else 1, 1),
                 1 if sd.pps.transform_8x8_mode else 0,
                 1 if sd.pps.constrained_intra else 0]
    s0 = _core_enter(sd.h, "parse-native")
    rc = core.h264_parse_slice_cabac(
        *args_head, *gp, *cp,
        None, 0, dl, None, 0, pl, None, 0, cl,
        mbc,
        s0[0], s0[1],
        _i64(sd.h.cortisol_ceiling), int(sd.mb_tax),
        so, co,
        *_RECON_OFF, *tmp_args)
    # Первая фаза — только оценка размеров (ядро не разбирает): существо
    # проходит насквозь. Через границу — как и все вызовы: правила в одном месте.
    if _core_leave(sd, s0, so, co, rc, "parse-native"):
        return None

    # БУФЕР КОЭФФИЦИЕНТОВ — ПО ПРЕДЕЛУ СТАНДАРТА, а не по оценке ядра.
    #
    # Ядро оценивает «16 блоков на макроблок». Это типичный случай, а не предел:
    # на клипах x264 в среднем 1.3 блока, на эталонной батарее JM (высокий
    # битрейт) — 19 в среднем и 26 в максимуме. Буфер переполнялся на первом
    # же кадре, ядро возвращало «неверные аргументы», и декодер падал вместо
    # того, чтобы уступить работу Python. Та же ошибка, что с «4 партициями».
    #
    # Предел на макроблок (формат записи: номер + длина + значения):
    #   яркость     max(16 x (2+16), 4 x (2+64)) = 288
    #   пост. ярк.  2 + 16                        =  18
    #   пост. цв.   2 x (2+4)                     =  12
    #   перем. цв.  8 x (2+16)                    = 144
    #   итого                                       462
    cl_cap = max(cl[0], sd.mbW * sd.mbH * _COEFF_INTS_PER_MB_MAX)
    # Буферы ответа ядра — кортизол ДО выделения (для заявленного кадра
    # 16k x 16k это ~1.8 ГБ). Отпускаются на ЛЮБОМ выходе — try/finally.
    _core_nb = 4 * (dl[0] + pl[0] + cl_cap)
    sd.h.charge(_core_nb, "core-out-buffers")
    try:
        desc = _array("i", bytes(4 * dl[0]))
        parts = _array("i", bytes(4 * pl[0]))
        coeff = _array("i", bytes(4 * cl_cap))
        dl2 = _cell_size(dl[0]); pl2 = _cell_size(pl[0]); cl2 = _cell_size(cl_cap)
        s0 = _core_enter(sd.h, "parse-native")      # вход — перед КАЖДЫМ вызовом
        rc = core.h264_parse_slice_cabac(
            *args_head, *gp, *cp,
            desc, dl[0], dl2,
            parts, pl[0], pl2,
            coeff, cl_cap, cl2,
            mbc,
            s0[0], s0[1],
            _i64(sd.h.cortisol_ceiling), int(sd.mb_tax),
            so, co,
            *recon_args, *tmp_args)
        if _core_leave(sd, s0, so, co, rc, "parse-native"):
            return None                       # ядро не смогло — отдаём Python (счётчик)

        # PCM-МАКРОБЛОК В СЛАЙСЕ — результат ядра отбрасывается целиком.
        #
        # Встретив PCM, ядро (путь CABAC) только помечает макроблок и продолжает
        # разбор, не прочитав 384 байта сырых пикселей и не переинициализировав
        # арифметический декодер (9.3.1.2). Всё после PCM разобрано с неверного
        # места потока. Сверка с эталоном JM (клип pcm) это показала.
        #
        # Проверка стоит ДО возврата сеток в декодер, поэтому отброшенный результат
        # следов не оставляет; Python-путь (сверен с JM на PCM) разбирает слайс с
        # начала и перезаписывает каждый его макроблок. PCM редок — по скорости это
        # ничего не стоит. Правильная починка — в самом ядре, как уже сделано в его
        # пути CAVLC, который на PCM отказывается сам.
        _D = _NB.DESC_STRIDE
        for _i in range(mbc[0]):
            if desc[_i * _D + _NB.D_IS_PCM]:
                return None

        # вернуть сетки обратно в декодер — массово
        def back8(dst, src, n):
            b = bytes(memoryview(src).cast("B")[:n])
            if isinstance(dst, bytearray):
                dst[:n] = b
            else:
                dst[:n] = list(b)

        def back32(dst, src, n):
            a = _array("i")
            a.frombytes(bytes(memoryview(src).cast("B")[:4 * n]))
            dst[:n] = a.tolist() if not isinstance(dst, _array_i) else a

        back8(sd.mb_avail, g_avail, n_mb); back8(sd.mb_intra, g_intra, n_mb)
        back32(sd.mb_slice, g_slice, n_mb); back8(sd.mb_qp, g_qp, n_mb)
        back8(sd.mb_tr8, g_tr8, n_mb); back8(sd.mb_is_i16, g_i16, n_mb)
        back8(sd.mb_skip, g_skip, n_mb)
        sd.mb_ddf[:n_mb] = bytearray([ddf0]) * n_mb if isinstance(sd.mb_ddf, bytearray) \
            else [ddf0] * n_mb
        sd.mb_ao[:n_mb] = [ao0] * n_mb
        sd.mb_bo[:n_mb] = [bo0] * n_mb
        back32(sd.mvx4, mvx, n4); back32(sd.mvy4, mvy, n4); back32(sd.refi4, rf0, n4)
        back8(sd.dec4, dec4, n4)
        # ВТОРОЙ СПИСОК ОПОР и признаки прямого предсказания — нужны B-слайсам.
        # Без них B-путь видит пустое состояние и предсказание уезжает.
        if hasattr(sd, "mvx4_l1"):
            back32(sd.mvx4_l1, mvx1, n4); back32(sd.mvy4_l1, mvy1, n4)
            back32(sd.refi4_l1, rf1, n4)
        if hasattr(sd, "direct4"):
            back8(sd.direct4, dir4, n4)
        if hasattr(sd, "mb_direct"):
            back8(sd.mb_direct, g_dir, n_mb)
        # Режимы предсказания и признаки ненулевых коэффициентов: их читает СБОРКА
        # кадра (внутрикадровое предсказание) и ФИЛЬТРАЦИЯ (сила фильтра). Без них
        # описания верны, а картинка нет.
        for a in range(n_mb):
            modes = [i4m[a * 16 + k] for k in range(16)]
            sd.i4modes[a] = None if modes[0] < 0 else modes
            sd.nz_luma[a] = [nzl[a * 16 + k] for k in range(16)]
            sd.nz_cb[a] = [nzcb[a * 4 + k] for k in range(4)]
            sd.nz_cr[a] = [nzcr[a * 4 + k] for k in range(4)]

        def _uid(refidx, list1):
            lst = sd.list1 if list1 else sd.list0
            r = _get_ref(lst, refidx, 'l1' if list1 else 'l0')
            return r.uid if r is not None else -1

        # метка зависит от типа СЛАЙСА: ic для I, pc для P, bc для B
        _tag = {2: "ic", 0: "pc", 1: "bc"}.get(slice_type, "ic")
        parsed = _NB.build_mb_list(desc, parts, coeff, mbc[0],
                                   ZIGZAG4, _BLK4_INV, _MBData, ref_uid=_uid,
                                   tag=_tag)
    finally:
        sd.h.release(_core_nb)          # буферы ответа отпущены
    # Ядро собрало кадр само, и фаза 2 Python не вызывается — поля всё равно
    # обязаны попасть в fm.
    for _kind, _m in parsed:
        _commit_from(sd, _kind, _m)
    # РАЗМЕТКА СЕТОК 4x4 для фильтрации: nz4, intra4, refid4 заполняются теми же
    # функциями, что и в чистом Python-пути. Дублировать их в ядре незачем —
    # это дешёвая операция, а так гарантируется совпадение с референсом.
    for kind, m in parsed:
        # Качество слайса ведёт ЯДРО, а разметка берёт его из sd.qp. Ставим
        # значение этого макроблока перед разметкой, иначе фильтрация получит
        # качество последнего разобранного, а не своё.
        if hasattr(m, "qp"):
            sd.qp = m.qp
        if m.is_intra:
            sd.mb_qp[sd.mb_addr(m.mx, m.my)] = sd.qp
            _mark_intra_mb(sd, m.mx, m.my)
        else:
            # НОМЕРА опорных картинок по блокам 4x4: их знает только Python
            # (буфером кадров управляет он), а фильтрация по ним считает силу.
            # Ядро вернуло индексы опор и векторы, номера подставляем здесь.
            if m.parts:
                for (px, py, pw, ph, ri, uid, mvx, mvy) in m.parts:
                    for yy in range(py >> 2, (py + ph) >> 2):
                        row = (m.my * 4 + yy) * sd.W4 + m.mx * 4
                        for xx in range(px >> 2, (px + pw) >> 2):
                            sd.refid4[row + xx] = uid
            # B-макроблоки отдают партиции в другом виде (b_parts / mc_tasks),
            # и номера опорных картинок надо проставить из НИХ — по обоим спискам.
            bl = getattr(m, "b_parts", None) or getattr(m, "mc_tasks", None)
            if bl:
                for (px, py, pw, ph, pred, m0x, m0y, r0, m1x, m1y, r1) in bl:
                    u0 = _uid(r0, False) if pred in ("L0", "Bi") else -1
                    u1 = _uid(r1, True) if pred in ("L1", "Bi") else -1
                    for yy in range(py >> 2, (py + ph) >> 2):
                        row = (m.my * 4 + yy) * sd.W4 + m.mx * 4
                        for xx in range(px >> 2, (px + pw) >> 2):
                            sd.refid4[row + xx] = u0
                            if hasattr(sd, "refid4_l1"):
                                sd.refid4_l1[row + xx] = u1
            _finish_inter_mb(sd, m.mx, m.my)
    # Кадр собран ядром, но РАЗМЕТКА СЕТОК (выше по функции) всё равно нужна:
    # её читает фильтрация. Она дешёвая, а номера опорных картинок знает только
    # Python.
    return mb_addr + mbc[0]


def _decode_slice_b_cabac(sd, br, sh, mb_addr, total, ddf0, ao0, bo0):
    """B-слайс через CABAC. L0/L1/Bi предсказание. Direct — следующий шаг
    (пока B_Direct/B_Skip декодируются как заглушка нулевым вектором L0)."""
    while br.pos % 8:
        br.u1()
    if sd.core is not None and _native_parse_ok(sd, sh):
        r = _parse_slice_native(sd, br, sh, mb_addr, total, ddf0, ao0, bo0,
                                slice_type=1)
        if r is not None:
            return r
    eng = _CB._CabacEngine(br.data, br.pos // 8)
    ctx = _CB.init_contexts_P(sd.qp, sh.cabac_init_idc)   # B использует те же PB
    if not hasattr(sd, "_cabac_cmap") or sd._cabac_cmap is None:
        sd._cabac_cmap = _CB._CbfMap(sd.mbW * sd.mbH, sd.mbW)
    cmap = sd._cabac_cmap
    prev_qpd_nz = False
    # РАСЩЕПЛЕНИЕ ФАЗ (ось B): парс всех MB → реконструкция всех.
    parsed = _Collector(sd, 'bc')   # конвейер, если включён; иначе накопление
    _billed = mb_addr        # первый неоплаченный макроблок (пачки)
    while mb_addr < total:
        if mb_addr >= _billed:   # строка оплачена целиком — внутри ни одного вызова существа
            _billed = _bill_rows(sd, mb_addr, _billed, total)
        mx = mb_addr % sd.mbW
        my = mb_addr // sd.mbW
        sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
        ca, cb = _p_skip_ctx(sd, mx, my)
        if _CB.decode_mb_skip_flag_b(eng, ctx, ca, cb):
            mbd = _parse_mb_bskip_cabac(sd, mx, my)
            parsed.append(mbd)
            prev_qpd_nz = False
        else:
            mbd, prev_qpd_nz = _parse_mb_b_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz)
            parsed.append(mbd)
        mb_addr += 1
        if eng.decode_terminate():
            break
    parsed.finish()
    return mb_addr


def _decode_slice_p_cabac(sd, br, sh, mb_addr, total, ddf0, ao0, bo0):
    """P-слайс через CABAC. Каждый MB: mb_skip_flag, затем skip или mb_type_p."""
    while br.pos % 8:
        br.u1()
    if sd.core is not None and _native_parse_ok(sd, sh):
        r = _parse_slice_native(sd, br, sh, mb_addr, total, ddf0, ao0, bo0,
                                slice_type=0)
        if r is not None:
            return r
    eng = _CB._CabacEngine(br.data, br.pos // 8)
    ctx = _CB.init_contexts_P(sd.qp, sh.cabac_init_idc)
    if not hasattr(sd, "_cabac_cmap") or sd._cabac_cmap is None:
        sd._cabac_cmap = _CB._CbfMap(sd.mbW * sd.mbH, sd.mbW)
    cmap = sd._cabac_cmap
    prev_qpd_nz = False
    # КОНВЕЙЕР: макроблок уходит в реконструкцию сразу, как разобран.
    # Раньше здесь копился весь кадр, и волна стартовала после разбора —
    # воркеры простаивали всё это время.
    emit_raw, emit_state = _start_pipeline(sd)
    if emit_state[0] == "seq":
        def emit(kind, mbd):
            emit_raw((kind, mbd))
    else:
        emit = emit_raw
    _billed = mb_addr        # первый неоплаченный макроблок (пачки)
    while mb_addr < total:
        if mb_addr >= _billed:   # строка оплачена целиком — внутри ни одного вызова существа
            _billed = _bill_rows(sd, mb_addr, _billed, total)
        mx = mb_addr % sd.mbW
        my = mb_addr // sd.mbW
        sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
        ca, cb = _p_skip_ctx(sd, mx, my)
        if _CB.decode_mb_skip_flag(eng, ctx, ca, cb):
            mbd = _parse_mb_pskip_cabac(sd, mx, my)
            emit("pc", mbd)
            prev_qpd_nz = False
        else:
            mbd, prev_qpd_nz = _parse_mb_p_cabac(sd, eng, ctx, cmap, mx, my, prev_qpd_nz)
            emit("pc", mbd)
        mb_addr += 1
        if eng.decode_terminate():
            break
    _finish_pipeline(sd, emit_state)
    return mb_addr


def _decode_slice_i_cabac(sd, br, sh, mb_addr, total, ddf0, ao0, bo0):
    """Штатное ведение I-слайса через CABAC. Использует тот же br (спозиционирован
    после slice header), byte-align, движок и _decode_mb_i_cabac. Возвращает mb_addr."""
    # cabac_alignment_one_bit до байтовой границы
    while br.pos % 8:
        br.u1()
    if sd.core is not None and _native_parse_ok(sd, sh):
        r = _parse_slice_native(sd, br, sh, mb_addr, total, ddf0, ao0, bo0,
                                slice_type=2)
        if r is not None:
            return r
        # ядро не справилось (например, встретило неподдержанное разбиение) —
        # молча в Python НЕ уходим только при ошибке ядра; здесь r=None означает
        # «эта конфигурация ядру не по зубам», и это штатный отказ до начала работы
    eng = _CB._CabacEngine(br.data, br.pos // 8)
    ctx = _CB.init_contexts_I(sd.qp)
    if not hasattr(sd, "_cabac_cmap") or sd._cabac_cmap is None:
        sd._cabac_cmap = _CB._CbfMap(sd.mbW * sd.mbH, sd.mbW)
    cmap = sd._cabac_cmap
    prev_qpd_nz = False
    # РАСЩЕПЛЕНИЕ ФАЗ (ось B): парс всех MB слайса → реконструкция всех.
    # end_of_slice_flag (decode_terminate) определяет конец в фазе 1; фаза 2 идёт по
    # собранному списку. Волны пока нет.
    parsed = _Collector(sd, 'ic')   # конвейер, если включён; иначе накопление
    _billed = mb_addr        # первый неоплаченный макроблок (пачки)
    while mb_addr < total:
        if mb_addr >= _billed:   # строка оплачена целиком — внутри ни одного вызова существа
            _billed = _bill_rows(sd, mb_addr, _billed, total)
        sd.mb_ddf[mb_addr] = ddf0; sd.mb_ao[mb_addr] = ao0; sd.mb_bo[mb_addr] = bo0
        mbd, prev_qpd_nz = _parse_mb_i_cabac(
            sd, eng, ctx, cmap, mb_addr % sd.mbW, mb_addr // sd.mbW, prev_qpd_nz)
        parsed.append(mbd)
        mb_addr += 1
        if eng.decode_terminate():
            break
    parsed.finish()
    return mb_addr




def _dbk_uses_wave(sd, dbk_pool, deblock):
    """Будет ли кадр фильтровать ВОЛНА — единственное место этого решения.

    От ответа зависят две вещи: оставит ли волна сборки кадр в общей памяти
    (рассчитывая, что его заберёт волна фильтрации) и кто фильтрует. Раньше
    они решались в разных местах по разным условиям: при нативном ядре сборка
    оставляла кадр в общей памяти, а фильтровало ядро — по картинке, в которую
    кадр так и не вернулся. Все B-кадры CAVLC выходили пустыми, а P-кадры,
    опиравшиеся на них, — искажёнными. Старая регрессия не гоняла сочетание
    «нативное ядро + волна» и не видела этого.
    """
    return deblock and sd.core is None and dbk_pool[0] is not None


def _deblock_frame_native(sd):
    """Деблокинг кадра нативным ядром. Референс — `_deblock_frame`, он остаётся навсегда.

    Вегетативка проходит НАСКВОЗЬ (требование протокола, раздел 0.1): ядро получает
    остаток упорства и уровень памяти, окучивает их между строками макроблоков и
    возвращает новое состояние. При исчерпании возвращает -100/-101, и мы поднимаем
    те же исключения, что и чистый Python, — вызывающий разницы не замечает.
    """
    h = sd.h
    h.touch("deblock")                   # вход в крупную операцию — как в референсе
    pic = sd.pic
    n_mb = sd.mbW * sd.mbH
    n4 = len(sd.nz4)

    _i32 = _core_i32
    _u8 = _core_u8

    avail = _u8(sd.mb_avail, n_mb); ddf = _u8(sd.mb_ddf, n_mb)
    qp = _u8(sd.mb_qp, n_mb); tr8 = _u8(sd.mb_tr8, n_mb)
    ao = _i32(sd.mb_ao, n_mb); bo = _i32(sd.mb_bo, n_mb); sl = _i32(sd.mb_slice, n_mb)
    nz = _u8(sd.nz4, n4); intra = _u8(sd.intra4, n4)
    mvx = _i32(sd.mvx4, n4); mvy = _i32(sd.mvy4, n4); rid = _i32(sd.refid4, n4)
    empty = [-1] * n4
    mvx1 = _i32(getattr(sd, "mvx4_l1", empty), n4)
    mvy1 = _i32(getattr(sd, "mvy4_l1", empty), n4)
    rid1 = _i32(getattr(sd, "refid4_l1", empty), n4)

    sero_out = _array("q", [_i64(h.serotonin)])   # насквозь, если ядро не напишет
    cort_out = _array("q", [_i64(h.cortisol)])
    s0 = _core_enter(h, "deblock-native")
    # плоскости меняются НА МЕСТЕ — отдаются без копии
    rc = sd.core.h264_deblock_frame(
        pic.Y, len(pic.Y), pic.Cb, len(pic.Cb), pic.Cr, len(pic.Cr),
        pic.w, pic.h, pic.cw, pic.ch,
        sd.mbW, sd.mbH, sd.W4,
        avail, ddf, qp, tr8, ao, bo, sl,
        nz, intra, mvx, mvy, rid, mvx1, mvy1, rid1, n4,
        1 if getattr(sd, "_is_b_slice", False) else 0,
        sd.pps.chroma_qp_offset, sd.pps.second_chroma_qp_offset,
        s0[0], s0[1], _i64(h.cortisol_ceiling),
        int(sd.limits.deblock_tax),
        sero_out, cort_out)

    # состояние возвращается всегда, даже при срыве защиты
    if _core_leave(sd, s0, sero_out, cort_out, rc, "deblock-native"):
        # У фильтрации отката нет: «не смогло» здесь — ошибка ядра.
        raise NativeCoreError("deblock-native: core refused (code %d)" % rc, rc)


# ═══ НАТИВНОЕ ЯДРО: описание для двери хоста ════════════════════════════════
# Ядро грузит дверь хоста (host.native_core); здесь — только имя, версия ABI и
# сигнатуры функций данными. Нет ядра — работа идёт на чистом Python, результат
# тот же.
#
# Версии ABI: 2 — матрицы квантования передаются ядру (таблицы LevelScale в конце
# обеих точек разбора слайса); 3 — временное прямое предсказание: POC
# передаются ядру (точка разбора CABAC); 4 — перевод кадра в RGB / BGR.
_NATIVE_ABI = 4
# Хвост параметров, означающий «сборку не делать, только разобрать»:
# нулевые плоскости кадра, нет опорных картинок.
_RECON_OFF = (None, None, None, 0, 0, 0, None, None, None, 0, None, None, None,
              0, 0, None, 0, None, 0, None, 0, 0, 0,
              None, 0)                              # матрицы квантования: нет
_P = "ptr"
_NATIVE_FUNCTIONS = {
    # деблокинг кадра целиком: кадр меняется на месте, вегетативка проходит насквозь
    "h264_deblock_frame": ("i32", (
        _P, "size", _P, "size", _P, "size",           # яркость, Cb, Cr
        "u32", "u32", "u32", "u32",                   # w h cw ch
        "u32", "u32", "u32",                          # mb_w mb_h w4
        _P, _P, _P, _P,                               # avail ddf qp tr8
        _P, _P, _P,                                   # ao bo slice
        _P, _P,                                       # nz4 intra4
        _P, _P, _P,                                   # mv/ref список 0
        _P, _P, _P,                                   # mv/ref список 1
        "size",                                       # длина сетки
        "i32", "i32", "i32",                          # B-кадр, смещения
        "i64", "i64", "i64", "i64",                   # вегетативка на вход
        _P, _P)),                                     # вегетативка на выход
    # разбор слайса CAVLC: своя точка входа, позиция в БИТАХ. Отдельный вызов, а
    # не флаг: у CAVLC нет параметров арифметического декодера, и конец слайса
    # определяется иначе.
    "h264_parse_slice_cavlc": ("i32", (
        (_P, "size", "size")                          # поток
        + ("u32",) * 3                                # геометрия
        + ("i32",) * 3                                # тип, качество, слайс
        + ("u32",)                                    # старт
        + ("i32",) * 4                                # опоры и флаги
        + (_P,) * 20                                  # сетки
        + (_P, "size", _P) * 3                        # описания, части, коэффициенты
        + (_P,)                                       # число макроблоков
        + ("i64",) * 4
        + (_P,) * 2
        + (_P,) * 3 + ("u32",) * 2                    # плоскости кадра
        + ("u32",) + (_P,) * 3                        # опорные картинки
        + ("i32",) * 2                                # смещения качества
        + (_P, "size")                                # таблица весов
        + ("i32",) * 2                                # масштабы весов
        + (_P, "size"))),                             # матрицы квантования
    # разбор слайса CABAC: двухфазный вызов, сетки соседей изменяемые
    "h264_parse_slice_cabac": ("i32", (
        (_P, "size", "size",                          # поток
         "u32", "u32", "u32",                         # геометрия
         "i32", "i32", "i32",                         # тип, idc, качество
         "i32", "u32",                                # номер слайса, старт
         "i32", "i32",                                # опоры
         "i32", "i32")                                # флаги
        + (_P,) * 20                                  # сетки
        + ("i32",) + (_P,) * 3                        # совмещённая, список 0
        + ("i32",) + (_P,) * 3                        # совмещённая, список 1
        + (_P, "size", _P) * 3
        + (_P,)                                       # число макроблоков
        + ("i64",) * 4
        + (_P,) * 2
        # сборка кадра: плоскости и опорные картинки. Нулевые указатели
        # означают «только разбор».
        + (_P,) * 3 + ("u32",) * 2
        + ("u32",) + (_P,) * 3
        + ("u32",) + (_P,) * 3
        + ("i32",) * 2
        + (_P, "size")                                # таблица неявных весов
        + (_P, "size") * 2                            # таблицы явных весов
        + ("i32",) * 2                                # масштабы
        + (_P, "size")                                # матрицы квантования
        + (_P, "size", _P))),                         # временное прямое
    # перевод видимой части кадра в RGB / BGR (mv_color)
    "h264_yuv_to_rgb": ("i32", (
        _P, "size", _P, "size", _P, "size",           # Y, Cb, Cr
        "size", "size",                               # шаги строк
        "size", "size", "size", "size",               # x0 y0 w h
        "u32", "u32", "u32",                          # BT.709, полный диапазон, порядок
        _P, "size")),                                 # выход
}
del _P

BACKENDS = ("auto", "python", "native")


def native_core(backend="auto"):
    """Ядро для режима backend: 'auto' — от двери, если она его даёт; 'python' —
    без ядра; 'native' — только ядро, нет его — NativeCoreError."""
    if backend not in BACKENDS:
        raise _MvArgumentError("backend must be one of %r, got %r" % (BACKENDS, backend))
    if backend == "python":
        return None
    core = get_host().native_core("h264dec", _NATIVE_ABI, _NATIVE_FUNCTIONS)
    if core is None and backend == "native":
        raise NativeCoreError("backend='native', but the host provides no native core "
                              "(disabled, missing binary or ABI mismatch)")
    return core


def _cell_size(v=0):
    """Ячейка size_t для ответа ядра (целевые платформы — 64-битные)."""
    return _array("Q", [v])


def _core_u8(seq, n):
    """Сетка байтов длиной n — копия для ядра."""
    b = bytearray(seq[:n])
    if len(b) < n:
        b += bytes(n - len(b))
    return b


def _core_i32(seq, n):
    """Сетка 32-битных целых длиной n — копия для ядра."""
    a = _array("i", seq[:n])
    if len(a) < n:
        a.frombytes(bytes(4 * (n - len(a))))
    return a


def _core_weights(wp, n):
    """Таблица явных весов предсказания для ядра: (буфер, длина, lwd, cwd)."""
    if not wp or not n:
        return None, 0, 0, 0
    lwd, lw, lo, cwd, cwv, co = wp
    vals = []
    for i in range(n):
        if i >= len(lw):
            vals.extend([(1 << lwd) if lwd else 1, 0] * 3)
            continue
        vals.extend([lw[i], lo[i], cwv[i][0], co[i][0], cwv[i][1], co[i][1]])
    return _array("i", vals), len(vals), lwd, cwd

__all__.append("native_core")
