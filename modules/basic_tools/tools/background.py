# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`run_in_background` — заглушка (вердикт архитектора 8 от 19.10): регистрация полная, тело бросает
`NotImplementedError`. Кто даёт когерентный снимок прав на целевой тул — модуль ролей или распознаватель (В5) —
решится при них; тогда тело: нагрузка `tool` → снимок прав → текст вызова генератором ядра
`kernel_generate_tool_call_text_atomic` и обычное добавление сообщения →
ответ «запущено: тул, id ребёнка»."""

NOT_IMPLEMENTED = 'тул будет сделан, когда появится модуль ролей и/или распознавания (roles / recognizer)'


async def run_in_background(**arguments):
    raise NotImplementedError(NOT_IMPLEMENTED)


RUN_IN_BACKGROUND = dict(
    name='run_in_background',
    description={'ru': 'Запустить следующий вызов тула асинхронно: работаешь дальше, результат доедет позже. '
                       'Аргументов нет — нагрузка берётся из следующего вызова в сообщении.',
                 'en': 'Run the next tool call in the background: keep working, the result arrives later. No '
                       'arguments — the payload is the next call in the message.'},
    arguments=(), required=True, wraps_next_call=True, default_timeout=95)

TOOLS = ((RUN_IN_BACKGROUND, run_in_background),)
