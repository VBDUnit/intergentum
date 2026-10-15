# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Одна дверь точек перехвата в воронку (арх 080 §2 «Общее правило перехвата и строгий режим»; записка §3).

`report_boundary` докладывает ошибку чужого кода и отвечает, продолжать ли операцию ядра: `True` — обычный режим
(вызов «не ответил», операция идёт дальше), `False` — строгий режим или ядро без воронки (точка перебрасывает
исключение). Точки, у которых есть вызывающий (акт, эффектор, публичная функция с перехватом), перебрасывают всегда
(вердикт 3 открытия 1.16) — ответ им не нужен.
"""


def report_boundary(kernel, error, kind, *, culprit=None, where=None):
    """Доложить ошибку чужого кода на границе; → продолжать ли операцию ядра."""
    errors = kernel.errors_or_none
    if errors is None or not kernel.is_alive():
        return False
    errors.catch(error, kind, culprit=culprit, where=where)
    return not errors.strict
