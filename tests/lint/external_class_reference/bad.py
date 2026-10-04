# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ссылки «класс внешней среды», которые никуда не ведут или ведут не туда."""
from kernel.multimodal import ExternalClass

MODULE = 'modules.demo.state'
MISSING = ExternalClass('modules.demo.missing', 'Codec')  # НАРУШЕНИЕ
SYSTEM_CLASS = ExternalClass('modules.demo.state', 'Plain')  # НАРУШЕНИЕ
NO_SESSION = ExternalClass('modules.demo.state', 'NoSession')  # НАРУШЕНИЕ
NOT_LITERAL = ExternalClass(MODULE, 'Session')  # НАРУШЕНИЕ
ABSENT_CLASS = ExternalClass('modules.demo.state', 'Ghost')  # НАРУШЕНИЕ


class Plain:
    def next(self):
        return None


# begin-external-environment-fragment
class NoSession:
    def helper(self):
        return None


class Session:
    def next(self):
        return None
# end-external-environment-fragment
