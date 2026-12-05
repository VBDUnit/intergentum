# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограничения роли применяются к тем же подписям, которые рисует окно."""
from kernel.rules import AssertionParameter, kit
from modules.gui.lib.ask_variants import InvalidVariants, parse


def body(argument, max_count, max_length, ctx):
    try:
        labels = parse(argument)
    except InvalidVariants:
        return kit.fail(ctx, 'ожидался список текстовых вариантов, например ["Да", "Нет"]',
                        'expected a list of text choices, for example ["Yes", "No"]')
    if len(labels) > max_count:
        return kit.fail(ctx, f'вариантов: {len(labels)}, допустимо {max_count}',
                        f'{len(labels)} choices, maximum {max_count}')
    for index, label in enumerate(labels, 1):
        if len(label) > max_length:
            return kit.fail(ctx, f'вариант {index}: {len(label)} символов, допустимо {max_length}',
                            f'choice {index}: {len(label)} characters, maximum {max_length}')
    return True


DESCRIPTOR = dict(
    name='gui.ask_variants', body=body, sync_allowed=True,
    schema=(AssertionParameter('max_count', 'int'), AssertionParameter('max_length', 'int')),
    description='Ограничить число и длину кнопок после разбора вариантов.',
    prose={'ru': lambda p: f"до {p['max_count']} вариантов по {p['max_length']} символов",
           'en': lambda p: f"up to {p['max_count']} choices of at most {p['max_length']} characters each"},
)
