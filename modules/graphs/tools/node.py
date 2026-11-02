# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Узлы-программы — `script_node_python_simple`, `script_node_python`, `script_node_python_full` (ТЗ graphs §3;
решения владельца 02.11). Узлы-команды (`command_node_*`) ждут модули оболочек (stdin, `run_process`, метки вывода).

Долгоживущий тул: «агент, у которого вместо LLM — программа». На каждое письмо в своей ленте (письмо — то, что
`basic_tools_read_letter` признаёт письмом почтового тула: `send_message`, окно gui) узел печатает себе вызов тула
исполнения (тул-в-туле, 110 §4), ждёт ответа в слоте, берёт из ответа чанк с меткой `script_output` и печатает себе
`send_message` адресату. Правило ответа программы: одна строка — содержимое тому, кто прислал письмо; больше — первая
строка адресат (без регистра; пробелы, табы, `\\v\\r\\n` по краям срезаются), со второй — содержимое. Дойдёт ли — решают
права узла на `send_message` (их дают связи графа). Письма, пришедшие за время работы, ждут в ленте — очередь сама
(110 §3). Шесть тулов — одно тело (`_run_node`) с привязкой: тул исполнения, имя аргумента-программы, какой
`script_output` брать.

Команды письмом: `/script <текст>` — заменить программу (действует последняя), `/exit` — завершиться.
Права: узел — доверенный код, право на тул исполнения пишет себе сам через Grant-API ролей; кому какой узел можно —
решают права вызвавшего на сам тул узла. Потолок отправок — `[limits].node_letters_per_minute` секундомером ядра.

Снапшот-контракт — РЕСТАРТ со сверкой ленты: каждое напечатанное узлом сообщение несёт отметку `tool_state` модуля с
id письма; письмо, у которого отметка есть, второй раз не разбирается."""
import collections

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.graphs import common, state, texts
from modules.graphs.common import argument

TOOL_STATE_KEY = 'tool_state'
OUTPUT_KEY = 'script_output'
ANSWER_KEY = 'answer'
SEND = 'send_message'
BASIC = 'basic_tools'
READ_LETTER = 'basic_tools_read_letter'
ROLES_GRANT = 'roles_set_tool_grant'
SCRIPT_COMMAND = '/script'
EXIT_COMMAND = '/exit'
STEP_RUN, STEP_SEND, STEP_NOTE = 'run', 'send', 'note'
#: Полулокальный ключ сообщения «действующая программа узла» — для вида ноды (навык gui §2.11: состояние тула — в
#: его ленте). Программа — только в мете: в тексте её увидел бы распознаватель как возможный вызов.
PROGRAM_KEY = 'program'
MINUTE = 60.0
#: Страховочный пересмотр ожидания узла, рабочих секунд.
RECHECK = 5.0
REFUSED_KEY = 'recognizer.refused'
RECOGNIZER = 'recognizer'

Binding = collections.namedtuple('Binding', 'tool program_argument output')


def text_of(message):
    return _text(message)


def _text(message):
    chunks = message.chunks if not callable(getattr(message, 'chunks', None)) else message.chunks_non_atomic()
    return ''.join(chunk.text for chunk in chunks if hasattr(chunk, 'text'))


def _mark_of(snapshot):
    """Отметка узла на сообщении-снимке своей ленты → словарь или `None`."""
    for key, value in snapshot.meta:
        if key.name == TOOL_STATE_KEY and key.area == AREA_SEMILOCAL and key.owner == common.MODULE:
            return value if isinstance(value, dict) else None
    return None


def _read_letter(message):
    """Письмо почтового тула → `{from, text, variants}` либо `None` (обязательная процедура 060 §9)."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(BASIC):
        return None
    if not any(info.name == READ_LETTER and info.function_class == FUNCTION_ATOMIC
               for info in ctx.kernel_get_module_public_functions_atomic(BASIC)):
        return None
    return ctx.kernel_call_module_function_atomic(BASIC, READ_LETTER, message)


async def grant_self(me_activity, tool):
    """Право узлу на тул исполнения — самовыдачей через Grant-API ролей (сильное, все аргументы — любые)."""
    ctx = state.CTX
    found = ctx.kernel_find_tool_atomic(tool, False)
    if not ctx.kernel_module_exists_atomic(common.ROLES) or not any(
            info.name == ROLES_GRANT and info.function_class == FUNCTION_ASYNC
            for info in ctx.kernel_get_module_public_functions_atomic(common.ROLES)):
        raise common.RolesMissing(ROLES_GRANT)
    arguments = {item.name: {'constraint': 'assert: const.true'} for item in found[0].arguments}
    await ctx.kernel_call_module_function_async(common.ROLES, ROLES_GRANT, me_activity.id, tool,
                                                {'tool': tool, 'arguments': arguments}, 'upsert')


def parse_output(text, sender):
    """Правило ответа программы → `(адресат, содержимое)`; пусто — `(None, None)`."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return None, None
    if len(lines) == 1:
        return sender, lines[0]
    return lines[0].strip(' \t\v\r\n').casefold(), '\n'.join(lines[1:])


class _Node:
    """Одно исполнение узла: лента, программа, окно отправок."""

    def __init__(self, me_activity, binding, program):
        self.me = me_activity
        self.binding = binding
        self.program = program
        self.sent = collections.deque()
        self.limited = False

    # --- лента ---

    def snapshot(self):
        return state.CTX.kernel_get_feed_snapshot_non_atomic(self.me.id).messages

    def handled(self, messages):
        return {mark.get('letter') for mark in (_mark_of(message) for message in messages) if mark}

    def print(self, text, letter_id, step):
        message = Message((TextChunk(text),), author=self.me.id)
        message.meta.set(AREA_SEMILOCAL, TOOL_STATE_KEY, {'letter': letter_id.value, 'step': step})
        return state.CTX.kernel_add_message_atomic(self.me.id, message)

    def note(self, letter_id, key, **values):
        self.print(texts.text(key, **values), letter_id, STEP_NOTE)

    def show_program(self):
        """Сообщение «программа узла» с программой в мете, если последнее такое — не о ней (рестарт не дублирует)."""
        last = None
        for message in self.snapshot():
            for key, value in message.meta:
                if key.name == PROGRAM_KEY and key.area == AREA_SEMILOCAL and key.owner == common.MODULE:
                    last = value
        if last == self.program:
            return
        message = Message((TextChunk(texts.text('node_program')),), author=self.me.id)
        message.meta.set(AREA_SEMILOCAL, PROGRAM_KEY, self.program)
        state.CTX.kernel_add_message_atomic(self.me.id, message)

    def answer_to(self, call_id):
        """Сообщение-ответ под своим вызовом: заполненный слот или отказ → снимок; ещё пуст — `None`."""
        messages = self.snapshot()
        ids = [message.id for message in messages]
        if call_id not in ids:
            return None
        for message in messages[ids.index(call_id) + 1:]:
            if any(key.name == REFUSED_KEY and key.owner == RECOGNIZER for key, _value in message.meta):
                return message                          # отказ распознавателя — заполненный ответ без тула
            if not any(key.name == ANSWER_KEY for key, _value in message.meta):
                if message.author == self.me.id:
                    return None
                continue
            return message if message.chunks else None
        return None

    # --- шаги ---

    def replay(self, messages):
        """Рестарт: команды `/script` из уже разобранных писем — по порядку ленты."""
        done = self.handled(messages)
        for message in messages:
            if message.id.value in done:
                letter = _read_letter(message)
                if letter is not None and letter['text'].lstrip().startswith(SCRIPT_COMMAND):
                    self.program = letter['text'].lstrip()[len(SCRIPT_COMMAND):].lstrip('\r\n ')

    def next_letter(self):
        messages = self.snapshot()
        done = self.handled(messages)
        for index, message in enumerate(messages):
            if index == 0 or message.id.value in done or message.author == self.me.id:
                continue
            letter = _read_letter(message)
            if letter is not None:
                return message, letter
        return None, None

    def allowed_to_send(self):
        while self.sent and self.sent[0].expired:
            self.sent.popleft()
        if len(self.sent) < state.SETTINGS.limits.node_letters_per_minute:
            self.limited = False
            return True
        if not self.limited:
            self.limited = True
            state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'graphs.node_rate_limited',
                                           {'node': self.me.id.value, 'per_minute': len(self.sent)})
        return False

    def inputs(self, letter):
        return state.CTX.kernel_dump_yaml_non_atomic({'message': letter['text'], 'sender': letter['from']})

    def output_of(self, answer):
        for chunk in answer.chunks:
            if hasattr(chunk, 'text') and chunk.meta.try_get(AREA_GLOBAL, OUTPUT_KEY) == (True, self.binding.output):
                return chunk.text
        return None


class Router(_Node):
    """Корень графа (`graph_io`): те же лента, отметки и будильник, что у узла, но без программы — письма снаружи
    он пересылает по своим связям, письмо узла графа — ответ графа."""

    TASK = 'task'

    def __init__(self, me_activity, inner):
        super().__init__(me_activity, None, None)
        self.inner = inner

    def started(self):
        return any(mark.get('letter') == self.TASK for mark in (_mark_of(message) for message in self.snapshot())
                   if mark)

    async def next_letter(self):
        return await _wait(self, lambda: (lambda pair: pair if pair[0] is not None else None)(_Node.next_letter(self)))

    def forward_outside(self, text, targets, letter_id=None):
        letter = letter_id.value if letter_id is not None else self.TASK
        if not targets:
            self._print_value(texts.text('graph_nobody_to_forward'), letter, STEP_NOTE)
            return
        for target in targets:
            call = state.CTX.kernel_generate_tool_call_text_atomic(SEND, (('target_activity_id', target.value),
                                                                          ('text', text)))
            self._print_value(call, letter, STEP_SEND)

    def finish(self, message, text):
        """Ответ графа — последним сообщением корня."""
        self._print_value(text, message.id.value, STEP_NOTE)

    def _print_value(self, text, letter_value, step):
        out = Message((TextChunk(text),), author=self.me.id)
        out.meta.set(AREA_SEMILOCAL, TOOL_STATE_KEY, {'letter': letter_value, 'step': step})
        state.CTX.kernel_add_message_atomic(self.me.id, out)


async def _wait(node, predicate):
    """Ждать изменения своей ленты (событие будит обработчик модуля), пока `predicate()` не даст значение (не `None`).
    Секундомер ядра — страховочный пересмотр раз в `RECHECK` рабочих секунд (окно отправок освобождается без событий
    ленты); пауза мира его замораживает."""
    ctx = state.CTX
    event = state.wake_event(node.me.id)
    while True:
        event.clear()
        value = predicate()
        if value is not None:
            return value
        await ctx.kernel_create_stopwatch_atomic(RECHECK).wait_async(
            event, sanity=lambda: ctx.kernel_activity_exists_atomic(node.me.id))


async def _handle(node, message, letter):
    text = letter['text']
    command = text.lstrip()
    if command.startswith(EXIT_COMMAND) and command[len(EXIT_COMMAND):].strip() == '':
        node.note(message.id, 'node_stopped')
        return False
    if command.startswith(SCRIPT_COMMAND):
        node.program = command[len(SCRIPT_COMMAND):].lstrip('\r\n ')
        node.note(message.id, 'node_script_replaced')
        node.show_program()
        return True
    arguments = ((node.binding.program_argument, node.program), ('inputs', node.inputs(letter)))
    call = state.CTX.kernel_generate_tool_call_text_atomic(node.binding.tool, arguments)
    call_id = node.print(call, message.id, STEP_RUN)
    answer = await _wait(node, lambda: node.answer_to(call_id))
    output = node.output_of(answer)
    if output is None and any(key.name == REFUSED_KEY and key.owner == RECOGNIZER for key, _value in answer.meta):
        node.note(message.id, 'node_refused', text=_text(answer))
        return True
    if output is None:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'graphs.script_output_missing',
                                       {'node': node.me.id.value, 'tool': node.binding.tool})
        node.note(message.id, 'node_no_output')
        return True
    limit = state.SETTINGS.limits.max_script_output_chars
    if len(output) > limit:
        node.note(message.id, 'node_too_long', limit=limit)
        return True
    target, content = parse_output(output, letter['from'])
    if target is None:
        node.note(message.id, 'node_empty_output')
        return True
    await _wait(node, lambda: True if node.allowed_to_send() else None)
    node.sent.append(state.CTX.kernel_create_stopwatch_atomic(MINUTE))
    send = state.CTX.kernel_generate_tool_call_text_atomic(SEND, (('target_activity_id', target),
                                                                  ('text', content)))
    node.print(send, message.id, STEP_SEND)
    return True


async def _run_node(binding, program, description=None):
    ctx = state.CTX
    me_activity = common.me()
    if not ctx.kernel_tool_exists_atomic(binding.tool):
        return texts.refusal('node_no_tool', tool=binding.tool)
    found = ctx.kernel_find_tool_atomic(binding.tool, False)
    if not any(item.name == 'inputs' for item in found[0].arguments):
        return texts.refusal('node_no_inputs', tool=binding.tool)
    try:
        await grant_self(me_activity, binding.tool)
    except common.RolesMissing:
        return texts.refusal('no_roles')
    node = _Node(me_activity, binding, program)
    node.replay(node.snapshot())
    node.show_program()
    state.wake_event(me_activity.id)
    try:
        while True:
            message, letter = await _wait(node, lambda: (lambda pair: pair if pair[0] is not None else None)(
                node.next_letter()))
            if not await _handle(node, message, letter):
                return None
    finally:
        state.forget_node(me_activity.id)


SIMPLE = Binding('calculate', 'expression', 'value')
PYTHON = Binding('run_python', 'script', 'value')
PYTHON_FULL = Binding('run_python_full', 'script', 'value')


async def script_node_python_simple(script, description=None):
    return await _run_node(SIMPLE, script, description)


async def script_node_python(script, description=None):
    return await _run_node(PYTHON, script, description)


async def script_node_python_full(script, description=None):
    return await _run_node(PYTHON_FULL, script, description)


SCRIPT = argument('script', 'текст программы на Python: письмо приходит переменными message (текст) и sender (id '
                            'отправителя); результат — первой строкой адресат, дальше ответ, либо одна строка — ответ '
                            'отправителю', 'the Python program: the letter arrives as variables message (text) and '
                                           'sender (sender id); the result — the addressee on the first line, then '
                                           'the answer, or one line — the answer to the sender')
DESCRIPTION_ARGUMENT = argument('description', 'что делает узел — для людей и графа', 'what the node does — for '
                                                                                      'people and the graph',
                                optional=True)
COMMON = dict(group='graphs', external=True, meta=(('only_direct_resolution', True),), required=False,
              default_timeout=0)
HOW = {'ru': ' На каждое письмо узлу запускает программу и пересылает её ответ. Команды письмом: /script <текст> — '
             'заменить программу, /exit — остановить узел.',
       'en': ' On every letter to the node runs the program and forwards its answer. Commands by letter: /script '
             '<text> — replace the program, /exit — stop the node.'}


def _description(ru, en):
    return {'ru': ru + HOW['ru'], 'en': en + HOW['en']}


NODE_SIMPLE = dict(
    name='script_node_python_simple',
    description=_description('Узел графа с программой на Python для расчётов и разбора текста: запрещено всё, кроме '
                             'значений, if/for/while, включений, f-строк, def верхнего уровня, встроенных функций, '
                             'math и регулярок tre без импорта.',
                             'A graph node with a Python program for calculations and text parsing: everything is '
                             'forbidden except values, if/for/while, comprehensions, f-strings, top-level def, the '
                             'built-in functions, math and tre regular expressions without import.'),
    arguments=(SCRIPT, DESCRIPTION_ARGUMENT), **COMMON)
NODE_PYTHON = dict(
    name='script_node_python',
    description=_description('Узел графа с программой на Python с пакетами из каталога, без доступа к машине.',
                             'A graph node with a Python program with packages from the catalogue, without access to '
                             'the machine.'),
    arguments=(SCRIPT, DESCRIPTION_ARGUMENT), **COMMON)
NODE_PYTHON_FULL = dict(
    name='script_node_python_full',
    description=_description('Узел графа с программой на настоящем Python: полный доступ к машине.',
                             'A graph node with a program in real Python: full access to the machine.'),
    arguments=(SCRIPT, DESCRIPTION_ARGUMENT), **COMMON)

TOOLS = ((NODE_SIMPLE, script_node_python_simple), (NODE_PYTHON, script_node_python),
         (NODE_PYTHON_FULL, script_node_python_full))
