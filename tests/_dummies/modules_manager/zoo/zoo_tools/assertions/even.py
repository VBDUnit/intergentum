# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение «чётное»."""


def is_even(argument):
    return isinstance(argument, int) and argument % 2 == 0


def _ru(params):
    return 'чётное'


def _en(params):
    return 'even'


def prose():
    return {'ru': _ru, 'en': _en}
