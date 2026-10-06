# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов захода 1.12 (ТЗ `TZ_phase1_12_text_render_and_fs.md` §4; записка
`design_text_render.md`).

Ядро «в одиночестве» на тест — то же, что у тестов движка деревьев: в нём есть акты, глобальные переменные,
движок деревьев и менеджер мультимодального контента (оценщик токенов). Идентичность модуля — кадр
`module_function` (`as_module`). Внешний мир (файлы, время, окружение) тесты подменяют затенением актов.
"""
from tests.contract.kernel.rules_engine._support import (P, RulesAsyncContractCase, RulesContractCase, as_module,
                                                         phrase)

__all__ = ('RenderContractCase', 'RenderAsyncContractCase', 'as_module', 'P', 'phrase', 'render', 'render_async',
           'count_act_runs')


class _RenderMixin:
    def make_render_kernel(self, **overrides):
        return self.make_rules_kernel(**overrides)

    @staticmethod
    def set_global(kernel, name, value):
        kernel.acts.kernel_get_act_atomic('global.var.set').run(name, value)


class RenderContractCase(_RenderMixin, RulesContractCase):
    pass


class RenderAsyncContractCase(_RenderMixin, RulesAsyncContractCase):
    pass


def render(kernel, template, data=None, options=None):
    """Попытка синхронного рендера через дверь ядра: текст или `None` («не получилось»)."""
    return kernel.kernel_try_render_text_non_atomic(template, data, options)


async def render_async(kernel, template, data=None, options=None):
    return await kernel.kernel_render_text_async(template, data, options)


def count_act_runs(kernel, act_name):
    """Счётчик исполнений атомарного акта: подписка на «после атомарного акта» от модуля-наблюдателя."""
    from kernel.acts import ATOMIC_ACT_RUN_AFTER
    from kernel.events import FORM_SYNC
    runs = []

    def after(payload):
        if payload.act == act_name:
            runs.append(payload.arguments)

    with as_module('watcher'):
        kernel.events.kernel_subscribe_atomic(ATOMIC_ACT_RUN_AFTER, after, FORM_SYNC)
    return runs
