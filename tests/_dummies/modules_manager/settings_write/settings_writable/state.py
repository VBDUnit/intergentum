# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контекст и схема настроек фикстуры."""
import dataclasses

CTX = None


@dataclasses.dataclass(frozen=True)
class Limits:
    max_items: int
    ratio: float
    label: str
    tags: list[str]


@dataclasses.dataclass(frozen=True)
class Settings:
    limits: Limits
    enabled: bool = True
