# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарный провайдер — семейство `SCENARIO` (арх §8.3, канон v26.178; концепт «Сценарный провайдер»). Реплики агентов
задаёт скрипт TyphonLight: на каждый ход — текст запроса в вид провайдера, ответ — текст реплики. Наружу семейство не
ходит: исполнителя-акта у него нет (`driver = internal`), порции отдаёт сам модуль (`pipeline/sources.py`). Здесь —
чистые части: текстовый вид запроса и нарезка реплики на порции (тем же кодом, что у дамми: поток для GUI и записи —
как у живой модели).

Текстовый вид запроса (ответ владельца В3 к ТЗ смоук-прогонов): `system:` и системная часть, затем блок `tools:`
(объявления, если тулы ушли полем), затем реплики по порядку блоками `user:` / `assistant:` / `tool:` с телами; часть
содержимого, которая не текст (вложение), — заглушкой с видимым именем."""
from modules.inference.providers.families import catalogs, dummy, family

MODEL = 'scenario'
BLOCKS = ('system', 'user', 'assistant', 'tool')


def _content_text(content):
    """Тело реплики текстом: строка как есть; у списка частей — текстовые части и заглушки прочих."""
    if isinstance(content, str):
        return content
    out = []
    for part in content or ():
        if part.get('type') == 'text':
            out.append(part.get('text', ''))
        elif 'label' not in part:  # Normalized media already has its reference in the preceding text.
            name = part.get('name') or part.get('visible_name') or part.get('type') or 'attachment'
            out.append(f'[attachment: {name}]')
    return '\n'.join(out)


def _tool_line(tool):
    name = tool.get('name') or (tool.get('function') or {}).get('name', '')
    description = tool.get('description') or (tool.get('function') or {}).get('description', '')
    return f'- {name}: {description}'.rstrip()


def text_of(request):
    """Запрос → текст для скрипта."""
    parts = [f"system:\n{request.get('system') or ''}"]
    if request.get('tools'):
        parts.append('tools:\n' + '\n'.join(_tool_line(tool) for tool in request['tools']))
    for message in request.get('messages', ()):
        body = _content_text(message.get('content', ''))
        calls = [f"tool_call: {call.get('name')} {base_arguments(call.get('arguments'))}"
                 for call in message.get('tool_calls') or ()]
        role = message.get('role') if message.get('role') in BLOCKS else 'user'
        parts.append(f'{role}:\n' + '\n'.join(item for item in [body] + calls if item))
    return '\n\n'.join(parts) + '\n'


def base_arguments(arguments):
    """Аргументы нативного вызова в истории — текстом (сценарий пишет вызовы текстом; нативные — у живой модели)."""
    return ' '.join(f'{name}={value}' for name, value in dict(arguments or {}).items())


def portions(reply, request, chunk_words):
    """Реплика → порции потока (вид событий — как у дамми): текст словами, финал `stop`, учёт — оценкой."""
    script = [[{'content': reply}]] if reply else [[]]
    return dummy.plan(request, {'mode': dummy.MODE_SCRIPT, 'script': script}, None, chunk_words)


class ScenarioFamily(family.Family):
    """Сценарий без сети: запрос — значение, исполнитель — модуль (не акт); тулы — текстом, вложения — заглушками."""
    name = 'SCENARIO'
    driver = family.DRIVER_INTERNAL
    native_types = frozenset()
    tool_result_attachments = False
    continuation_styles = frozenset()

    def serialize(self, request, quirks):
        return request

    def models(self, extra):
        return [catalogs.ModelFacts.of_value(item) for item in extra.get('models') or [MODEL]]

    def text_of(self, request):
        return text_of(request)

    def portions(self, reply, request, chunk_words):
        return portions(reply, request, chunk_words)
