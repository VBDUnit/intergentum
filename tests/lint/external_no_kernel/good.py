# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Код внешней среды: внешний мир напрямую и лёгкие классы стороны без ядра — можно."""
import subprocess

from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk


def encode(path):
    with open(path, 'rb') as source:
        data = source.read()
    subprocess.run(['true'], check=False)
    return DetachedBinaryChunk(data, type_hint='image/png')
