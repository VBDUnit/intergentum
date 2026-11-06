# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер мультимодального контента (концепт и арх 043; заход 1.11г, ТЗ `TZ_phase1_11d_multimodal_manager.md`,
записка `design_multimodal_manager.md`).

Пакет лёгкий: здесь — то, что нужно авторам эффекторов и стороне воркера без ядра (паспорта, сеансы, схема, ошибки,
ссылка на класс внешней среды). Подсистема ядра `KernelMultimodalManager` — в `kernel.multimodal.manager`; её
импортирует сборка ядра, а не авторы эффекторов.
"""
from kernel.multimodal.effectors import (EXECUTION_BOTH, EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, EXECUTIONS,
                                         KIND_ANALYZER, KIND_CONVERTER, KIND_DECODER, KIND_ENCODER, KIND_GENERATOR,
                                         KIND_PROCESSOR, NOT_UNIVERSAL, PREFER_IN_PROCESS, PREFER_POOL, PREFERENCES,
                                         UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT, UNIVERSALITIES, Analyzer,
                                         Converter, Decoder, Effector, Encoder, ExternalClass, Generator, Processor)
from kernel.multimodal.detection import ContentTypeCandidate, ContentTypeDetection
from kernel.multimodal.errors import (EffectorChainError, EffectorExecutionError, EffectorInputError,
                                      EffectorInUseError, EffectorNotRegisteredError, EffectorRegistrationError, EffectorRouteError,
                                      MultimodalError, StructureError, SyncAttemptRefusedError)
from kernel.multimodal.schema import REQUIRED, Field, Schema, check_structure
from kernel.multimodal.session import (END_OF_STREAM, AsyncEffectorSession, AsyncSingleShotSession, EffectorSession,
                                       SingleShotSession, read_all_or_refuse)

__all__ = [
    'Effector', 'Encoder', 'Decoder', 'Processor', 'Converter', 'Generator', 'Analyzer', 'ExternalClass',
    'EffectorSession', 'AsyncEffectorSession', 'SingleShotSession', 'AsyncSingleShotSession', 'END_OF_STREAM',
    'read_all_or_refuse', 'SyncAttemptRefusedError', 'EffectorInputError',
    'Field', 'Schema', 'REQUIRED', 'check_structure',
    'ContentTypeDetection', 'ContentTypeCandidate',
    'EXECUTION_IN_PROCESS_ONLY', 'EXECUTION_POOL_ONLY', 'EXECUTION_BOTH', 'EXECUTIONS',
    'PREFER_IN_PROCESS', 'PREFER_POOL', 'PREFERENCES',
    'KIND_ENCODER', 'KIND_DECODER', 'KIND_PROCESSOR', 'KIND_CONVERTER', 'KIND_GENERATOR', 'KIND_ANALYZER',
    'NOT_UNIVERSAL', 'UNIVERSAL_BINARY', 'UNIVERSAL_BINARY_AND_TEXT', 'UNIVERSALITIES',
    'MultimodalError', 'EffectorRegistrationError', 'EffectorNotRegisteredError', 'EffectorInUseError',
    'EffectorExecutionError', 'StructureError', 'EffectorChainError', 'EffectorRouteError',
]
