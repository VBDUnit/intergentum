# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декодеры и кодировщики звука, конвертеры формата отсчёта (арх §9, §9.3).

Кодеки — только в пуле воркеров (`pool_only`, канон 043), маршрутизируемы: из них маршрутизатор строит «mp3 → PCM →
wav». Декодер отдаёт сырьё в формате отсчёта файла; закодированное читается окнами. Кодировщик MP3 пишет то, что умеет
формат: частоты 44100 (MPEG-1) и 16000/22050/24000 (MPEG-2), моно или стерео — иные частоты он ресемплирует к
ближайшей годной, больше двух каналов сводит в стерео: это часть кодирования с потерями, а не конвертация входа.

Тяжёлое (по каждому отсчёту на чистом Python) — только в пуле воркеров, как кодеки (решение владельца 02.11).
Конвертеры формата отсчёта — по паре на ребро маршрута (`converter_audio_pcm_<из>_to_pcm_<в>`): у маршрутизируемого
конвертера у входа один выход, а потери у пары свои (CANON-QUESTION в отчёте: арх §9 называет один конвертер
`converter_audio_sample_format`)."""
from kernel.multimodal import (EXECUTION_POOL_ONLY, Converter, Decoder, Encoder, Field,
                               SingleShotSession)
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.video_audio import formats, pcm
from modules.video_audio.effectors.audio_common import load_raw, map_tracks
from modules.video_audio.effectors.common import CODEC_DURATION, PROCESS_DURATION, PYTHON_COST, ChunkSource
from modules.video_audio.lib import microaudio

MP3_RATES = (44100, 24000, 22050, 16000)
#: Битность без потерь при переходе: целое уже в число с плавающей запятой — пока мантиссы хватает.
_EXACT = {'u8': 8, 's16': 16, 's24': 24, 's32': 32, 'f32': 24, 'f64': 53}


class DecodeSession(SingleShotSession):
    def process(self, input, parameters):
        return pcm.to_chunk(microaudio.decode(ChunkSource(input)))


class WavEncodeSession(SingleShotSession):
    def process(self, input, parameters):
        data = microaudio.encode(load_raw(input), 'wav')
        return DetachedBinaryChunk(data, type_hint='audio/wav', extension='wav')


def mp3_ready(sound):
    """Звук в том, что пишет кодировщик MP3: ≤ 2 каналов, частота из `MP3_RATES` (ближайшая не выше, иначе меньшая)."""
    if len(sound.tracks) > 2:
        sound = microaudio.remix_channels(sound, 'stereo')
    rate = sound.tracks[0].sample_rate
    if rate not in MP3_RATES:
        lower = [value for value in MP3_RATES if value <= rate]
        target = max(lower) if lower else min(MP3_RATES)
        sound = map_tracks(sound, lambda track: microaudio.resample(track, target))
    return sound


class Mp3EncodeSession(SingleShotSession):
    def process(self, input, parameters):
        data = microaudio.encode(mp3_ready(load_raw(input)), 'mp3', {'bitrate': parameters['bitrate']})
        return DetachedBinaryChunk(data, type_hint='audio/mpeg', extension='mp3')


class SampleFormatSession(SingleShotSession):
    def process(self, input, parameters):
        target = parameters['target']
        return pcm.to_chunk(map_tracks(load_raw(input), lambda track: microaudio.convert(track, target)))


def lossy_pair(source, target):
    """Потери перехода формата отсчёта: целевой формат хранит меньше точных бит или целое теряет дробь."""
    if source.startswith('f') and not target.startswith('f'):
        return True
    return _EXACT[target] < _EXACT[source]


def effectors(settings):
    """Паспорта: декодеры → кодировщики → конвертеры формата отсчёта."""
    common = dict(execution=EXECUTION_POOL_ONLY, max_duration=CODEC_DURATION, cost=PYTHON_COST)
    made = [Decoder(name=f'decoder_audio_{fmt.name}', session=DecodeSession, input_types=(fmt.hint,),
                    output_types=formats.PCM_HINTS, routable=True, lossy=False, **common)
            for fmt in formats.AUDIO]
    made += [
        Encoder(name='encoder_audio_wav', session=WavEncodeSession, input_types=formats.PCM_HINTS,
                output_types=('audio/wav',), routable=True, lossy=False, lossless_compression=False,
                lossy_compression=False, **common),
        Encoder(name='encoder_audio_mpeg', session=Mp3EncodeSession, input_types=formats.PCM_HINTS,
                output_types=('audio/mpeg',), parameters=(Field('bitrate', 'int', default=settings.convert.mp3_bitrate),),
                routable=True, lossy=True, lossless_compression=False, lossy_compression=True, **common),
    ]
    for source in formats.PCM_FORMATS:
        for target in formats.PCM_FORMATS:
            if source == target:
                continue
            made.append(Converter(name=f'converter_audio_pcm_{source}_to_pcm_{target}', session=SampleFormatSession,
                                  pairs={pcm.hint_of(source): pcm.hint_of(target)},
                                  parameters=(Field('target', 'str', default=target),), routable=True,
                                  lossy=lossy_pair(source, target), cost=PYTHON_COST,
                                  execution=EXECUTION_POOL_ONLY, max_duration=PROCESS_DURATION))
    return made
