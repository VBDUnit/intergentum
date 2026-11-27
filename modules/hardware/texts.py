# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Локализованные сообщения сборщика."""
import os
import tomllib

from kernel.acts import names
from kernel.render import VARIANTS_ONLY
from modules.hardware import state

_KEYS = frozenset(('invalid', 'none', 'start', 'exchange', 'cleanup', 'aborted', 'truncated'))
_STATUS = {
    'ru': {'ok': 'получено', 'partial': 'частично', 'unavailable': 'недоступно',
           'unsupported': 'не поддерживается', 'disabled': 'выключено', 'true': 'да', 'false': 'нет',
           'detected': 'обнаружено', 'not_detected': 'не обнаружено', 'unknown': 'неизвестно',
           'base': 'базовая', 'nominal': 'номинальная', 'reported_max': 'заявленный максимум',
           'active': 'включён', 'inactive': 'выключен', 'nvapi': 'NVAPI', 'windows_label': 'имя выхода Windows',
           'non_nvidia_output': 'выход другого производителя', 'default': 'признаков Surround нет',
           'panels': 'число панелей', 'horizontal': 'горизонтальный ряд', 'vertical': 'вертикальный ряд',
           'driver': 'данные драйвера', 'estimate': 'оценка', 'bezel_correction': 'компенсация рамок',
           'full': 'полный', 'limited': 'ограниченный', 'bits': 'бита'},
    'en': {'ok': 'available', 'partial': 'partial', 'unavailable': 'unavailable',
           'unsupported': 'unsupported', 'disabled': 'disabled', 'true': 'yes', 'false': 'no',
           'detected': 'detected', 'not_detected': 'not detected', 'unknown': 'unknown',
           'base': 'base', 'nominal': 'nominal', 'reported_max': 'reported maximum',
           'active': 'active', 'inactive': 'inactive', 'nvapi': 'NVAPI', 'windows_label': 'Windows output name',
           'non_nvidia_output': 'non-NVIDIA output', 'default': 'no Surround evidence',
           'panels': 'panel count', 'horizontal': 'horizontal row', 'vertical': 'vertical row',
           'driver': 'driver data', 'estimate': 'estimate', 'bezel_correction': 'bezel correction',
           'full': 'full', 'limited': 'limited', 'bits': 'bits'},
}


def load(ctx, folder):
    read = ctx.kernel_get_act_atomic(names.FS_FILE_READ_ACT_NAME)
    banks = {}
    for language in _STATUS:
        data = read.run(os.path.join(folder, 'banks', language + '.toml')).value
        bank = tomllib.loads(data.decode('utf-8'))['templates']
        if set(bank) != _KEYS or not all(isinstance(text, str) and text for text in bank.values()):
            raise ValueError('invalid hardware text bank')
        banks[language] = bank
    return banks


def language():
    found, value = state.CTX.kernel_global_try_get_atomic('kernel_language')
    return value if found and value in _STATUS else 'en'


def variant(key):
    return state.CTX.kernel_try_render_text_non_atomic(state.TEXTS[language()][key], None, VARIANTS_ONLY)


def label(key):
    return _STATUS[language()].get(key, key)
