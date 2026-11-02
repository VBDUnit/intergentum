# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестры кодеков, контейнеров и кодировщиков; базовые классы Codec, Container, Encoder."""
from .core.common import (ArgumentError, DEFAULT, MalformedError, Sound, Track, UnsupportedError, beast)

# ==========================================================================
# АРХИТЕКТУРА: кодеки, контейнеры, кодировщики -- через реестры
# ==========================================================================
# Файл = КОНТЕЙНЕР (сигнатура, разбор на пакеты) + КОДЕК (декод пакетов). Добавить кодек или
# формат = написать класс и зарегистрировать; публичный диспетчер не трогается.
#   Codec     -- декод пакетов: open_stream / probe_stream (владеет своим _StreamDecoder).
#   Container -- файловый формат: sniff / probe / demux / decode. decode() по умолчанию =
#                demux + потоковый декод кодеком (поток = файл по построению). Контейнер может
#                иметь оптимизированный путь, но ОБЯЗАН совпадать с общим бит в бит (тест).
#   Encoder   -- Sound -> байты формата.
# «Никогда не молчать» (3 корзины): распознан и поддержан / распознан, но слой не читаем
# (UnsupportedError) / не наш формат (MalformedError).


class _Registry:
    """Реестр по имени с сохранением порядка регистрации (для контейнеров -- приоритет сниффинга)."""

    def __init__(self, kind):
        self.kind = kind
        self._by = {}
        self._order = []

    def register(self, obj):
        name = obj.name
        if not isinstance(name, str) or not name:
            raise ArgumentError('%s must have a name' % self.kind)
        if name in self._by:
            raise ArgumentError('%s %r already registered' % (self.kind, name))
        self._by[name] = obj
        self._order.append(obj)
        return obj

    def get(self, name):
        return self._by.get(name) if isinstance(name, str) else None

    def names(self):
        return tuple(o.name for o in self._order)

    def __iter__(self):
        return iter(self._order)

    def __contains__(self, name):
        return name in self._by


CODECS = _Registry('codec')

CONTAINERS = _Registry('container')

ENCODERS = _Registry('encoder')


# кодеки, которые мы знаем по имени, но пока не декодируем (явный отказ, не «неизвестно»)
KNOWN_UNSUPPORTED_CODECS = ('vorbis', 'ac3', 'eac3', 'alac', 'dts')


# --------------------------------------------------------------------------- Codec
class Codec:
    """Кодек: декод пакетов. Наследник задаёт name и stream_class (подкласс _StreamDecoder).
    probe_stream по умолчанию -- создать декодер, снять свойства, вернуть кортизол."""
    name = None
    stream_class = None

    def open_stream(self, config, h, limits=DEFAULT, on_error='raise'):
        return self.stream_class(config, limits=limits, state=h, on_error=on_error)

    def probe_stream(self, config, first_packet, h, limits=DEFAULT):
        d = self.open_stream(config, h, limits, 'raise')
        info = d.info()
        h.release(d._charged)                   # probe не держит состояния
        return info


# --------------------------------------------------------------------------- Container
class Demuxed:
    """Результат demux: кодек, конфиг, пакеты и подсказка объёма (кадров) для гейта формы."""
    __slots__ = ('codec', 'config', 'packets', 'frames_hint')

    def __init__(self, codec, config, packets, frames_hint=None):
        self.codec = codec
        self.config = config
        self.packets = packets
        self.frames_hint = frames_hint


class Container:
    """Файловый формат. Наследник задаёт name, sniff(), probe(); для общего пути -- demux()."""
    name = None

    def sniff(self, data):
        return False

    def probe(self, data, limits=DEFAULT, state=None):
        raise UnsupportedError('format %r recognized but probe not implemented' % self.name)

    def demux(self, data, h):
        raise UnsupportedError('format %r recognized but its payload is not supported' % self.name)

    def decode(self, data, limits=DEFAULT, state=None):
        return self.decode_generic(data, limits, state)

    def decode_generic(self, data, limits=DEFAULT, state=None):
        """Общий путь: demux -> потоковый декодер кодека -> Sound. Битый пакет -> тишина ровно
        той длины (время не съезжает). Смена формата посреди файла: канал 1 -> 2 (PS позже) --
        ранние куски дублируются (dual-mono); смена частоты -- UnsupportedError."""
        h = beast(state, limits)
        h.touch('decode.' + self.name)
        dm = self.demux(data, h)
        codec = CODECS.get(dm.codec)
        if codec is None:
            raise UnsupportedError('%s: codec %r not supported' % (self.name, dm.codec))
        dec = codec.open_stream(dm.config, h, limits, 'conceal')
        if dm.frames_hint is not None:
            h.require_shape(max(1, dec.max_channels), max(1, dec.sample_rate or 1),
                            dm.frames_hint * dec.max_packet_samples, dec.sample_format)
        outs = None
        rate = 0
        fmt = dec.sample_format
        ok = 0
        try:
            for pkt in dm.packets:
                ck = dec.decode(pkt)
                if not ck.concealed:
                    ok += 1
                if ck.sample_count == 0 and outs is None:
                    continue
                if outs is None:
                    outs = [bytearray() for _ in range(ck.channels)]
                    rate = ck.sample_rate
                    roles = list(ck.channel_roles)
                elif ck.format_changed or ck.channels != len(outs):
                    if ck.sample_rate != rate:
                        raise UnsupportedError('%s: sample rate changed mid-file (%d -> %d)' % (self.name, rate, ck.sample_rate))
                    if ck.channels == 2 and len(outs) == 1:
                        outs.append(bytearray(outs[0]))
                        roles = list(ck.channel_roles)
                    elif ck.channels != len(outs):
                        raise UnsupportedError('%s: channel count changed mid-file' % self.name)
                for c in range(len(outs)):
                    t = ck.tracks[c] if c < len(ck.tracks) else ck.tracks[0]
                    outs[c] += t.samples
        finally:
            dec.close()
        if ok == 0 or outs is None:
            raise MalformedError('%s: no decodable frames' % self.name)
        h.charge(sum(len(o) for o in outs), 'decode.output')     # дорожки живут с Sound
        return Sound(tracks=[Track(outs[c], rate, fmt, roles[c]) for c in range(len(outs))],
                     source_format=self.name)


# --------------------------------------------------------------------------- Encoder
class Encoder:
    name = None

    def encode(self, sound, options=None, limits=DEFAULT, state=None):
        raise NotImplementedError

try:
    del _leak
except NameError:
    pass
