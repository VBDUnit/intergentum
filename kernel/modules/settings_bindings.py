# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Привязки секретов именованных сущностей и восстановление незавершённой записи настроек.

Пока TOML меняется, затронутые значения доступны только в зашифрованном журнале. Его завершает
держатель замка settings.toml. Произвольная третья версия файла снимает спорные привязки.
"""
import hashlib
from urllib.parse import urlsplit

from kernel.modules import protected, settings_secrets

PENDING = 'settings.pending'
BINDINGS = 'settings.bindings'
INITIAL = 'initial'


def fingerprint(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest() if text is not None else None


def origin(value):
    """Фиксировать только схему, узел и порт. Ошибочные адреса не эквивалентны рабочему серверу."""
    try:
        url = urlsplit(value)
        if url.scheme in ('http', 'https') and url.hostname:
            return (url.scheme, url.hostname, url.port if url.port is not None else
                    (443 if url.scheme == 'https' else 80))
    except (ValueError, TypeError):
        pass
    return ('invalid', value)


def fields(settings, root, rows):
    result = {}
    for name, row in rows.items():
        for field, markup in settings.entity_secret_fields(root, name, row).items():
            sibling = markup.get('bind_origin')
            result[(*root, name, field)] = origin(row.get(sibling, '')) if sibling else None
    return result


def transitions(settings, root, before, after, sources):
    """Для каждого изменённого секретного пути — откуда перенести ключ и с каким сервером он связан."""
    old, new = fields(settings, root, before), fields(settings, root, after)
    result = {}
    for path in old.keys() - new.keys():
        result[path] = (None, None)
    for path, endpoint in new.items():
        name, field = path[-2:]
        source = sources.get(name, name)
        previous = (*root, source, field)
        if source is not None and previous in old and old[previous] == endpoint:
            if source != name:
                result[path] = (previous, endpoint)
        else:
            result[path] = (None, endpoint)
    return result


def binding(tree, path):
    return protected.get_at(tree, (BINDINGS, *path))[1] or (INITIAL, None)


def prepare(tree, moves, previous, following, version, cleared_in_place=()):
    """Снять доступ к изменяемым ключам за одну замену зашифрованного файла."""
    if PENDING in tree:
        raise RuntimeError('не завершена предыдущая запись привязок секретов')
    updated = tree
    records = []
    for path, (source, endpoint) in moves.items():
        key = settings_secrets.store_path(path)
        # Любой источник переноса сам исчезает, переименовывается или получает другую привязку.
        if source is not None and source not in moves:
            raise ValueError('источник переноса сохраняет прежнюю привязку')
        records.append((path, source, endpoint, protected.get_at(tree, key)[1],
                        protected.get_at(tree, (BINDINGS, *path))[1], path in cleared_in_place))
        updated = protected.delete_at(updated, key)[0]
        updated = protected.set_at(updated, (BINDINGS, *path), ('pending', None))
    return {**updated, PENDING: (version, previous, following, records)}, None


def recover(tree, actual):
    pending = tree.get(PENDING)
    if pending is None:
        return tree, ()
    version, previous, following, records = pending
    old = {tuple(path): value for path, _, _, value, _, _ in records}
    updated = dict(tree)
    del updated[PENDING]
    for path, source, endpoint, value, old_binding, keep_binding in records:
        path = tuple(path)
        if actual == previous:
            target_binding = old_binding
        else:
            value = old.get(tuple(source)) if source is not None and actual == following else None
            target_binding = old_binding if keep_binding and actual == following else (version, endpoint)
        if value is not None:
            updated = protected.set_at(updated, settings_secrets.store_path(path), value)
        if target_binding is None:
            updated = protected.delete_at(updated, (BINDINGS, *path))[0]
        else:
            updated = protected.set_at(updated, (BINDINGS, *path), target_binding)
    return updated, tuple(old)
