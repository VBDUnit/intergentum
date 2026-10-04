# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Код системы лезет в код внешней среды мимо ссылки «класс внешней среды»."""
from modules.demo.external_environment import codec  # НАРУШЕНИЕ
import modules.demo.tools.render.external_environment.engine  # НАРУШЕНИЕ


# begin-external-environment-fragment
def raw_read(path):
    with open(path, 'rb') as source:
        return source.read()
# end-external-environment-fragment


def use():
    return raw_read('x'), codec, modules  # НАРУШЕНИЕ
