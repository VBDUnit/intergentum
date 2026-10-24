# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты сообщений-прав набора роли (ТЗ 2.5 §2.6 п.4–5; приложение распознавателя «Регламент сообщения-права»).

Право — строгий YAML ядра (текст — дверью ядра «структура → текст строгого YAML»): шапка `tool` первой строкой,
`description` — готовый текст тула, `taboo_kept`, `arguments.<имя>` — готовый текст аргумента с прозой ограничения,
`constraint` (дерево текстом), `uses`. Запрет — `tool` + `deny: true`. Право на тул, которого нет, — заметка без
шапки `tool`: распознаватель её правом не примет. Право, которое ничего не даст (обязательный аргумент без
ограничения, дерево не загружается, у тула нет такого аргумента), остаётся правом с пометкой для модели и WARNING
оператору — так велит канон концепта ролей. Тексты для модели — по-английски."""
from kernel.rules.errors import RulesEngineError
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
    description = await descriptions.render_async(ctx, info, info.describe(language), None, trees, missing_owners,
                                                  **detail)
    if broken:
        description = (f'{description}\n[This grant is broken and gives nothing: {"; ".join(broken)}. Do not call '
                       f'{right["tool"]}.]')
    document = {'tool': right['tool'], 'description': description}
    if kept:
        document['taboo_kept'] = kept
    described = {}
    known = {argument.name for argument in info.arguments}
    for name, spec in arguments.items():
        entry = {}
        if name in known:
            text = await descriptions.render_async(ctx, info, info.describe_argument(name, language), name, trees,
                                                   missing_owners, **detail)
            if name in trees:
                text = f'{text}\n{label}{trees[name].prose(language)}'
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
