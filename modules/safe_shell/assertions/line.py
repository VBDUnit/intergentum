# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения над строкой оболочки (арх §11) — три, все синхронные: разбор — работа с текстом, актов внутри нет.

Главное отличие от утверждений настоящей оболочки: те «скорее всего» видят команды строки, эти гарантируют —
проверяет и исполняет один разборщик библиотеки (`parser.inspect`, тот же, что в воркере) с одними пределами —
настройками модуля, которые хост отдаёт процессу оболочки с каждым прогоном. Строка, которая не разбирается, — провал с причиной, а не исключение: она и не исполнится.

Имена — с неймспейсом модуля: ядро регистрирует только «неймспейс.имя» (каталог 042_builtin §0).
# CANON-QUESTION: арх §11 называет утверждения без неймспейса (`shell_line_uses_only_listed` и т. д.) — ядро такие не
# регистрирует; взято `safe_shell.line_uses_only_listed` и т. д."""
from kernel.rules import AssertionParameter, kit
from modules.safe_shell import state
from modules.safe_shell.lib.safeshell.parser import Construct, inspect

ALLOWED = AssertionParameter('allowed', 'str_list')
FORBIDDEN = AssertionParameter('forbidden', 'str_list', default=tuple(construct.value for construct in Construct))


def _inspected(argument, ctx):
    if not isinstance(argument, str):
        return None, kit.fail(ctx, 'значение — не строка оболочки', 'the value is not a shell line')
    found = inspect(argument, state.HOST.limits)
    if not found.ok:
        text = (found.error or {}).get('text', '')
        return None, kit.fail(ctx, f'строка не разбирается: {text}', f'the line does not parse: {text}')
    return found, None


def uses_only_listed(argument, allowed, ctx=None):
    found, reason = _inspected(argument, ctx)
    if found is None:
        return reason
    extra = sorted(set(found.command_names) - set(allowed))
    if not extra:
        return True
    return kit.fail(ctx, f'в строке команды вне перечня: {", ".join(extra)}',
                    f'the line uses commands outside the list: {", ".join(extra)}')


def is_single_listed(argument, allowed, ctx=None):
    found, reason = _inspected(argument, ctx)
    if found is None:
        return reason
    if len(found.command_names) == 1 and found.link_count == 1 and found.command_names[0] in set(allowed):
        return True
    return kit.fail(ctx, 'строка — не одна команда из перечня', 'the line is not a single command from the list')


def has_no_constructs(argument, forbidden=FORBIDDEN.default, ctx=None):
    found, reason = _inspected(argument, ctx)
    if found is None:
        return reason
    met = sorted(set(found.constructs) & set(forbidden))
    if not met:
        return True
    return kit.fail(ctx, f'в строке есть конструкции: {", ".join(met)}', f'the line has constructs: {", ".join(met)}')


def _prose(ru, en):
    return {'ru': lambda params: ru.format_map(params), 'en': lambda params: en.format_map(params)}


def baseline_command(argument, ctx=None):
    if isinstance(argument, str) and argument.strip() in state.SETTINGS.commands.always_available:
        return True
    return kit.fail(ctx, 'команда отсутствует в базовом наборе', 'the command is outside the configured baseline')


ASSERTIONS = (
    dict(name='safe_shell.command_is_baseline', body=baseline_command, schema=(), sync_allowed=True,
         description='имя команды из настроенного базового набора SafeShell',
         prose=_prose('команда включена в базовый набор', 'command is enabled in the baseline')),
    dict(name='safe_shell.line_uses_only_listed', body=uses_only_listed, schema=(ALLOWED,), sync_allowed=True,
         description='строка оболочки использует только команды из перечня (гарантия: разбор тот же, что исполняет)',
         prose=_prose('строка оболочки использует только команды из перечня {allowed}',
                      'the shell line uses only commands from the list {allowed}')),
    dict(name='safe_shell.line_is_single_listed', body=is_single_listed, schema=(ALLOWED,), sync_allowed=True,
         description='строка оболочки — ровно одна команда из перечня, без конвейера и связок',
         prose=_prose('строка оболочки — одна команда из перечня {allowed}',
                      'the shell line is a single command from the list {allowed}')),
    dict(name='safe_shell.line_has_no_constructs', body=has_no_constructs, schema=(FORBIDDEN,), sync_allowed=True,
         description='в строке оболочки нет перечисленных конструкций (конвейер, перенаправление, подстановка, связки, '
                     'переменные, шаблоны имён …)',
         prose=_prose('в строке оболочки нет конструкций {forbidden}', 'the shell line has no constructs {forbidden}')),
)
