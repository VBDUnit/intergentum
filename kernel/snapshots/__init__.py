# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Снимки, захват и загрузка (концепт 090; арх 078 §3; заходы 1.15б–в): подсистема `KernelSnapshotManager`, контекст
захвата с настройками, кадры I/P, записи кадра, журнал изменений, факты, хранение одного кадра, материализация и
вливание снимка с параметрами загрузки."""
from kernel.snapshots import records
from kernel.snapshots.capture import DeferredBody
from kernel.snapshots.context import CaptureContext, Frame
from kernel.snapshots.facts import Facts, FactsState
from kernel.snapshots.journal import JournalState
from kernel.snapshots.manager import KernelSnapshotManager
from kernel.snapshots.load import LoadOutcome
from kernel.snapshots.materialize import MaterializedWorld
from kernel.snapshots.read import SnapshotChunkResult, SnapshotRead
from kernel.snapshots.model import (CaptureInfo, BODIES_EMBED, BODIES_HOT_ONLY, BODIES_LIMIT, BODIES_POLICIES, BODIES_SKIP,
                                    CAPTURE_CONTEXT_CREATING, COHERENCE_AFTER_TIMEOUT, COHERENCE_FROZEN,
                                    CONTAINER_BODIES_INLINE, CONTAINER_BODIES_MOUNT,
                                    CONTAINER_BODIES_POLICIES, CONTAINER_BODIES_REFUSE, CONTAINER_BODIES_STUB,
                                    CONTAINER_OVERFLOW_CORRUPT, CONTAINER_OVERFLOW_POLICIES, CONTAINER_OVERFLOW_REFUSE,
                                    DEFERRED_COLD, DEFERRED_KNOWN, DEFERRED_POLICY,
                                    DEFERRED_REASONS, FACT_CPU_COUNT, FACT_MEMORY, FACT_NAMES, FRAME_CAPTURED, FRAME_I,
                                    FRAME_COLLECTED, FRAME_KINDS, FRAME_P, FRAME_RELEASED, LOAD_ADD, LOAD_MODES,
                                    LOAD_REPLACE, MERGE_ADDED, MERGE_CHANGED, MERGE_REMOVED, MISSING_BODY_CORRUPTED,
                                    MISSING_BODY_POLICIES, MISSING_BODY_REFUSE, MODULE_STATE_LOAD, MODULE_STATE_MODES,
                                    MODULE_STATE_SKIP, OPERATION_CAPTURE_I, PROCESSES_ALL, PROCESSES_CHILD_PROCESSES,
                                    PROCESSES_CHILD_WORLDS, PROCESSES_MODES, PROCESSES_NONE, SNAPSHOT_LOADED,
                                    SNAPSHOT_LOADING, TOOL_ACTIVITY_RESTORING, CaptureContextDeadError,
                                    CaptureContextPayload, CaptureSettingsError, CaptureVetoedError, FramePayload,
                                    FrameCollectedPayload, FrameReleasedPayload, FrameSubstitutionError,
                                    LoadParamsError, MaterializedConsumedError, SnapshotApplyRefusedError,
                                    SnapshotApplyTimeoutError, SnapshotBodiesMissingError,
                                    SnapshotChainError, SnapshotCollisionError, SnapshotContainerBodiesError,
                                    ChunkNotFoundError, WindowTooLargeError,
                                    SnapshotError, SnapshotLoadError,
                                    SnapshotLoadedPayload, SnapshotLoadingPayload, SnapshotMergeRulesError,
                                    SnapshotReferenceError, SnapshotRoomSelectionError, SnapshotUnsupportedError,
                                    SnapshotVersionError, ToolRestoringPayload)
from kernel.snapshots.settings import LOAD_DEADLINE, MUTABLE_SETTINGS, CaptureSettings, LoadParams, MergeRules
from kernel.snapshots.storage import (SnapshotFrame, SnapshotFrameI, SnapshotFrameP, SnapshotReader, SnapshotStorageError,
                                      SnapshotWriter)

__all__ = ['CaptureInfo', 'KernelSnapshotManager', 'CaptureContext', 'CaptureSettings', 'MUTABLE_SETTINGS', 'Frame', 'DeferredBody',
           'Facts', 'FactsState', 'JournalState', 'records', 'SnapshotFrame', 'SnapshotFrameI', 'SnapshotFrameP',
           'SnapshotReader', 'SnapshotWriter', 'SnapshotStorageError', 'SnapshotRead', 'SnapshotChunkResult',
           'FRAME_I', 'FRAME_P', 'FRAME_KINDS', 'BODIES_EMBED', 'BODIES_SKIP', 'BODIES_LIMIT', 'BODIES_HOT_ONLY',
           'BODIES_POLICIES', 'PROCESSES_NONE', 'PROCESSES_CHILD_WORLDS', 'PROCESSES_CHILD_PROCESSES', 'PROCESSES_ALL',
           'PROCESSES_MODES', 'FACT_MEMORY', 'FACT_CPU_COUNT', 'FACT_NAMES', 'DEFERRED_POLICY', 'DEFERRED_KNOWN',
           'DEFERRED_COLD', 'DEFERRED_REASONS', 'CAPTURE_CONTEXT_CREATING', 'FRAME_COLLECTED', 'FRAME_CAPTURED',
           'FRAME_RELEASED', 'CaptureContextPayload', 'FrameCollectedPayload', 'FramePayload', 'FrameReleasedPayload',
           'SnapshotError', 'CaptureSettingsError', 'CaptureContextDeadError', 'CaptureVetoedError',
           'FrameSubstitutionError',
           'LoadParams', 'MergeRules', 'LOAD_DEADLINE', 'LoadOutcome', 'MaterializedWorld', 'LOAD_REPLACE', 'LOAD_ADD',
           'LOAD_MODES', 'MERGE_ADDED', 'MERGE_REMOVED', 'MERGE_CHANGED', 'MODULE_STATE_LOAD', 'MODULE_STATE_SKIP',
           'MODULE_STATE_MODES', 'MISSING_BODY_REFUSE', 'MISSING_BODY_CORRUPTED', 'MISSING_BODY_POLICIES',
           'SNAPSHOT_LOADING', 'SNAPSHOT_LOADED', 'TOOL_ACTIVITY_RESTORING', 'SnapshotLoadingPayload',
           'SnapshotLoadedPayload', 'ToolRestoringPayload', 'SnapshotLoadError', 'LoadParamsError',
           'SnapshotVersionError', 'SnapshotChainError', 'SnapshotReferenceError', 'SnapshotUnsupportedError',
           'SnapshotBodiesMissingError', 'SnapshotCollisionError', 'SnapshotMergeRulesError',
           'SnapshotRoomSelectionError', 'MaterializedConsumedError', 'SnapshotApplyRefusedError',
           'SnapshotApplyTimeoutError', 'SnapshotContainerBodiesError',
           'ChunkNotFoundError', 'WindowTooLargeError',
           'CONTAINER_BODIES_REFUSE', 'CONTAINER_BODIES_INLINE', 'CONTAINER_BODIES_MOUNT', 'CONTAINER_BODIES_STUB',
           'CONTAINER_BODIES_POLICIES', 'CONTAINER_OVERFLOW_REFUSE', 'CONTAINER_OVERFLOW_CORRUPT',
           'CONTAINER_OVERFLOW_POLICIES', 'COHERENCE_FROZEN', 'COHERENCE_AFTER_TIMEOUT', 'OPERATION_CAPTURE_I']
