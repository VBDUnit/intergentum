# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализатор длины текста."""
from kernel.multimodal import SingleShotSession


class LengthSession(SingleShotSession):
    def process(self, input, parameters):
        return {'length': len(input.text)}
