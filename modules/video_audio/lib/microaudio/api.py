# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичный API: определение формата, probe, decode, encode, потоковый вход, WorkContext."""
from types import MappingProxyType as _MappingProxyType
from .codecs.aac.decoder import (_aac_AacDecoder)
from .codecs.aac.stream import (AacCodec)
from .codecs.flac.stream import (FlacCodec)
from .codecs.mp3.encoder import (Mp3Encoder)
from .codecs.mp3.stream import (Mp3Codec)
from .codecs.pcm import (PcmCodec)
from .codecs.wav import (WavEncoder)
from .containers.adts import (AdtsContainer)
from .containers.flac import (FlacContainer)
from .containers.mp3 import (Mp3Container)
from .containers.ogg import (OggContainer)
from .containers.wav import (WavContainer)
from .core.common import (ArgumentError, AudioError, DEFAULT, Homeostasis, Limits, MalformedError, Sound, UnsupportedError, beast)
from .codecs.opus.stream import (OpusCodec)
from .registry import (CODECS, CONTAINERS, ENCODERS, KNOWN_UNSUPPORTED_CODECS)
from .stream.file import (_file_decode, _file_probe, _file_sniff)


# ==========================================================================
# ПУБЛИЧНЫЙ API: диспетчер по sniff
# ==========================================================================

# стейтфул декодер AAC-LC -- шов с контейнерной либой (MP4/MOV: сырые AU + ASC)
AacDecoder = _aac_AacDecoder


_WORK_FUNCTIONS = {}


def _bind_work_functions(namespace):
    """Таблица публичных функций для WorkContext: строится один раз при импорте пакета (до
    любой работы в потоках) и дальше не меняется."""
    global _WORK_FUNCTIONS
    _WORK_FUNCTIONS = _MappingProxyType({n: f for n, f in namespace.items()
                                        if callable(f) and not isinstance(f, type)})


class WorkContext:
    """Контекст работы: один зверь на блок with, авто-проброс во все операции.
    Множитель спокойствия (0..1000) и mem_kill задаются здесь и поднимают серотонин
    И потолок кортизола.

        with WorkContext(calm=10) as w:
            t2 = w.biquad(t, "lowpass", 1000)
            t3 = w.gain_db(t2, -6)            # тот же зверь, усталость копится
    """

    def __init__(self, calm=1.0, mem_kill=False):
        self.state = Homeostasis(Limits(calm=calm, mem_kill=mem_kill))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __getattr__(self, name):
        fn = _WORK_FUNCTIONS.get(name)
        if fn is None:
            raise AttributeError(name)
        st = self.state

        def wrapped(*args, **kw):
            kw.setdefault("state", st)
            return fn(*args, **kw)

        return wrapped


for _c in (AacCodec(), Mp3Codec(), FlacCodec(), PcmCodec(), OpusCodec()):
    CODECS.register(_c)

for _c in (WavContainer(), FlacContainer(), Mp3Container(), AdtsContainer(), OggContainer()):
    CONTAINERS.register(_c)


for _c in (WavEncoder(), Mp3Encoder()):
    ENCODERS.register(_c)
del _c


# --------------------------------------------------------------------------- публичное API
def sniff(data):
    """Имя формата-контейнера по сигнатуре или None. Не парсит дальше, не бросает.
    data -- байты, объект источника (.size, .read(offset, n)) или путь (через дверь file_open)."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        if data is None or isinstance(data, (int, float, list, tuple, dict)):
            return None
        return _file_sniff(data)
    for ct in CONTAINERS:
        try:
            if ct.sniff(data):
                return ct.name
        except AudioError:
            continue                    # сигнатура не разобралась -- значит, не этот формат
    return None


def _container_for(data):
    name = sniff(data)
    if name is None:
        raise MalformedError('unrecognized audio format')
    return CONTAINERS.get(name)


def probe(data, limits=DEFAULT, state=None):
    """Дешёвые метаданные БЕЗ полного декода. Лимиты проверяются до аллокаций.
    data -- байты, объект источника или путь: источник читается окнами, результат тот же."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return _file_probe(data, limits, state)
    return _container_for(data).probe(data, limits, state)


def decode(data, limits=DEFAULT, state=None):
    """Байты -> Sound. Контейнер по сигнатуре, дальше -- его декод (демукс + кодек).
    data -- байты, объект источника или путь: вход читается окнами (в памяти не держится), выход --
    Sound целиком, бит в бит как у байтов. Длинное -- open_file() и блоки."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return _file_decode(data, limits, state)
    return _container_for(data).decode(data, limits, state)


def encode(sound, format, options=None, limits=DEFAULT, state=None):
    """Sound -> байты в указанном формате. Не умеет -> UnsupportedError."""
    enc = ENCODERS.get(format)
    if enc is None:
        raise UnsupportedError(f'encode: format {format!r} not supported')
    return enc.encode(sound, options, limits, state)


def _codec_or_raise(codec):
    if not isinstance(codec, str):
        raise ArgumentError('codec must be str')
    c = CODECS.get(codec)
    if c is None:
        if codec in KNOWN_UNSUPPORTED_CODECS:
            raise UnsupportedError('stream codec %r is not supported yet' % codec)
        raise UnsupportedError('unknown stream codec %r' % codec)
    return c


def open_stream(codec, config=None, *, state=None, limits=DEFAULT, on_error='raise'):
    """Потоковый декодер кодека из реестра (см. Codec). Неподдержанное -> UnsupportedError
    сразу, битый конфиг -> MalformedError сразу."""
    return _codec_or_raise(codec).open_stream(config, state, limits, on_error)


def probe_stream(codec, config=None, first_packet=None, *, state=None, limits=DEFAULT):
    """Свойства потока без декодера и выходных буферов. first_packet только РАЗБИРАЕТСЯ."""
    c = _codec_or_raise(codec)
    h = beast(state, limits)
    h.touch('stream.probe')
    return c.probe_stream(config, first_packet, h, limits)
