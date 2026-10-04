# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Код внешней среды поднимает ядро системы: сборка ядра, точка входа процесса, протокол модуля."""
import subprocess
import kernel.kernel  # НАРУШЕНИЕ
from launch import worker  # НАРУШЕНИЕ
from modules.demo import main  # НАРУШЕНИЕ


def start():
    from kernel.kernel import Kernel  # НАРУШЕНИЕ
    return Kernel(), subprocess, worker, main, kernel  # НАРУШЕНИЕ
