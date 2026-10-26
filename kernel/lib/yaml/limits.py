# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потолки YAML ядра (ТЗ «полный YAML в ядре» §4): одни для всех профилей — тексты агентов и чужие конфиги
разбираются тем же конвейером. Потолок — `YamlLimitError` до выделения памяти, без усечений."""

__all__ = ('MAX_INPUT', 'MAX_DEPTH', 'MAX_NODES', 'MAX_EXPANSION', 'MAX_PLAIN_KEY', 'check_input', 'check_depth')

from kernel.lib.yaml.errors import YamlLimitError

#: Самые большие честные YAML (спеки OpenAPI) — единицы мегабайт; ×10 запаса.
MAX_INPUT = 64 * 1024 * 1024
#: Честные документы — десятки уровней вложенности.
MAX_DEPTH = 512
#: Узлов документа с учётом раскрытия ссылок: не больше этого и не больше `MAX_EXPANSION` × узлов источника
#: («миллион смехов» — 10 якорей по 10 ссылок дают 10¹⁰ — отказ по счёту на графе, до раскрытия).
MAX_NODES = 10_000_000
MAX_EXPANSION = 100
#: Неявный ключ (простой или в кавычках, без `? `) — на одной строке и не длиннее 1024 символов (спека §7.4.3).
MAX_PLAIN_KEY = 1024


def check_input(text):
    if len(text) > MAX_INPUT:
        raise YamlLimitError(f'текст YAML длиной {len(text)} больше потолка {MAX_INPUT} символов')


def check_depth(depth, line=0, column=1):
    if depth > MAX_DEPTH:
        raise YamlLimitError(f'вложенность глубже {MAX_DEPTH} уровней', line, column)
