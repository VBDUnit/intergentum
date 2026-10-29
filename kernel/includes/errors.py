# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки включений файлов (арх 040 §6.3; ТЗ 1.12 §2.3)."""


class IncludeError(Exception):
    """База ошибок семейства включений."""


class IncludeCycleError(IncludeError):
    """Включение файла, который ещё собирается (`on_cycle = "error"`): текст несёт цепочку путей."""


class IncludeMissingError(IncludeError):
    """Файла включения нет (`on_missing = "error"`)."""


class IncludeLimitError(IncludeError):
    """Превышен лимит `IncludeOptions`: глубина, размер файла, размер результата, число файлов."""


class IncludeOutsideRootError(IncludeError):
    """Путь включения выходит из корня `IncludeOptions.root` (`on_missing = "error"`): после приведения он вне папки
    или на пути внутри неё стоит символическая ссылка; файл не читался."""


class IncludeNotCachedError(IncludeError):
    """Синхронная подстановка: содержимого включения нет в переданном кеше (на диск она не ходит никогда)."""
