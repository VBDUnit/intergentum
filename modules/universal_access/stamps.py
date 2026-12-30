# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Парные штампы недоверия. Метки живут в тексте готового ответа, без отдельного состояния модуля."""
from kernel.entities.chunks import TextChunk
from modules.universal_access import state, texts
from modules.universal_access.schema import StampsSection

# 128 бит на вхождение источника. Код различает секции, секретом он не является.
CODE_BYTES = 16


def _contains(section, code):
    """Проверяем и стыки соседних текстов на случай склейки при показе."""
    if code in section.address or code in (section.failure or '') or any(code in note for note in section.planks):
        return True
    tail = ''
    for chunk in section.chunks:
        body = chunk.text if isinstance(chunk, TextChunk) else chunk.visible_name
        if code in body or code in tail + body[:len(code)]:
            return True
        tail = (tail + body[-len(code):])[1 - len(code):]
    return False


def pair(section, labels, used):
    """Выбор кода после добычи. В сами штампы попадают только подписи из настроек и наш код."""
    prefix, suffix = labels
    if prefix == StampsSection.untrusted_prefix:
        prefix = texts.text('stamp_start')
    if suffix == StampsSection.untrusted_suffix:
        suffix = texts.text('stamp_end')
    while True:
        code = state.CTX.kernel_random_bytes_atomic(CODE_BYTES).hex()
        if code not in used and not _contains(section, code):
            used.add(code)
            break
    rule = texts.text('stamp_rule', code=code)
    return TextChunk(f'[{prefix} — {code}. {rule}]'), TextChunk(f'[{suffix} — {code}]')
