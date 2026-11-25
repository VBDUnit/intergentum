# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правила политики конвертации (арх §7.3; ТЗ 2.2г §1 п.2–3): правило — условие и действие.

Условие `when` — дерево утверждений движка ядра таблицей (та же форма, что у дополнений сжатия); его данные
собирает `prepare.py`. `result_when` проверяет непосредственный результат конвертации, `final_when` — итог прогона.
Действие `action` — строка без параметров (`pass_through`, `pass_through_as_text`, `stub`, `drop`, `error`) либо
таблица `{ kind, effector?, target?, parameters?, parameter_keys? }` (`convert_direct` — эффектор по имени, `convert_auto` —
маршрутизатор в `target`; без `target` — в ближайший тип, который модель ест: текст и нативные типы семейства по её
модальностям, арх §7.3). Параметры — таблица значений либо строка-подстановка целиком
(`"{{model.limits.image}}"`). `parameter_keys` у прямого вызова выбирает поля из полученной таблицы."""
import dataclasses

from kernel.rules import AssertionTreeError

PASS_THROUGH = 'pass_through'
# CANON-QUESTION: `pass_through_as_text` есть в арх модуля изображений §6 (svg текстом), но не в перечне действий
# арх инференса §7.3 — вопрос 2 ТЗ 2.2г.
PASS_THROUGH_AS_TEXT = 'pass_through_as_text'
STUB = 'stub'
DROP = 'drop'
ERROR = 'error'
CONVERT_DIRECT = 'convert_direct'
CONVERT_AUTO = 'convert_auto'
PLAIN = frozenset((PASS_THROUGH, PASS_THROUGH_AS_TEXT, STUB, DROP, ERROR))
CONVERTS = frozenset((CONVERT_DIRECT, CONVERT_AUTO))
TEXT_PLAIN = 'text/plain'
#: Секции файла дополнения: паспорт и правила конвертации; прочее — неизвестная секция (§7.3: оповещение и пропуск).
META = 'meta'
CONVERSION = 'conversion'
RULE_FIELDS = frozenset(('when', 'action', 'result_when', 'final_when', 'result_note'))
ACTION_FIELDS = frozenset(('kind', 'effector', 'target', 'parameters', 'parameter_keys'))


class RuleError(ValueError):
    """Правило или файл дополнения не по форме: причина словами и место."""


@dataclasses.dataclass(frozen=True)
class Rule:
    """Правило политики: откуда (`source` — уровень и файл), номер, дерево условия (или `None`), действие."""
    source: str
    index: int
    tree: object
    kind: str
    effector: str = ''
    target: str = ''
    parameters: object = None
    #: Только для текстовых чанков (стоковое «текст — как есть»: условия-дерева у стокового финала нет).
    text_only: bool = False
    result_tree: object = None
    final_tree: object = None
    operator: bool = False
    result_note: str = ''
    parameter_keys: tuple = ()

    @property
    def label(self):
        return f'{self.source}#{self.index}'


def _action(raw, where):
    if isinstance(raw, str):
        if raw not in PLAIN:
            raise RuleError(f'{where}: действие «{raw}» неизвестно (без параметров: {", ".join(sorted(PLAIN))}; '
                            f'с параметрами — таблица kind = {CONVERT_DIRECT} | {CONVERT_AUTO})')
        return {'kind': raw}
    if not isinstance(raw, dict):
        raise RuleError(f'{where}: действие — строка или таблица, получено {type(raw).__name__}')
    unknown = set(raw) - ACTION_FIELDS
    if unknown:
        raise RuleError(f'{where}: неизвестные поля действия {sorted(unknown)}')
    kind = raw.get('kind')
    if kind in PLAIN and set(raw) == {'kind'}:
        return {'kind': kind}
    if kind not in CONVERTS:
        raise RuleError(f'{where}: kind «{kind}» — {CONVERT_DIRECT} или {CONVERT_AUTO} (параметры есть только у них)')
    parameters = raw.get('parameters')
    if parameters is not None and not isinstance(parameters, (dict, str)):
        raise RuleError(f'{where}: parameters — таблица или строка-подстановка «{{{{путь}}}}»')
    if kind == CONVERT_DIRECT:
        effector = raw.get('effector')
        if not isinstance(effector, str) or not effector:
            raise RuleError(f'{where}: у {CONVERT_DIRECT} нет имени эффектора (effector)')
        if 'target' in raw:
            raise RuleError(f'{where}: target — поле {CONVERT_AUTO}')
        keys = raw.get('parameter_keys', ())
        if 'parameter_keys' in raw:
            if parameters is None:
                raise RuleError(f'{where}: parameter_keys требует parameters')
            if (not isinstance(keys, (list, tuple)) or not keys
                    or any(not isinstance(key, str) or not key for key in keys)
                    or len(set(keys)) != len(keys)):
                raise RuleError(f'{where}: parameter_keys — непустой список разных имён параметров')
        return {'kind': kind, 'effector': effector, 'parameters': parameters, 'parameter_keys': tuple(keys)}
    target = raw.get('target', '')
    if not isinstance(target, str) or ('target' in raw and not target):
        raise RuleError(f'{where}: target — подсказка типа строкой (нет поля — ближайший тип, который ест модель)')
    if 'effector' in raw or parameters is not None or 'parameter_keys' in raw:
        raise RuleError(f'{where}: у {CONVERT_AUTO} нет effector, parameters и parameter_keys — '
                        'цепочку строит маршрутизатор')
    return {'kind': kind, 'target': target.casefold()}


def _condition(ctx, raw, field, where):
    if field not in raw:
        return None
    value = raw[field]
    if not isinstance(value, dict):
        raise RuleError(f'{where}: {field} — дерево утверждений таблицей, получено {type(value).__name__}')
    try:
        return ctx.kernel_parse_assertion_tree_non_atomic(value, 'structure', name=f'{where} ({field})', strict=True)
    except AssertionTreeError as error:
        raise RuleError(f'{where}: условие {field} не собирается: {error}') from None


def parse_rule(ctx, raw, source, index, *, operator=False):
    """Правило из таблицы → `Rule`; не по форме — `RuleError`."""
    where = f'{source}, правило №{index}'
    if not isinstance(raw, dict):
        raise RuleError(f'{where}: правило — таблица, получено {type(raw).__name__}')
    unknown = set(raw) - RULE_FIELDS
    if unknown:
        raise RuleError(f'{where}: неизвестные поля {sorted(unknown)} (есть: {", ".join(sorted(RULE_FIELDS))})')
    if 'action' not in raw:
        raise RuleError(f'{where}: нет действия (action)')
    action = _action(raw['action'], where)
    for field in ('result_when', 'final_when', 'result_note'):
        if field in raw and action['kind'] not in CONVERTS:
            raise RuleError(f'{where}: {field} допустим только при конвертации')
    note = raw.get('result_note', '')
    if 'result_note' in raw and (not isinstance(note, str) or '.' not in note
                                 or not all(part.isidentifier() and part.isascii() for part in note.split('.'))):
        raise RuleError(f'{where}: result_note — имя полулокального ключа с префиксом модуля')
    return Rule(source=source, index=index, tree=_condition(ctx, raw, 'when', where),
                result_tree=_condition(ctx, raw, 'result_when', where), final_tree=_condition(ctx, raw, 'final_when', where),
                result_note=note, operator=operator, **action)


def parse_rules(ctx, items, source, *, operator=False):
    """Список правил секции → кортеж `Rule` по порядку."""
    if not isinstance(items, (list, tuple)):
        raise RuleError(f'{source}: секция {CONVERSION} — список правил, получено {type(items).__name__}')
    return tuple(parse_rule(ctx, item, source, index, operator=operator) for index, item in enumerate(items, 1))


def parse_addition(ctx, data, source):
    """Файл дополнения (словарь) → правила конвертации. Своей ветки финала у дополнения нет по формату."""
    unknown = set(data) - {META, CONVERSION}
    if unknown:
        raise RuleError(f'{source}: неизвестные секции {sorted(unknown)} (есть: {META}, {CONVERSION})')
    if META in data and not isinstance(data[META], dict):
        raise RuleError(f'{source}: {META} — таблица')
    return parse_rules(ctx, data.get(CONVERSION, ()), source)


#: Стоковый финал (§7.3: «дефолтная политика — чистая»): текст — как есть; иначе маршрутизатор в ближайший тип, который
#: модель ест, не вышло — заглушка. Ни одного контентного типа он не знает и не называет.
STOCK = (Rule(source='stock', index=1, tree=None, kind=PASS_THROUGH, text_only=True),
         Rule(source='stock', index=2, tree=None, kind=CONVERT_AUTO),
         Rule(source='stock', index=3, tree=None, kind=STUB))
