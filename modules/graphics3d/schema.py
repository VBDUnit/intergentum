# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля трёхмерной графики (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).

Потолки аргументов тулов настройками не задаются (арх §13: из физики задачи, таблицей `limits.py`). `[tokens]` и
`[render].show_progress` — сверх таблицы §13 (цена сцены в контексте — `get_<подсказка>_tokens`, §6.4; показ рендера
по ходу — решение владельца 04.11)."""
import dataclasses

from modules.graphics3d.lib.micro3d.core.names import MIN_LABEL_CAP
from modules.graphics3d.limits import VIEWPORT_SIDE


@dataclasses.dataclass
class SceneSettings:
    unit: float = 1.0


@dataclasses.dataclass
class InfoSettings:
    faces: bool = True


@dataclasses.dataclass
class ReportSettings:
    compact_faces: int = 30
    compact_tail: int = 0


@dataclasses.dataclass
class CreateSettings:
    segments: int = 32
    rings: int = 16
    sides: int = 16


@dataclasses.dataclass
class MeshSettings:
    amount: float = 0.1
    inset: float = 0.1
    edge_angle: float = 30.0


@dataclasses.dataclass
class CadSettings:
    sketch_tolerance: float = 1e-4


@dataclasses.dataclass
class ViewportSettings:
    reject_empty_frame: bool = True
    light_coverage_warnings: bool = True
    max_size: int = 800
    views: list[str] = dataclasses.field(default_factory=lambda: ['front', 'right', 'top', 'iso'])
    hardware: bool = True
    color_samples: str = 'auto'

    def __post_init__(self):
        if self.color_samples not in ('auto', 'always', 'off'):
            raise ValueError('viewport.color_samples: auto, always or off')


@dataclasses.dataclass
class FrameWarningSettings:
    exposure_warning_stops: float = 16.0
    dark_luma: int = 8
    bright_luma: int = 247
    extreme_percent: float = 99.0
    uniform_span: int = 4
    uniform_tail_percent: float = 1.0
    contrast_span: int = 32
    contrast_tail_percent: float = 5.0
    min_visible_samples: int = 32

    def __post_init__(self):
        if not 0 < self.exposure_warning_stops <= 64:
            raise ValueError("frame_warnings.exposure_warning_stops must be in (0, 64]")
        if not 0 <= self.dark_luma < self.bright_luma <= 255:
            raise ValueError('frame_warnings: expected 0 <= dark_luma < bright_luma <= 255')
        if not (0 <= self.uniform_span <= 255 and 0 <= self.contrast_span <= 255):
            raise ValueError('frame_warnings: spans must be in [0, 255]')
        if not (0 <= self.uniform_tail_percent <= 49 and 0 <= self.contrast_tail_percent <= 49):
            raise ValueError('frame_warnings: tail percentages must be in [0, 49]')
        if not (0.01 <= self.extreme_percent <= 100 and 1 <= self.min_visible_samples <= 64000):
            raise ValueError('frame_warnings: invalid coverage or visible sample count')


@dataclasses.dataclass
class ViewsSettings:
    size: int = 256
    preview_legend_limit: int = 128
    markup_level: str = 'surface'
    node_level_bodies: int = 20
    wireframe: bool = False
    # One quarter of bounding-sphere radius: same physical neighbourhood under uniform scaling.
    ao_radius_ratio: float = 0.25
    # Existing SSAO defaults: bounded 8 px neighbourhood, 16 samples; half-strength keeps palette readable.
    ao_radius_px: int = 8
    ao_samples: int = 16
    ao_strength: float = 0.5
    # Library's tested 7 px minimum after a 2:1 reduction (1024 px collage -> 512 px provider).
    label_min_cap: int = 14

    def __post_init__(self):
        if self.preview_legend_limit < 1:
            raise ValueError('views.preview_legend_limit: at least one entry')
        if not 0 <= self.ao_strength <= 1:
            raise ValueError('views.ao_strength: a finite number in [0, 1]')
        if not 0 < self.ao_radius_ratio <= 1:
            raise ValueError('views.ao_radius_ratio: a finite fraction in (0, 1]')
        if not 1 <= self.ao_radius_px <= 64:
            raise ValueError('views.ao_radius_px: integer 1–64 (SSAO library limit)')
        if not 1 <= self.ao_samples <= 256:
            raise ValueError('views.ao_samples: integer 1–256 (SSAO library limit)')
        if not MIN_LABEL_CAP <= self.label_min_cap <= VIEWPORT_SIDE[1]:
            raise ValueError(f'views.label_min_cap: integer {MIN_LABEL_CAP}–{VIEWPORT_SIDE[1]}')


@dataclasses.dataclass
class AsciiViewsSettings:
    views: list[str] = dataclasses.field(default_factory=lambda: ['front', 'right', 'top', 'iso'])
    cols: int = 60
    rows: int = 30


@dataclasses.dataclass
class RenderSettings:
    engine: str = 'WORKBENCH'
    resolution_x: int = 640
    resolution_y: int = 480
    samples: int = 1
    # Множитель запаса работы буферного процесса финальной трассировки.
    work_budget_multiplier: float = 2.0
    # Предел процессов рендера на машину (знаки — как у `[decode].max_processes` видео): 0 — все ядра; отрицательное —
    # ядра минус столько, не меньше 1; положительное — столько, но не больше ядер.
    max_processes: int = -1
    # Рендер видно по ходу работы (решение владельца 04.11): выключено — эффектор отдаёт только итоговый кадр.
    show_progress: bool = True
    # Как часто отдавать промежуточный кадр: доля кадра (0 < f ≤ 1) — по тайлам у обычных рендереров, по проходам у
    # прогрессивного (`progress_every` либы).
    progress_every: float = 0.05

    def __post_init__(self):
        if not 0 <= self.work_budget_multiplier <= 1000:
            raise ValueError('render.work_budget_multiplier: number from 0 to 1000')


@dataclasses.dataclass
class ViewerSettings:
    # Снимок для просмотрщика в окне интерфейса (арх §6.4): пропорция кадра камеры и сторона запекания процедурных
    # полей материалов; запасная картинка без WebGL2 — того же размера.
    width: int = 1280
    height: int = 720
    bake_size: int = 256


@dataclasses.dataclass
class TurntableSettings:
    frames: int = 24


@dataclasses.dataclass
class LimitsSettings:
    # Множитель вегетативного запаса либы на операцию (запас работы и потолок живой памяти).
    multiplier: float = 1.0


@dataclasses.dataclass
class TokensSettings:
    # Грубая цена сцены в контексте (арх §6.4): плашка + «первый взгляд» фиксированного размера (картинка видов или
    # ASCII-виды — берётся большее: анализатор не знает, какую модель кормят).
    pixels_per_token: int = 750
    chars_per_token: int = 4
    stub_tokens: int = 20
    # Картинка EXR / HDR в контексте: площадь не больше этой (доводка под модель по умолчанию — как у картинок).
    max_pixels: int = 4_000_000


@dataclasses.dataclass
class AxesSettings:
    # Таблица осей новых сцен (маски `micro3d_masks.axes`): ось Blender → ось ядра со знаком; свободен поворот вокруг
    # вертикали, сцена хранит свою таблицу в контейнере.
    x: str = '+x'
    y: str = '-z'
    z: str = '+y'


@dataclasses.dataclass
class Graphics3dSettings:
    scene: SceneSettings = dataclasses.field(default_factory=SceneSettings)
    axes: AxesSettings = dataclasses.field(default_factory=AxesSettings)
    info: InfoSettings = dataclasses.field(default_factory=InfoSettings)
    report: ReportSettings = dataclasses.field(default_factory=ReportSettings)
    create: CreateSettings = dataclasses.field(default_factory=CreateSettings)
    mesh: MeshSettings = dataclasses.field(default_factory=MeshSettings)
    cad: CadSettings = dataclasses.field(default_factory=CadSettings)
    frame_warnings: FrameWarningSettings = dataclasses.field(default_factory=FrameWarningSettings)
    viewport: ViewportSettings = dataclasses.field(default_factory=ViewportSettings)
    views: ViewsSettings = dataclasses.field(default_factory=ViewsSettings)
    ascii_views: AsciiViewsSettings = dataclasses.field(default_factory=AsciiViewsSettings)
    render: RenderSettings = dataclasses.field(default_factory=RenderSettings)
    viewer: ViewerSettings = dataclasses.field(default_factory=ViewerSettings)
    turntable: TurntableSettings = dataclasses.field(default_factory=TurntableSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    tokens: TokensSettings = dataclasses.field(default_factory=TokensSettings)
