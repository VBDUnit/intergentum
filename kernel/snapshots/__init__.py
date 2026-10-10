# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Снимки и захват (концепт 090; арх 078 §3; заход 1.15б): подсистема `KernelSnapshotManager`, контекст захвата с
настройками, кадры I/P, записи кадра, журнал изменений, факты, хранение одного кадра."""
from kernel.snapshots import records
from kernel.snapshots.capture import DeferredBody
from kernel.snapshots.context import CaptureContext, Frame
from kernel.snapshots.facts import Facts, FactsState
from kernel.snapshots.journal import JournalState
from kernel.snapshots.manager import KernelSnapshotManager
from kernel.snapshots.model import (BODIES_EMBED, BODIES_HOT_ONLY, BODIES_LIMIT, BODIES_POLICIES, BODIES_SKIP,
                                    CAPTURE_CONTEXT_CREATING, DEFERRED_COLD, DEFERRED_KNOWN, DEFERRED_POLICY,
                                    DEFERRED_REASONS, FACT_CPU_COUNT, FACT_MEMORY, FACT_NAMES, FRAME_CAPTURED, FRAME_I,
                                    FRAME_COLLECTED, FRAME_KINDS, FRAME_P, FRAME_RELEASED, PROCESSES_ALL, PROCESSES_CHILD_PROCESSES,
                                    PROCESSES_CHILD_WORLDS, PROCESSES_MODES, PROCESSES_NONE, CaptureContextDeadError,
                                    CaptureContextPayload, CaptureSettingsError, CaptureVetoedError, FramePayload,
                                    FrameCollectedPayload, FrameReleasedPayload, FrameSubstitutionError, SnapshotError)
from kernel.snapshots.settings import MUTABLE_SETTINGS, CaptureSettings
from kernel.snapshots.storage import (SnapshotFrame, SnapshotFrameI, SnapshotFrameP, SnapshotReader, SnapshotStorageError,
                                      SnapshotWriter)

__all__ = ['KernelSnapshotManager', 'CaptureContext', 'CaptureSettings', 'MUTABLE_SETTINGS', 'Frame', 'DeferredBody',
           'Facts', 'FactsState', 'JournalState', 'records', 'SnapshotFrame', 'SnapshotFrameI', 'SnapshotFrameP',
           'SnapshotReader', 'SnapshotWriter', 'SnapshotStorageError',
           'FRAME_I', 'FRAME_P', 'FRAME_KINDS', 'BODIES_EMBED', 'BODIES_SKIP', 'BODIES_LIMIT', 'BODIES_HOT_ONLY',
           'BODIES_POLICIES', 'PROCESSES_NONE', 'PROCESSES_CHILD_WORLDS', 'PROCESSES_CHILD_PROCESSES', 'PROCESSES_ALL',
           'PROCESSES_MODES', 'FACT_MEMORY', 'FACT_CPU_COUNT', 'FACT_NAMES', 'DEFERRED_POLICY', 'DEFERRED_KNOWN',
           'DEFERRED_COLD', 'DEFERRED_REASONS', 'CAPTURE_CONTEXT_CREATING', 'FRAME_COLLECTED', 'FRAME_CAPTURED',
           'FRAME_RELEASED', 'CaptureContextPayload', 'FrameCollectedPayload', 'FramePayload', 'FrameReleasedPayload', 'SnapshotError', 'CaptureSettingsError',
           'CaptureContextDeadError', 'CaptureVetoedError', 'FrameSubstitutionError']
