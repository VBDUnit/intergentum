# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Typhon: безопасный интерпретатор и движок TyphonRegex.

Публичная поверхность узкая: run / run_async — запуск чужого кода (по умолчанию в ОТДЕЛЬНОМ процессе,
это рубеж изоляции); пространство tre — регулярные выражения (tre.search и т.д.); дверь хоста
(set_host / get_host / HostMethods, set_process_io / get_process_io / ProcessIOMethods); и типы
для разбора результата: RunResult, TyphonError, ErrorKind, Position. Всё остальное — внутреннее: доступно
из подмодулей (typhon_light.evaluator, typhon_light.serotonin, typhon_light.values, typhon_light.lang, typhon_light.config,
typhon_light.regex и т.д.), но в публичный интерфейс не входит.
"""

__version__ = "0.6.11"

from .errors import TyphonError, ErrorKind, Position
from .evaluator import RunResult
from .api import run, run_async, analyze, analyze_async, aclose
from .api import set_process_io, get_process_io, set_host, get_host
from .parameters import TyphonLightRunParameters
from .pool.process_io import ProcessIOMethods
from .host import HostMethods
from .analyze import AnalyzeResult
from . import tre
from .language_prompt import get_language_prompt

__all__ = [
    "run", "run_async", "RunResult",
    "analyze", "analyze_async", "AnalyzeResult",
    "TyphonError", "ErrorKind", "Position",
    "tre",
    "get_language_prompt",
    "aclose",
    "set_process_io",
    "get_process_io",
    "ProcessIOMethods",
    "set_host",
    "get_host",
    "HostMethods",
    "TyphonLightRunParameters",
]
