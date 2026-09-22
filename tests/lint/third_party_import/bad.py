# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторонний пакет: зависимостей у системы ровно ноль."""
import requests  # НАРУШЕНИЕ
from PIL import Image  # НАРУШЕНИЕ


def fetch_non_atomic(url):
    return requests.get(url), Image
