# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт режет текст по splitlines: он рвёт и по \\v, а это перенос внутри сообщения."""


def split(text, data):
    lines = text.splitlines()  # НАРУШЕНИЕ
    raw = data.splitlines(keepends=True)  # НАРУШЕНИЕ
    return lines, raw, str.splitlines  # НАРУШЕНИЕ
