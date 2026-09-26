# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов движка деревьев утверждений (ТЗ 1.9 §3; навык `assertions` §11; записка
`design_rules_engine.md`).

Ядро «в одиночестве» на тест (движок — подсистема `rules`, стартует последней). Идентичность модуля — кадр
`module_function` в контексте действия (`as_module`), как это сделает `ModuleContext` (1.13). Деревья в тестах
строятся из структуры (`format="structure"`), TOML — отдельными тестами загрузки.
"""
from kernel.rules import AssertionParameter
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase, UnitsContractCase, as_module

__all__ = ('RulesContractCase', 'RulesAsyncContractCase', 'as_module', 'P', 'prose')


def P(name, kind='value', **extra):
    """Короткая запись параметра схемы в тестах."""
    return AssertionParameter(name, kind, **extra)


def prose(text):
    """Проза-заглушка для тестовых утверждений: фраза с подставленными параметрами."""
    return lambda params: text.format(**{key: value for key, value in params.items()})


class _RulesMixin:
    def make_rules_kernel(self, **overrides):
        return self.make_units_kernel(**overrides)

    @staticmethod
    def register(kernel, name, body, schema=(), sync_allowed=True, description='тестовое утверждение', *,
                 module=None, prose_ru=None, prose_en=None, **extra):
        """Зарегистрировать утверждение от имени модуля (или ядра, если `module=None`)."""
        rules = kernel.rules
        prose_ru = prose_ru if prose_ru is not None else prose(f'тест {name}')
        prose_en = prose_en if prose_en is not None else prose(f'test {name}')
        if module is None:
            return rules.kernel_register_assertion_atomic(name, body, schema, sync_allowed, description,
                                                          prose_ru=prose_ru, prose_en=prose_en, **extra)
        with as_module(module):
            return rules.kernel_register_assertion_atomic(name, body, schema, sync_allowed, description,
                                                          prose_ru=prose_ru, prose_en=prose_en, **extra)

    @staticmethod
    def parse(kernel, spec, **kwargs):
        kwargs.setdefault('format', 'structure')
        return kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, **kwargs)

    def check(self, kernel, spec, argument, context=None):
        return self.parse(kernel, spec).check(argument, context)

    def assert_passes(self, kernel, spec, argument, context=None):
        result = self.check(kernel, spec, argument, context)
        self.assertIs(result, True, f'{spec!r} на {argument!r}: ожидалось «пройдено», причина {result!r}')

    def assert_fails(self, kernel, spec, argument, context=None):
        result = self.check(kernel, spec, argument, context)
        self.assertIsNot(result, True, f'{spec!r} на {argument!r}: ожидался провал')
        return result


class RulesContractCase(_RulesMixin, UnitsContractCase):
    pass


class RulesAsyncContractCase(_RulesMixin, UnitsAsyncContractCase):
    pass
