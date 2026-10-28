# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.safety.collisions — обнаружение коллизий имён после нормализации.

Две «разные» строки в NFC/NFD или с разным регистром могут указывать на один файл
на ФС (особенно на macOS/Windows: case-insensitive, NFD-нормализация). Атакующий
кладёт в архив два «разных» члена, которые схлопнутся в один при извлечении — и
второй молча перезапишет первый. Ловим ДО записи, сверяя нормализованные имена
всего набора.
"""

from .path_policy import normalize_unicode


def collision_key(safe_relname):
    """Ключ, по которому два имени считаются коллизирующими на типичной ФС:
    NFC-нормализация + приведение регистра (case-insensitive ФС). Разные сырые
    имена с одним ключом → потенциальная молчаливая перезапись."""
    return normalize_unicode(safe_relname).casefold()


def find_collisions(safe_relnames):
    """Вернуть список групп имён, схлопывающихся в один ключ. Пустой список —
    коллизий нет. safe_relnames — уже прошедшие scan_name имена."""
    seen = {}
    for name in safe_relnames:
        key = collision_key(name)
        seen.setdefault(key, []).append(name)
    return [group for group in seen.values() if len(group) > 1]
