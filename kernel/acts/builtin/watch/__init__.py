# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `watch.*` — приватные акты ядра: наблюдение за изменениями файлов ОС (041_builtin; решение архитектора 21.10 —
бывший `block.watch.*`, вынесен в свой домен, когда им стал пользоваться не только менеджер блоков).

Потребители — менеджер блоков (файлы под блоками-ссылками и своп) и наблюдатель настроек менеджера модулей
(`settings.toml` модулей и `global_settings.toml` ядра). Видимость `private`: модулю не найти и не позвать; объекты
актов потребитель берёт при своём старте под идентичностью ядра. Наблюдатели (`watchers/`: inotify / kqueue /
ReadDirectoryChangesW, иначе опрос отпечатков) живут в карантине ядра под талонами. Категории — `filesystem`, `local`.
"""
from kernel.acts import names as act_names
from kernel.acts.builtin._shared import check_path
from kernel.acts.builtin.watch import watchers
from kernel.acts.errors import ActRefusedTypeError
from kernel.acts.model import KIND_BARE, PRIVATE, SYNC, ActArgument

READ = ('filesystem', 'local')


def watch_begin(paths, *, quarantine):
    """Создать платформенный наблюдатель за путями → талон."""
    if not isinstance(paths, (tuple, list)):
        raise ActRefusedTypeError('watch.begin: пути — кортеж строк')
    watcher = watchers.create(tuple(check_path(p) for p in paths))
    return quarantine.issue_talon(watcher)


def watch_add(talon, path, *, quarantine):
    quarantine.by_talon(talon).add(check_path(path))
    return None


def watch_remove(talon, path, *, quarantine):
    quarantine.by_talon(talon).remove(check_path(path))
    return None


def watch_next(talon, *, quarantine):
    """Накопленные события без ожидания: кортеж путей; `('*',)` — пересканировать всё."""
    return tuple(quarantine.by_talon(talon).drain())


def watch_finish(talon, *, quarantine):
    quarantine.revoke_talon(talon).close()
    return None


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec
    P = ActArgument('path', kind='path')
    T = ActArgument('talon', kind='talon')

    def spec(name, body, categories, description, arguments=(), sync=SYNC, kind=KIND_BARE):
        return ActSpec(name, body, categories, arguments, sync, description, kind, PRIVATE)
    return (
        spec(act_names.WATCH_BEGIN_ACT_NAME, watch_begin, READ, 'наблюдатель изменений файлов → талон',
             (ActArgument('paths', kind='tuple'),)),
        spec(act_names.WATCH_ADD_ACT_NAME, watch_add, READ, 'добавить путь в наблюдение', (T, P)),
        spec(act_names.WATCH_REMOVE_ACT_NAME, watch_remove, READ, 'снять путь с наблюдения', (T, P)),
        spec(act_names.WATCH_NEXT_ACT_NAME, watch_next, READ, 'накопленные события: кортеж путей или (\'*\',)', (T,)),
        spec(act_names.WATCH_FINISH_ACT_NAME, watch_finish, READ, 'остановить наблюдатель', (T,)),
    )


ACTS = _acts
