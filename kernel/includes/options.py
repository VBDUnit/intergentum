# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опции включений файлов (арх 040 §6.3; ТЗ 1.12 §1 п.14, п.16)."""
import dataclasses

ON_CYCLE = ('error', 'empty', 'marker')
ON_MISSING = ('error', 'marker')
#: Глубина по умолчанию — 4 перехода, как у включений Claude Code (обратная совместимость — ТЗ 1.12 §1 п.14).
DEFAULT_DEPTH = 4
#: Один файл — до 1 МБ: промпты, роли и навыки — тексты в килобайты; мегабайт — с запасом на три порядка.
DEFAULT_INCLUDE_BYTES = 1 << 20
#: Результат — до 8 МБ: восемь файлов по пределу; больше — уже не промпт, а ошибка сборки.
DEFAULT_TOTAL_BYTES = 8 << 20
#: Файлов в графе — до 256: полка навыков в сотню с запасом вдвое.
DEFAULT_FILES = 256


def _positive(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f'{name} — целое больше нуля, получено {value!r}')


@dataclasses.dataclass(frozen=True, slots=True)
class IncludeOptions:
    max_depth: int = DEFAULT_DEPTH
    max_include_bytes: int = DEFAULT_INCLUDE_BYTES
    max_total_bytes: int = DEFAULT_TOTAL_BYTES
    max_files: int = DEFAULT_FILES
    include_once: bool = False
    on_cycle: str = 'error'
    on_missing: str = 'error'
    #: Корень (ТЗ 2.7 §4 К): включения — только из этой папки; путь вне неё или через символическую ссылку на пути
    #: внутри неё — по `on_missing`, файл не читается. `None` — без ограничения. Абсолютность проверяет дверь.
    root: str | None = None

    def __post_init__(self):
        for name in ('max_depth', 'max_include_bytes', 'max_total_bytes', 'max_files'):
            _positive(name, getattr(self, name))
        if not isinstance(self.include_once, bool):
            raise TypeError(f'include_once — bool, получено {self.include_once!r}')
        if self.on_cycle not in ON_CYCLE:
            raise ValueError(f'on_cycle — одно из {ON_CYCLE}, получено {self.on_cycle!r}')
        if self.root is not None and (not isinstance(self.root, str) or not self.root):
            raise TypeError(f'root — непустая строка или None, получено {self.root!r}')
        if self.on_missing not in ON_MISSING:
            raise ValueError(f'on_missing — одно из {ON_MISSING}, получено {self.on_missing!r}')


DEFAULT = IncludeOptions()
