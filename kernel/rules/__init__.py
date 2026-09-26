# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Движок деревьев утверждений (концепт 042; арх 042; каталог 042_builtin; записка `design_rules_engine.md`).

Подсистема ядра — `kernel.rules.engine.KernelRulesEngine` (`kernel.rules` у ядра). Здесь — публичная модель для
авторов утверждений и проверяющего кода: схема параметров, контекст проверки, дерево, ошибки, маркер «аргумент не
передан». Набор приёмов для составных утверждений — `kernel.rules.kit`.
"""
from kernel.rules.errors import (AssertionCheckError, AssertionContextError, AssertionGlobalError, AssertionLimitError,
                                 AssertionRaisedError, AssertionReferenceError, AssertionRegistrationError, AssertionStubError,
                                 AssertionSyncViolationError, AssertionTreeError, AssertionTreeLimitError,
                                 AssertionTreeLoadError, AssertionUnavailableError, AsyncAssertionInSyncCheckError,
                                 RulesEngineError)
from kernel.rules.model import (NOT_PROVIDED, Assertion, AssertionNode, AssertionTree, AsyncAssertion, CheckContext,
                                CompositeAssertion, ConstantAssertion, ErrorAssertion, FunctionAssertion, LoadIssue,
                                NotAssertion)
from kernel.rules.schema import REQUIRED, AssertionParameter, AssertionSchema

__all__ = [name for name in dir() if not name.startswith('_')]
