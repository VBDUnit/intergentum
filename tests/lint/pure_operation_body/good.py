# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чистая операция — функция своих аргументов и либ ядра."""
from kernel.atomic import pure_operation
from kernel.lib import strict_yaml


class Kernel:
    @pure_operation('kernel.text')
    def kernel_text_atomic(self, name):
        return strict_yaml.format_pair('tool', name)
