# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ссылка «класс внешней среды» ведёт в участок внешней среды к классу с методами сеанса."""
from kernel.multimodal import ExternalClass


# begin-external-environment-fragment
class Session:
    def next(self):
        return None
# end-external-environment-fragment


SESSION = ExternalClass('modules.demo.state', 'Session')
