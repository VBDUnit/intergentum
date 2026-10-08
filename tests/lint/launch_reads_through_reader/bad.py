# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Точка входа читает конфиг сама, мимо маленького читателя: в записи сборки этого чтения не будет."""


def read_settings(path):
    with open(path, 'rb') as stream:  # НАРУШЕНИЕ
        return stream.read()
