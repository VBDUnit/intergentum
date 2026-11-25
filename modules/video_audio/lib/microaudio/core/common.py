# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фундамент: семейство исключений, вегетативная система (Homeostasis, Limits), дорожки и звук."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import array


class AudioError(Exception):
    """Базовое. Любой кривой вход → одно из производных, НИКОГДА голый
    IndexError/struct.error/MemoryError/зависание."""


class MalformedError(AudioError):
    """Структура файла битая/не соответствует формату (вкл. обрезанный вход,
    отрицательные/переполненные длины, недозаявленный объём)."""


class UnsupportedError(AudioError):
    """Формат/подвид валиден как понятие, но не реализован."""


class LimitExceededError(AudioError):
    """Вегетативное истощение: операция запросила больше, чем зверь готов вынести.
    Это НЕ «битый файл» (см. MalformedError) -- это срабатывание защиты (бомба либо
    непомерная работа). Несёт .hormone ('serotonin'|'cortisol') и .op (имя операции),
    чтобы вызывающий различал ситуации: serotonin -- зациклили/перемололи/гигантский
    размер; cortisol -- бомба памяти. Отличать от MalformedError = бомба vs кривой файл."""

    def __init__(self, message: str='', *, hormone: str | None=None, op: str | None=None):
        super().__init__(message)
        self.hormone = hormone
        self.op = op


class DecodeError(AudioError):
    """Общий сбой, вкл. несоответствие факта заявленному (перезаявленный объём
    = бомба)."""


class ArgumentError(AudioError, ValueError, TypeError):
    """Неверный аргумент вызова (не битый вход, а ошибка вызывающего): тип, диапазон, имя,
    несовместимый буфер. Наследует и ValueError, и TypeError -- ловится любым из них."""

INT_COST = 32

BATCH = 64

S0_DEFAULT = 20000000000   # запас серотонина: 24 ч звука стоят ~1e9 (AAC-LC ~12 ед/мс), x10 ~1e10 -- с запасом


SAMPLE_DIVISOR = 1000

OP_THRESH = 2000

OP_BASE = 1.001

OP_MAX_EXP = 32000   # 1.001^32000 ~ 7.9e13 > запас даже при calm=1000 (2e13): абсурдный номер добивает одним вызовом

BIT_SLACK = 16

MEM_BIT_SLACK = 40

GRIND_DIVISOR = 50000000   # упорство на КАДРЕ/пакете. 24ч ~1.6e7 шагов -> незаметно; x10 кусает ~20%; смерть ~x17


@dataclass
class Limits:
    """Ручки вегетативной системы для хозяина (одна операция или одно существо).

    step_budget      -- запас серотонина (шаги работы); None -- по умолчанию S0_DEFAULT x calm.
    calm             -- множитель спокойствия 0..1000: во сколько раз больше работы и памяти
                        существо готово вынести (1.0 -- по умолчанию).
    max_output_bytes -- база потолка кортизола (живая память операции); потолок = база x calm.
    mem_kill         -- при выходе памяти за потолок: False -- LimitExceededError (по умолчанию),
                        True -- SystemExit (процесс падает; включается только явно).
    """
    max_output_bytes: int = 2 * 1024 * 1024 * 1024
    step_budget: int | None = None
    calm: float = 1.0
    mem_kill: bool = False

DEFAULT = Limits()


def beast(state=None, limits: Limits=DEFAULT) -> 'Homeostasis':
    """Вернуть переданного зверя (общий на каскад) или завести нового «на доверии».
    state -- опциональный указатель на живую гормоналку (один зверь на всю задачу,
    протянут сквозь все вызовы;). Если не передали -- функция заводит своего из
    limits (одиночный вызов, усталость между вызовами не копится)."""
    if state is not None:
        return state
    return Homeostasis(limits)


class Homeostasis:
    """Один экземпляр на ОДНУ операцию. Течёт сквозь все фазы и фреймы.

    серотонин -- счётчик тиков, только вниз; ушёл в минус → LimitExceededError.
    кортизол  -- УРОВЕНЬ живой памяти; растёт на charge, падает на release;
                 в минус уходит не он, а проверка cortisol > cap при charge.
    """
    __slots__ = ('serotonin', 'cortisol', 'cortisol_peak', '_ser_cap', '_cort_cap', 'limits', 'op_counter', 'grind_counter', 'mem_kill')

    def __init__(self, limits: Limits=DEFAULT):
        self.limits = limits
        calm = getattr(limits, 'calm', 1.0)
        if calm < 0.0:
            calm = 0.0
        elif calm > 1000.0:
            calm = 1000.0
        s0 = limits.step_budget if limits.step_budget is not None else int(S0_DEFAULT * calm)
        c0 = int(limits.max_output_bytes * calm)
        self.serotonin = s0
        self._ser_cap = s0
        self.cortisol = 0
        self.cortisol_peak = 0
        self._cort_cap = c0
        self.op_counter = 0
        self.grind_counter = 0
        self.mem_kill = getattr(limits, 'mem_kill', False)

    def _drain(self, k: int, op: str='work') -> None:
        """Низкоуровневое списание серотонина на ровно k. Отрицательное
        не поднимает. Ушёл в минус → паника с именем операции. Сырое число
        переполнения в текст НЕ кладём: оно может быть в тысячи цифр (длинное
        число), и str() такого int сам по себе бомба (CPython >4300 цифр)."""
        if k < 0:
            k = 0
        self.serotonin -= k
        if self.serotonin < 0:
            raise LimitExceededError(f'serotonin exhausted during {op}', hormone='serotonin', op=op)

    def _mem_panic(self, msg: str, op: str) -> None:
        """Реакция на превышение потолка памяти. mem_kill ВЫКЛ (по умолчанию):
        поправимый LimitExceededError -- зверь отказал, программа живёт. mem_kill ВКЛ:
        SystemExit -- программа «падает» (без os._exit и без управления процессами:
        изоляция -- забота вызывающего; ловится, если вызывающий хочет)."""
        if self.mem_kill:
            raise SystemExit(f'microaudio: memory ceiling exceeded during {op} ({msg}); mem_kill=on')
        raise LimitExceededError(f'cortisol cap exceeded during {op}: {msg}', hormone='cortisol', op=op)

    def stress(self, n: int=1, op: str='work') -> None:
        """Грубый страх за РАЗМЕР (величина). Сэмпл дёшев: списываем ceil(n/DIV),
        округление вверх (любая ненулевая работа ≥1). Зубы не здесь."""
        if n <= 0:
            return
        self._drain((n + SAMPLE_DIVISOR - 1) // SAMPLE_DIVISOR, op)

    def touch(self, op: str='op') -> None:
        """Страх за ЧАСТОТУ и УПОРСТВО. Звать ПЕРВЫМ в каждой операции и на каждый
        батч мутного цикла: -1 (минимум за «тебя попросили»), затем экспонента от
        номера операции. Честный конвейер (< OP_THRESH) её не чувствует."""
        self._drain(1, op)
        self.op_counter += 1
        e = self.op_counter - OP_THRESH
        if e > 0:
            if e > OP_MAX_EXP:
                e = OP_MAX_EXP
            self._drain(int(OP_BASE ** e), op)

    def grind(self, op: str='grind') -> None:
        """Один шаг мутного цикла (скан кадров, метаблоков). Крутит внутренний
        счётчик упорства и применяет мягкую накрутку. Зови в незавершаемых
        while-циклах разбора: честный декод (миллионы кадров) её не чувствует,
        застрявший/невращающийся цикл умирает на сотнях миллионов шагов."""
        self.grind_counter += 1
        self.fear_grind(self.grind_counter, op)

    def fear_grind(self, k: int, op: str='grind') -> None:
        """Мягкая накрутка за УПОРСТВО мутного цикла: квадратично по номеру
        шага, но делённому на огромный делитель. ~0 для миллионов кадров честного
        декода, кусается на сотнях миллионов (застрявший/невращающийся цикл). НЕ
        путать с touch (крутая экспонента по числу крупных ОПЕРАЦИЙ)."""
        if k <= 0:
            return
        d = k // GRIND_DIVISOR
        if d > 0:
            self._drain(d * d, op)

    def fear_bits(self, value: int, slack: int=BIT_SLACK, op: str='size') -> None:
        """Битовый гейт размерного аргумента ДО арифметики над ним (длинные
        числа). drain (bits-slack)^2 -- настоящая аномалия по битам убивает запас."""
        b = int(value).bit_length() - slack
        if b > 0:
            self._drain(b * b, op)

    def fear_value(self, value: int, soft: int, scale: int=1, op: str='size', power: int=2) -> None:
        """Страх за абсурдно БОЛЬШОЕ (но мелкобитное) значение: степенью power выше
        порога soft. Для частоты/каналов, где честные значения малы. power=2
        для частоты (пологий рост), power=3 для каналов (любая тысяча -- дичь)."""
        if value > soft:
            d = (value - soft) // scale
            if d > 0:
                self._drain(d ** power, op)

    def charge(self, n: int, op: str='memory') -> None:
        """Поднимает кортизол ДО аллокации. Превысил cap → LimitExceededError
        (кортизол НЕ коммитится, аллокация не происходит). Битовый гейт аргумента
        размера ДО сложения: гигантское n убьёт серотонин раньше дорогой
        арифметики над cortisol+n."""
        if n < 0:
            raise MalformedError('negative charge')
        self.fear_bits(n, MEM_BIT_SLACK, op)
        new = self.cortisol + n
        if new > self._cort_cap:
            self._mem_panic(f'{new} > {self._cort_cap} bytes', op)
        self.cortisol = new
        if new > self.cortisol_peak:
            self.cortisol_peak = new

    def absorb(self, serotonin: int, cortisol_delta: int, grind_steps: int=0, op_steps: int=0, op: str='absorb') -> None:
        """Принять траты, сделанные ОТРАЖЕНИЕМ этого существа в другом процессе (асинхронный
        поток): существо одно, у вызывающего. Счётчики упорства продвигаются (накрутку
        процесс уже списал от того же снимка); серотонин -- только вниз; кортизол -- по знаку
        (подъём проверяет потолок). Паника -- здесь, у вызывающего."""
        if grind_steps > 0:
            self.grind_counter += grind_steps
        if op_steps > 0:
            self.op_counter += op_steps
        if serotonin > 0:
            self._drain(serotonin, op)
        if cortisol_delta > 0:
            self.charge(cortisol_delta, op)
        elif cortisol_delta < 0:
            self.release(-cortisol_delta)

    def release(self, n: int) -> None:
        self.cortisol -= n
        if self.cortisol < 0:
            self.cortisol = 0

    def alloc_bytes(self, n: int) -> bytearray:
        self.charge(n, 'alloc.bytes')
        try:
            return bytearray(n)
        except (MemoryError, OverflowError) as e:
            self.release(n)
            self._mem_panic('allocation failed (bytes)', 'alloc.bytes')

    def alloc_array(self, typecode: str, n: int) -> array.array:
        itemsize = array.array(typecode).itemsize
        self.charge(n * itemsize, 'alloc.array')
        try:
            return array.array(typecode, bytes(n * itemsize))
        except (MemoryError, OverflowError) as e:
            self.release(n * itemsize)
            self._mem_panic('allocation failed (array)', 'alloc.array')

    def alloc_intlist(self, n: int) -> list:
        self.charge(n * INT_COST, 'alloc.intlist')
        try:
            return [0] * n
        except (MemoryError, OverflowError) as e:
            self.release(n * INT_COST)
            self._mem_panic('allocation failed (intlist)', 'alloc.intlist')

    @contextmanager
    def scope(self):
        """Всё charge'нутое внутри release'нётся на выходе. Для per-frame
        временных буферов: пик ограничен одним фреймом, не суммой. ВЫХОДНЫЕ
        дорожки сюда НЕ кладём (они переживают фреймы)."""
        base = self.cortisol
        try:
            yield
        finally:
            if self.cortisol > base:
                self.release(self.cortisol - base)

    def require_shape(self, channels: int, sample_rate: int, samples_per_track: int, sample_format: str) -> None:
        """Вегетативный гейт ДО любой работы. Капов нет: битовые гейты измерений ДО
        арифметики, страх за абсурдные значения, грубый размер наперёд, проверка пика
        памяти. Злая метаинфа сама по себе истощает зверя."""
        if channels < 1 or sample_rate < 1 or samples_per_track < 0:
            raise MalformedError(f'nonsensical shape: ch={channels} rate={sample_rate} samples={samples_per_track}')
        self.fear_bits(channels, BIT_SLACK, 'shape.channels')
        self.fear_bits(sample_rate, BIT_SLACK, 'shape.rate')
        self.fear_bits(samples_per_track, BIT_SLACK, 'shape.samples')
        self.fear_value(channels, 256, 1, 'shape.channels', power=4)
        self.fear_value(sample_rate, 768000, 10, 'shape.rate')
        total = channels * samples_per_track
        self.stress(total, 'shape.size')
        bps = bytes_per_sample(sample_format)
        native_output_bytes = total * bps
        self.fear_bits(native_output_bytes, MEM_BIT_SLACK, 'shape.bytes')
        if native_output_bytes > self._cort_cap:
            self._mem_panic(f'output {native_output_bytes} > cortisol cap {self._cort_cap} bytes', 'shape')


@dataclass
class Track:
    """Один моно-канал. samples -- МУТАБЕЛЬНЫЙ плоский буфер.

    Счётное -- свойствами (единый источник истины = буфер), чтобы мутация
    буфера не рассинхронизировала метаданные.
    """
    samples: bytearray
    sample_rate: int
    sample_format: str
    channel_role: str = 'mono'
    extra: dict = field(default_factory=dict)

    @property
    def bytes_per_sample(self) -> int:
        return bytes_per_sample(self.sample_format)

    @property
    def sample_count(self) -> int:
        return len(self.samples) // self.bytes_per_sample

    @property
    def duration_ms(self) -> float:
        if self.sample_rate <= 0:
            return 0.0
        return self.sample_count / self.sample_rate * 1000.0

    @property
    def is_aligned(self) -> bool:
        return len(self.samples) % self.bytes_per_sample == 0


@dataclass
class Sound:
    tracks: list
    source_format: str | None = None
    extra: dict = field(default_factory=dict)

    @property
    def track_count(self) -> int:
        return len(self.tracks)

    @property
    def total_duration_ms(self) -> float:
        if not self.tracks:
            return 0.0
        return max((t.duration_ms for t in self.tracks))


TIMELINE_FIELDS = ('time_origin_ms', 'source_duration_ms', 'time_basis')


def window_timeline(extra, first_sample, sample_rate, duration_ms):
    """Metadata for a non-empty contiguous window, on the input's sample clock."""
    result = dict(extra)
    result['time_origin_ms'] = extra.get('time_origin_ms', 0.0) + first_sample * 1000.0 / sample_rate
    if 'time_origin_ms' not in extra:
        result.setdefault('source_duration_ms', duration_ms)
    return result


def edited_timeline(extra):
    """Start a local timeline when there is no continuous mapping to the input."""
    result = dict(extra)
    result.pop('time_origin_ms', None)
    result.pop('source_duration_ms', None)
    result['time_basis'] = 'edited'
    return result


def deinterleave(h: Homeostasis, data, channels: int, bps: int):
    """Интерливнутый буфер LRLR... → список из channels моно-буферов.

    Возвращает (list[bytearray], n_samples). Хвостовой неполный фрейм
    отбрасывается (вызывающий сверяет с заявленным отдельно). Буферы каналов --
    ВЫХОД (заряжены, переживают scope). A-политика: stress(n_samples) один раз.
    """
    frame = channels * bps
    if frame <= 0:
        raise MalformedError('deinterleave: bad frame size')
    n_samples = len(data) // frame
    usable = n_samples * frame
    h.stress(n_samples + channels)
    out = []
    for c in range(channels):
        ch = h.alloc_bytes(n_samples * bps)
        base = c * bps
        for b in range(bps):
            ch[b::bps] = data[base + b:usable:frame]
        out.append(ch)
    return (out, n_samples)


def interleave(h: Homeostasis, channel_bufs, bps: int) -> bytearray:
    """Список моно-буферов → один интерливнутый LRLR... Все одной длины."""
    channels = len(channel_bufs)
    if channels == 0:
        return h.alloc_bytes(0)
    n_bytes = len(channel_bufs[0])
    for cb in channel_bufs:
        if len(cb) != n_bytes:
            raise MalformedError('interleave: channels differ in length')
    n_samples = n_bytes // bps
    frame = channels * bps
    h.stress(n_samples + channels)
    out = h.alloc_bytes(n_samples * frame)
    for c in range(channels):
        cb = channel_bufs[c]
        base = c * bps
        for b in range(bps):
            out[base + b::frame] = cb[b::bps]
    return out


def to_wire(sound: Sound, state=None) -> dict:
    """Sound → dict из разрешённых менеджером типов. Сэмплы -- raw binary
    ПО ДОРОЖКАМ (список словарей легален: вложенность разрешена)."""
    h = beast(state)
    h.touch('to_wire')
    total = sum((len(t.samples) for t in sound.tracks))
    h.stress(total, 'to_wire')
    h.charge(total, 'to_wire')
    result = {'tracks': [{'samples': bytes(t.samples), 'sample_rate': t.sample_rate, 'sample_format': t.sample_format, 'channel_role': t.channel_role, 'extra': dict(t.extra)} for t in sound.tracks], 'source_format': sound.source_format, 'extra': dict(sound.extra)}
    h.release(total)
    return result


_WIRE_NUMBER_SOFT = 24   # длина честной записи частоты; длиннее -- страх растёт квадратом


def from_wire(d: dict, state=None) -> Sound:
    """dict ← обратно в Sound. Лёгкая валидация формы (формат в реестре,
    alignment); содержимое строк не трогаем. Недоверенный вход «с провода»:
    гейтим int()-парсинг по длине строки и заряжаем копии."""
    h = beast(state)
    h.touch('from_wire')
    if not isinstance(d, dict):
        raise MalformedError('from_wire: expected a dict')
    tws = d.get('tracks', [])
    extra = d.get('extra', {})
    if not isinstance(tws, (list, tuple)) or not isinstance(extra, dict):
        raise MalformedError('from_wire: tracks must be a list and extra a dict')
    tracks = []
    for tw in tws:
        h.grind('from_wire.track')
        if not isinstance(tw, dict):
            raise MalformedError('from_wire: track must be a dict')
        fmt = tw.get('sample_format')
        sr_raw = tw.get('sample_rate')
        raw = tw.get('samples')
        role = tw.get('channel_role', 'mono')
        textra = tw.get('extra', {})
        if not isinstance(fmt, str) or not isinstance(role, str) or not isinstance(textra, dict) \
                or not isinstance(raw, (bytes, bytearray, memoryview)):
            raise MalformedError('from_wire: track fields have wrong types')
        bps = bytes_per_sample(fmt)
        if isinstance(sr_raw, str):
            h.fear_value(len(sr_raw), _WIRE_NUMBER_SOFT, op='from_wire.rate')   # длинное число до int()
            try:
                sr_raw = int(sr_raw)
            except ValueError:
                raise MalformedError('from_wire: sample_rate is not an integer') from None
        if isinstance(sr_raw, bool) or not isinstance(sr_raw, int):
            raise MalformedError('from_wire: sample_rate is not an integer')
        h.fear_bits(sr_raw, BIT_SLACK, 'from_wire.rate')
        h.stress(len(raw), 'from_wire')
        h.charge(len(raw), 'from_wire')
        samples = bytearray(raw)
        if len(samples) % bps != 0:
            raise MalformedError('from_wire: unaligned samples buffer')
        tracks.append(Track(samples=samples, sample_rate=sr_raw, sample_format=fmt, channel_role=role, extra=dict(textra)))
    return Sound(tracks=tracks, source_format=d.get('source_format'), extra=dict(extra))


@dataclass
class AudioInfo:
    format: str
    track_count: int
    sample_rate: int
    sample_format: str
    duration_ms: float
    declared_samples: int
    native_output_bytes: int
    subtype: str
    trailing_bytes: int = 0
    pre_skip: int = 0              # Opus: отсчётов в начале, которые декодер отбрасывает (RFC 7845 §4.2)
    input_sample_rate: int = 0     # Opus: частота исходника до кодирования (справочно; 0 -- не указана)


@dataclass(frozen=True)
class SampleFormat:
    bits: int
    kind: str
    byte_order: str
    bytes_per_sample: int

_REGISTRY = {'u8': SampleFormat(8, 'uint', 'le', 1), 's16': SampleFormat(16, 'int', 'le', 2), 's24': SampleFormat(24, 'int', 'le', 3), 's32': SampleFormat(32, 'int', 'le', 4), 'f32': SampleFormat(32, 'float', 'le', 4), 'f64': SampleFormat(64, 'float', 'le', 8)}


def sample_formats() -> dict:
    return dict(_REGISTRY)


def bytes_per_sample(fmt: str) -> int:
    sf = _REGISTRY.get(fmt)
    if sf is None:
        raise UnsupportedError(f'unknown sample_format: {fmt!r}')
    return sf.bytes_per_sample


def get_format(fmt: str) -> SampleFormat:
    sf = _REGISTRY.get(fmt)
    if sf is None:
        raise UnsupportedError(f'unknown sample_format: {fmt!r}')
    return sf
