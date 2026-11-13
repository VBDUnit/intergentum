# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Инцидент (П3 канона loop_guard) — история одного залипания агента: какой такт лестницы применён, идёт ли лечение,
сколько прошло окна наблюдения, какие тексты уже были (антидубль). Неизменяемый: каждое изменение — новый объект, и
держатель меняет его целиком одной операцией (сравнение и замена), поэтому порванного состояния не бывает."""
import dataclasses


@dataclasses.dataclass(frozen=True, slots=True)
class Incident:
    number: int                  # номер инцидента у агента (счётчик ситуаций, П3)
    key: str                     # отпечаток паттерна, с которого открыт
    tact: int = -1               # индекс применённого такта; -1 — ещё ни одного
    curing: bool = False         # такт исполняется прямо сейчас
    watch_chars: int = 0         # символов новой генерации после такта
    watch_messages: int = 0      # своих сообщений агента после такта
    used: tuple = ()             # номера текстов банков, уже применённых в инциденте
    armed: bool = False          # сверло уже било на потолке силы: рецидив — ситуационная петля (П3)
    pivoted: bool = False        # реакция на ситуационную петлю уже была
    branch: str = ''             # ветка лестницы политики, по которой лечится ('' — основная)

    def start_tact(self, tact):
        return dataclasses.replace(self, tact=tact, curing=True, watch_chars=0, watch_messages=0)

    def tact_done(self, used=(), armed=False, pivoted=False):
        return dataclasses.replace(self, curing=False, used=self.used + tuple(used), armed=self.armed or armed,
                                   pivoted=self.pivoted or pivoted)

    def watched(self, chars=0, messages=0):
        return dataclasses.replace(self, watch_chars=self.watch_chars + chars,
                                   watch_messages=self.watch_messages + messages)

    def calm(self, stream_chars, feed_messages):
        """Окно наблюдения прошло без рецидива — инцидент можно закрыть."""
        return (not self.curing and self.tact >= 0
                and (self.watch_chars >= stream_chars or self.watch_messages >= feed_messages))
