# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль зовёт акт от своего имени — идентичность из контекста действия."""


def own_call(act):
    return act.run()
