# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогресс скачивания для глаз человека и агента (концепт: «сдвинулся хотя бы на 1% **и** прошло не меньше 5
секунд»; настройки `[progress]`). Длина неизвестна — байты вместо процентов, частота — только по сроку. Срок меряет
секундомер ядра: пауза мира его замораживает (навык tools §8 п.8). Прогресс — не источник смещения докачки: смещение —
размер `.download` на диске (арх §7)."""
from modules.download import state, texts


class Progress:
    """Решает, пора ли новой записи прогресса, и даёт её текст."""

    def __init__(self, total, done=0):
        self.total = total if isinstance(total, int) and total > 0 else None
        self.done = done
        self._clock = state.CTX.kernel_create_stopwatch_atomic(None)
        self._shown = self.percent()

    def percent(self):
        if self.total is None:
            return None
        return min(100, self.done * 100 // self.total)

    def add(self, count):
        self.done += count

    def due(self):
        """Пора: прошёл срок `[progress].min_seconds` и (при известной длине) процент сдвинулся на `min_percent`."""
        settings = state.SETTINGS.progress
        if self._clock.elapsed < settings.min_seconds:
            return False
        percent = self.percent()
        return percent is None or self._shown is None or percent - self._shown >= settings.min_percent

    def shown(self):
        """Запись сделана — отсчёт заново."""
        self._shown = self.percent()
        self._clock.restart()

    def text(self):
        percent = self.percent()
        if percent is None:
            return texts.text('progress_bytes', done=self.done)
        return texts.text('progress_percent', percent=percent, done=self.done, total=self.total)
