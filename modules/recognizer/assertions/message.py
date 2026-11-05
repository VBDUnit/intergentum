# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения над сообщением (ТЗ 2.3 §2.17; арх модуля §11; вердикт Р13): `recognizer.is_tool_call(name)` и
`recognizer.is_tool_call_allowed(name)`.

Тот же детектор, что у обработчика ленты, в режиме «только найти»: без ответов, активностей, замечаний и пометок —
распознавание без исполнения; та же машина прав по автору сообщения. Не синхронные (`sync_allowed=False`): разбор
текста идёт в бюджете шагов, но это работа по всему сообщению, а для второго — ещё и снимок прав по родословной;
место им — асинхронные проверки (триггеры, политики), не синхронный обработчик."""
from kernel.entities.identifiers import Identifier
from kernel.rules import AssertionParameter
from modules.recognizer import state
from modules.recognizer.launch import pipeline
from modules.recognizer.rights import machine
from modules.recognizer.scoring import names

SCHEMA_ANY = (AssertionParameter('name', 'str', default=''),)
SCHEMA_NAMED = (AssertionParameter('name', 'str'),)


def _calls(message):
    """Вызовы в сообщении (имена — канонические, если тул есть) или текст причины, почему искать нельзя."""
    if not hasattr(message, 'chunks_non_atomic'):
        return None
    found = pipeline.segments(message)
    if not found or pipeline.oversized(found):
        return ()
    ctx = state.CTX
    report = state.DETECTOR.detect(found, lambda name: pipeline.known(ctx, name))
    return tuple(pipeline.known(ctx, call.name) or names.normalize(call.name) for call in report.calls)


def _wanted(name):
    return pipeline.known(state.CTX, name) or names.normalize(name)


def is_tool_call(argument, name, ctx):
    calls = _calls(argument)
    if calls is None:
        return ctx.text('аргумент — не сообщение', 'the argument is not a message')
    if not name:
        return True if calls else ctx.text('в сообщении нет вызова тула', 'the message has no tool call')
    if _wanted(name) in calls:
        return True
    return ctx.text(f'в сообщении нет вызова тула {name}', f'the message has no call of the tool {name}')


def is_tool_call_allowed(argument, name, ctx):
    found = is_tool_call(argument, name, ctx)
    if found is not True:
        return found
    author = argument.author
    if not isinstance(author, Identifier) or state.CTX.kernel_find_activity_atomic(author) is None:
        return ctx.text('у сообщения нет автора-активности: права проверить не у кого',
                        'the message has no author activity: there is no one to check the rights of')
    aliases = state.SETTINGS.detector.allow_aliases
    tool = state.CTX.kernel_find_tool_atomic(name, aliases)
    if tool is None:
        return ctx.text(f'тула {name} нет', f'there is no tool {name}')
    verdict = machine.decide(state.CTX, tool[0], machine.snapshot(state.CTX, author), aliases)
    if verdict.allowed:
        return True
    return ctx.text(f'у автора сообщения нет права на тул {name} ({verdict.reason})',
                    f'the message author has no right to the tool {name} ({verdict.reason})')


def _prose_call(language):
    def prose(params):
        name = params.get('name')
        if language == 'ru':
            return f'сообщение — вызов тула {name}' if name else 'сообщение — вызов какого-либо тула'
        return f'the message is a call of the tool {name}' if name else 'the message is a call of some tool'
    return prose


def _prose_allowed(language):
    def prose(params):
        name = params.get('name')
        if language == 'ru':
            return f'сообщение — вызов тула {name}, и у автора есть на него право'
        return f'the message is a call of the tool {name}, and its author has the right to it'
    return prose


ASSERTIONS = (
    ('recognizer.is_tool_call', is_tool_call, SCHEMA_ANY, False,
     'Сообщение — вызов тула (любого или названного): детектор распознавателя без исполнения.',
     {'ru': _prose_call('ru'), 'en': _prose_call('en')}),
    ('recognizer.is_tool_call_allowed', is_tool_call_allowed, SCHEMA_NAMED, False,
     'Сообщение — вызов названного тула, и у автора-активности есть на него право (машина прав распознавателя).',
     {'ru': _prose_allowed('ru'), 'en': _prose_allowed('en')}),
)
