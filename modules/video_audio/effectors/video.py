# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Паспорта видео-эффекторов (арх §9, §9.2). Сеансы — код внешней среды (`effectors/external_environment/video.py`),
паспорта ссылаются на них `ExternalClass` (модуль и класс — строковые литералы: ссылку проверяет линтер);
исполнение — только в пуле воркеров.

- `converter_video_<контейнер>_extract` — разбор контейнера (немаршрутизируемый, несколько выходов): звуковые дорожки
  чанками их собственного кодека, как есть (не отдаётся файлом — сырьём), субтитры текстом; `with_images` — ещё и кадры картинкой, не больше `max_images` (конвенция извлекателей);
- `converter_video_keyframes` — маршрутизируемый (арх §9.1: выход — N кадров независимо от длины ролика, перемотка
  к ключевым — дёшево);
- `converter_video_overview_frames` — тот же отбор со сроком для автоматического запроса;
- `converter_video_overview` — текстовые сведения контейнера без декода дорожек;
- `converter_video_subtitles` — реплики текстом (немаршрутизируемый);
- анализаторы: длительность, размер кадра, частота кадров — числа или None; дорожки, декодируемость, субтитры, сведения
  целиком — структуры.

Параметры `native` и `processes` у всех: ядро Rust по `[native].enabled`, предел процессов декода — вычисленный в
`init` из `[decode].max_processes` и числа ядер машины."""
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, Converter, ExternalClass, Field, Schema
from modules.video_audio import formats, frame_sampling, storyboard
from modules.video_audio.effectors.common import HEAD_DURATION, PYTHON_COST, VIDEO_DURATION

CONTAINERS = ('mp4', 'quicktime', 'x_matroska', 'webm', 'mp2t')
NUMBERS = ('duration_ms', 'width', 'height', 'frame_rate')
INFO_DURATION = HEAD_DURATION * 12
#: Предел кадрам внутри построения запроса. Явные тулы сохраняют обычный таймаут декодера.
OVERVIEW_FRAMES_DURATION = 60.0
_MEASUREMENT = Schema((Field('value', 'any', description='Число или None, если определить его нельзя'),))
_BOOL = Schema((Field('value', 'bool'),))
_INFO = Schema((Field('container', 'str'), Field('duration_s', 'any'), Field('width_px', 'any'),
                Field('height_px', 'any'), Field('frame_rate_fps', 'any'), Field('frame_count', 'any'),
                Field('tracks', 'list'), Field('is_decodable', 'bool'), Field('has_subtitles', 'bool'),
                Field('error', 'str', default='')))


def _span():
    return (Field('from_s', 'float', default=0.0), Field('to_s', 'float', default=-1.0))


def _info_analyzer(name, measure, schema, base):
    session = ExternalClass('modules.video_audio.effectors.external_environment.video', 'InfoSession')
    return Analyzer(name=name, session=session, input_types=formats.VIDEO_HINTS,
                    parameters=base + (Field('measure', 'str', default=measure),), output_schema=schema,
                    execution=EXECUTION_POOL_ONLY, cost=PYTHON_COST, max_duration=INFO_DURATION)


def effectors(settings, processes):
    """Паспорта: анализаторы → разбор контейнеров → ключевые кадры → субтитры."""
    base = (Field('native', 'bool', default=bool(settings.native.enabled)),
            Field('processes', 'int', default=int(processes)))
    hints = formats.VIDEO_HINTS
    pool = dict(execution=EXECUTION_POOL_ONLY, cost=PYTHON_COST, max_duration=VIDEO_DURATION)
    made = [_info_analyzer(f'analyzer_video_{what}', what, _MEASUREMENT, base) for what in NUMBERS]
    made += [
        _info_analyzer('analyzer_video_tracks', 'tracks', Schema((Field('container', 'str'), Field('tracks', 'list'))),
                       base),
        _info_analyzer('analyzer_video_is_decodable', 'is_decodable', _BOOL, base),
        _info_analyzer('analyzer_video_has_subtitles', 'has_subtitles', _BOOL, base),
        _info_analyzer('analyzer_video_info', 'all', _INFO, base),
    ]
    outputs = formats.AUDIO_HINTS + ('text/plain', 'image/bgra8')
    extract = ExternalClass('modules.video_audio.effectors.external_environment.video', 'ExtractSession')
    keyframes = ExternalClass('modules.video_audio.effectors.external_environment.video', 'KeyframesSession')
    sampling = base + (Field('count', 'int', default=settings.keyframes.count),
                       Field('exact', 'bool', default=False))
    for name in CONTAINERS:
        hint = formats.BY_NAME[name].hint
        made.append(Converter(name=f'converter_video_{name}_extract', session=extract,
                              pairs=tuple((hint, out) for out in outputs),
                              parameters=base + (Field('track', 'str', default=''),
                                                 Field('decode_audio', 'bool', default=False),
                                                 Field('with_images', 'bool', default=False),
                                                 Field('max_images', 'int', default=settings.keyframes.count),
                                                 Field('exact', 'bool', default=False)) + _span(),
                              routable=False, lossy=False, **pool))
    made += [
        Converter(name='converter_video_overview',
                  session=ExternalClass('modules.video_audio.effectors.external_environment.video', 'OverviewSession'),
                  pairs={hint: 'text/plain' for hint in hints}, parameters=base, routable=False, lossy=True,
                  execution=EXECUTION_POOL_ONLY, cost=PYTHON_COST, max_duration=INFO_DURATION),
        Converter(name='converter_video_overview_frames', session=keyframes,
                  pairs={hint: 'image/bgra8' for hint in hints}, parameters=sampling + _span(),
                  routable=False, lossy=True, **(pool | {'max_duration': OVERVIEW_FRAMES_DURATION})),
        Converter(name='converter_video_keyframes',
                  session=keyframes,
                  pairs={hint: 'image/bgra8' for hint in hints},
                  parameters=sampling + (Field('subtitles', 'bool', default=False),) + _span(),
                  routable=True, lossy=True, **pool),
        Converter(name='converter_video_keyframes_subtitles',
                  session=keyframes,
                  pairs=tuple((hint, out) for hint in hints for out in ('image/bgra8', 'text/plain')),
                  parameters=sampling + (Field('subtitles', 'bool', default=True),) + _span(),
                  routable=False, lossy=True, **pool),
        Converter(name=storyboard.EFFECTOR,
                  session=ExternalClass('modules.video_audio.effectors.external_environment.video', 'StoryboardSession'),
                  pairs=tuple((hint, out) for hint in hints for out in ('image/png', 'image/bgra8')),
                  parameters=base + (Field('count', 'int', default=settings.keyframes.count),) + _span(),
                  output_stream=True, routable=False, lossy=True, **pool),
        Converter(name=frame_sampling.EFFECTOR,
                  session=ExternalClass('modules.video_audio.effectors.external_environment.video',
                                        'FrameSamplesSession'),
                  pairs=tuple((hint, out) for hint in hints for out in ('image/png', 'image/bgra8')),
                  parameters=base + (Field('times_s', 'list'), Field('crop', 'list', default=[]),
                                     Field('png', 'bool', default=False)),
                  output_stream=True, routable=False, lossy=True, **pool),
        Converter(name='converter_video_subtitles',
                  session=ExternalClass('modules.video_audio.effectors.external_environment.video', 'SubtitlesSession'),
                  pairs={hint: 'text/plain' for hint in hints},
                  parameters=base + (Field('track', 'str', default=''),) + _span(),
                  routable=False, lossy=False, **pool),
    ]
    return made
