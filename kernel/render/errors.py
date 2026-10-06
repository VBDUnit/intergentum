# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки рендерера текста (арх 040 §6.4; ТЗ 1.12 §2.2). Каждая несёт позицию в шаблоне — строку и столбец
с единицы, — если она известна: ошибку читает автор шаблона, ему нужно место, а не стек вызовов."""


class TextRenderError(Exception):
    """База ошибок рендера: причина и место в шаблоне (`line`, `column`; `None`, если места нет)."""

    def __init__(self, message, line=None, column=None):
        self.line = line
        self.column = column
        where = f' (строка {line}, столбец {column})' if line is not None else ''
        super().__init__(message + where)


class TemplateSyntaxError(TextRenderError):
    """Шаблон не разбирается: незакрытый тег или блок, чужой закрывающий тег, неверный путь, глубина."""


class RenderBurnoutError(TextRenderError):
    """`burnout`: бюджет рендера («серотонин») исчерпан — операция, на которую не хватило, не выполнена."""


class RenderMissingKeyError(TextRenderError):
    """Значения нет, а политика отсутствующего ключа — `error`."""


class RenderReservedNameError(TextRenderError):
    """Корневой ключ данных занимает зарезервированное имя (`jinja_data`, `global*`, `now*`, `this`, `@*`)."""


class RenderValueTypeError(TextRenderError):
    """Значение недопустимого типа: преобразовать в текст нечем или обойти `{{#each}}` нельзя."""


class RenderAssertionError(TextRenderError):
    """Проверка дерева в `{{#iif}}` бросила исключение (заглушка, ошибка времени проверки)."""


class RenderAsyncAssertionError(TextRenderError):
    """Попытка синхронного рендера упёрлась в асинхронное утверждение, а решение — «ошибка» (константа `STRICT`)."""
