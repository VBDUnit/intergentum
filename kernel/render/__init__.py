# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шаблонный рендерер текста ядра (арх 040 §6.4; ТЗ 1.12; записка `design_text_render.md`).

Два синтаксиса: мир данных `{{…}}` в стиле Handlebars (подстановка, дефолт, `if`/`iif`/`each`/`raw`/`lod`, `else`,
`this`, `@index`, `@key`, `../`, пространства `global.*` и `now.*`) и мир вариативности `{a|b}` в стиле Dynamic
Prompts (веса, вложенность). Снаружи — двери `Kernel`: `kernel_try_render_text_non_atomic`,
`kernel_render_text_async`, `kernel_parse_text_template_non_atomic`.
"""
from kernel.render.errors import (RenderAssertionError, RenderAsyncAssertionError, RenderBurnoutError,
                                  RenderMissingKeyError, RenderReservedNameError, RenderValueTypeError,
                                  TemplateSyntaxError, TextRenderError)
from kernel.render.options import (DEFAULT, MISSING_POLICIES, RULES_PARAMETERS, STRICT, TEMPLATE_ONLY,
                                   VARIANTS_ONLY, AsyncDecision, TextRenderOptions)
from kernel.render.parser import TextTemplate

__all__ = [name for name in dir() if not name.startswith('_')]
