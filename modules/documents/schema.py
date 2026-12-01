# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля документов (арх §13); проверяется ядром."""
import dataclasses

IMAGE_ATTACHMENT_BYTES = 32 * 1024 * 1024


@dataclasses.dataclass
class ReadSettings:
    default_format: str = 'markdown'
    hidden_mode: str = 'ignore'
    pdf_show_uncertain: bool = True
    pptx_show_uncertain: bool = True


@dataclasses.dataclass
class GostSettings:
    default_style: str = 'gost-7.32'


@dataclasses.dataclass
class CreateSettings:
    max_attachment_bytes: int = IMAGE_ATTACHMENT_BYTES


@dataclasses.dataclass
class RenderSettings:
    default_dpi: int = 150
    max_pages_per_call: int = 20
    thumb_width: int = 160
    # Шрифты, названные документом, с машины (или метрические двойники); выключено — встроенные гарнитуры.
    system_fonts: bool = True


@dataclasses.dataclass
class PdfSettings:
    # Частей `split_pdf` за вызов: каждая — вложение-плашка в ленте вызвавшего (≈ `[tokens].stub_tokens`); 40 —
    # постраничная разбивка договора или пачки скана, 2× кэпа `render_pages` (там картинки, здесь плашки).
    split_max_parts: int = 40


@dataclasses.dataclass
class PlotSettings:
    default_format: str = 'png'
    default_theme: str = 'clean'
    formula_dpi: int = 200
    chart_width: int = 1200


@dataclasses.dataclass
class SearchSettings:
    max_images: int = 50
    snippet_chars: int = 160
    max_matches: int = 50
    max_files: int = 50
    max_unpacked_bytes: int = 67108864

    def __post_init__(self):
        if not 1 <= self.max_files <= 500:
            raise ValueError('[search].max_files must be in 1..500')
        if self.max_unpacked_bytes < 1:
            raise ValueError('[search].max_unpacked_bytes must be positive')


@dataclasses.dataclass
class CompressSettings:
    max_images_in_answer: int = 10


@dataclasses.dataclass
class TokensSettings:
    # Документ уходит модели плашкой (арх §6): цена в контексте — плашка, не содержимое.
    stub_tokens: int = 40


@dataclasses.dataclass
class DocumentsSettings:
    read: ReadSettings = dataclasses.field(default_factory=ReadSettings)
    gost: GostSettings = dataclasses.field(default_factory=GostSettings)
    create: CreateSettings = dataclasses.field(default_factory=CreateSettings)
    render: RenderSettings = dataclasses.field(default_factory=RenderSettings)
    pdf: PdfSettings = dataclasses.field(default_factory=PdfSettings)
    plot: PlotSettings = dataclasses.field(default_factory=PlotSettings)
    search: SearchSettings = dataclasses.field(default_factory=SearchSettings)
    compress: CompressSettings = dataclasses.field(default_factory=CompressSettings)
    tokens: TokensSettings = dataclasses.field(default_factory=TokensSettings)
