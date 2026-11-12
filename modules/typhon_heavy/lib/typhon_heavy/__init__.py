# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Typhon: безопасный интерпретатор и движок TyphonRegex.

Публичная поверхность узкая: run / run_async — запуск чужого кода (по умолчанию в ОТДЕЛЬНОМ процессе,
это рубеж изоляции); пространство tre — регулярные выражения (tre.search и т.д.); и типы
для разбора результата: RunResult, TyphonError, ErrorKind, Position. Всё остальное — внутреннее: доступно
из подмодулей (typhon_heavy.evaluator, typhon_heavy.serotonin, typhon_heavy.values, typhon_heavy.lang, typhon_heavy.config,
typhon_heavy.regex и т.д.), но в публичный интерфейс не входит.
"""

__version__ = "0.11.1"

from .errors import TyphonError, ErrorKind, Position
from .evaluator import RunResult
from .api import (run, run_async, analyze, analyze_async, aclose, set_process_io, set_host, get_host,
                  configure, get_configuration,
                  set_pool_limits, set_timeouts, set_memory_limits,
                  register_facade,
                  unregister_facade, help_group, help_members,
                  registered_types, registered_libraries, catalog, catalog_async, create, allow_facade_directory, allow_core_directory,
                  set_provider_settings, get_provider_settings,
                  get_facades_prompt,
                  get_language_prompt, get_language_and_facades_prompt)
from .analyze import AnalyzeResult
# ⚠ Декораторы берутся из ПАКЕТА РАЗМЕТКИ, а не из недр библиотеки: тот же файл импортирует
# фасад в обычном Python, где Typhon не установлен.
from .facade_kit import typhon_type, typhon_visible, typhon_release
# Протокол объекта фасада (0.10.0): пометки, «не моё» и конец потока.
from .facade_kit import (typhon_getitem, typhon_setitem, typhon_delitem, typhon_delattr,
                         typhon_iter, typhon_next, typhon_len, typhon_contains, typhon_bool,
                         typhon_str, typhon_repr, typhon_int, typhon_float, typhon_operator,
                         typhon_unary, typhon_compare, typhon_exclude, NOT_MINE, STOP)
# Вызов типа как класса в Python (0.11.0): `Font(bold=True)`.
from .facade_kit import typhon_constructor
from .values.DANGER_facade import TyphonCustomType
from .values.DANGER_facade_object import Facade, Group
from .run_params import TyphonHeavyRunParameters
from .milieu import Milieu
from .host import HostMethods, describe_worker
from .pool.process_io import ProcessIOMethods
from . import tre

__all__ = [
    "run", "run_async", "RunResult",
    "analyze", "analyze_async", "AnalyzeResult",
    # Закрытие асинхронного пула, подстановка запуска процессов и двери хоста.
    "aclose", "set_process_io", "set_host", "get_host", "HostMethods", "describe_worker",
    "ProcessIOMethods",
    # ⚠ Настройка пределов: раньше размер пула и таймауты были зашиты намертво, и дотянуться
    # до них было неоткуда.
    "configure", "get_configuration", "set_pool_limits", "set_timeouts", "set_memory_limits",
    "register_facade", "unregister_facade", "help_group", "help_members",
    "registered_types", "registered_libraries", "catalog", "catalog_async", "create", "allow_facade_directory", "allow_core_directory",
    "set_provider_settings", "get_provider_settings",
    "get_facades_prompt", "get_language_prompt", "get_language_and_facades_prompt",
    "TyphonCustomType", "typhon_type", "typhon_visible", "typhon_release", "Milieu",
    "typhon_getitem", "typhon_setitem", "typhon_delitem", "typhon_delattr", "typhon_iter",
    "typhon_next", "typhon_len", "typhon_contains", "typhon_bool", "typhon_str",
    "typhon_repr", "typhon_int", "typhon_float", "typhon_operator", "typhon_unary",
    "typhon_compare", "typhon_exclude", "NOT_MINE", "STOP", "typhon_constructor",
    "Facade", "Group", "TyphonHeavyRunParameters",
    "TyphonError", "ErrorKind", "Position",
    "tre",
]
