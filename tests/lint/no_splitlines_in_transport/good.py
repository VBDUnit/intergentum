# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт режет по \\n явно; слово в имени и тексте — не обращение к методу."""

SPLITLINES_NOTE = 'str.splitlines() запрещён'


def split(text):
    return text.split('\n')


def splitlines_free(text):
    return text.partition('\n')
