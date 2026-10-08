# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сам маленький читатель — единственное место точки входа, где файл открывается мимо актов."""


def read_bytes(path, limit):
    with open(path, 'rb') as stream:
        return stream.read(limit + 1)
