# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Подключатель фасада документов (python-docx, openpyxl, python-pptx, pypdf, markitdown) для TyphonHeavy —
исполняется В ВОРКЕРЕ песочницы, не в процессе системы.

Сам фасад (`_documentsfacade.py` рядом; подчёркивание — служебный файл, каталог TyphonHeavy его не берёт) пишет
фасадописатель, и он импортирует либы модуля по коротким именам. Путь к либе — забота владельца фасада, а не
TyphonHeavy (решение архитектора 20.10): этот файл кладёт папку либ модуля в путь импорта воркера, загружает фасад по
пути и отдаёт загрузчику его объявление (`ФАСАД`) — регистрирует загрузчик."""
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.realpath(__file__))
_LIBS = os.path.join(os.path.dirname(_HERE), 'lib')
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

_spec = importlib.util.spec_from_file_location('documents_documentsfacade', os.path.join(_HERE, '_documentsfacade.py'))
_facade = importlib.util.module_from_spec(_spec)
# The support module is private to the facades, outside the installed libraries.
sys.path.insert(0, _HERE)
try:
    _spec.loader.exec_module(_facade)
finally:
    sys.path.remove(_HERE)

ФАСАД = _facade.ФАСАД
