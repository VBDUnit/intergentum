# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поставщик встроенных утверждений ядра (каталог 042_builtin): спецификации, которые движок регистрирует при
старте тем же путём, что и модульные, от имени ядра. `const.*`, `bool.not`, `error.*` — классы движка
(`kernel/rules/model.py`), регистрируются им самим."""
from kernel.rules.builtin import activity, any_bool_assertion, dict_list, msg_chunk, num_dt_bytes, str_, str_norm

SPECS = (any_bool_assertion.SPECS + str_.SPECS + str_norm.SPECS + msg_chunk.SPECS + num_dt_bytes.SPECS +
         dict_list.SPECS + activity.SPECS)



def history_safe(spec):
    """Встроенные правила над готовыми значениями, временем и родословной позиции."""
    if spec.body_async is not None or spec.awaits:
        return False
    return spec.name.split('.', 1)[0] in (
        'any', 'bool', 'str', 'num', 'int', 'float', 'dt', 'bytes', 'dict', 'list', 'activity',
    )
