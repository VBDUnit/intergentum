# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мировой лок (заход 1.15а, транспорт на запросах — 1.15е; арх 040 §5б; навык `kernel-lock` §7–§9; записка
`design_snapshots_and_world_lock.md` §1, §10)."""
from kernel.world_lock.arbiter import Arbiter
from kernel.world_lock.manager import OPERATION_EXISTS_MANY, KernelWorldLockManager, LockedOutcome
from kernel.world_lock.model import (CARRIER_DEADLINE_CEILING, FREEZE_OPERATION, KIND_DO, KIND_EXPIRED, KIND_FREEZE, KIND_RELEASE, KIND_REQUEST,
                                     KIND_THAW, KIND_WITHDRAW, REQUEST_KINDS, GrantToken, NotFrozenError,
                                     WorldLockAbortedError, WorldLockError, WorldLockNestedError,
                                     WorldLockTimeoutError, WorldLockTokenError)

__all__ = [
    'Arbiter', 'KernelWorldLockManager', 'LockedOutcome', 'OPERATION_EXISTS_MANY', 'FREEZE_OPERATION', 'GrantToken',
    'CARRIER_DEADLINE_CEILING',
    'WorldLockError', 'WorldLockNestedError', 'WorldLockTokenError', 'WorldLockAbortedError', 'WorldLockTimeoutError',
    'NotFrozenError', 'KIND_REQUEST', 'KIND_RELEASE', 'KIND_WITHDRAW', 'KIND_FREEZE', 'KIND_DO', 'KIND_THAW',
    'KIND_EXPIRED', 'REQUEST_KINDS',
]
