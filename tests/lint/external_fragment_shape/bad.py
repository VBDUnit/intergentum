# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Участок внешней среды не по форме: на верхнем уровне не только определения, участок внутри функции, без пары."""
import os

# begin-external-environment-fragment
import subprocess  # НАРУШЕНИЕ


def render():
    return subprocess, os
# end-external-environment-fragment


def outer():
    value = 1
    # begin-external-environment-fragment  # НАРУШЕНИЕ
    return value
    # end-external-environment-fragment


# begin-external-environment-fragment  # НАРУШЕНИЕ
