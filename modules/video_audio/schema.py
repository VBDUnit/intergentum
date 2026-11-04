# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля видео и звука (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).

Потолков на вредный вход нет: им занимаются библиотеки (вегетативная защита). `#@ default` в `settings.toml` обязан
совпадать с умолчаниями ниже."""
import dataclasses


@dataclasses.dataclass
class DecodeSettings:
    # 0 — без ограничения; отрицательное — «ядра минус столько», не меньше 1; положительное — столько, не больше ядер.
    max_processes: int = -1


@dataclasses.dataclass
class NativeSettings:
    enabled: bool = True


@dataclasses.dataclass
class KeyframesSettings:
    count: int = 16


@dataclasses.dataclass
class FramesSettings:
    max_per_call: int = 32


@dataclasses.dataclass
class SpectrogramSettings:
    canvas_pixels: int = 1_000_000
    text_rows: int = 60


@dataclasses.dataclass
class MeasureSettings:
    # Что мерит `audio_measure` без аргумента `what`: короткая сводка всего.
    what: str = 'summary'
    # Строк огибающей текстом (`TextEnvelope.max_rows`): шаг строки растёт, чтобы их было не больше.
    envelope_rows: int = 120
    # Линий спектра в отчёте `partials` (`max_lines`).
    partials_lines: int = 24


@dataclasses.dataclass
class SilenceSettings:
    threshold_db: float = -45.0
    min_seconds: float = 0.5


@dataclasses.dataclass
class ConvertSettings:
    default_format: str = 'wav'
    mp3_bitrate: int = 128


@dataclasses.dataclass
class LimitsAudioSettings:
    max_duration_sec: int = 600
    sample_rates: list[int] = dataclasses.field(default_factory=lambda: [16000, 24000, 44100, 48000])
    max_channels: int = 2
    max_bytes: int = 0


@dataclasses.dataclass
class LimitsVideoSettings:
    formats: list[str] = dataclasses.field(default_factory=lambda: ['video/mp4'])
    max_duration_sec: int = 300
    max_side: int = 1920
    max_bytes: int = 0


@dataclasses.dataclass
class CompressSettings:
    min_seconds: int = 10


@dataclasses.dataclass
class TokensSettings:
    audio_per_second: float = 32.0
    video_per_second: float = 300.0
    stub_tokens: int = 40
    # Длительность не узнать по шапке — оценка по весу файла и битрейту (кбит/с).
    audio_fallback_kbps: int = 128
    video_fallback_kbps: int = 2000


@dataclasses.dataclass
class AssertionsSettings:
    # true — все форматы, false — никакие, список — только эти (wav, flac, mp3, aac, ogg).
    auto_decode: bool | list[str] = True


@dataclasses.dataclass
class VideoAudioSettings:
    decode: DecodeSettings = dataclasses.field(default_factory=DecodeSettings)
    native: NativeSettings = dataclasses.field(default_factory=NativeSettings)
    keyframes: KeyframesSettings = dataclasses.field(default_factory=KeyframesSettings)
    frames: FramesSettings = dataclasses.field(default_factory=FramesSettings)
    spectrogram: SpectrogramSettings = dataclasses.field(default_factory=SpectrogramSettings)
    measure: MeasureSettings = dataclasses.field(default_factory=MeasureSettings)
    silence: SilenceSettings = dataclasses.field(default_factory=SilenceSettings)
    convert: ConvertSettings = dataclasses.field(default_factory=ConvertSettings)
    limits_audio: LimitsAudioSettings = dataclasses.field(default_factory=LimitsAudioSettings)
    limits_video: LimitsVideoSettings = dataclasses.field(default_factory=LimitsVideoSettings)
    compress: CompressSettings = dataclasses.field(default_factory=CompressSettings)
    tokens: TokensSettings = dataclasses.field(default_factory=TokensSettings)
    assertions: AssertionsSettings = dataclasses.field(default_factory=AssertionsSettings)
