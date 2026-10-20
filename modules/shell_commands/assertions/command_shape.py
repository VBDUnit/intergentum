# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Три утверждения над аргументом `command` (арх §11) — все синхронные: разбор — работа с текстом, актов внутри нет.

Порядок строгости (брать самое строгое, что покрывает задачу): одна команда → простая цепочка → наивная проверка имён.

- **мягкое** `uses_only_listed` — «в строке **скорее всего** только команды из перечня»; разбирает наивно, пропускает
  непонятое; строит на этом политику нельзя, и проза говорит об этом честно;
- **строгое** `is_plain_chain_of_listed` — «простая цепочка команд из перечня: только конвейеры, без подстановок,
  группировок, связок, перенаправлений, переменных и фона»; гарантирует **форму записи**, не безопасность действия
  (команда удаления всего диска — идеально простая цепочка);
- **самое строгое** `is_single_listed` — «ровно одна команда из перечня», без единой конструкции.

Разбор — свой, распознающий (`parser.inspect`), не разборщик `safe_shell`: см. арх §11. Строка, которая не
разбирается (незакрытая кавычка), — провал с причиной, а не исключение.

Имена — с неймспейсом модуля: ядро регистрирует только «неймспейс.имя» (каталог 042_builtin §0).
# CANON-QUESTION: арх §11 называет утверждения без неймспейса (`shell_command_uses_only_listed` и т. д.) — ядро такие
# не регистрирует; взято `shell_command.uses_only_listed` и т. д. (вопрос В3-бис)."""
from kernel.rules import AssertionParameter, kit
from modules.shell_commands.parser import PIPELINE, inspect

ALLOWED = AssertionParameter('allowed', 'str_list')
#: Необязательный потолок числа звеньев цепочки (арх §11 «Потолок длины цепочки»): по умолчанию 16 — с большим запасом.
MAX_LINKS = AssertionParameter('max_links', 'int', default=16)


def _inspected(argument, ctx):
    if not isinstance(argument, str):
        return None, kit.fail(ctx, 'значение — не строка команды', 'the value is not a command line')
    found = inspect(argument)
    if not found.ok:
        text = (found.error or {}).get('text', '')
        return None, kit.fail(ctx, f'строка не разбирается: {text}', f'the line does not parse: {text}')
    return found, None


def _links_ok(found, max_links, ctx):
    if found.link_count > max_links:
        return kit.fail(ctx, f'звеньев в цепочке больше {max_links}: {found.link_count}',
                        f'more than {max_links} links in the chain: {found.link_count}')
    return None


def _extra_names(found, allowed, ctx):
    extra = sorted(set(found.command_names) - set(allowed))
    if extra:
        return kit.fail(ctx, f'в строке команды вне перечня: {", ".join(extra)}',
                        f'the line uses commands outside the list: {", ".join(extra)}')
    return None


def uses_only_listed(argument, allowed, max_links=16, ctx=None):
    found, reason = _inspected(argument, ctx)
    if found is None:
        return reason
    return _links_ok(found, max_links, ctx) or _extra_names(found, allowed, ctx) or True


def is_plain_chain_of_listed(argument, allowed, max_links=16, ctx=None):
    found, reason = _inspected(argument, ctx)
    if found is None:
        return reason
    extra_constructs = sorted(found.constructs - {PIPELINE})
    if extra_constructs:
        return kit.fail(ctx, f'строка — не простая цепочка: {", ".join(extra_constructs)}',
                        f'the line is not a plain chain: {", ".join(extra_constructs)}')
    return _links_ok(found, max_links, ctx) or _extra_names(found, allowed, ctx) or True


def is_single_listed(argument, allowed, ctx=None):
    found, reason = _inspected(argument, ctx)
    if found is None:
        return reason
    if found.constructs:
        return kit.fail(ctx, f'строка — не одна команда, есть конструкции: {", ".join(sorted(found.constructs))}',
                        f'the line is not a single command, it has constructs: {", ".join(sorted(found.constructs))}')
    if found.link_count == 1 and len(found.command_names) == 1 and found.command_names[0] in set(allowed):
        return True
    return kit.fail(ctx, 'строка — не одна команда из перечня', 'the line is not a single command from the list')


def _prose(ru, en):
    return {'ru': lambda params: ru.format_map(params), 'en': lambda params: en.format_map(params)}


ASSERTIONS = (
    dict(name='shell_command.uses_only_listed', body=uses_only_listed, schema=(ALLOWED, MAX_LINKS), sync_allowed=True,
         description='в строке команды оболочки скорее всего только инструменты из перечня (наивный разбор: фильтр от '
                     'промахов, а не барьер; строить на нём политику нельзя)',
         prose=_prose('в строке команды скорее всего только инструменты из перечня {allowed}, звеньев не более {max_links}',
                      'the command line most likely uses only tools from the list {allowed}, at most {max_links} links')),
    dict(name='shell_command.is_plain_chain_of_listed', body=is_plain_chain_of_listed, schema=(ALLOWED, MAX_LINKS),
         sync_allowed=True,
         description='строка команды — простая цепочка команд из перечня (только конвейеры), без подстановок, '
                     'группировок, связок, перенаправлений, переменных и фона; гарантирует форму записи, не безопасность',
         prose=_prose('строка команды — простая цепочка из перечня {allowed} (только конвейеры), звеньев не более '
                      '{max_links}, без подстановок, группировок и объединения команд',
                      'the command line is a plain chain from the list {allowed} (pipelines only), at most {max_links} '
                      'links, without substitutions, grouping or joining commands')),
    dict(name='shell_command.is_single_listed', body=is_single_listed, schema=(ALLOWED,), sync_allowed=True,
         description='строка команды — ровно одна команда из перечня, без конвейеров, подстановок и объединения',
         prose=_prose('строка команды — одна команда из перечня {allowed}',
                      'the command line is a single command from the list {allowed}')),
)
