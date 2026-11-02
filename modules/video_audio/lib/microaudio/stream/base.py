# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потоковый вход: общая база декодеров пакетов, конфиг сырого PCM, куски и выходные буферы."""
from dataclasses import dataclass, field
import struct
from ..core.common import (ArgumentError, AudioError, LimitExceededError, MalformedError, Track, UnsupportedError, beast, bytes_per_sample)
from ..core.pcm import (_aac__pack_s16, _flac__wav_roles)

# ==========================================================================
# ПОТОКОВЫЙ ВХОД: open_stream / probe_stream / PcmConfig / StreamChunk / AudioBuffer
# ==========================================================================
# Контейнер (mp4/mkv) отдаёт звук ПАКЕТАМИ, конфигурацию -- отдельно. Здесь: «вот конфиг --
# вот пакет -- вот следующий -- сбрось, перемотали». Файловый decode() AAC/MP3/FLAC использует
# ТЕ ЖЕ покадровые декодеры -> поток = файл по построению.

# ВЕГЕТАТИВКА:
#  * существо: переданное (state=) не создаём и не убиваем -- оно у вызывающего; не передали --
#    заводим своё на время жизни декодера (open_stream ... close).
#  * КАЖДЫЙ вызов (decode/flush/reset/close/make_buffer, вкл. пустые) -- минимум 1 и шаг
#    упорства grind: единица упорства -- пакет; GRIND_DIVISOR подобран так, что 24 ч звука
#    (~1.6e7 пакетов) проходят почти даром, а x10 уже кусает.
#  * размер пакета -- грубо + страх абсурдного размера (fear_value) ДО разбора.
#  * заявленное конфигом (частота, каналы, blocksize FLAC, разрядность PCM) -- недоверенное:
#    require_shape на открытии ДО выделений.
#  * кортизол: состояние декодера и буферы make_buffer() поднимают, close() опускает.
#    decode(out=buf) не выделяет выходной памяти; кадровая временная память -- в scope().
#  * паника -> LimitExceededError, декодер помечается «нужен reset» (NeedsResetError).

class NeedsResetError(AudioError):
    """Состояние декодера не гарантировано (паника существа посреди пакета, отменённый
    асинхронный вызов): следующий decode требует reset(). Лучше честная ошибка, чем тихий мусор."""


@dataclass(frozen=True)
class PcmConfig:
    """Описание сырого PCM из контейнера (mp4 sowt/twos/lpcm/ipcm, mkv A_PCM/*).
    bits: 8/16/24/32 (целые) или 32/64 (float=True). signed: для 8 бит (twos -- знаковый,
    'raw ' -- беззнаковый). max_packet_samples: верхняя граница отсчётов на канал в пакете
    (для make_buffer; контейнер знает размер чанка)."""
    bits: int
    channels: int
    sample_rate: int
    float: bool = False
    big_endian: bool = False
    signed: bool = True
    max_packet_samples: int = 65536
    channel_roles: tuple = ()


@dataclass
class StreamInfo:
    """То же, что свойства потокового декодера, без его создания (probe_stream)."""
    codec: str
    sample_rate: int
    channels: int
    channel_roles: list
    sample_format: str
    max_packet_samples: int
    max_channels: int
    delay_samples: int
    preroll_packets: int
    preroll_exact: bool
    preroll_note: str
    extra: dict = field(default_factory=dict)


class StreamChunk:
    """Кусок звука от одного пакета. Дорожки -- как у Track (по дорожке на канал, отсчёты в
    bytearray, тот же sample_format и channel_role). sample_count может быть 0 (пакет прочитан,
    звука ещё нет). format_changed -- частота/каналы изменились (неявный SBR/PS): новые значения
    в полях куска, свойства декодера уже обновлены. concealed -- пакет был битый, отдана тишина
    РОВНО той длины (on_error='conceal')."""
    __slots__ = ('tracks', 'sample_count', 'sample_rate', 'channels', 'channel_roles',
                 'sample_format', 'format_changed', 'concealed', 'settled')

    def __init__(self, tracks, sample_count, sample_rate, channel_roles, sample_format,
                 format_changed=False, concealed=False):
        self.tracks = tracks
        self.sample_count = sample_count
        self.sample_rate = sample_rate
        self.channels = len(channel_roles)
        self.channel_roles = list(channel_roles)
        self.sample_format = sample_format
        self.format_changed = format_changed
        self.concealed = concealed
        self.settled = True


class AudioBuffer:
    """Переиспользуемый выходной буфер (dec.make_buffer()). Ёмкость -- max_packet_samples на
    каждый из max_channels. decode(packet, out=buf) пишет сюда, выставляет sample_count и
    текущие sample_rate/channels/channel_roles, и НЕ выделяет выходной памяти."""
    __slots__ = ('data', 'capacity', 'max_channels', 'sample_format', 'bytes_per_sample',
                 'sample_count', 'sample_rate', 'channels', 'channel_roles', 'format_changed',
                 'concealed', 'settled', '_owner')

    def view(self, ch):
        """memoryview на отсчёты канала ch текущего куска (без копии)."""
        if ch < 0 or ch >= self.channels:
            raise ArgumentError('channel %d of %d' % (ch, self.channels))
        return memoryview(self.data[ch])[:self.sample_count * self.bytes_per_sample]

    def to_tracks(self):
        """Копия текущего куска в список Track (выделяет память -- для удобства, не для потока)."""
        n = self.sample_count * self.bytes_per_sample
        return [Track(bytearray(self.data[c][:n]), self.sample_rate, self.sample_format,
                      self.channel_roles[c]) for c in range(self.channels)]


_STREAM_PACKET_SOFT = {'aac': 8192, 'mp3': 4096, 'flac': 1 << 22, 'pcm': 1 << 22}


def _stream_pack(kind, fmt, seq, buf, off):
    """Упаковать канал в buf с байтового смещения off. kind: 'f' -- float в единицах int16
    (AAC: округление от нуля + клиппинг, как _aac__pack_s16); 'i' -- целые под fmt; 'b' --
    готовые байты. -> байт записано."""
    if kind == 'b':
        n = len(seq)
        buf[off:off + n] = seq
        return n
    if kind == 'f':
        end = _aac__pack_s16(seq, buf, off)
        return end - off
    n = len(seq)
    if fmt == 's16':
        struct.pack_into('<%dh' % n, buf, off, *seq)
        return 2 * n
    if fmt == 's32':
        struct.pack_into('<%di' % n, buf, off, *seq)
        return 4 * n
    if fmt == 's24':
        o = off
        for v in seq:
            if v < 0:
                v += 16777216
            buf[o] = v & 255
            buf[o + 1] = v >> 8 & 255
            buf[o + 2] = v >> 16 & 255
            o += 3
        return 3 * n
    raise UnsupportedError('stream pack: format %s' % fmt)


class _StreamDecoder:
    """Общая база потоковых декодеров: вегетативка вызовов, буферы, политика ошибок."""
    codec = '?'

    def __init__(self, limits, state, on_error):
        if on_error not in ('raise', 'conceal'):
            raise ArgumentError("on_error must be 'raise' or 'conceal'")
        self._limits = limits
        self._h = beast(state, limits)          # чужое существо не создаём
        self.on_error = on_error
        self._closed = False
        self._needs_reset = False
        self._charged = 0                        # поднятый нами кортизол (снимается в close)
        self._packet_index = 0
        self._fmt_changed = False
        # свойства (заполняют наследники)
        self.sample_rate = 0
        self.channels = 0
        self.channel_roles = []
        self.sample_format = 's16'
        self.max_packet_samples = 0
        self.max_channels = 0
        self.delay_samples = 0
        self.preroll_packets = 0
        self.preroll_exact = True
        self.preroll_note = ''
        self._last_n = 0                         # длина последнего куска (для conceal)
        self._settled = True                     # выход совпадает с непрерывным декодом
        self._since = 0                          # пакетов с последнего reset
        self._good = 0

    # --- вегетативка
    def _enter(self, op):
        h = self._h
        h.stress(1, op)                          # минимум 1, включая пустые вызовы
        h.grind(op)                              # упорство на пакете/вызове
        if self._closed:
            raise ArgumentError('stream decoder is closed')
        return h

    def _charge(self, n, op):
        self._h.charge(n, op)
        self._charged += n

    def _declare_shape(self):
        """Заявленное конфигом -- недоверенное: гейты ДО выделений."""
        self._h.require_shape(max(1, self.max_channels), max(1, self.sample_rate or 1),
                              max(0, self.max_packet_samples), self.sample_format)

    # --- публичное API
    @property
    def packet_index(self):
        return self._packet_index

    def info(self):
        return StreamInfo(self.codec, self.sample_rate, self.channels, list(self.channel_roles),
                          self.sample_format, self.max_packet_samples, self.max_channels,
                          self.delay_samples, self.preroll_packets, self.preroll_exact,
                          self.preroll_note, self._extra_info())

    def _extra_info(self):
        return {}

    def make_buffer(self):
        h = self._enter('stream.make_buffer')
        bps = bytes_per_sample(self.sample_format)
        cap = self.max_packet_samples
        mc = max(1, self.max_channels)
        buf = AudioBuffer()
        buf.data = []
        for _ in range(mc):
            buf.data.append(h.alloc_bytes(cap * bps))   # кортизол вверх (снимется в close)
            self._charged += cap * bps
        buf.capacity = cap
        buf.max_channels = mc
        buf.sample_format = self.sample_format
        buf.bytes_per_sample = bps
        buf.sample_count = 0
        buf.sample_rate = self.sample_rate
        buf.channels = self.channels
        buf.channel_roles = list(self.channel_roles)
        buf.format_changed = False
        buf.concealed = False
        buf.settled = self._settled
        buf._owner = self
        return buf

    def _check_out(self, out):
        """Неподходящий буфер -- ошибка ДО записи."""
        if not isinstance(out, AudioBuffer):
            raise ArgumentError('out must be AudioBuffer from make_buffer()')
        if out.sample_format != self.sample_format:
            raise ArgumentError('out buffer format %s != decoder %s' % (out.sample_format, self.sample_format))
        if out.capacity < self.max_packet_samples or out.max_channels < max(1, self.max_channels):
            raise ArgumentError('out buffer too small: %dx%d, need %dx%d' % (
                out.capacity, out.max_channels, self.max_packet_samples, self.max_channels))

    def decode(self, packet, out=None):
        h = self._enter('stream.decode')
        if self._needs_reset:
            raise NeedsResetError('decoder state is not guaranteed: call reset()')
        if out is not None:
            self._check_out(out)
        n = len(packet)
        h.fear_value(n, _STREAM_PACKET_SOFT[self.codec], 1024, 'stream.packet')   # абсурдный пакет
        h.stress(n, 'stream.packet')                                               # грубо, байт дёшев
        self._fmt_changed = False
        concealed = False
        try:
            with h.scope():
                kind, chans, ns = self._decode_packet(bytes(packet), h)
        except MalformedError:
            if self.on_error == 'raise':
                self._packet_index += 1
                raise
            kind, chans, ns = self._conceal()
            concealed = True
        except LimitExceededError:
            self._needs_reset = True
            raise
        self._packet_index += 1
        if not concealed and not self._settled:
            self._update_settled()
        if ns > self.max_packet_samples:
            # честное объявление максимума нарушено потоком -- это враньё входа
            raise MalformedError('%s: packet gave %d samples > max_packet_samples %d' % (
                self.codec, ns, self.max_packet_samples))
        self._last_n = ns
        bps = bytes_per_sample(self.sample_format)
        if out is not None:
            if len(chans) > out.max_channels:
                raise ArgumentError('out buffer has %d channels, stream now has %d' % (out.max_channels, len(chans)))
            for c in range(len(chans)):
                if ns:
                    _stream_pack(kind, self.sample_format, chans[c], out.data[c], 0)
            out.sample_count = ns
            out.sample_rate = self.sample_rate
            out.channels = len(chans)
            out.channel_roles = self._roles_for(len(chans))
            out.format_changed = self._fmt_changed
            out.concealed = concealed
            out.settled = self._settled and not concealed
            return out
        total = ns * bps * len(chans)
        roles = self._roles_for(len(chans))
        h.charge(total, 'stream.chunk')          # страх ДО выделения
        try:
            tracks = []
            for c in range(len(chans)):
                b = bytearray(ns * bps)
                if ns:
                    _stream_pack(kind, self.sample_format, chans[c], b, 0)
                tracks.append(Track(b, self.sample_rate or 1, self.sample_format, roles[c]))
        finally:
            h.release(total)                     # кусок отдан вызывающему -- не наш живой объём
        ck = StreamChunk(tracks, ns, self.sample_rate, roles, self.sample_format,
                         self._fmt_changed, concealed)
        ck.settled = self._settled and not concealed
        return ck

    @property
    def settled(self):
        """Выход декодера после перемотки снова совпадает с непрерывным декодом (для SBR/PS --
        в пределах 1 LSB): все межпакетные состояния восстановлены. Точный признак вместо
        фиксированного числа пакетов разогрева."""
        return self._settled

    def _update_settled(self):
        self._settled = True

    def _roles_for(self, n):
        r = list(self.channel_roles)
        return r if len(r) == n else list(_flac__wav_roles(n))

    def _conceal(self):
        """Тишина РОВНО той длины, что дал бы пакет: число отсчётов не сбивается."""
        ns = self._conceal_len()
        ch = max(1, self.channels)
        if self.sample_format == 's16':
            return 'f', [[0.0] * ns for _ in range(ch)], ns
        return 'b', [bytes(ns * bytes_per_sample(self.sample_format)) for _ in range(ch)], ns

    def _conceal_len(self):
        return self._last_n or self.max_packet_samples

    def flush(self):
        """Остаток в конце потока. Наши декодеры не удерживают выходных отсчётов (задержка
        алгоритмическая, не буферная), поэтому кусок пустой; состояние не ломается."""
        self._enter('stream.flush')
        return StreamChunk([Track(bytearray(), self.sample_rate or 1, self.sample_format, r)
                            for r in self.channel_roles], 0, self.sample_rate,
                           self.channel_roles, self.sample_format)

    def reset(self, packet_index=None):
        """Разрыв (перемотка): полный сброс межпакетного состояния. packet_index -- номер
        пакета, с которого пойдёт подача (с учётом разогрева): восстанавливает детерминированные
        счётчики шума (PNS AAC, шум/синусы SBR) бит в бит с непрерывным декодом."""
        h = self._enter('stream.reset')
        if packet_index is not None:
            h.fear_bits(packet_index, 40, 'stream.reset.index')   # длинное число из API
            if packet_index < 0:
                raise ArgumentError('packet_index must be >= 0')
        self._reset_state()
        self._packet_index = int(packet_index) if packet_index is not None else 0
        self._needs_reset = False
        self._last_n = 0
        self._settled = packet_index == 0        # начало потока -- точно по определению
        self._since = 0
        self._good = 0

    def close(self):
        h = self._enter('stream.close') if not self._closed else None
        if h is not None:
            h.release(self._charged)             # кортизол вниз
            self._charged = 0
            self._closed = True
            self._close_state()

    def _close_state(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False
