# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Класс в имени не совпал с формой определения."""


def kernel_fetch_page_async():  # НАРУШЕНИЕ
    return None


async def kernel_read_meta_non_atomic():  # НАРУШЕНИЕ
    return None
