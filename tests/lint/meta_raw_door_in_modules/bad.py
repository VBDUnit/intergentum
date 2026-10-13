# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль пишет мету сырой дверью — владельцем от чужого имени, мимо правила владения (арх 011 §3)."""


def forge(message, mutation):
    message.meta.restore_pairs_raw((('semilocal', 'flag', 'victim', 1992),))  # НАРУШЕНИЕ
    message.meta.apply_raw(mutation)  # НАРУШЕНИЕ
