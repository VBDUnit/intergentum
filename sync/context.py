# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контекстные переменные, которые слой ЧИТАЕТ для диагностики, а пишет — ядро (навык §2).

`current_operation` — имя атомарной операции ядра, исполняющейся сейчас в этом контексте: ядро
(декоратор атомарных операций, заход 1.3) кладёт его сюда, слой подписывает им держателя замка в
ошибках ожидания и снимках. Слой сам сюда ничего не пишет.

Обёртки потоков слоя копируют весь контекст (`contextvars.copy_context`) — вместе с этой переменной
и с кадрами `ActionContext` ядра, о которых слой ничего не знает.
"""
import contextvars

#: Имя текущей операции ядра или `None`. Пишет ядро; слой читает.
current_operation = contextvars.ContextVar('fmaos_sync_current_operation', default=None)
