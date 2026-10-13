# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Структурный слой сериализации (заход 1.11а; записка `design_structural_serialization.md`).

Структуры системы (мета, чанки, сообщения; далее — ленты, активности, записи кадра в 1.15) ↔ записи базового слоя
078 по режимам вызывающего. Слой один для всех потребителей — пула воркеров, транспорта между процессами,
снимков; различаются только режимы (`PackModes`). О байтах слой не знает (это базовый слой), о том, что
потребитель сделает с записями, — тоже.

Публичная поверхность: режимы и адресаты (`modes`), контексты укладки и восстановления (`context`; в них же —
обход значения любой формы и вложенности, `values`), реестр видов и ошибки (`registry`), метки видов и ссылка на
файл (`kinds`), источник тела в файле для стороны без ядра (`detached`). Снаружи менеджера блоков есть только чанк: слово «блок» в именах и ошибках слоя не встречается.
"""
from kernel.serialization.structural import kinds as _kinds          # регистрация видов этого захода при импорте
from kernel.serialization.structural.context import (DetachedUnpackContext, KernelUnpackContext, PackContext,
                                                     PackResult)
from kernel.serialization.structural.detached import AbsentBody, FileBody
from kernel.serialization.structural.kinds import (FILE_FOREIGN, FILE_KINDS, FILE_OWN, LABEL_BINARY_CHUNK_BODY_REF,
                                                   LABEL_BINARY_CHUNK_FILE, LABEL_BINARY_CHUNK_INLINE, LABEL_BODY,
                                                   LABEL_MESSAGE, LABEL_META, LABEL_OBJECT_LINK, LABEL_SHARED_OBJECT,
                                                   LABEL_TEXT_CHUNK, BODY_PAYLOAD_BYTES, BODY_PAYLOAD_DEFERRED,
                                                   BODY_PAYLOAD_FILE, BODY_PAYLOAD_KINDS, BODY_VERSION, DeferredPayload,
                                                   FileReference, body_token_text)
from kernel.serialization.structural.modes import (BODY_BYTES, BODY_FILE_REF, BODY_FORMS, META_ALL, META_AREAS_MODES,
                                                   META_VISIBLE, RECIPIENT_DURABLE_STORAGE,
                                                   RECIPIENT_PROCESS_WITH_KERNEL, RECIPIENT_PROCESS_WITHOUT_KERNEL,
                                                   RECIPIENTS, PackModes)
from kernel.serialization.structural.registry import (DanglingBodyError, DetachedBodyAbsentError, DetachedBodyChangedError,
                                                      ForeignFileChangedError, ForeignOwnFileError, PackModesError,
                                                      PackNeedsAsyncError, StructureError, StructureKind,
                                                      StructureKindRegistration, StructureRegistryError, StructureVersionError,
                                                      UnknownStructureError, UnsupportedValueError, ValueCycleError,
                                                      kernel_find_structure_kind_non_atomic,
                                                      kernel_register_structure_kind_non_atomic)

del _kinds

__all__ = [
    'PackModes', 'PackContext', 'PackResult', 'KernelUnpackContext', 'DetachedUnpackContext', 'FileBody', 'AbsentBody', 'FileReference',
    'RECIPIENT_PROCESS_WITHOUT_KERNEL', 'RECIPIENT_PROCESS_WITH_KERNEL', 'RECIPIENT_DURABLE_STORAGE', 'RECIPIENTS',
    'BODY_BYTES', 'BODY_FILE_REF', 'BODY_FORMS', 'META_ALL', 'META_VISIBLE', 'META_AREAS_MODES',
    'FILE_OWN', 'FILE_FOREIGN', 'FILE_KINDS',
    'LABEL_META', 'LABEL_TEXT_CHUNK', 'LABEL_BINARY_CHUNK_INLINE', 'LABEL_BINARY_CHUNK_BODY_REF',
    'LABEL_BINARY_CHUNK_FILE', 'LABEL_BODY', 'BODY_VERSION', 'body_token_text', 'LABEL_MESSAGE', 'LABEL_SHARED_OBJECT',
    'LABEL_OBJECT_LINK', 'BODY_PAYLOAD_BYTES', 'BODY_PAYLOAD_FILE', 'BODY_PAYLOAD_KINDS',
    'StructureKind', 'StructureKindRegistration', 'kernel_register_structure_kind_non_atomic', 'kernel_find_structure_kind_non_atomic',
    'StructureError', 'StructureRegistryError', 'UnknownStructureError', 'StructureVersionError', 'DanglingBodyError',
    'DetachedBodyAbsentError', 'BODY_PAYLOAD_DEFERRED', 'DeferredPayload',
    'ForeignOwnFileError', 'ForeignFileChangedError', 'DetachedBodyChangedError', 'PackModesError', 'PackNeedsAsyncError',
    'ValueCycleError', 'UnsupportedValueError',
]
