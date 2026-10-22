# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Образец правильного вызова для замечаний и вопросов (ТЗ 2.3 §2.14, вердикт Р23): в колее модели, если её формат
разбирается, — внутри её же маркера; эталонный вызов ядра (строгий YAML) — при полном провале и у колей, которые
образцом не воспроизводятся без потерь (имя снаружи маркера, диалекты с особым экранированием). Секретные значения —
заглушкой: образец ложится в ленту."""
from modules.recognizer import texts
from modules.recognizer.detector import loose_json

#: Колеи, у которых образец пишется их же записью; остальные — эталоном ядра.
JSON = 'json'
PYTHON = 'python'
XML = 'xml'
XML_FUNCTION = 'xml_function'


def sample(ctx, call, tool, arguments, secrets=frozenset()):
    """Текст образца: `call` — разобранный вызов модели или `None` (провал), `tool` — каноническое имя, `arguments` —
    пары по схеме тула (значения — строки или структуры модели), `secrets` — имена секретных аргументов."""
    stub = texts.text(texts.SECRET_STUB)
    pairs = tuple((name, stub if name in secrets else value) for name, value in arguments)
    track = call.track if call is not None else None
    if track == JSON:
        body = loose_json.dump({'name': tool, 'arguments': dict(pairs)})
    elif track == PYTHON:
        body = f'{tool}(' + ', '.join(f'{name}={loose_json.dump(value)}' for name, value in pairs) + ')'
    elif track == XML:
        body = f'<{tool}>' + ''.join(f'<{name}>{_text(value)}</{name}>' for name, value in pairs) + f'</{tool}>'
    elif track == XML_FUNCTION:
        body = f'<function={tool}>\n' + ''.join(f'<parameter={name}>\n{_text(value)}\n</parameter>\n'
                                                for name, value in pairs) + '</function>'
    else:
        return ctx.kernel_generate_tool_call_text_atomic(tool, tuple((name, _text(value)) for name, value in pairs))
    marker = call.marker
    if marker is not None and marker[1]:
        return marker[0] + body + marker[1]
    return body


def _text(value):
    return value if isinstance(value, str) else loose_json.dump(value)
