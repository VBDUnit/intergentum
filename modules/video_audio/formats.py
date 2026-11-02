# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Форматы модуля видео и звука (арх §6): подсказки типа, расширения, распознавание по первым байтам, длительность по
шапке для грубой цены в токенах.

Сторона без ядра: файл импортируют и процесс системы, и воркер пула. Звук распознаёт сигнатурами реестра контейнеров
`microaudio.sniff`; видео — пробами распаковщиков `microvideo` (`DEMUXERS`), а внутри семейства ISO BMFF и Matroska
различает по шапке: `qt  ` в `ftyp` — QuickTime, `webm` в DocType — WebM. Бренды `ftyp` картинок и звука (heic, avif,
M4A…) видео не считаются: ни контейнера звука, ни картинок модуль не привносит. Сырой поток H.264 — только с
уверенной пробой (первая единица — срез или служебная).

Длительность по шапке без декода (её зовёт синхронный анализатор токенов, арх §6): mp4/mov — `mvhd` в `moov`, если
оглавление в начале файла; mkv/webm — `Duration` сегмента; звук — `microaudio.probe` по шапке (wav и flac знают
длительность из заголовка, у сжатых по кадрам — по доле шапки в весе файла). Не узнать — `None`: цену считают по весу
файла и битрейту из настроек."""
import dataclasses
import struct

from modules.video_audio.lib import microaudio
from modules.video_audio.lib.microvideo import mv_demux


@dataclasses.dataclass(frozen=True)
class Format:
    name: str               # имя в именах эффекторов и утверждений: wav, mpeg, mp4, …
    hint: str               # подсказка типа чанка
    extensions: tuple       # расширения без точки; первое — для записи
    title: str              # заглавное имя для проз и описаний
    lossy: bool = False     # звук: сжатие с потерями
    writable: bool = False  # звук: кодировщик есть


AUDIO = (
    Format('wav', 'audio/wav', ('wav', 'wave'), 'WAV', writable=True),
    Format('flac', 'audio/flac', ('flac',), 'FLAC'),
    Format('mpeg', 'audio/mpeg', ('mp3',), 'MP3', lossy=True, writable=True),
    Format('aac', 'audio/aac', ('aac', 'adts'), 'AAC', lossy=True),
    Format('ogg', 'audio/ogg', ('opus', 'ogg', 'oga'), 'Opus', lossy=True),
)
#: Имя формата у `microaudio.sniff` → наш формат.
_SNIFFED = {'wav': 'wav', 'flac': 'flac', 'mp3': 'mpeg', 'aac': 'aac', 'ogg': 'ogg'}
#: Сырой звук (сигнатуры нет: подсказка и мета `video_audio.pcm`, которые ставит сам модуль, арх §6).
PCM_FORMATS = ('u8', 's16', 's24', 's32', 'f32', 'f64')
PCM_HINTS = tuple(f'audio/pcm_{name}' for name in PCM_FORMATS)
AUDIO_HINTS = tuple(fmt.hint for fmt in AUDIO) + PCM_HINTS

VIDEO = (
    Format('mp4', 'video/mp4', ('mp4', 'm4v'), 'MP4'),
    Format('quicktime', 'video/quicktime', ('mov', 'qt'), 'QuickTime'),
    Format('x_matroska', 'video/x-matroska', ('mkv',), 'Matroska'),
    Format('webm', 'video/webm', ('webm',), 'WebM'),
    Format('mp2t', 'video/mp2t', ('ts', 'm2ts', 'mts'), 'MPEG-TS'),
    Format('h264', 'video/h264', ('h264', '264'), 'H.264'),
)
VIDEO_HINTS = tuple(fmt.hint for fmt in VIDEO)
ENCODED = AUDIO + VIDEO
ALL_HINTS = AUDIO_HINTS + VIDEO_HINTS
BY_NAME = {fmt.name: fmt for fmt in ENCODED}
BY_HINT = {fmt.hint: fmt for fmt in ENCODED}

#: Сколько байт шапки смотрят распознавание и анализаторы синхронно (шапка чанка в памяти — первые 4 КиБ).
HEAD = 4096
#: Бренды `ftyp`, которые не видео: картинки (HEIF, AVIF, JPEG 2000, CR3) и звук (M4A, M4B, M4P).
_NOT_VIDEO_BRANDS = frozenset((b'heic', b'heix', b'hevc', b'hevx', b'heim', b'heis', b'mif1', b'msf1', b'avif',
                               b'avis', b'jp2 ', b'jpx ', b'crx ', b'M4A ', b'M4B ', b'M4P ', b'F4A ', b'F4B '))
#: Уверенная проба распаковщика (у сырого H.264 неуверенная — 10: так бывают и случайные байты).
_CONFIDENT = 50
_DEMUXER_FAMILY = {'AnnexBDemuxer': 'h264', 'Mp4Demuxer': 'mp4', 'MkvDemuxer': 'x_matroska', 'TsDemuxer': 'mp2t'}


def audio_format(head):
    """Звук по шапке → `Format` или `None`."""
    name = microaudio.sniff(bytes(head))
    return BY_NAME[_SNIFFED[name]] if name in _SNIFFED else None


def _ftyp_brand(head):
    return bytes(head[8:12]) if len(head) >= 12 and head[4:8] == b'ftyp' else None


def video_format(head):
    """Видео по шапке → `Format` или `None`."""
    head = bytes(head)
    best, score = None, 0
    for demuxer in mv_demux.DEMUXERS:
        value = demuxer.probe(head)
        if value > score:
            best, score = demuxer, value
    if best is None or score < _CONFIDENT:
        return None
    family = _DEMUXER_FAMILY.get(best.__name__)
    if family == 'mp4':
        brand = _ftyp_brand(head)
        if brand in _NOT_VIDEO_BRANDS:
            return None
        return BY_NAME['quicktime' if brand == b'qt  ' else 'mp4']
    if family == 'x_matroska':
        return BY_NAME['webm' if b'webm' in head[:64] else 'x_matroska']
    return BY_NAME[family] if family else None


def recognize(head):
    """Звук или видео по шапке → `Format` или `None`."""
    return audio_format(head) or video_format(head)


def is_pcm_hint(hint):
    return hint in PCM_HINTS


def pcm_format(hint):
    """`audio/pcm_s16` → `s16`."""
    return hint[len('audio/pcm_'):] if hint in PCM_HINTS else None


# --- длительность по шапке (грубая цена в токенах) ---

def audio_duration_s(head, size):
    """Длительность звука по шапке, секунды, или `None`. У сжатых по кадрам — по доле шапки в весе файла (оценка
    сверху сойдёт: цена грубая по замыслу)."""
    head = bytes(head)
    try:
        info = microaudio.probe(head)
    except microaudio.AudioError:
        return None
    seconds = (info.duration_ms or 0) / 1000.0
    if info.format in ('mp3', 'aac', 'ogg') and len(head) < size and seconds > 0:
        seconds = max(seconds, seconds * size / len(head))
    return seconds if seconds > 0 else None


def _boxes(data, start, end):
    """Боксы ISO BMFF в [start, end): (тип, начало тела, конец)."""
    offset = start
    while offset + 8 <= end:
        size, kind = struct.unpack_from('>I4s', data, offset)
        header = 8
        if size == 1 and offset + 16 <= end:
            size, header = struct.unpack_from('>Q', data, offset + 8)[0], 16
        elif size == 0:
            size = end - offset
        if size < header:
            return
        yield kind, offset + header, min(offset + size, end)
        offset += size


def _mp4_duration(head):
    for kind, body, end in _boxes(head, 0, len(head)):
        if kind != b'moov':
            continue
        for child, cbody, cend in _boxes(head, body, end):
            if child != b'mvhd' or cbody + 4 > cend:
                continue
            version = head[cbody]
            if version == 1 and cbody + 32 <= cend:
                timescale, duration = struct.unpack_from('>IQ', head, cbody + 20)
            elif cbody + 20 <= cend:
                timescale, duration = struct.unpack_from('>II', head, cbody + 12)
            else:
                return None
            return duration / timescale if timescale else None
    return None


def _mkv_duration(head):
    """`Duration` (0x4489, float) и `TimecodeScale` (0x2AD7B1) сегмента Matroska в шапке."""
    scale = 1_000_000
    at = head.find(b'\x2a\xd7\xb1')
    if at >= 0 and at + 4 <= len(head):
        width = head[at + 3]
        length = {0x81: 1, 0x82: 2, 0x83: 3, 0x84: 4}.get(width)
        if length and at + 4 + length <= len(head):
            scale = int.from_bytes(head[at + 4:at + 4 + length], 'big') or scale
    for marker, fmt in ((b'\x44\x89\x88', '>d'), (b'\x44\x89\x84', '>f')):
        at = head.find(marker)
        if at >= 0 and at + 3 + struct.calcsize(fmt) <= len(head):
            ticks = struct.unpack_from(fmt, head, at + 3)[0]
            return ticks * scale / 1e9 if ticks > 0 else None
    return None


def video_duration_s(head, fmt):
    """Длительность ролика по шапке, секунды, или `None` (оглавление в конце файла, поток без длительности)."""
    head = bytes(head)
    if fmt.name in ('mp4', 'quicktime'):
        return _mp4_duration(head)
    if fmt.name in ('x_matroska', 'webm'):
        return _mkv_duration(head)
    return None
