# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Код «внешней среды» для теста: процесс системы его не импортирует — менеджер ссылается на класс строками."""

from kernel.entities.chunks import TextChunk
from kernel.multimodal import SingleShotSession
from tests._support import world


class Codec(SingleShotSession):
    def process(self, input, parameters):
        return TextChunk(f'декодировано в {world.getpid()}', type_hint='text/plain')
