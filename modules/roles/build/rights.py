# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты сообщений-прав набора роли (ТЗ 2.5 §2.6 п.4–5; приложение распознавателя «Регламент сообщения-права»).

Право — строгий YAML ядра (текст — дверью ядра «структура → текст строгого YAML»): шапка `tool` первой строкой,
`description` — готовый текст тула плюс дописки модуля (напоминание о секретных аргументах, пометка о мёртвом праве),
`taboo_kept`, `arguments.<имя>` — готовый текст аргумента с прозой ограничения,
`constraint` (дерево текстом), `uses`. Запрет — `tool` + `deny: true`. Право на тул, которого нет, — заметка без
шапки `tool`: распознаватель её правом не примет. Право, которое ничего не даст (обязательный аргумент без
ограничения, дерево не загружается, у тула нет такого аргумента), остаётся правом с пометкой для модели и WARNING
оператору — так велит канон концепта ролей. Тексты для модели — по-английски."""
from kernel.rules.errors import RulesEngineError
from modules.roles import rolefile, state
from modules.roles.build import descriptions

TABOOS = ('untrusted', 'confidential', 'external')
EXTERNAL = 'external'
#: Подпись прозы ограничения в описании аргумента — на языке описаний; нет языка — английский.
CONSTRAINT_LABEL = {'ru': 'Ограничение: ', 'en': 'Constraint: '}


def deny_text(ctx, tool_name):
    return ctx.kernel_dump_strict_yaml_non_atomic({'tool': tool_name, 'deny': True})


def unknown_text(role_name, tool_name):
    return (f'The role {role_name} grants the tool {tool_name}, but there is no such tool in the system: this grant '
            f'gives nothing, do not call {tool_name}.')


def taboo_kept(right, info, auto_external):
    kept = list(right.get('taboo_kept', ()))
    if auto_external and not info.external and EXTERNAL not in kept:
        kept.append(EXTERNAL)
    return kept


def _trees(ctx, info, arguments):
    """Деревья ограничений права → `(имя → дерево, причины «право мёртвое»)`."""
    trees, broken = {}, []
    known = {argument.name for argument in info.arguments}
    for name, spec in arguments.items():
        if name not in known:
            broken.append(f'the tool has no argument {name}')
            continue
        source = spec.get('constraint')
        if source is None:
            continue
        try:
            trees[name] = ctx.kernel_parse_assertion_tree_non_atomic(source, 'yaml', name=f'{info.name}.{name}',
                                                                     strict=True)
        except RulesEngineError as error:
            broken.append(f'the constraint of the argument {name} does not load ({error})')
    for argument in info.arguments:
        if not argument.optional and not arguments.get(argument.name, {}).get('constraint'):
            broken.append(f'the required argument {argument.name} has no constraint')
    return trees, broken


def problems(ctx, rights_list, deny):
    """Права в формате секции `tools:` файла роли и запреты → изъяны по-английски (пусто — права годны): та же
    проверка, что при сборке роли (форма, тул есть, `_trees`), без сообщений и оповещений — для авторов навыков и ролей
    (решение владельца 29.10)."""
    if not isinstance(rights_list, (list, tuple)):
        return (f'the rights are a list in the format of the tools: section of a role file, got '
                f'{type(rights_list).__name__}',)
    out = []
    for index, right in enumerate(rights_list):
        try:
            right = rolefile.check_right(ctx, right, index)
        except rolefile.RoleFileError as error:
            out.append(str(error))
            continue
        found = ctx.kernel_find_tool_atomic(right['tool'], True)
        if found is None:
            out.append(f'there is no tool {right["tool"]}')
            continue
        _trees_found, broken = _trees(ctx, found[0], right.get('arguments', {}))
        out.extend(f'{right["tool"]}: {reason}' for reason in broken)
    for name in deny if isinstance(deny, (list, tuple)) else (deny,):
        if not isinstance(name, str) or not name:
            out.append(f'a denial is a tool name, got {name!r}')
        elif ctx.kernel_find_tool_atomic(name, True) is None:
            out.append(f'the denial names no tool: there is no tool {name}')
    return tuple(out)


def _constraint_text(ctx, tree, source):
    try:
        return ctx.kernel_serialize_assertion_tree_non_atomic(tree, 'yaml')
    except RulesEngineError:
        return source


async def right_async(ctx, right, info, language, kept, missing_owners, *, lod=1.0, counts=None):
    """Право на найденный тул → `(текст строгим YAML, причины «мёртвое» или ())`; описания — на уровне `lod`, число
    веток их блоков `{{#lod}}` — в `counts`."""
    arguments = right.get('arguments', {})
    trees, broken = _trees(ctx, info, arguments)
    label = CONSTRAINT_LABEL.get(language, CONSTRAINT_LABEL['en'])
    detail = dict(lod=lod, counts=counts)
    # Отдельное значение не доказывает разрешение в условиях с uses. Сами деревья права не меняются.
    secret = {a.name for a in info.arguments if a.secret}
    filters = {a.name: None if a.secret or arguments.get(a.name, {}).get('uses') else trees.get(a.name)
               for a in info.arguments}
    description = descriptions.render(ctx, info, language, None, filters, missing_owners, **detail)
    # Напоминание о секретных аргументах дописывает **модуль**, а не владелец тула и не автор роли: механика общая,
    # владельцы повторили бы её десятки раз, а автор роли её не знает и дублировать не должен (концепт «Секретные
    # аргументы тулов»; ТЗ `TZ_secret_placeholder_single_source`, решение владельца 15.11). Через `right_async`
    # проходят все источники прав — файл роли и доп-роли, гранты навыков, доп-права и пересборка после правки
    # ограничений, — поэтому дописка появляется везде и её переживает пересборка. Строка дописывается уже после
    # `render`, то есть вне блоков `{{#lod}}`: это правило, а не пояснение, детализация срезать его не вправе
    # (арх 040 §6.4). Пустая строка в настройке — дописки нет, иначе в описании висели бы пустые скобки.
    # Секретность читается из `info.arguments`: наружу ядро отдаёт `ToolInfo` (дескриптор без тела), а свойство
    # `secret_names` — у `Tool`, до которого модуля нет.
    notice = state.SETTINGS.descriptions.secret_notice
    if notice and any(argument.secret for argument in info.arguments):
        description = f'{description}\n[{notice}]'
    if broken:
        description = (f'{description}\n[This grant is broken and gives nothing: {"; ".join(broken)}. Do not call '
                       f'{right["tool"]}.]')
    document = {'tool': right['tool'], 'description': description,
                'rendered': {'revision': info.help.revision, 'language': language, 'lod': str(float(lod))}}
    if kept:
        document['taboo_kept'] = kept
    described = {}
    known = {argument.name for argument in info.arguments}
    for name, spec in arguments.items():
        entry = {}
        if name in known:
            text = descriptions.render(ctx, info, language, name, filters, missing_owners, **detail)
            private = name in secret or not secret.isdisjoint(spec.get('uses', ()))
            prose = trees[name].prose(language) if name in trees and not private else ''
            if prose:                           # пустая проза законна (ТЗ «Порядок 04.11» §7): без хвоста
                text = f'{text}\n{label}{prose}'
            entry['description'] = text
        if 'constraint' in spec:
            entry['constraint'] = (_constraint_text(ctx, trees[name], spec['constraint']) if name in trees
                                   else spec['constraint'])
        if 'uses' in spec:
            entry['uses'] = list(spec['uses'])
        described[name] = entry
    if described:
        document['arguments'] = described
    return ctx.kernel_dump_strict_yaml_non_atomic(document), tuple(broken)


async def rerender_async(ctx, document, language, *, lod=1.0):
    """Документ сообщения-права → тот же документ, собранный заново (описание тула и аргументов — по нынешним деревьям
    ограничений, на уровне `lod`); запрет и право на тул, которого больше нет, — `None` (пересобирать нечего). Нужен
    после правки ограничений (расширение, отзыв): ключи `{{…}}` описаний, зависящие от прав, иначе застыли бы на
    моменте сборки (письмо сессии модулей 10.11)."""
    if not isinstance(document, dict) or document.get('deny') is True or not isinstance(document.get('tool'), str):
        return None
    found = ctx.kernel_find_tool_atomic(document['tool'], True)
    if found is None:
        return None
    arguments = {}
    for name, spec in (document.get('arguments') or {}).items():
        if isinstance(spec, dict):
            arguments[name] = {key: spec[key] for key in ('constraint', 'uses') if key in spec}
    right = {'tool': document['tool'], 'arguments': arguments}
    text, _broken = await right_async(ctx, right, found[0], language, list(document.get('taboo_kept') or ()), set(),
                                      lod=lod)
    return ctx.kernel_parse_strict_yaml_non_atomic(text)[0]
