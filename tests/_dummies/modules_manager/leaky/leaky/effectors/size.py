# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализатор-фикстура."""
from kernel.multimodal import SingleShotSession


class SizeSession(SingleShotSession):
    def process(self, input, parameters):
        return {"value": input.size}
