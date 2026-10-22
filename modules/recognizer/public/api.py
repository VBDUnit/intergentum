# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции распознавателя (ТЗ 2.3 §2.17; арх модуля §8) — единая точка проверки прав системы наружу.

Все — та же машина прав, что решает каждый вызов (снимок прав по родословной, запрет где угодно, сильное и слабое,
`only_direct_resolution`), и та же проверка аргументов, что у функции-проверки перед запуском: «можно по функции, а
вызвать нельзя» невозможно по построению. Под замком (атомарные) деревья ограничений не разбираются и тяжёлое не
гоняется: право не в кеше или дерево не синхронное — честное «не проверено». Это подсказки другим модулям и GUI, не
защита: при вызове тул проверяется как обычно.

Причина отказа — слово машины прав (`denied`, `no_right`, `only_direct`, `no_strong`) либо `unknown` (тула нет),
`constraint` (не пропустило ограничение аргумента), `not_checked` (проверить здесь нельзя)."""
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.recognizer import state, texts
from modules.recognizer.launch import check
from modules.recognizer.rights import machine

UNKNOWN = 'unknown'
CONSTRAINT = 'constraint'
NOT_CHECKED = 'not_checked'


def _verdict(ctx, activity_id, tool_name):
    """Тул по имени или алиасу и решение машины прав по нему → `(сведения тула, решение)`; тула нет — `(None, None)`."""
    aliases = state.SETTINGS.detector.allow_aliases
    found = ctx.kernel_find_tool_atomic(tool_name, aliases)
    if found is None:
        return None, None
    return found[0], machine.decide(ctx, found[0], machine.snapshot(ctx, activity_id), aliases)


def _refusal_text(reason, tool_name):
    key = f'refused.{reason}'
    return texts.text(key, tool=tool_name) if texts.has(key) else ''


def recognizer_is_tool_allowed(activity_id, tool_name):
    """Можно ли активности тул — машина прав без разбора деревьев аргументов → `{'allowed', 'reason'}`."""
    tool, verdict = _verdict(state.CTX, activity_id, tool_name)
    if tool is None:
        return {'allowed': False, 'reason': UNKNOWN}
    return {'allowed': verdict.allowed, 'reason': verdict.reason}


def recognizer_try_check_tool_call(activity_id, tool_name, arguments):
    """Попытка проверить вызов с аргументами под замком: права в кеше и деревья синхронные — вердикт, иначе «не
    проверено» → `{'checked', 'allowed', 'reason', 'text'}`."""
    return _check(activity_id, tool_name, arguments, cached_only=True)


def recognizer_check_tool_call(activity_id, tool_name, arguments):
    """Проверка вызова с аргументами вне замка: полный разбор прав и проверка ограничений; дерево с асинхронными
    узлами — «не проверено» (ждать здесь нельзя) → `{'checked', 'allowed', 'reason', 'text'}`."""
    return _check(activity_id, tool_name, arguments, cached_only=False)


def _check(activity_id, tool_name, arguments, *, cached_only):
    ctx = state.CTX
    tool, verdict = _verdict(ctx, activity_id, tool_name)
    if tool is None:
        return {'checked': True, 'allowed': False, 'reason': UNKNOWN, 'text': _refusal_text(UNKNOWN, tool_name)}
    if not verdict.allowed:
        return {'checked': True, 'allowed': False, 'reason': verdict.reason,
                'text': _refusal_text(verdict.reason, tool_name)}
    link = check.CheckLink(tool.name, tuple(dict(arguments or {}).items()), check.refs_of(verdict.rights))
    checked, allowed, text = check.check_sync(ctx, activity_id, (link,), cached_only=cached_only)
    if not checked:
        return {'checked': False, 'allowed': None, 'reason': NOT_CHECKED, 'text': ''}
    return {'checked': True, 'allowed': allowed, 'reason': machine.ALLOWED if allowed else CONSTRAINT, 'text': text}


def recognizer_list_allowed_tools(activity_id):
    """Имена тулов, разрешённых активности здесь и сейчас (по наличию прав; ограничения аргументов — при вызове)."""
    ctx = state.CTX
    rights = machine.snapshot(ctx, activity_id)
    return [tool.name for tool in machine.accessible(ctx, rights, state.SETTINGS.detector.allow_aliases)]


def recognizer_get_tool_grants_chain(activity_id, tool_name, max_results=None):
    """Все права и запреты на тул по родословной — от корневой к активности: чья лента, сообщение, запрет, слабое,
    своя ли лента, сырой текст права (отладка и подсветка в GUI). Тула нет — пустой список. Не задан `max_results` —
    предел из `[rights].max_grants`."""
    tool, verdict = _verdict(state.CTX, activity_id, tool_name)
    if tool is None:
        return []
    ordered = tuple(reversed(verdict.rights))            # снимок — своя лента первой, новые раньше; здесь — от корня
    return [{'activity': right.activity_id, 'message': right.message.id, 'deny': right.deny,
             'extended': right.extended, 'own': right.own, 'text': machine.text_of(right.message)}
            for right in ordered[:max(0, state.SETTINGS.rights.max_grants if max_results is None else max_results)]]


def recognizer_tool_targets(activity_id, tool_name, argument_name, candidates, known_args=None):
    """К каким кандидатам (id активностей) активность может применить тул через аргумент `argument_name` → список.
    Права нет — пустой список; ограничения на аргумент нет — никто (у необязательного — только его умолчание);
    кандидатов даёт зовущий. Подсказка интерфейсу, не защита."""
    ctx = state.CTX
    tool, verdict = _verdict(ctx, activity_id, tool_name)
    if tool is None or not verdict.allowed:
        return []
    known = tuple((name, value) for name, value in dict(known_args or {}).items() if name != argument_name)
    return check.targets(ctx, activity_id, tool, check.refs_of(verdict.rights), argument_name, tuple(candidates),
                         known)


#: Регистрации: (имя, делегат, класс, описание) — `main.py` раскладывает их в `kernel_register_public_function_atomic`.
FUNCTIONS = (
    ('recognizer_is_tool_allowed', recognizer_is_tool_allowed, FUNCTION_ATOMIC,
     'Можно ли активности тул: машина прав распознавателя без проверки аргументов → {allowed, reason}.'),
    ('recognizer_try_check_tool_call', recognizer_try_check_tool_call, FUNCTION_ATOMIC,
     'Попытка проверить вызов тула с аргументами под замком: права в кеше и деревья синхронные — вердикт, иначе '
     '«не проверено» → {checked, allowed, reason, text}.'),
    ('recognizer_check_tool_call', recognizer_check_tool_call, FUNCTION_NON_ATOMIC,
     'Проверка вызова тула с аргументами: полный разбор прав и ограничений; асинхронные узлы — «не проверено» → '
     '{checked, allowed, reason, text}.'),
    ('recognizer_list_allowed_tools', recognizer_list_allowed_tools, FUNCTION_ATOMIC,
     'Имена тулов, разрешённых активности здесь и сейчас.'),
    ('recognizer_get_tool_grants_chain', recognizer_get_tool_grants_chain, FUNCTION_ATOMIC,
     'Все права и запреты на тул по родословной активности, от корневой к ней: кто выдал, вид, сырой текст.'),
    ('recognizer_tool_targets', recognizer_tool_targets, FUNCTION_NON_ATOMIC,
     'К каким активностям из кандидатов активность может применить тул через аргумент — список; права или '
     'ограничения на аргумент нет — пустой (у необязательного без ограничения — только его умолчание). Подсказка '
     'интерфейсу, не защита.'),
)
