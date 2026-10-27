# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подстановка переменных в запись сервера перед подъёмом (решение архитектора по вопросу В2): форма VS Code —
`${env:ИМЯ}` и `${input:id}` — в команде, аргументах, окружении, рабочей папке, адресе и заголовках.

- `${env:ИМЯ}` — переменная окружения хозяина актом `sys.env.get`; нет такой — пустая строка (как у VS Code).
- `${input:id}` — значение, которое VS Code спрашивает у человека при запуске сервера. У нас оно — секретное поле
  настроек модуля `[inputs.<id>].value` (ядро держит его в защищённых настройках, в окне настроек — маска). Нет
  записи — модуль заводит её сам, с описанием из объявления `inputs` файла, и сервер не поднимается с причиной
  «впишите значение»; WARNING `mcp_tools.input_required`. Человек вписывает значение (окно настроек, файл) —
  следующий вызов тула поднимет сервер.

Прочие переменные VS Code (`${workspaceFolder}` и подобные) остаются как есть: их смысл у нас не определён.
Подставленные значения в записи менеджера не хранятся — подстановка на каждый подъём, запись остаётся с `${…}`.
"""
import dataclasses
import re

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools.transports.base import HINTS, TransportClosedError

#: Шаблон из кода (статичный — законен `re`).
PATTERN = re.compile(r'\$\{(env|input):([^}]+)\}')
SECTION = 'inputs'


class InputRequiredError(TransportClosedError):
    """Записи нужен вход, у которого нет значения: сервер не поднимается, текст — человеку и агенту."""


def _strings(config):
    yield config.command
    yield config.cwd
    yield config.url
    yield from config.args
    for _name, value in config.env + config.headers:
        yield value


def references(config):
    """Имена `(вид, имя)` всех переменных записи."""
    return {match.groups() for text in _strings(config) if isinstance(text, str) for match in PATTERN.finditer(text)}


async def resolve_async(ctx, config, settings):
    """Запись с подставленными значениями; не хватает входов — `InputRequiredError` (записи входов заведены)."""
    wanted = references(config)
    if not wanted:
        return config
    env = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME)
    values = {}
    missing = []
    for kind, name in sorted(wanted):
        if kind == 'env':
            value = env.run(name, hints=HINTS).value
            values[(kind, name)] = value if isinstance(value, str) else ''
            continue
        found, value = await ctx.kernel_get_settings_secret_async((SECTION, name, 'value'))
        if found and isinstance(value, str) and value:
            values[(kind, name)] = value
        else:
            missing.append(name)
    if missing:
        await _declare_async(ctx, config, settings, missing)
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.input_required',
                                 f'сервер MCP {config.name!r} ждёт значения входов {missing}: настройки mcp_tools, '
                                 f'раздел inputs.<id>, поле value')
        raise InputRequiredError(f'нужны значения входов {", ".join(missing)} — впишите их в настройки модуля '
                                 f'mcp_tools (раздел inputs.<id>, поле value), затем повторите вызов')

    def sub(text):
        return PATTERN.sub(lambda match: values[match.groups()], text) if isinstance(text, str) else text
    return dataclasses.replace(config, command=sub(config.command), cwd=sub(config.cwd), url=sub(config.url),
                               args=tuple(sub(arg) for arg in config.args),
                               env=tuple((name, sub(value)) for name, value in config.env),
                               headers=tuple((name, sub(value)) for name, value in config.headers))


async def _declare_async(ctx, config, settings, missing):
    """Завести записи входов, которых ещё нет в настройках: описание — из объявления файла, значение — пусто."""
    described = dict(config.inputs)
    changes = {}
    for name in missing:
        if name not in settings.inputs:
            changes[(f'{SECTION}.{name}', 'description')] = described.get(name) or f'{config.name}: {name}'
            changes[(f'{SECTION}.{name}', 'value')] = ''
    if changes:
        await ctx.kernel_update_module_settings_async(changes)
