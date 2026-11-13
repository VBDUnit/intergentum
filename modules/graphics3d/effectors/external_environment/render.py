# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Сеансы рендера с замком «один многопроцессный рендер на машину» (арх §3.1, §13 `[render].max_processes`).

Код внешней среды: работает только в воркере пула менеджера мультимодальности; паспорт эффектора ссылается на класс
по имени (`ExternalClass`). Сам рендер и его ход — у сеанса модуля (`effectors/live.py`); здесь — только сторож."""
from modules.graphics3d.effectors.external_environment.render_lock import render_lock
from modules.graphics3d.effectors.live import LiveRenderSession


class LockedLiveRenderSession(LiveRenderSession):
    """Финал по ходу работы; многопроцессный — под замком на машину."""

    GUARD = staticmethod(render_lock)
