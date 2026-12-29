# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Одна неизменяемая версия описания в регистрации тула (044).

Авторский язык дерева — английский. Локализуются корень и плоские аргументы. Индекс
хранит исходный порядок заголовков; разрешения конкретного читателя сюда не входят.
"""
import dataclasses
import hashlib
import re
from types import MappingProxyType

from kernel.language import pick_text
from kernel.lib.markdown import fence_after
from kernel.lib.text_normalize import cased, replaced_in_order
from kernel.render import TEMPLATE_ONLY, TextRenderError, lod, parser
from kernel.tools import gates
from kernel.tools.errors import ToolRegistrationError

MAX_PATH = 4096
MAX_DEPTH = 32
MAX_NODES = 1024
MAX_SOURCE = 262144
MAX_OUTPUT = 65536
MAX_WORK = 2097152
_HEADING = re.compile(r'^(#+)\s+(.*)$')
_DROP = (('-', ''), ('_', ''))


def key(component):
    return ''.join(replaced_in_order(cased(component, 'casefold'), _DROP).split())


@dataclasses.dataclass(frozen=True, slots=True)
class Body:
    text: str
    template: object = None
    counts: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True)
class Node:
    path: tuple
    bodies: MappingProxyType
    children: MappingProxyType

    @property
    def address(self):
        return '/'.join(self.path)

    def body(self, language, system_language=None):
        return pick_text(self.bodies, language, system_language)


@dataclasses.dataclass(frozen=True, slots=True)
class ToolHelp:
    name: str
    source: MappingProxyType
    root: Node
    arguments: tuple
    fields: MappingProxyType
    literal: bool
    revision: str = dataclasses.field(init=False)

    def __post_init__(self):
        # Метка пригодности уже готового текста в сохранённом сообщении, без копии глав.
        arguments = tuple((a.name, a.kind, a.optional, a.secret, tuple(a.description.items())) for a in self.arguments)
        source = (self.name, self.literal, tuple(self.source.items()), arguments)
        stamp = hashlib.blake2s(repr(source).encode(), digest_size=12).hexdigest()
        object.__setattr__(self, 'revision', stamp)

    def trace(self, path):
        """Совпавшие узлы от корня и признак точного пути. Пустая компонента останавливает поиск."""
        node = self.root
        nodes = [node]
        if not isinstance(path, str) or not path or len(path) > MAX_PATH:
            return tuple(nodes), False
        for part in path.split('/'):
            node = node.children.get(key(part))
            if node is None:
                return tuple(nodes), False
            nodes.append(node)
        return tuple(nodes), True


def meaningful(text):
    """Маркеры пустого блока сами по себе не считаются прозой."""
    opened = None
    for line in text.splitlines():
        after = fence_after(line, opened)
        if after == opened and line.strip():
            return True
        opened = after
    return False


def _guaranteed(nodes, level, literals):
    for node in nodes:
        if isinstance(node, parser.Text):
            if node.offset not in literals:
                literals[node.offset] = meaningful(node.text)
            if literals[node.offset]:
                return True
        elif isinstance(node, parser.Lod):
            if _guaranteed(node.branches[lod.index(level, len(node.branches))], level, literals):
                return True
        elif isinstance(node, (parser.If, parser.Iif, parser.Each)):
            if _guaranteed(node.body, level, literals) and _guaranteed(node.otherwise, level, literals):
                return True
    return False


def _validate_nodes(nodes, where):
    total = 0
    for node in nodes:
        total += 1
        if isinstance(node, parser.Lod):
            total += sum(_validate_nodes(branch, where) for branch in node.branches)
        elif isinstance(node, (parser.If, parser.Iif, parser.Each)):
            if isinstance(node, parser.Iif) and not node.tree.preview_safe:
                raise ToolRegistrationError(f'{where}: условие справки требует внешней или неизвестной проверки')
            total += _validate_nodes(node.body, where) + _validate_nodes(node.otherwise, where)
    return total


def _body(kernel, where, text, *, root=False, literal=False):
    if len(text) > MAX_OUTPUT:
        raise ToolRegistrationError(f'{where}: разделите текст на главы до {MAX_OUTPUT} символов')
    if literal or '{{' not in text:
        if root and not meaningful(text):
            raise ToolRegistrationError(f'{where}: нет текста корня')
        return Body(text)
    if kernel is None:
        raise ToolRegistrationError(f'{where}: шаблон нужно подготовить через kernel_prepare_tool_description_non_atomic')
    try:
        template = kernel.kernel_parse_text_template_non_atomic(text, TEMPLATE_ONLY)
    except TextRenderError as error:
        raise ToolRegistrationError(f'{where}: {error}') from None
    size = _validate_nodes(template.nodes, where)
    counts = parser.lod_branch_counts(template)
    if root:
        levels = lod.levels(counts)
        if size * len(levels) > MAX_WORK:
            raise ToolRegistrationError(f'{where}: слишком много сочетаний LOD, разделите текст на главы')
        literals = {}
        for level in levels:
            if not _guaranteed(template.nodes, level, literals):
                raise ToolRegistrationError(f'{where}: при LOD={level} не гарантирован текст корня')
    return Body(text, template, counts)


class _Draft:
    def __init__(self, path=(), line=0):
        self.path = path
        self.line = line
        self.children = {}
        self.bodies = {}

    def freeze(self):
        children = {name: draft.freeze() for name, draft in self.children.items()}
        return Node(self.path, MappingProxyType(self.bodies), MappingProxyType(children))


def _read(kernel, root, source, language, where):
    chain = [root]
    start = offset = opening = count = 0
    opened = None
    for number, line in enumerate(source.splitlines(keepends=True), 1):
        content = line.rstrip('\r\n')
        after = fence_after(content, opened)
        if after and not opened:
            opening = number
        heading = _HEADING.fullmatch(content) if not opened and not after else None
        opened = after
        if heading:
            count += 1
            if count > MAX_NODES:
                raise ToolRegistrationError(f'{where}: больше {MAX_NODES} разделов')
            if language != 'en':
                raise ToolRegistrationError(f'{where}:{number}: разделы допустимы только в en')
            if kernel is None:
                raise ToolRegistrationError(f'{where}: подготовьте разделы через kernel_prepare_tool_description_non_atomic')
            depth, title = len(heading[1]), heading[2].strip()
            part = key(title)
            if depth > len(chain) or depth > MAX_DEPTH:
                raise ToolRegistrationError(f'{where}:{number}: недопустимый уровень {depth}')
            if not part or any(char in title for char in '/{}'):
                raise ToolRegistrationError(f'{where}:{number}: заголовок должен быть статическим компонентом пути')
            current = chain[-1]
            current.bodies[language] = _body(kernel, f'{where}:{current.line + 1}', source[start:offset].rstrip(),
                                             root=current is root)
            del chain[depth:]
            parent = chain[-1]
            if part in parent.children:
                old = parent.children[part]
                path = '/'.join(parent.path) or '/'
                raise ToolRegistrationError(f'{where}: в {path} совпали «{old.path[-1]}» (строка {old.line}) '
                                            f'и «{title}» (строка {number})')
            node = _Draft(parent.path + (title,), number)
            if len('/'.join(node.path)) > MAX_PATH:
                raise ToolRegistrationError(f'{where}:{number}: длина пути превышает {MAX_PATH}')
            parent.children[part] = node
            chain.append(node)
            start = offset + len(line)
        offset += len(line)
    if opened:
        raise ToolRegistrationError(f'{where}:{opening}: блок кода не закрыт')
    current = chain[-1]
    current.bodies[language] = _body(kernel, f'{where}:{current.line + 1}', source[start:], root=current is root)


def prepare(kernel, name, description, arguments, *, literal=False, previous=None):
    """Без рендера и обращения к владельцу. Под замком допустима только простая плоская проза."""
    name = gates.check_tool_name(name)
    source = gates.check_description(name, description)
    args = gates.check_arguments(name, arguments)
    size = sum(map(len, source.values())) + sum(len(t) for a in args for t in a.description.values())
    if size > MAX_SOURCE:
        raise ToolRegistrationError(f'тул {name}: описания превышают {MAX_SOURCE} символов')
    if previous is not None and previous.source == source:
        if previous.arguments == args:
            return previous
        root = previous.root
        literal = previous.literal
    else:
        draft = _Draft()
        for language, text in source.items():
            where = f'тул {name}, {language}'
            if literal:
                draft.bodies[language] = _body(kernel, where, text, root=True, literal=True)
            else:
                _read(kernel, draft, text, language, where)
        root = draft.freeze()
    if previous is not None and previous.arguments == args and previous.literal == literal:
        return ToolHelp(name, source, root, args, previous.fields, literal)
    fields = {}
    for arg in args:
        fields[arg.name] = MappingProxyType({
            lang: _body(kernel, f'тул {name}, {arg.name}, {lang}', text, literal=literal)
            for lang, text in arg.description.items()})
    return ToolHelp(name, source, root, args, MappingProxyType(fields), literal)


def checked(name, description, arguments, previous=None):
    if isinstance(description, ToolHelp):
        if description.name != name or description.arguments != gates.check_arguments(name, arguments):
            raise ToolRegistrationError(f'тул {name}: подготовленное описание не соответствует регистрации')
        return description
    return prepare(None, name, description, arguments, previous=previous)
