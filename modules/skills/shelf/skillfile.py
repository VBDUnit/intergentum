# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор файла навыка `SKILL.md` — стандарт Agent Skills (ТЗ 2.7 §1.1.3–§1.1.6; арх модуля §4а).

Шапка — YAML между строками `---` в начале файла: YAML ядра, при ошибке — строгий YAML ядра (в живых навыках
`description` часто несёт `: ` без кавычек — YAML 1.2 такое отвергает, строгий YAML ядра и Claude Code читают). Поля —
по стандарту: `name` (строчные латинские буквы, цифры, дефис; до 64 символов; без дефиса по краям и двух подряд;
совпадает с папкой), `description` (непустой, до 1024 символов — анонс), необязательные `license`, `compatibility`,
`metadata`, `allowed-tools` — сведения как есть, без толкования (`allowed-tools` — не право).

Тело — инструкция. Блок кода с меткой `tool-grants` — права навыка: строгий YAML, ровно секции `tools:` и `deny:` файла
роли; здесь проверяется только форма, полную проверку делает Grant-API ролей при загрузке. Блок остаётся в тексте.
Права на тулы из `[grant].forbidden` отбрасываются здесь же (их список уходит в `dropped`); запреты на них живы —
запрет только сужает.

Пачки прав (`@путь` с первой колонки в секции блока, ТЗ «Пачки прав» §5): ядро внутри блоков кода директив не
разворачивает, поэтому каталог вынимает текст блока (`grants_block`), отдаёт его модулю ролей
(`roles_expand_rights_packs`: правила пачек одни с ролями) и передаёт сюда уже развёрнутым. Синхронный скан пачек не
развернуть — права такого навыка «не готовы» (`grants_pending`)."""
import dataclasses
import re

FENCE = '---'
GRANTS_LABEL = 'tool-grants'
#: Строка-директива пачки прав: `@` в первой колонке (правила пачек — у модуля ролей; здесь — только «есть ли»).
PACK_DIRECTIVE = '@'
#: Правило имени стандарта Agent Skills (статичный шаблон из кода): сегменты строчных букв и цифр через одиночный дефис.
_NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
NAME_MAX = 64
DESCRIPTION_MAX = 1024
KNOWN_FIELDS = ('name', 'description', 'license', 'compatibility', 'metadata', 'allowed-tools')
_CODE_FENCES = ('```', '~~~')


class SkillFileError(ValueError):
    """Файл навыка не по стандарту — навык не принимается; текст — причина для оператора."""


class GrantsBlockError(ValueError):
    """Блок `tool-grants` не разбирается — навык принимается без прав."""


@dataclasses.dataclass(frozen=True)
class SkillFile:
    """Разобранный `SKILL.md`: имя, анонс, инструкция (тело целиком), права (`tools` — отображения формата роли),
    запреты (имена тулов), отброшенные невыдаваемые тулы, сведения шапки, причина отказа блока прав (или `None`),
    права ещё не собраны (пачки не развёрнуты: синхронный скан)."""
    name: str
    description: str
    instruction: str
    tools: tuple
    deny: tuple
    dropped: tuple
    extra: dict
    grants_error: str | None
    grants_pending: bool = False


def _split(text):
    if text.startswith('﻿'):
        text = text[1:]
    lines = text.split('\n')
    if not lines or lines[0].rstrip('\r') != FENCE:
        raise SkillFileError('no frontmatter: the file must start with a line «---»')
    for index in range(1, len(lines)):
        if lines[index].rstrip('\r') == FENCE:
            return '\n'.join(lines[1:index]), '\n'.join(lines[index + 1:])
    raise SkillFileError('the frontmatter is not closed with a line «---»')


def _head(ctx, text):
    try:
        value = ctx.kernel_load_yaml_non_atomic(text)
    except ValueError:
        try:
            documents = ctx.kernel_parse_strict_yaml_non_atomic(text)
        except ValueError as error:
            raise SkillFileError(f'the frontmatter is not YAML: {error}') from None
        value = documents[0] if len(documents) == 1 else None
    if not isinstance(value, dict):
        raise SkillFileError('the frontmatter is not a mapping')
    return value


def check_name(name, folder_name):
    """Имя по стандарту и совпадает с папкой; иначе — `SkillFileError`."""
    if not isinstance(name, str) or not name:
        raise SkillFileError('the frontmatter has no name')
    if len(name) > NAME_MAX or _NAME.fullmatch(name) is None:
        raise SkillFileError(f'name «{name}»: lowercase letters, digits and single hyphens, at most {NAME_MAX} '
                             f'characters, no hyphen at the start or the end')
    if name != folder_name:
        raise SkillFileError(f'name «{name}» differs from the folder name «{folder_name}»')
    return name


def _description(value):
    if not isinstance(value, str) or not value.strip():
        raise SkillFileError('the frontmatter has no description')
    if len(value) > DESCRIPTION_MAX:
        raise SkillFileError(f'the description is longer than {DESCRIPTION_MAX} characters')
    return value.strip()


def _blocks(body):
    """Тексты блоков кода с меткой `tool-grants`."""
    found = []
    lines = body.split('\n')
    index = 0
    while index < len(lines):
        line = lines[index].rstrip('\r')
        stripped = line.lstrip()
        fence = next((mark for mark in _CODE_FENCES if stripped.startswith(mark)), None)
        if fence is None:
            index += 1
            continue
        run = len(stripped) - len(stripped.lstrip(fence[0]))
        label = stripped[run:].strip()
        content = []
        index += 1
        while index < len(lines):
            inner = lines[index].rstrip('\r').strip()
            if inner.startswith(fence[0] * run) and not inner.lstrip(fence[0]):
                break
            content.append(lines[index].rstrip('\r'))
            index += 1
        if label == GRANTS_LABEL:
            found.append('\n'.join(content))
        index += 1
    return found


def body_of(text):
    """Текст `SKILL.md` → тело (инструкция) без шапки."""
    return _split(text)[1]


def grants_block(body):
    """Текст блока `tool-grants` тела или `None`; блоков больше одного — `GrantsBlockError`."""
    blocks = _blocks(body)
    if len(blocks) > 1:
        raise GrantsBlockError(f'more than one «{GRANTS_LABEL}» block')
    return blocks[0] if blocks else None


def has_packs(block):
    """В блоке есть строки-директивы пачек прав."""
    return any(line.startswith(PACK_DIRECTIVE) for line in block.split('\n'))


def _grants(ctx, body, block=None):
    if block is None:
        block = grants_block(body)
    if block is None:
        return (), ()
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(block)
    except ValueError as error:
        raise GrantsBlockError(f'the «{GRANTS_LABEL}» block is not strict YAML: {error}') from None
    value = documents[0] if len(documents) == 1 else None
    if not isinstance(value, dict) or not set(value) <= {'tools', 'deny'}:
        raise GrantsBlockError(f'the «{GRANTS_LABEL}» block is a mapping with the sections tools: and deny: only')
    tools = value.get('tools') or []
    deny = value.get('deny') or []
    if not isinstance(tools, list) or not all(isinstance(item, dict) and isinstance(item.get('tool'), str)
                                              and item['tool'] for item in tools):
        raise GrantsBlockError('tools: is a list of rights, each with a non-empty «tool»')
    if not isinstance(deny, list) or not all(isinstance(item, str) and item for item in deny):
        raise GrantsBlockError('deny: is a list of tool names')
    return tuple(tools), tuple(deny)


def parse(ctx, text, folder_name, forbidden, *, block=None, block_error=None, pending=False):
    """Текст `SKILL.md` и имя его папки → `SkillFile`; не по стандарту — `SkillFileError`. `block` — текст блока прав
    с развёрнутыми пачками (нет — блок из тела как есть); `block_error` — пачки не развернулись (причина);
    `pending` — пачки ещё не развёрнуты (синхронный скан): права навыка не готовы."""
    head_text, body = _split(text)
    head = _head(ctx, head_text)
    name = check_name(head.get('name'), folder_name)
    description = _description(head.get('description'))
    extra = {key: value for key, value in head.items() if key not in ('name', 'description')}
    if pending:
        return SkillFile(name, description, body.lstrip('\n'), (), (), (), extra, None, True)
    try:
        if block_error is not None:
            raise GrantsBlockError(block_error)
        tools, deny = _grants(ctx, body, block)
        error = None
    except GrantsBlockError as problem:
        tools, deny, error = (), (), str(problem)
    banned = {item.casefold() for item in forbidden}
    dropped = tuple(dict.fromkeys(item['tool'] for item in tools if item['tool'].casefold() in banned))
    tools = tuple(item for item in tools if item['tool'].casefold() not in banned)        # запрет только сужает — жив
    return SkillFile(name, description, body.lstrip('\n'), tools, deny, dropped, extra, error)
