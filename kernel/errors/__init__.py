# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработка ошибок ядра (080): классы, политики, доклад, воронки — одна точка импорта."""
from kernel.errors.boundary import report_boundary
from kernel.errors.kinds import EXIT_CODE_ERROR_POLICY, ErrorAction, ErrorKind
from kernel.errors.manager import (ERROR_EVENTS, ERROR_REPORTED_ATOMIC, ERROR_REPORTED_NON_ATOMIC, ErrorDoorError,
                                   ErrorReportedPayload, KernelErrorManager)
from kernel.errors.policy import ErrorPolicies, ErrorPoliciesError
from kernel.errors.report import ErrorReport

__all__ = ['ErrorKind', 'ErrorAction', 'EXIT_CODE_ERROR_POLICY', 'ErrorPolicies', 'ErrorPoliciesError', 'ErrorReport',
           'KernelErrorManager', 'ErrorReportedPayload', 'ErrorDoorError', 'ERROR_REPORTED_ATOMIC',
           'ERROR_REPORTED_NON_ATOMIC', 'ERROR_EVENTS', 'report_boundary']
