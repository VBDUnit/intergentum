# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Код системы ссылается на класс внешней среды строками — без импорта и без прямого вызова."""
from kernel.multimodal import ExternalClass


# begin-external-environment-fragment
class Session:
    def next(self):
        return None
# end-external-environment-fragment


SESSION = ExternalClass('modules.demo.state', 'Session')
