# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мировой лок (заход 1.15а; арх 040 §5б; навык `kernel-lock` §7–§9; записка `design_snapshots_and_world_lock.md`)."""
from kernel.world_lock.arbiter import Arbiter
from kernel.world_lock.manager import OPERATION_EXISTS_MANY, KernelWorldLockManager, LockedOutcome
from kernel.world_lock.model import (FREEZE_OPERATION, WAVE_DO, WAVE_DONE, WAVE_EXPIRED, WAVE_FREEZE, WAVE_FROZEN,
                                     WAVE_GRANT, WAVE_KINDS, WAVE_RELEASE, WAVE_REQUEST, WAVE_THAW, WAVE_THAWED,
                                     WAVE_WITHDRAW, GrantToken, WorldLockAbortedError, WorldLockError,
                                     WorldLockNestedError, WorldLockTimeoutError, WorldLockTokenError)

__all__ = [
    'Arbiter', 'KernelWorldLockManager', 'LockedOutcome', 'OPERATION_EXISTS_MANY', 'FREEZE_OPERATION', 'GrantToken',
    'WorldLockError', 'WorldLockNestedError', 'WorldLockTokenError', 'WorldLockAbortedError', 'WorldLockTimeoutError',
    'WAVE_REQUEST', 'WAVE_GRANT', 'WAVE_RELEASE', 'WAVE_FREEZE', 'WAVE_FROZEN', 'WAVE_DO', 'WAVE_DONE', 'WAVE_THAW',
    'WAVE_THAWED', 'WAVE_EXPIRED', 'WAVE_WITHDRAW', 'WAVE_KINDS',
]
