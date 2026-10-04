# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Код «внешней среды» для теста: процесс системы его не импортирует — менеджер ссылается на класс строками."""
import os

from kernel.entities.chunks import TextChunk
from kernel.multimodal import SingleShotSession


class Codec(SingleShotSession):
    def process(self, input, parameters):
        return TextChunk(f'декодировано в {os.getpid()}', type_hint='text/plain')
