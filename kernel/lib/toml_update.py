# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обновление значений TOML по месту с сохранением комментариев (ТЗ 1.13 §1 п.7; концепт 060 «мини-писатель»).

В stdlib есть только читатель `tomllib`, и после `loads` комментариев уже нет — поэтому запись идёт по ТЕКСТУ:
найти секцию `[имя]`, найти строку `ключ = …`, заменить значение (хвостовой комментарий остаётся), недостающий ключ
дописать в конец секции, недостающую секцию — в конец файла. Имя секции — путь ключей TOML (`providers.alpha` —
вложенная таблица; пробелы вокруг точек, ключи в кавычках): адрес изменения и заголовки файла сравниваются путями, и
самопроверка идёт по тому же пути; путь разбирает сам `tomllib` (`[имя]` читается во вложенный словарь). Значения — скаляры и списки скаляров; таблицы, `None`
и многострочные значения не переписываются (`TomlUpdateError`). Результат проверяется обратным чтением `tomllib`:
структура обязана равняться исходной с применёнными изменениями — иначе ошибка, текст не отдаётся.

Чистая либа без постфикса: файлов не читает и не пишет — это делает вызывающий актами.
"""
import tomllib

from kernel.lib.toml_writer import TomlWriteError, dumps_at, format_inline, format_key

__all__ = ('TomlUpdateError', 'update_values', 'remove_values', 'replace_table', 'remove_table')


class TomlUpdateError(ValueError):
    """Изменение не выразить по месту: таблица или пустое значение, повторная секция, несогласованный результат."""


def _scalar_text(path, value):
    if value is None or isinstance(value, dict):
        raise TomlUpdateError(f'{path}: по месту пишутся скаляры и списки скаляров, получено {type(value).__name__}')
    if isinstance(value, (list, tuple)) and any(isinstance(item, (dict, list, tuple)) or item is None for item in value):
        raise TomlUpdateError(f'{path}: список по месту — только из скаляров')
    try:
        return format_inline(value)
    except TomlWriteError as error:
        raise TomlUpdateError(f'{path}: {error}') from None


def _is_section_header(stripped):
    return stripped.startswith('[') and not stripped.startswith('[[') and stripped.endswith(']')


def _section_name(stripped):
    return stripped[1:-1].strip()


def _section_path(name):
    """Имя секции → путь ключей (`''` — корень): `providers."b.c"` → `('providers', 'b.c')`. Разбирает `tomllib`;
    не имя секции — `TomlUpdateError`."""
    if name == '':
        return ()
    try:
        node = tomllib.loads(f'[{name}]\n')
    except tomllib.TOMLDecodeError as error:
        raise TomlUpdateError(f'[{name}]: не имя секции TOML ({error})') from None
    path = []
    while node:
        (key, node), = node.items()
        path.append(key)
    return tuple(path)


def _header_path(stripped):
    """Путь заголовка строки `[…]` (не TOML — `None`: такую строку правщик не трогает)."""
    try:
        return _section_path(_section_name(stripped))
    except TomlUpdateError:
        return None


def _key_of(stripped):
    """Ключ строки `ключ = значение` (голый или в кавычках) или `None`."""
    if '=' not in stripped or stripped.startswith('#'):
        return None
    head = stripped.split('=', 1)[0].strip()
    if head.startswith(('"', "'")) and head.endswith(head[0]) and len(head) >= 2:
        return head[1:-1]
    return head


def _comment_tail(rest):
    """Хвост строки после значения: ` # комментарий` или пусто. Значение — до `#` вне строковых литералов."""
    quote = None
    depth = 0
    for index, char in enumerate(rest):
        if quote:
            if char == quote:
                quote = None
        elif char in ('"', "'"):
            quote = char
        elif char == '[':
            depth += 1
        elif char == ']':
            depth -= 1
        elif char == '#' and depth <= 0:
            return rest[index:]
    return ''


def _apply(lines, section, key, text):
    """Заменить или добавить `key = text` в секции `section` (`''` — корневая); вернуть новые строки."""
    path = _section_path(section)
    headers = [index for index, line in enumerate(lines) if _is_section_header(line.strip())]
    same = [index for index in headers if _header_path(lines[index].strip()) == path]
    if len(same) > 1:
        raise TomlUpdateError(f'[{section}]: секция объявлена больше одного раза — по месту не обновить')
    if section and not same:
        if lines and lines[-1].strip():
            lines.append('')
        lines.extend([f'[{".".join(format_key(part) for part in path)}]', f'{format_key(key)} = {text}'])
        return lines
    starts = {section: same[0]} if same else {}
    begin = starts[section] + 1 if section else 0
    end = len(lines)
    for index in headers:
        if index >= begin:
            end = index
            break
    for index in range(begin, end):
        stripped = lines[index].strip()
        if _key_of(stripped) == key:
            prefix = lines[index][:len(lines[index]) - len(lines[index].lstrip())]
            rest = lines[index].split('=', 1)[1]
            lines[index] = f'{prefix}{format_key(key)} = {text}{(" " + _comment_tail(rest).rstrip()) if _comment_tail(rest) else ""}'
            return lines
    insert_at = end
    while insert_at > begin and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines.insert(insert_at, f'{format_key(key)} = {text}')
    return lines


def update_values(text, changes):
    """Применить `changes` — `{(секция, ключ): значение}` — к тексту TOML; вернуть новый текст.

    Секция `''` — корневая таблица. Результат читается `tomllib` и сверяется с ожиданием: исходная структура с
    применёнными изменениями; расхождение — `TomlUpdateError` (текст не возвращается)."""
    if not isinstance(text, str):
        raise TomlUpdateError('текст TOML — строка')
    try:
        expected = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise TomlUpdateError(f'исходный текст не читается: {error}') from None
    lines = text.split('\n')
    trailing_newline = text.endswith('\n')
    if trailing_newline:
        lines.pop()
    for (section, key), value in changes.items():
        if not isinstance(section, str) or not isinstance(key, str) or not key:
            raise TomlUpdateError(f'адрес изменения — (секция, ключ) строками, получено {(section, key)!r}')
        path = f'[{section}].{key}' if section else key
        if isinstance(value, dict):
            raise TomlUpdateError(f'{path}: таблицы по месту не переписываются')
        lines = _apply(lines, section, key, _scalar_text(path, value))
        target = expected
        for part in _section_path(section):
            target = target.setdefault(part, {})
            if not isinstance(target, dict):
                raise TomlUpdateError(f'[{section}]: не таблица')
        target[key] = list(value) if isinstance(value, tuple) else value
    out = '\n'.join(lines) + ('\n' if trailing_newline or lines else '')
    try:
        actual = tomllib.loads(out)
    except tomllib.TOMLDecodeError as error:
        raise TomlUpdateError(f'результат не читается обратно: {error}') from None
    if actual != expected:
        raise TomlUpdateError('результат не совпал с ожидаемой структурой — по месту не обновить')
    return out


def _parse(text):
    if not isinstance(text, str):
        raise TomlUpdateError('текст TOML — строка')
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise TomlUpdateError(f'исходный текст не читается: {error}') from None


def _split_lines(text):
    lines = text.split('\n')
    if text.endswith('\n'):
        lines.pop()
    return lines


def _join_checked(lines, expected):
    out = '\n'.join(lines) + ('\n' if lines else '')
    try:
        actual = tomllib.loads(out)
    except tomllib.TOMLDecodeError as error:
        raise TomlUpdateError(f'результат не читается обратно: {error}') from None
    if actual != expected:
        raise TomlUpdateError('результат не совпал с ожидаемой структурой — по месту не обновить')
    return out


def _any_header_path(stripped):
    """Путь заголовка `[…]` или `[[…]]` строки (не заголовок — `None`)."""
    if stripped.startswith('[[') and stripped.endswith(']]'):
        try:
            return _section_path(stripped[2:-2].strip())
        except TomlUpdateError:
            return None
    if _is_section_header(stripped):
        return _header_path(stripped)
    return None


def _blocks(lines):
    """Разбить строки на блоки по заголовкам: `[(путь заголовка или () для корня, начало, конец)]`."""
    marks = [(index, _any_header_path(line.strip())) for index, line in enumerate(lines)]
    heads = [(index, path) for index, path in marks if path is not None]
    out = []
    first = heads[0][0] if heads else len(lines)
    out.append(((), 0, first))
    for number, (index, path) in enumerate(heads):
        end = heads[number + 1][0] if number + 1 < len(heads) else len(lines)
        out.append((path, index, end))
    return out


def _drop_trailing_blank(lines):
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def remove_values(text, keys):
    """Убрать ключи `keys` — `[(секция, ключ)]` — из текста TOML (нет ключа — ничего); опустевшая секция уходит вместе
    с заголовком. Значение в одну строку; многострочное или иное, после которого результат не сходится с ожиданием, —
    `TomlUpdateError` (текст не возвращается)."""
    expected = _parse(text)
    lines = _split_lines(text)
    for section, key in keys:
        if not isinstance(section, str) or not isinstance(key, str) or not key:
            raise TomlUpdateError(f'адрес ключа — (секция, ключ) строками, получено {(section, key)!r}')
        path = _section_path(section)
        target = expected
        for part in path:
            target = target.get(part) if isinstance(target, dict) else None
        if not isinstance(target, dict) or key not in target:
            continue
        del target[key]
        for block_path, begin, end in _blocks(lines):
            if block_path != path:
                continue
            start = begin + 1 if path else begin
            for index in range(start, end):
                if _key_of(lines[index].strip()) == key:
                    del lines[index]
                    break
            break
    # Опустевшие секции (только пустые строки и комментарии-пустышки нет: комментарий секцию держит).
    changed = True
    while changed:
        changed = False
        for block_path, begin, end in _blocks(lines):
            if not block_path:
                continue
            body = lines[begin + 1:end]
            node = expected
            for part in block_path:
                node = node.get(part) if isinstance(node, dict) else None
            if all(not line.strip() for line in body) and node == {}:
                del lines[begin:end]
                _remove_empty_parents(expected, block_path)
                changed = True
                break
    return _join_checked(_drop_trailing_blank(lines), expected)


def _remove_empty_parents(tree, path):
    parent = tree
    for part in path[:-1]:
        parent = parent.get(part)
    if parent.get(path[-1]) == {}:
        del parent[path[-1]]


def replace_table(text, path, table):
    """Заменить таблицу по пути `path` (кортеж ключей) целиком на `table` (словарь сущностей; список словарей —
    массив таблиц): все её секции и массивы `[[…]]` убираются вместе с телами, строчная запись `ключ = { … }` в
    родителе — тоже; новая таблица дописывается в конец файла. Проверка обратным чтением — как у `update_values`."""
    if not isinstance(path, tuple) or not path or not all(isinstance(part, str) and part for part in path):
        raise TomlUpdateError(f'путь таблицы — непустой кортеж ключей, получено {path!r}')
    if not isinstance(table, (dict, list, tuple)):
        raise TomlUpdateError(f'{".".join(path)}: таблица — словарь или список словарей')
    expected = _parse(text)
    parent = expected
    for part in path[:-1]:
        parent = parent.setdefault(part, {})
        if not isinstance(parent, dict):
            raise TomlUpdateError(f'{".".join(path)}: родитель не таблица')
    parent[path[-1]] = [dict(item) for item in table] if isinstance(table, (list, tuple)) else table
    kept = _without_table(_split_lines(text), path)
    _drop_trailing_blank(kept)
    try:
        tail = dumps_at(path, parent[path[-1]])
    except TomlWriteError as error:
        raise TomlUpdateError(f'{".".join(path)}: {error}') from None
    if kept:
        kept.append('')
    kept.extend(_split_lines(tail))
    return _join_checked(kept, expected)


def _without_table(lines, path):
    """Строки без таблицы `path`: её секции и массивы `[[…]]` с телами и строчная запись `ключ = …` в родителе."""
    kept = []
    for block_path, begin, end in _blocks(lines):
        block = lines[begin:end]
        if block_path and block_path[:len(path)] == path:
            continue
        if block_path == path[:-1]:
            start = 1 if block_path else 0
            block = block[:start] + [line for line in block[start:] if _key_of(line.strip()) != path[-1]]
        kept.extend(block)
    return kept


def remove_table(text, path):
    """Убрать таблицу по пути `path` целиком (нет её — ничего). Проверка обратным чтением — как у `update_values`."""
    if not isinstance(path, tuple) or not path or not all(isinstance(part, str) and part for part in path):
        raise TomlUpdateError(f'путь таблицы — непустой кортеж ключей, получено {path!r}')
    expected = _parse(text)
    parent = expected
    for part in path[:-1]:
        parent = parent.get(part) if isinstance(parent, dict) else None
    if not isinstance(parent, dict) or path[-1] not in parent:
        return text
    del parent[path[-1]]
    return _join_checked(_drop_trailing_blank(_without_table(_split_lines(text), path)), expected)
