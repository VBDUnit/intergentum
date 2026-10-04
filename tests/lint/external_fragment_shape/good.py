# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Участок внешней среды по форме: целые определения верхнего уровня, импорты внутри методов."""


def system_side():
    return 'код системы'


# begin-external-environment-fragment
class Renderer:
    def next(self):
        import subprocess
        return subprocess.run


def helper():
    return Renderer
# end-external-environment-fragment
