# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дамми-провайдер (концепт инференса «Тестовый провайдер-дамми»; ТЗ 2.2 §2.6): ответ без сети, порциями. Чистая
функция — случайность приходит снаружи (`rng` от тела акта: тело и есть граница мира).

Режимы (`extra` провайдера): `script` — сценарий, шаг на ход: номер шага = число реплик ассистента в истории запроса
(последний шаг повторяется; запрос `continuation` — следующий шаг после доделываемого, каким бы способом полуответ ни
вошёл в запрос), шаг — список событий: `content` / `thinking` (текст поля), `signature` (подпись
рассуждений), `tool_call` (`{id, name, arguments}`), `tool_call_raw` (`{name, arguments_text}` — нативный вызов с
неразбираемыми аргументами), `usage`, `no_usage` (учёта нет вовсе), `finish`, `fail` (на этой порции поток рвётся ответом мира — сеть: `reset`
— соединение сброшено, `refused` — отказано, `http_<код>` — ответ сервера с этим кодом, `http_500_template` — ошибка
рендера шаблона, `stream_error` — событие ошибки в теле потока, его тело — `body`; `attempts` — только первые N попыток генерации),
`stall` (поток молчит столько секунд — для сторожа; `attempts` — так же), `connect_stall` (подключение — открытие
потока — длится столько секунд: остановка при подключении; `attempts` — так же); `chatbot` — шаблонная реплика и, с вероятностью
`tool_call_probability`, вызов случайного объявленного тула; `native_calls` — такой вызов нативный, иначе текстом."""
import re

from modules.inference.providers.families import catalogs, family, openai_chat

MODE_SCRIPT = 'script'
MODE_CHATBOT = 'chatbot'
#: Разбиение текста на слова с сохранением промежутков: склейка порций — ровно исходный текст.
_WORDS = re.compile(r'\s*\S+\s*')
CHATBOT_REPLY = 'I am the dummy provider: inference is not configured, I only echo. You said: {text}'


def plan(request, options, rng, chunk_words):
    """Порции ответа: список списков событий; последняя порция несёт `usage` и `finish`."""
    mode = options.get('mode', MODE_CHATBOT)
    step = _script_step(request, options) if mode == MODE_SCRIPT else _chatbot_step(request, options, rng)
    portions = []
    usage = None
    finish = 'stop'
    for event in step:
        if 'content' in event or 'thinking' in event:
            field = 'content' if 'content' in event else 'thinking'
            words = _WORDS.findall(event[field]) or [event[field]]
            for start in range(0, len(words), chunk_words):
                portions.append([{'kind': 'text', 'field': field, 'text': ''.join(words[start:start + chunk_words])}])
        elif 'signature' in event:
            portions.append([{'kind': 'signature', 'value': event['signature']}])
        elif 'tool_call' in event:
            call = event['tool_call']
            portions.append([{'kind': 'tool_call', 'id': call['id'], 'name': call['name'],
                              'arguments': call.get('arguments', {})}])
        elif 'tool_call_raw' in event:
            call = event['tool_call_raw']
            portions.append([{'kind': 'tool_call_raw', 'name': call['name'], 'arguments_text': call['arguments_text']}])
        elif 'connect_stall' in event:
            portions.append([{'kind': 'connect_stall', 'seconds': float(event['connect_stall']),
                              'attempts': event.get('attempts')}])
        elif 'stall' in event:
            portions.append([{'kind': 'stall', 'seconds': float(event['stall']), 'attempts': event.get('attempts')}])
        elif 'fail' in event:
            portions.append([{'kind': 'fail', 'reason': event['fail'], 'attempts': event.get('attempts'),
                              'body': event.get('body')}])
        elif 'usage' in event:
            usage = dict(event['usage'])
        elif 'no_usage' in event:
            usage = {}                                   # провайдер, который учёта не присылает
        elif 'finish' in event:
            finish = event['finish']
    if not portions:
        portions.append([])
    portions[-1].append({'kind': 'finish', 'reason': finish, 'usage': usage if usage is not None else _estimate(request, portions)})
    return portions


def _script_step(request, options):
    script = options.get('script') or [[{'content': 'ok'}]]
    messages = request.get('messages', ())
    turn = sum(1 for message in messages if message.get('role') == 'assistant')
    if request.get('continuation') and not (messages and messages[-1].get('role') == 'assistant'):
        turn += 1                                         # полуответ — внутри реплики пользователя: его ход тоже был
    return script[min(turn, len(script) - 1)]


def _text(content):
    """Текст содержимого реплики: строка как есть, у списка частей — текстовые части."""
    if isinstance(content, str):
        return content
    return '\n'.join(part['text'] for part in content if part.get('type') == 'text')


def _chatbot_step(request, options, rng):
    messages = request.get('messages', ())
    last = next((_text(m.get('content', '')) for m in reversed(messages) if m.get('role') == 'user'), '')
    step = [{'content': CHATBOT_REPLY.format(text=last[:92])}]
    tools = request.get('tools') or ()
    if tools and rng.random() < float(options.get('tool_call_probability', 0)):
        tool = rng.choice(tools)
        if options.get('native_calls'):
            step.append({'tool_call': {'id': f'dummy_{rng.randrange(1 << 32):08x}', 'name': tool['name'],
                                       'arguments': {}}})
        else:
            step.append({'content': f'\ntool: {tool["name"]}'})
    return step


def _estimate(request, portions):
    sent = sum(len(_WORDS.findall(_text(m.get('content', '')))) for m in request.get('messages', ()))
    received = sum(len(_WORDS.findall(e.get('text', ''))) for portion in portions for e in portion)
    return {'input': sent, 'output': received}


class DummyFamily(family.Family):
    """Дамми без сети: запрос виден тесту как есть, доставляет те же типы, что Chat Completions (стенд проверяет тот
    же путь), доделывает ответ любым способом. Список моделей — `extra.models` провайдера: строка — только имя,
    словарь — со сведениями (`ModelFacts`); по умолчанию — одна модель."""
    name = 'DUMMY'
    driver = family.DRIVER_LOCAL
    native_types = openai_chat.IMAGE_TYPES
    tool_result_attachments = False
    continuation_styles = frozenset(('autoprefill', 'prefix_flag', 'continue_final_message', 'prefill'))

    def serialize(self, request, quirks):
        return request                                    # значение на границе акта — словарь

    def models(self, extra):
        return [catalogs.ModelFacts.of_value(item) for item in extra.get('models') or ['dummy-model']]

    def plan(self, request, options, rng, chunk_words):
        return plan(request, options, rng, chunk_words)
