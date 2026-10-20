# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение «процесс из нашего дерева» (арх §11) — главная проверка для автора роли на аргументе любого тула,
трогающего процесс: «пусть управляет только тем, что мы породили».

Синхронное (`sync_allowed=True`, арх §11): проверка поднимается от процесса по родителям атомарными актами
(`tree.belongs`) — несколько системных вызовов на уровень дерева, без перечня всей машины и без ожиданий.

Имя — `process.belongs_to_our_tree`: ядро требует «неймспейс.имя» (каталог 042_builtin §0), а арх §11 называет его
`process_belongs_to_our_tree` без неймспейса.
# CANON-QUESTION: имя утверждения в арх §11 без неймспейса, ядро такое не регистрирует; взято `process.belongs_to_our_tree`."""
from kernel.rules import kit
from modules.process_manager import handle, tree

NAME = 'process.belongs_to_our_tree'


def belongs_to_our_tree(argument, ctx=None):
    """Истина — значение есть ручка живого процесса из нашего дерева; иначе причина."""
    parsed = handle.parse(argument)
    if parsed is None:
        return kit.fail(ctx, 'значение — не ручка процесса («номер:жетон»)',
                        'the value is not a process handle («number:token»)')
    if tree.belongs(parsed):
        return True
    return kit.fail(ctx, 'процесс не порождён агентной системой либо уже завершился',
                    'the process was not started by the agent system or has already exited')


ASSERTIONS = (
    dict(name=NAME, body=belongs_to_our_tree, schema=(), sync_allowed=True,
         description='процесс с этой ручкой порождён агентной системой (или её потомком) и жив',
         prose={'ru': lambda params: 'процесс принадлежит дереву процессов агентной системы',
                'en': lambda params: 'the process belongs to the process tree of the agent system'}),
)
