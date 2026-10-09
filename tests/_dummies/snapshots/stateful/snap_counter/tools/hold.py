# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул-долгожитель: живёт, пока активность не снесут — даёт инструментальную активность для пер-туловой пары."""
import asyncio

DESCRIPTION = {'ru': 'держать активность живой', 'en': 'keep the activity alive'}


async def body(**kwargs):
    while True:
        await asyncio.sleep(0.02)
