# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор файла навыка `SKILL.md` — стандарт Agent Skills (ТЗ 2.7 §1.1.3–§1.1.6; арх модуля §4а).

Шапка — YAML между строками `---` в начале файла: YAML ядра, при ошибке — строгий YAML ядра (в живых навыках
`description` часто несёт `: ` без кавычек — YAML 1.2 такое отвергает, строгий YAML ядра и Claude Code читают). Поля —
по стандарту: `name` (строчные латинские буквы, цифры, дефис; до 64 символов; без дефиса по краям и двух подряд;
совпадает с папкой), `description` (непустой, до 1024 символов — анонс), необязательные `license`, `compatibility`,
`metadata`, `allowed-tools` — сведения как есть, без толкования (`allowed-tools` — не право).

Тело — инструкция. Блок кода с меткой `tool-grants` — права навыка: строгий YAML, ровно секции `tools:` и `deny:` файла
роли; здесь проверяется только форма, полную проверку делает Grant-API ролей при загрузке. Инструкция — проза БЕЗ блока
(арх модуля §4а, решение владельца 05.11, v26.182): в ответ `load_skill` / `load_skill_for*` блок не идёт — права ложатся
в ленту сообщениями-правами, агенту печатается проза; по ней же — предел строк тела у `check_skill`. Блок и проза делятся
одним сканером блоков кода: что разобрано как права, то и вырезано из прозы.
Права на тулы из `[grant].forbidden` отбрасываются здесь же (их список уходит в `dropped`); запреты на них живы —
запрет только сужает."""
import dataclasses
import re

FENCE = '---'
GRANTS_LABEL = 'tool-grants'
DYNAMIC_GRANTS = '{{skill.grants}}'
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
    """Разобранный `SKILL.md`: имя, анонс, инструкция (тело без блока `tool-grants`), права (`tools` — отображения формата роли),
    запреты (имена тулов), отброшенные невыдаваемые тулы, сведения шапки, причина отказа блока прав (или `None`)."""
    name: str
    description: str
    instruction: str
    tools: tuple
    deny: tuple
    dropped: tuple
    extra: dict
    grants_error: str | None
    dynamic_grants: bool = False
    replace_grants: bool = False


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


def _fenced(lines):
    """Блоки кода тела: `(метка, первая строка, строка за концом, строки содержимого)`; строки — индексы `lines`,
    забор открытия и закрытия входят в диапазон. Незакрытый блок идёт до конца тела."""
    found = []
    index = 0
    while index < len(lines):
        stripped = lines[index].rstrip('\r').lstrip()
        fence = next((mark for mark in _CODE_FENCES if stripped.startswith(mark)), None)
        if fence is None:
            index += 1
            continue
        start = index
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
        index += 1
        found.append((label, start, min(index, len(lines)), content))
    return found


def _blocks(body):
    """Тексты блоков кода с меткой `tool-grants`."""
    return ['\n'.join(content) for label, _start, _end, content in _fenced(body.split('\n')) if label == GRANTS_LABEL]


def _prose(body):
    """Тело без блоков `tool-grants` (забор с ними): то, что читает агент. Пустые строки на месте вырезанного
    схлопываются в одну."""
    lines = body.split('\n')
    cut = set()
    for label, start, end, _content in _fenced(lines):
        if label == GRANTS_LABEL:
            cut.update(range(start, end))
    kept = []
    for index, line in enumerate(lines):
        if index in cut:
            continue
        if not line.strip() and kept and not kept[-1].strip() and (index - 1 in cut or index + 1 in cut):
            continue
        kept.append(line)
    return '\n'.join(kept)


def _grants(ctx, body):
    blocks = _blocks(body)
    if not blocks:
        return (), (), False
    if len(blocks) > 1:
        raise GrantsBlockError(f'more than one «{GRANTS_LABEL}» block')
    if blocks[0].strip() == DYNAMIC_GRANTS:
        return (), (), True
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(blocks[0])
    except ValueError as error:
        raise GrantsBlockError(f'the «{GRANTS_LABEL}» block is not strict YAML: {error}') from None
    value = documents[0] if len(documents) == 1 else None
    tools, deny = grant_lists(value)
    return tools, deny, False


def grant_lists(value):
    """Декларация из YAML или от владельца → списки прав и запретов одной формы."""
    if not isinstance(value, dict) or not set(value) <= {'tools', 'deny'}:
        raise GrantsBlockError(f'the «{GRANTS_LABEL}» block is a mapping with the sections tools: and deny: only')
    tools = value.get('tools')
    deny = value.get('deny')
    tools = [] if tools is None else tools
    deny = [] if deny is None else deny
    if not isinstance(tools, list) or not all(isinstance(item, dict) and isinstance(item.get('tool'), str)
                                              and item['tool'] for item in tools):
        raise GrantsBlockError('tools: is a list of rights, each with a non-empty «tool»')
    if not isinstance(deny, list) or not all(isinstance(item, str) and item for item in deny):
        raise GrantsBlockError('deny: is a list of tool names')
    return tuple(tools), tuple(deny)


def filter_grants(tools, forbidden):
    banned = {item.casefold() for item in forbidden}
    dropped = tuple(dict.fromkeys(item['tool'] for item in tools if item['tool'].casefold() in banned))
    return tuple(item for item in tools if item['tool'].casefold() not in banned), dropped


def parse(ctx, text, folder_name, forbidden):
    """Текст `SKILL.md` и имя его папки → `SkillFile`; не по стандарту — `SkillFileError`."""
    head_text, body = _split(text)
    head = _head(ctx, head_text)
    name = check_name(head.get('name'), folder_name)
    description = _description(head.get('description'))
    extra = {key: value for key, value in head.items() if key not in ('name', 'description')}
    try:
        tools, deny, dynamic_grants = _grants(ctx, body)
        error = None
    except GrantsBlockError as problem:
        tools, deny, dynamic_grants, error = (), (), False, str(problem)
    tools, dropped = filter_grants(tools, forbidden)
    metadata = head.get('metadata')
    replace = isinstance(metadata, dict) and metadata.get('grant_mode') == 'replace'
    if replace and not dynamic_grants:
        raise SkillFileError('grant_mode: replace requires a dynamic tool-grants block')
    return SkillFile(name, description, _prose(body).lstrip('\n'), tools, deny, dropped, extra, error, dynamic_grants,
                     replace)
