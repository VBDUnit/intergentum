# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подсказки типа контента (арх 043 §7; ТЗ 1.11г §1 п.10, §2.7) — чистые функции без побочных эффектов.

Каноническая нормализация «подсказка → фрагмент имени эффектора»: нижний регистр, `/` и любые недопустимые для имени
символы → `_` (`image/png` → `image_png`, искомый анализатор токенов — `get_image_png_tokens`). Функция одна на
систему: две самописные нормализации в разных местах гарантируют тихое «анализатор не найден». Модулям она доступна
дверью менеджера мультимодального контента `kernel_normalize_type_hint_atomic` (либы ядра модули напрямую не зовут).
"""

#: Тип текстового чанка без подсказки.
TEXT_PLAIN = 'text/plain'
#: Тип бинарного чанка без подсказки (общепринятое «просто байты»).
OCTET_STREAM = 'application/octet-stream'


def normalize_type_hint(hint):
    """Подсказка типа → фрагмент имени: латиница, цифры и `_`, нижний регистр."""
    if not isinstance(hint, str):
        raise TypeError(f'подсказка типа — строка, получено {type(hint).__name__}')
    if not hint or not hint.isascii():
        raise ValueError(f'подсказка типа — непустая строка ASCII вида «image/png», получено {hint!r}')
    return ''.join(char if char.isalnum() or char == '_' else '_' for char in hint.lower())
