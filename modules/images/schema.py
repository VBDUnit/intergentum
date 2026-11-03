# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля изображений (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).

Потолков на вредный вход нет (арх §13): этим занимается библиотека. `[vision].*` арх-дока сняты вместе с тулами
распознавания через подагента (решение владельца 26.10: смысл картинки извлекает роль «смотрящий», не тул)."""
import dataclasses


@dataclasses.dataclass
class NativeSettings:
    # Нативное ядро библиотеки — только в процессах-воркерах пула (решение владельца 26.10): процесс системы бинарь не
    # грузит. Выключено — чистый Python, результат тот же.
    enabled: bool = True


@dataclasses.dataclass
class RotateSettings:
    fill: str = 'black'


@dataclasses.dataclass
class DecodeSettings:
    # Скрипты (фасад Pillow) и команды оболочки ставят снимок прямо по EXIF при декодировании (арх §13, v26.112);
    # доезжает до них настройками поставщика при старте воркера (v26.113).
    auto_orient: bool = True


@dataclasses.dataclass
class JpegSettings:
    default_quality: int = 85


@dataclasses.dataclass
class LimitsImageSettings:
    # Пределы доводки под модель, когда карточка модели своих не называет (арх §13 — цели уменьшения, не защита).
    max_side: int = 2000
    max_pixels: int = 4_000_000
    max_bytes: int = 0


@dataclasses.dataclass
class CompressSettings:
    canvas_pixels: int = 1_000_000
    shrink_factor: int = 2
    max_side: int = 1000
    max_pixels: int = 1_000_000


@dataclasses.dataclass
class StoryboardSettings:
    # Раскадровка анимации для модели (письмо головной сессии 28.10, решение владельца): кадров не больше `max_frames`
    # (равномерно, с пропусками), сетка с подписями — в `canvas_pixels`, вес её сырья — в `max_bytes`.
    max_frames: int = 16
    canvas_pixels: int = 1_000_000
    max_bytes: int = 4_000_000
    caption: str = '{index}/{total} · {time} s'


@dataclasses.dataclass
class TokensSettings:
    # Грубая оценка цены в контексте (навык content-modules §6): площадь после доводки / пикселей на токен.
    pixels_per_token: int = 750
    chars_per_token: int = 4
    stub_tokens: int = 20


@dataclasses.dataclass
class ToolsSettings:
    # Дефолты опциональных аргументов тулов (навык tools §4).
    resize_filter: str = 'lanczos'
    ascii_cols: int = 100
    ascii_mode: str = 'auto'
    ascii_synthetic_top16: float = 0.5
    ascii_synthetic_repeat: float = 0.5
    line_width: int = 1
    text_size: int = 16
    text_bg_pad: int = 4
    text_bg_opacity: float = 0.75
    frame_duration_ms: int = 100
    watermark_opacity: float = 0.3
    canvas_color: str = 'white'


@dataclasses.dataclass
class ImagesSettings:
    native: NativeSettings = dataclasses.field(default_factory=NativeSettings)
    rotate: RotateSettings = dataclasses.field(default_factory=RotateSettings)
    decode: DecodeSettings = dataclasses.field(default_factory=DecodeSettings)
    jpeg: JpegSettings = dataclasses.field(default_factory=JpegSettings)
    limits_image: LimitsImageSettings = dataclasses.field(default_factory=LimitsImageSettings)
    compress: CompressSettings = dataclasses.field(default_factory=CompressSettings)
    storyboard: StoryboardSettings = dataclasses.field(default_factory=StoryboardSettings)
    tokens: TokensSettings = dataclasses.field(default_factory=TokensSettings)
    tools: ToolsSettings = dataclasses.field(default_factory=ToolsSettings)
