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




def render(kernel, template, data=None, options=None):
    """Попытка синхронного рендера через дверь ядра: текст или `None` («не получилось»)."""
    return kernel.kernel_try_render_text_non_atomic(template, data, options)


async def render_async(kernel, template, data=None, options=None):
    return await kernel.kernel_render_text_async(template, data, options)


def count_act_runs(kernel, act_name, kinds=('atomic',)):
    """Счётчик исполнений акта: подписка на «после акта» нужных классов (`atomic`, `sync`, `async`) от
    модуля-наблюдателя; акт и его близнец `_async` считаются вместе. В журнал — аргументы (только атомарные) или
    `(акт, аргументы, вызывающий)`."""
    from kernel.acts import ACT_RUN_AFTER, ASYNC_ACT_RUN_AFTER, ATOMIC_ACT_RUN_AFTER
    from kernel.events import FORM_SYNC
    events = {'atomic': ATOMIC_ACT_RUN_AFTER, 'sync': ACT_RUN_AFTER, 'async': ASYNC_ACT_RUN_AFTER}
    runs = []

    def after(payload):
        if payload.act == act_name or payload.act.startswith(act_name + '_'):
            runs.append(payload.arguments if kinds == ('atomic',) else (payload.act, payload.arguments, payload.caller))

    with as_module('watcher'):
        for kind in kinds:
            kernel.events.kernel_subscribe_atomic(events[kind], after, FORM_SYNC)
    return runs


class _FilesMixin:
    """Файлы теста — во временном каталоге, пишутся актом `fs.file.write` (внешний мир и в тестах — актами)."""

    def make_dir(self):
        import shutil
        import tempfile
        path = tempfile.mkdtemp(prefix='fmaos-includes-')
        self.addCleanup(lambda: shutil.rmtree(path, ignore_errors=True))
        return path

    @staticmethod
    def write(kernel, path, text, encoding='utf-8'):
        import os
        directory = os.path.dirname(path)
        if not kernel.acts.kernel_get_act_atomic('fs.file.exists').run(directory).value:
            kernel.acts.kernel_get_act_atomic('fs.dir.create').run(directory)
        kernel.acts.kernel_get_act_atomic('fs.file.write').run(path, text.encode(encoding))
        return path


class RenderContractCase(_FilesMixin, _RenderMixin, RulesContractCase):
    pass


class RenderAsyncContractCase(_FilesMixin, _RenderMixin, RulesAsyncContractCase):
    pass
