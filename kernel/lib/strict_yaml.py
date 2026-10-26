# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строгий YAML ядра — текст лент: вызовы тулов, первое сообщение, права, роли, встроенные деревья (приложение к
ТЗ 1.10 §11; арх 044 §5а: единственный источник правды о формате вызова живёт в ядре).

Фасад над YAML ядра (`kernel.lib.yaml`) со строгим профилем (`schema='strict'`; решение архитектора 24.10 «не
плодить сущности», ТЗ «полный YAML в ядре» §5): имена и сигнатуры прежние, поведение — прежнее плюс кавычки и flow
при чтении. Подмножество, скаляры, писатель — см. `kernel/lib/yaml/strict.py`."""

__all__ = ('StrictYamlError', 'loads', 'dumps', 'format_pair')

from kernel.lib.yaml.strict import StrictYamlError, dumps, format_pair, loads
