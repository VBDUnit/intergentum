# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Загрузка и сохранение деревьев утверждений (концепт 042 «Сохранение и загрузка»; арх 042 §4; записка §5–§6).

Узел в файле — таблица: `assert` — имя типа (с сахаром `[не]` / `[not]`), остальные ключи — параметры.
Порядок на каждом узле — арх 042 §4: разбор → поиск типа → нормализация → валидация параметров → лимиты.
Ошибка узла на стадиях «структура / имя / параметры» → заглушка `error.missing_assertion` с исходной структурой
(сохраняется без потерь); превышение глубины и числа узлов — ошибка загрузки. Обход итеративный: вредоносная
глубина даёт ошибку лимита, а не `RecursionError`.

Отрицание существует только в канонической форме: каждое `[не]X` и явный `bool.not` проходят через одну функцию
`negate`, которая над узлом отрицания снимает его, а над прочим — надевает; двойные схлопываются по построению.
"""
import copy
import tomllib

from kernel.lib import strict_yaml, toml_writer
from kernel.notifications import SEVERITY_WARNING
from kernel.rules.errors import AssertionTreeError, AssertionTreeLimitError, AssertionTreeLoadError
from kernel.rules.model import MAX_DEPTH, MAX_NODES, AssertionNode, AssertionTree, LoadIssue, NotAssertion
from kernel.rules.schema import (NODE, NODE_REF, NODES, ArgumentRef, LiveTemplate, ParameterValueError, convert,
                                 find_ref, find_template, serialize)

FORMATS = ('toml', 'yaml', 'structure')
_NEGATIONS = ('[не]', '[not]')
STAGE_STRUCTURE = 'structure'
STAGE_NAME = 'name'
STAGE_PARAMETERS = 'parameters'


class _Task:
    """Узел в работе: исходная структура, путь, глубина, куда отдать результат, собранные части."""

    __slots__ = ('spec', 'path', 'depth', 'parent', 'slot', 'assertion', 'negations', 'params', 'children',
                 'expanded')

    def __init__(self, spec, path, depth, parent, slot):
        self.spec = spec
        self.path = path
        self.depth = depth
        self.parent = parent
        self.slot = slot
        self.assertion = None
        self.negations = 0
        self.params = None
        self.children = None
        self.expanded = False


class _Stub(Exception):
    def __init__(self, stage, message, name=None):
        super().__init__(message)
        self.stage = stage
        self.message = message
        self.name = name


class TreeParser:
    """Сборщик деревьев над опубликованным снимком реестра (без замков: реестр читается безлоково)."""

    def __init__(self, view, not_type, stub_type, env):
        self._view = view
        self._not = not_type
        self._stub = stub_type
        self._env = env

    # --- вход ---

    def parse(self, source, format='toml', *, name=None, strict=False):
        if format not in FORMATS:
            raise ValueError(f'формат дерева — одно из {FORMATS}, получено {format!r} (JSON/XML канона 042 — '
                             f'вердикт архитектора к отчёту 1.9: файлы — TOML, ленты — строгий YAML)')
        issues = []
        if format == 'yaml':
            if not isinstance(source, str):
                raise TypeError(f'YAML-дерево — текст, получено {type(source).__name__}')
            try:
                documents = strict_yaml.loads(source)
            except strict_yaml.StrictYamlError as error:
                issue = LoadIssue(STAGE_STRUCTURE, (), f'YAML не разбирается: {error}')
                return self._finish(self._stub_node(source, issue), [issue], name, strict)
            if len(documents) != 1:
                issue = LoadIssue(STAGE_STRUCTURE, (), f'YAML-дерево — ровно один документ, получено {len(documents)}')
                return self._finish(self._stub_node(source, issue), [issue], name, strict)
            structure = documents[0]
        elif format == 'toml':
            if not isinstance(source, str):
                raise TypeError(f'TOML-дерево — текст, получено {type(source).__name__}')
            try:
                structure = tomllib.loads(source)
            except tomllib.TOMLDecodeError as error:
                issue = LoadIssue(STAGE_STRUCTURE, (), f'TOML не разбирается: {error}')
                root = self._stub_node(source, issue)
                return self._finish(root, [issue], name, strict)
        else:
            structure = source
        root = self._build(structure, issues)
        return self._finish(root, issues, name, strict)

    def _finish(self, root, issues, name, strict):
        if strict and issues:
            raise AssertionTreeLoadError(
                f'дерево «{name or "<дерево>"}» не загружается строго: ' +
                '; '.join(f'{issue.stage} {"/".join(map(str, issue.path)) or "<корень>"}: {issue.message}'
                          for issue in issues[:10]), issues)
        tree = AssertionTree(root, name or '<дерево>', issues, self._env)
        if tree.depth > MAX_DEPTH:
            raise AssertionTreeLimitError(f'дерево «{tree.name}»: глубина {tree.depth} больше {MAX_DEPTH}')
        if tree.node_count > MAX_NODES:
            raise AssertionTreeLimitError(f'дерево «{tree.name}»: узлов {tree.node_count} больше {MAX_NODES}')
        if issues and self._env.notify is not None:
            self._env.notify(SEVERITY_WARNING, 'rules.tree_stubbed',
                             f'дерево «{tree.name}» загружено с заглушками: {len(issues)} узл.; ' +
                             '; '.join(f'{issue.stage} {"/".join(map(str, issue.path)) or "<корень>"}: {issue.message}'
                                       for issue in issues[:5]))
        return tree

    # --- сборка ---

    def _stub_node(self, raw, issue):
        return AssertionNode(self._stub, {'details': f'{issue.stage}: {issue.message}'}, raw=raw, issue=issue)

    def negate(self, node):
        """Отрицание в канонической форме: над `bool.not` — снять, над прочим — надеть."""
        if isinstance(node.assertion, NotAssertion) and node.issue is None:
            return node.params['inner']
        return AssertionNode(self._not, {'inner': node})

    def _build(self, structure, issues):
        holder = {}
        root_task = _Task(structure, (), 1, None, None)
        stack = [root_task]
        count = 0
        while stack:
            task = stack.pop()
            if task.expanded:
                self._deliver(task, self._assemble(task), holder)
                continue
            count += 1
            if count > MAX_NODES:
                raise AssertionTreeLimitError(f'дерево: узлов больше {MAX_NODES}')
            if task.depth > MAX_DEPTH:
                raise AssertionTreeLimitError(f'дерево: глубина больше {MAX_DEPTH} (путь '
                                              f'{"/".join(map(str, task.path[:8]))}…)')
            try:
                children = self._analyse(task)
            except _Stub as stub:
                issue = LoadIssue(stub.stage, task.path, stub.message, stub.name)
                issues.append(issue)
                node = self._stub_node(copy.deepcopy(task.spec), issue)
                for _ in range(task.negations):
                    node = self.negate(node)
                self._deliver(task, node, holder)
                continue
            task.expanded = True
            stack.append(task)
            for key, index, spec in reversed(children):
                path = task.path + ((key,) if index is None else (key, index))
                stack.append(_Task(spec, path, task.depth + 1, task, (key, index)))
        return holder['root']

    @staticmethod
    def _deliver(task, node, holder):
        if task.parent is None:
            holder['root'] = node
            return
        key, index = task.slot
        if index is None:
            task.parent.children[key] = node
        else:
            task.parent.children.setdefault(key, {})[index] = node

    def _analyse(self, task):
        """Стадии «структура», «имя», «параметры»; вернуть вложенные структуры для сборки."""
        spec = task.spec
        if not isinstance(spec, dict):
            raise _Stub(STAGE_STRUCTURE, f'узел — таблица с ключом «assert», получено {type(spec).__name__}')
        for key in spec:
            if not isinstance(key, str):
                raise _Stub(STAGE_STRUCTURE, f'ключ узла — строка, получено {key!r}')
        raw_name = spec.get('assert')
        if not isinstance(raw_name, str):
            raise _Stub(STAGE_STRUCTURE, 'у узла нет строкового ключа «assert» (имя утверждения)')
        name, negations = raw_name.strip(), 0
        while True:
            for prefix in _NEGATIONS:
                if name.casefold().startswith(prefix):
                    name = name[len(prefix):].strip()
                    negations += 1
                    break
            else:
                break
        task.negations = negations
        assertion = self._view.get(name.casefold())
        if assertion is None:
            raise _Stub(STAGE_NAME, f'утверждение «{name}» не зарегистрировано (модуль не загружен или опечатка)', name)
        task.assertion = assertion
        schema = assertion.schema
        params, children = {}, []
        for key, value in spec.items():
            if key == 'assert':
                continue
            parameter = schema.get(key)
            if parameter is None:
                raise _Stub(STAGE_PARAMETERS, f'неизвестный параметр «{key}» (есть: {", ".join(schema.names) or "—"})',
                            assertion.name)
            if parameter.kind in (NODE, NODE_REF):
                children.append((key, None, self._node_spec(value, assertion.name, key)))
            elif parameter.kind == NODES:
                if not isinstance(value, (list, tuple)):
                    raise _Stub(STAGE_PARAMETERS, f'параметр «{key}» — список узлов, получено {type(value).__name__}',
                                assertion.name)
                for index, item in enumerate(value):
                    children.append((key, index, self._node_spec(item, assertion.name, key)))
                params[key] = ()
            else:
                try:
                    reference = find_ref(parameter, value)
                    if reference is not None:
                        params[key] = reference
                        continue
                    template = find_template(parameter, value)
                    if template is not None:
                        params[key] = template
                        continue
                    params[key] = convert(parameter, value)
                except ParameterValueError as error:
                    raise _Stub(STAGE_PARAMETERS, f'параметр «{key}»: {error}', assertion.name) from None
        for parameter in schema:
            if parameter.name in params or any(child[0] == parameter.name for child in children):
                continue
            if parameter.kind == NODES:
                params[parameter.name] = ()
            elif parameter.required:
                raise _Stub(STAGE_PARAMETERS, f'нет обязательного параметра «{parameter.name}»', assertion.name)
            else:
                params[parameter.name] = parameter.default
        task.params = params
        task.children = {}
        return children

    @staticmethod
    def _node_spec(value, owner, key):
        if isinstance(value, str):
            return {'assert': value}
        if isinstance(value, dict):
            return value
        raise _Stub(STAGE_PARAMETERS, f'параметр «{key}» — вложенное утверждение (таблица или имя), получено '
                                      f'{type(value).__name__}', owner)

    def _assemble(self, task):
        params = dict(task.params)
        for key, value in task.children.items():
            if isinstance(value, dict):
                params[key] = tuple(value[index] for index in sorted(value))
            else:
                params[key] = value
        ordered = {parameter.name: params[parameter.name] for parameter in task.assertion.schema}
        if isinstance(task.assertion, NotAssertion):
            node = self.negate(ordered['inner'])
        else:
            node = AssertionNode(task.assertion, ordered)
        for _ in range(task.negations):
            node = self.negate(node)
        return node


# --- сохранение ---

def to_structure(node):
    """Узел → структура файла: каноническая форма, умолчания выписаны, заглушка — исходной структурой."""
    if node.issue is not None:
        return copy.deepcopy(node.raw)
    out = {'assert': node.assertion.name}
    for parameter in node.assertion.schema:
        value = node.params[parameter.name]
        if isinstance(value, AssertionNode):
            out[parameter.name] = to_structure(value)
        elif parameter.kind == NODES:
            out[parameter.name] = [to_structure(item) for item in value]
        elif isinstance(value, LiveTemplate):
            out[parameter.name] = value.raw if isinstance(value.raw, str) else list(value.raw)
        elif isinstance(value, ArgumentRef):
            out[parameter.name] = {'ref': value.name}
        else:
            out[parameter.name] = serialize(parameter, value)
    return out


def serialize_tree(tree, format='toml'):
    if format not in FORMATS:
        raise ValueError(f'формат дерева — одно из {FORMATS}, получено {format!r}')
    root = tree.root
    if format == 'structure':
        return to_structure(root)
    if root.issue is not None and isinstance(root.raw, str) and root.issue.stage == STAGE_STRUCTURE:
        return root.raw                                  # TOML не разобрался — возвращаем исходный текст как был
    structure = to_structure(root)
    if not isinstance(structure, dict):
        raise AssertionTreeError(f'дерево «{tree.name}»: корень-заглушка — не таблица ({type(structure).__name__}), '
                                 f'в {format.upper()} не записывается; сохраняй в format="structure"')
    if format == 'yaml':
        try:
            return strict_yaml.dumps(structure)
        except TypeError as error:
            raise AssertionTreeError(f'дерево «{tree.name}» не выражается в строгом YAML: {error}') from None
    return toml_writer.dumps(structure)
