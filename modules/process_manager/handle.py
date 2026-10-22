# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ручка процесса — личность процесса «номер + жетон старта» (`ProcessIdentity` слоя `sync/`) в текстовом виде
`pid:жетон` для агента (арх II.3.1).

Голый номер не годится: ОС переиспользует номера, и снятие по номеру из старого перечня попало бы в чужой процесс.
Пара — факт ОС, вести её не надо: новый процесс с тем же номером стартовал позже, жетон не совпадёт. Ручка видна
человеку в ленте и понятна, в отличие от случайного талона."""
from sync.world import ProcessIdentity

SEPARATOR = ':'


def to_text(identity):
    return f'{identity.pid}{SEPARATOR}{identity.start_token}'


def parse(value):
    """Текст ручки → `ProcessIdentity` либо `None`, если это не ручка."""
    if not isinstance(value, str):
        return None
    pid_text, separator, token_text = value.strip().partition(SEPARATOR)
    pid_text, token_text = pid_text.strip(), token_text.strip()
    if not separator or not pid_text.isdigit() or not token_text.isdigit():
        return None
    pid = int(pid_text)
    return ProcessIdentity(pid, int(token_text)) if pid > 0 else None
