# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Внешний мир напрямую: ни надзора, ни трассы, ни снимков."""
import os
import time


def read_settings_non_atomic(path):
    stamp = time.time()  # НАРУШЕНИЕ
    home = os.environ.get('HOME')  # НАРУШЕНИЕ
    with open(path) as f:  # НАРУШЕНИЕ
        return f.read(), stamp, home
