# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подмножество JSON Schema для MCP: проверка значения по схеме, перевод текста аргумента в значение, разбор
`inputSchema` тула на аргументы.

Схемы приходят от серверов — генераторы pydantic, zod, TypeScript; черновики 2020-12 и 07 вперемешку. Ключевые
слова: `type` (строка или список), `enum`, `const`, `properties`, `required`, `additionalProperties`, `items` (схема;
массив схем — кортеж черновика 07), `prefixItems`, `minItems` / `maxItems`, `uniqueItems`, `anyOf` / `oneOf` / `allOf` /
`not`, `minimum` / `maximum` / `exclusiveMinimum` / `exclusiveMaximum` (числом; булевой формой черновика 04),
`multipleOf`, `minLength` / `maxLength` (в символах), `pattern`, `contentEncoding`, `contentMediaType`, местные ссылки
`$ref` (`#`, `#/$defs/…`, `#/definitions/…`) и булевы схемы. Незнакомые ключевые слова (`format`, `title`, `default`…)
не проверяются — так велит сама JSON Schema.

`pattern` — регулярное выражение от чужой стороны: проверять его стандартным `re` системе запрещено (только своим
движком регулярок), а движок либе недоступен. Поэтому `validate` его не исполняет, а возвращает просьбу —
`PatternCheck(путь, шаблон, текст)`; вызывающий проверяет её своей дверью и сам решает, ошибка ли это.
"""
from .errors import ArgumentError, MessageError, SchemaError
from .jsonrpc import decode_json

#: Потолок глубины проверки: ссылка `$ref` бывает рекурсивной (дерево ссылается на себя) — проверка идёт по
#: значению, но кривая схема `{"$ref": "#"}` без значения-глубины крутилась бы вечно. Сто уровней — с запасом.
MAX_DEPTH = 100

TYPES = ('null', 'boolean', 'object', 'array', 'number', 'integer', 'string')


class Issue:
    """Несоответствие: `path` — где в значении (`/a/0`), `reason` — словами."""

    __slots__ = ('path', 'reason')

    def __init__(self, path, reason):
        self.path = path
        self.reason = reason

    def __str__(self):
        return f'{self.path or "/"}: {self.reason}'

    def __repr__(self):
        return f'Issue({str(self)!r})'


class PatternCheck:
    """Просьба проверить шаблоном: `text` должен соответствовать `pattern` (поиск, не полное совпадение — так в
    JSON Schema), иначе — несоответствие по пути `path`."""

    __slots__ = ('path', 'pattern', 'text')

    def __init__(self, path, pattern, text):
        self.path = path
        self.pattern = pattern
        self.text = text

    def __repr__(self):
        return f'PatternCheck({self.path!r}, {self.pattern!r}, {self.text!r})'


class Result:
    """Итог проверки: `issues` — найденное, `patterns` — что проверить шаблонами. `ok` — нет найденного (шаблоны
    ещё не проверены вызывающим)."""

    __slots__ = ('issues', 'patterns')

    def __init__(self):
        self.issues = []
        self.patterns = []

    @property
    def ok(self):
        return not self.issues


def type_of(value):
    """Тип значения JSON по словарю JSON Schema; целое число вида `1.0` — тоже `integer` (черновик 06+)."""
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'integer' if value.is_integer() else 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, (list, tuple)):
        return 'array'
    if isinstance(value, dict):
        return 'object'
    return type(value).__name__


def _is_type(value, name):
    actual = type_of(value)
    return actual == name or (name == 'number' and actual == 'integer')


def _resolve(root, ref, path):
    if ref == '#':
        return root
    if not ref.startswith('#/'):
        raise SchemaError(f'ссылка {ref!r} не местная: внешние схемы не загружаются', path)
    node = root
    for part in ref[2:].split('/'):
        part = part.replace('~1', '/').replace('~0', '~')
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            raise SchemaError(f'ссылка {ref!r} никуда не ведёт', path)
    return node


def _equal(a, b):
    """Равенство значений JSON: `1` и `1.0` равны, `True` и `1` — нет."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def validate(value, schema, *, root=None):
    """Проверить значение по схеме → `Result`. Битая схема — `SchemaError`."""
    result = Result()
    _check(value, schema, root if root is not None else schema, '', '#', 0, result)
    return result


def _number(schema, key, spath):
    bound = schema.get(key)
    if bound is not None and (isinstance(bound, bool) or not isinstance(bound, (int, float))):
        raise SchemaError(f'{key} — число', spath)
    return bound


def _check(value, schema, root, path, spath, depth, result):
    if depth > MAX_DEPTH:
        raise SchemaError(f'проверка глубже {MAX_DEPTH} уровней (кольцо ссылок?)', spath)
    if schema is True:
        return
    if schema is False:
        result.issues.append(Issue(path, 'схема запрещает любое значение'))
        return
    if not isinstance(schema, dict):
        raise SchemaError('схема — объект или булево', spath)
    issues = result.issues
    if '$ref' in schema:
        ref = schema['$ref']
        if not isinstance(ref, str):
            raise SchemaError('$ref — строка', spath)
        _check(value, _resolve(root, ref, spath), root, path, ref, depth + 1, result)
    kind = schema.get('type')
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        for name in kinds:
            if name not in TYPES:
                raise SchemaError(f'тип {name!r} JSON Schema не знает', spath)
        if not any(_is_type(value, name) for name in kinds):
            issues.append(Issue(path, f'ожидался {" или ".join(kinds)}, получен {type_of(value)}'))
            return
    if 'enum' in schema:
        options = schema['enum']
        if not isinstance(options, list):
            raise SchemaError('enum — массив', spath)
        if not any(_equal(value, option) for option in options):
            issues.append(Issue(path, f'значение не из перечня {options!r}'))
    if 'const' in schema and not _equal(value, schema['const']):
        issues.append(Issue(path, f'ожидалось ровно {schema["const"]!r}'))
    for key in ('allOf', 'anyOf', 'oneOf'):
        if key in schema:
            branches = schema[key]
            if not isinstance(branches, list) or not branches:
                raise SchemaError(f'{key} — непустой массив схем', spath)
            outcomes = []
            for index, branch in enumerate(branches):
                inner = Result()
                _check(value, branch, root, path, f'{spath}/{key}/{index}', depth + 1, inner)
                outcomes.append(inner)
            passed = [inner for inner in outcomes if inner.ok]
            if key == 'allOf':
                for inner in outcomes:
                    issues.extend(inner.issues)
                    result.patterns.extend(inner.patterns)
            elif key == 'anyOf':
                if passed:
                    result.patterns.extend(passed[0].patterns)
                else:
                    issues.append(Issue(path, 'не подошёл ни один вариант anyOf: '
                                              + '; '.join(str(i) for inner in outcomes for i in inner.issues[:1])))
            elif len(passed) != 1:
                issues.append(Issue(path, f'oneOf: подошло вариантов {len(passed)}, нужно ровно один'))
            else:
                result.patterns.extend(passed[0].patterns)
    if 'not' in schema:
        inner = Result()
        _check(value, schema['not'], root, path, f'{spath}/not', depth + 1, inner)
        if inner.ok:
            issues.append(Issue(path, 'значение подходит под запрещённую схему not'))
    actual = type_of(value)
    if actual in ('integer', 'number'):
        _check_number(value, schema, path, spath, issues)
    elif actual == 'string':
        _check_string(value, schema, path, spath, result)
    elif actual == 'array':
        _check_array(value, schema, root, path, spath, depth, result)
    elif actual == 'object':
        _check_object(value, schema, root, path, spath, depth, result)


def _check_number(value, schema, path, spath, issues):
    minimum, maximum = _number(schema, 'minimum', spath), _number(schema, 'maximum', spath)
    low, high = schema.get('exclusiveMinimum'), schema.get('exclusiveMaximum')
    if low is True:                                  # черновик 04: булево при minimum
        low, minimum = minimum, None
    if high is True:
        high, maximum = maximum, None
    low = None if low is False else low
    high = None if high is False else high
    if minimum is not None and value < minimum:
        issues.append(Issue(path, f'меньше минимума {minimum}'))
    if maximum is not None and value > maximum:
        issues.append(Issue(path, f'больше максимума {maximum}'))
    if low is not None and value <= low:
        issues.append(Issue(path, f'должно быть больше {low}'))
    if high is not None and value >= high:
        issues.append(Issue(path, f'должно быть меньше {high}'))
    step = _number(schema, 'multipleOf', spath)
    if step is not None:
        if step <= 0:
            raise SchemaError('multipleOf — число больше нуля', spath)
        quotient = value / step
        if abs(quotient - round(quotient)) > 1e-9 * max(1.0, abs(quotient)):
            issues.append(Issue(path, f'не кратно {step}'))


def _count(schema, key, spath):
    bound = schema.get(key)
    if bound is None:
        return None
    if isinstance(bound, float) and bound.is_integer():
        bound = int(bound)
    if not isinstance(bound, int) or isinstance(bound, bool) or bound < 0:
        raise SchemaError(f'{key} — целое ≥ 0', spath)
    return bound


def _check_string(value, schema, path, spath, result):
    length = len(value)
    low, high = _count(schema, 'minLength', spath), _count(schema, 'maxLength', spath)
    if low is not None and length < low:
        result.issues.append(Issue(path, f'короче {low} символов'))
    if high is not None and length > high:
        result.issues.append(Issue(path, f'длиннее {high} символов'))
    pattern = schema.get('pattern')
    if pattern is not None:
        if not isinstance(pattern, str):
            raise SchemaError('pattern — строка', spath)
        result.patterns.append(PatternCheck(path, pattern, value))


def _check_array(value, schema, root, path, spath, depth, result):
    low, high = _count(schema, 'minItems', spath), _count(schema, 'maxItems', spath)
    if low is not None and len(value) < low:
        result.issues.append(Issue(path, f'элементов меньше {low}'))
    if high is not None and len(value) > high:
        result.issues.append(Issue(path, f'элементов больше {high}'))
    if schema.get('uniqueItems') is True:
        for i in range(len(value)):
            if any(_equal(value[i], value[j]) for j in range(i)):
                result.issues.append(Issue(f'{path}/{i}', 'повтор элемента при uniqueItems'))
                break
    prefix = schema.get('prefixItems')
    items = schema.get('items')
    if isinstance(items, list):                      # черновик 07: кортеж; хвост — additionalItems
        prefix, items = items, schema.get('additionalItems', True)
    if prefix is not None and not isinstance(prefix, list):
        raise SchemaError('prefixItems — массив схем', spath)
    head = len(prefix) if prefix else 0
    for index, item in enumerate(value):
        branch = prefix[index] if index < head else items
        if branch is not None:
            _check(item, branch, root, f'{path}/{index}', f'{spath}/items', depth + 1, result)


def _check_object(value, schema, root, path, spath, depth, result):
    required = schema.get('required', [])
    if not isinstance(required, list):
        raise SchemaError('required — массив имён', spath)
    for name in required:
        if name not in value:
            result.issues.append(Issue(path, f'нет обязательного поля {name!r}'))
    properties = schema.get('properties', {})
    if not isinstance(properties, dict):
        raise SchemaError('properties — объект', spath)
    extra = schema.get('additionalProperties', True)
    for name, item in value.items():
        child = f'{path}/{name}'
        if name in properties:
            _check(item, properties[name], root, child, f'{spath}/properties/{name}', depth + 1, result)
        elif extra is False:
            result.issues.append(Issue(child, 'лишнее поле при additionalProperties: false'))
        elif extra is not True:
            _check(item, extra, root, child, f'{spath}/additionalProperties', depth + 1, result)


# --- аргументы тула ---


class ArgumentSpec:
    """Аргумент тула из `inputSchema`: имя, описание, обязательность, схема свойства; `binary` — байты (строка с
    `contentEncoding: base64` или массив таких — тогда `multiple`), `media_type` — `contentMediaType`, если объявлен.
    `resolved_schema` — то же свойство после раскрытия верхней ссылки."""

    __slots__ = ('name', 'description', 'required', 'schema', 'resolved_schema', 'binary', 'multiple', 'media_type',
                 'encoding')

    def __init__(self, name, description, required, schema, binary=False, multiple=False, media_type=None,
                 encoding=None, *, resolved_schema=None):
        self.name = name
        self.description = description
        self.required = required
        self.schema = schema
        self.resolved_schema = schema if resolved_schema is None else resolved_schema
        self.binary = binary
        self.multiple = multiple
        self.media_type = media_type
        self.encoding = encoding

    def __repr__(self):
        return f'ArgumentSpec({self.name!r}, required={self.required}, binary={self.binary})'


def _binary(schema):
    """(кодировка, медиатип) свойства-байтов или `None`."""
    if isinstance(schema, dict) and isinstance(schema.get('contentEncoding'), str):
        media = schema.get('contentMediaType')
        return schema['contentEncoding'].lower(), media if isinstance(media, str) else None
    return None


def arguments(input_schema):
    """Верхние свойства `inputSchema` → кортеж `ArgumentSpec` в порядке схемы. Схема — объект с `type: object`
    (спека MCP); свойство-ссылка `$ref` разворачивается для распознавания байтов и описания."""
    if not isinstance(input_schema, dict):
        raise SchemaError('inputSchema — объект')
    if input_schema.get('type', 'object') != 'object':
        raise SchemaError(f'inputSchema — схема объекта, получен тип {input_schema.get("type")!r}')
    properties = input_schema.get('properties') or {}
    if not isinstance(properties, dict):
        raise SchemaError('properties — объект', '#/properties')
    required = input_schema.get('required') or []
    if not isinstance(required, list):
        raise SchemaError('required — массив имён', '#/required')
    out = []
    for name, schema in properties.items():
        spath = f'#/properties/{name}'
        target = schema
        if isinstance(schema, dict) and isinstance(schema.get('$ref'), str):
            target = _resolve(input_schema, schema['$ref'], spath)
        description = target.get('description') if isinstance(target, dict) else None
        if isinstance(schema, dict) and isinstance(schema.get('description'), str):
            description = schema['description']
        binary = _binary(target)
        multiple = False
        if binary is None and isinstance(target, dict) and target.get('type') == 'array':
            binary = _binary(target.get('items'))
            multiple = binary is not None
        encoding, media = binary if binary else (None, None)
        out.append(ArgumentSpec(name, description if isinstance(description, str) else '', name in required, schema,
                                binary is not None, multiple, media, encoding, resolved_schema=target))
    return tuple(out)


def allowed_types(schema, root, depth=0):
    """Какие типы JSON допускает схема (по `type`, веткам `anyOf`/`oneOf`, `enum`, `const`); `None` — любые."""
    if depth > MAX_DEPTH or schema is True or not isinstance(schema, dict):
        return None
    if isinstance(schema.get('$ref'), str):
        try:
            return allowed_types(_resolve(root, schema['$ref'], ''), root, depth + 1)
        except SchemaError:
            return None
    kind = schema.get('type')
    if isinstance(kind, str):
        return {kind}
    if isinstance(kind, list) and all(isinstance(option, str) for option in kind):
        return set(kind)
    if kind is not None:
        return None
    if 'const' in schema:
        return {type_of(schema['const'])}
    if isinstance(schema.get('enum'), list):
        return {type_of(option) for option in schema['enum']}
    for key in ('anyOf', 'oneOf'):
        if isinstance(schema.get(key), list):
            out = set()
            for branch in schema[key]:
                inner = allowed_types(branch, root, depth + 1)
                if inner is None:
                    return None
                out |= inner
            return out
    return None


def coerce(name, text, schema, *, root=None):
    """Текст аргумента от агента → значение по схеме свойства. Агент пишет строку как есть, а число, логику, объект и
    список — JSON-текстом (так их отдаёт распознаватель). Строка-схема — текст без изменений; иной тип — разбор JSON;
    не разобралось, но строка допустима — остаётся строкой; иначе `ArgumentError` со словами для агента.
    Проверку по схеме (диапазоны, перечни) делает `validate` после — здесь только перевод."""
    root = root if root is not None else schema
    allowed = allowed_types(schema, root)
    if allowed is not None and allowed <= {'string'}:
        return text
    try:
        value = decode_json(text.strip())
    except MessageError:
        if allowed is None or 'string' in allowed:
            return text
        raise ArgumentError(name, f'ожидался {" или ".join(sorted(allowed))} записью JSON, получено {text[:80]!r}')
    if allowed is not None and not any(_is_type(value, kind) for kind in allowed):
        if 'string' in allowed:
            return text
        raise ArgumentError(name, f'ожидался {" или ".join(sorted(allowed))}, получен {type_of(value)}')
    return value
