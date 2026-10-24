# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §16): РЕСТАРТ — тело заново с аргументами из записи активности
(под флагом `RESTARTED`: тулы «со сверкой» узнают повтор); ОБРЫВ — объяснение агенту вместо повтора. `virt_`-двойник
повторяется под тем же скоупом «только виртуальные носители». Имена протокола носит только `main.py`."""
import contextlib

from modules.files import state, texts
from modules.files.tools.common import ABORT, RESTARTED, VIRTUAL_PREFIX


def _original(name):
    return name[len(VIRTUAL_PREFIX):] if name.startswith(VIRTUAL_PREFIX) else name


def restore_body(tool_activity):
    name = tool_activity.tool_name
    original = _original(name)
    if state.TOOL_CONTRACTS[original] == ABORT:
        async def abort():
            return texts.text('aborted')
        return abort
    body = state.TOOL_BODIES[original]
    arguments = {key: value for key, value in tool_activity.arguments}
    virtual = name != original

    async def restart():
        restarted = RESTARTED.set(True)
        try:
            with state.virtual_drives_only() if virtual else contextlib.nullcontext():
                return await body(**arguments)
        finally:
            RESTARTED.reset(restarted)
    return restart
