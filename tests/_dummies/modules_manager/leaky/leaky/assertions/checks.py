# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение-фикстура."""


def is_ok(argument):
    return argument == "ok"


def _ru(params):
    return "ок"


def _en(params):
    return "ok"


def prose():
    return {"ru": _ru, "en": _en}
