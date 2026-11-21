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

Программа получает переменные `message` (текст письма), `sender` (id отправителя) и `addresses` — кому узел вправе
писать сейчас (жильцы комнаты через его права на `send_message`): «имя узла из описания графа → id» (корень графа —
`self`), прочие — «id → id».

Снапшот-контракт — РЕСТАРТ со сверкой ленты: перед разбором письма узел кладёт в свою ленту сообщение состояния
`graphs: handled <id>` (`composition.py`); письмо с таким сообщением второй раз не разбирается."""
import collections

from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.graphs import common, composition, state, texts
from modules.graphs.common import argument

SELF_NAME = 'self'
#: Тул корня графа: эмиттер узла с этим тулом — `self` в `addresses`.
GRAPH_ROOT_TOOL = 'graph_io'
OUTPUT_KEY = 'script_output'
ANSWER_KEY = 'answer'
SEND = 'send_message'
BASIC = 'basic_tools'
READ_LETTER = 'basic_tools_read_letter'
ROLES_GRANT = 'roles_set_tool_grant'
SCRIPT_COMMAND = '/script'
EXIT_COMMAND = '/exit'
#: Полулокальный ключ сообщения «действующая программа узла» — для вида ноды (навык gui §2.11: состояние тула — в
#: его ленте). Программа — только в мете: в тексте её увидел бы распознаватель как возможный вызов.
PROGRAM_KEY = 'program'
MINUTE = 60.0
#: Страховочный пересмотр ожидания узла, рабочих секунд.
RECHECK = 5.0
REFUSED_KEY = 'recognizer.refused'
RECOGNIZER = 'recognizer'

#: Привязка вида узла к тулу исполнения: `kind` — `script` (письмо входом `inputs`, ответ — значение), `command`
#: (строка оболочки, письмо — на stdin), `process` (программа без оболочки, письмо — на stdin или аргументами);
#: `program_argument` — аргумент тула, куда идёт программа узла; `input_argument` — вход письма, без которого узел не
#: запускается.
Binding = collections.namedtuple('Binding', 'tool kind program_argument input_argument')
SCRIPT_KIND, COMMAND_KIND, PROCESS_KIND = 'script', 'command', 'process'
REPLY_WITH = ('stdout', 'stderr')
INPUTS = ('stdin', 'args')


def text_of(message):
    return _text(message)


def _text(message):
    chunks = message.chunks if not callable(getattr(message, 'chunks', None)) else message.chunks_non_atomic()
    return ''.join(chunk.text for chunk in chunks if hasattr(chunk, 'text'))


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


def canonical_target(target, known):
    """Адресат из ответа программы — без учёта регистра против известных id (`addresses`, отправитель) → настоящий
    id; не нашёлся — как написан (распознаватель честно откажет). В хвосте id есть заглавные буквы: опускать регистр
    самого id нельзя."""
    folded = target.casefold()
    return next((value for value in known if value.casefold() == folded), target)


def _lines(text):
    return str(text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')


def parse_output(text, sender):
    """Правило ответа программы → `(адресат, содержимое)`; пусто — `(None, None)`."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return None, None
    if len(lines) == 1:
        return sender, lines[0]
    return lines[0].strip(' \t\v\r\n'), '\n'.join(lines[1:])


class _Node:
    """Одно исполнение узла: лента, программа, окно отправок."""

    def __init__(self, me_activity, binding, program, options=None):
        self.me = me_activity
        self.binding = binding
        self.program = program
        self.options = dict(options or {})
        self.sent = collections.deque()
        self.limited = False

    # --- лента ---

    def snapshot(self):
        return state.CTX.kernel_get_feed_snapshot_non_atomic(self.me.id).messages

    def handled(self):
        return composition.handled(self.me.id)

    def print(self, text):
        return state.CTX.kernel_add_message_atomic(self.me.id, Message((TextChunk(text),), author=self.me.id))

    def note(self, key, **values):
        self.print(texts.text(key, **values))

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

    def replay(self):
        """Рестарт: команды `/script` из уже разобранных писем — по порядку ленты."""
        done = self.handled()
        for message in self.snapshot():
            if message.id.value in done:
                letter = _read_letter(message)
                if letter is not None and letter['text'].lstrip().startswith(SCRIPT_COMMAND):
                    self.program = letter['text'].lstrip()[len(SCRIPT_COMMAND):].lstrip('\r\n ')

    def next_letter(self):
        done = self.handled()
        for message in self.snapshot():
            if message.id.value in done or message.author == self.me.id:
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

    def addresses(self):
        """Кому узел вправе писать сейчас: жильцы своей комнаты (`kernel_get_descendants_atomic` комнаты; вложенная
        комната — лист), прогнанные распознавателем через права узла на `send_message`. Ключ — хвост id (имя узла из
        описания графа: граф рождает узлы с `id_tail`), корень графа (`graph_io`) — `self`; без хвоста или при совпадении — сам id."""
        ctx = state.CTX
        candidates = [item for item in ctx.kernel_get_descendants_atomic(self.me.room_id) if item != self.me.id]
        allowed = common.recognizer_targets(self.me.id, SEND, common.TARGET_ARGUMENT, candidates)
        emitter = ctx.kernel_find_activity_atomic(self.me.emitter_id) if self.me.emitter_id is not None else None
        root = emitter.id.value if getattr(emitter, 'tool_name', None) == GRAPH_ROOT_TOOL else None
        out = {}
        for value in sorted(allowed):
            identifier, _refusal = common.parse_id(value)
            name = custom_tail(identifier) if identifier is not None else None
            if value == root:
                name = SELF_NAME                         # корень графа — всегда `self`, кем бы он ни был создан
            out[name if name and name not in out else value] = value
        return out

    def inputs(self, letter, addresses):
        return state.CTX.kernel_dump_yaml_non_atomic({'message': letter['text'], 'sender': letter['from'],
                                                      'addresses': addresses})

    def output_kind(self):
        """Какой чанк ответа брать: значение программы у скриптов, stdout или stderr (`reply_with`) у команд."""
        return 'value' if self.binding.kind == SCRIPT_KIND else self.options.get('reply_with') or 'stdout'

    def call_arguments(self, letter, addresses):
        """Аргументы вызова тула исполнения на это письмо."""
        binding = self.binding
        if binding.kind == SCRIPT_KIND:
            return ((binding.program_argument, self.program), ('inputs', self.inputs(letter, addresses)))
        if binding.kind == COMMAND_KIND:
            return ((binding.program_argument, self.program), ('stdin', letter['text']))
        path = ('path', self.options['path'])
        if self.options.get('input') == 'args':
            lines = [line for line in _lines(self.program) + _lines(letter['text']) if line.strip()]
            return (path, (binding.program_argument, '\n'.join(lines)))
        constant = ((binding.program_argument, self.program),) if self.program.strip() else ()
        return (path,) + constant + (('stdin', letter['text']),)

    def output_of(self, answer):
        kind = self.output_kind()
        for chunk in answer.chunks:
            if hasattr(chunk, 'text') and chunk.meta.try_get(AREA_GLOBAL, OUTPUT_KEY) == (True, kind):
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
        return self.TASK in self.handled()

    async def next_letter(self):
        return await _wait(self, lambda: (lambda pair: pair if pair[0] is not None else None)(_Node.next_letter(self)))

    def forward_outside(self, text, targets, letter_id=None):
        composition.mark_handled(self.me.id, letter_id.value if letter_id is not None else self.TASK)
        if not targets:
            self.note('graph_nobody_to_forward')
            return
        for target in targets:
            self.print(state.CTX.kernel_generate_tool_call_text_atomic(SEND, (('target_activity_id', target.value),
                                                                              ('text', text))))

    @staticmethod
    def result(message, text):
        """Результат тула состоит из разобранного текста письма и его вложений по ссылке."""
        chunks = message.chunks
        for index, chunk in enumerate(chunks):
            if isinstance(chunk, TextChunk):
                # Первый текстовый чанк прочитан как текст письма. Разбор убирает строку отправителя и варианты.
                if chunk.text != text:
                    body = (text,) if text else ()
                    chunks = chunks[:index] + body + chunks[index + 1:]
                break
        return chunks or (text,)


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
    composition.mark_handled(node.me.id, message.id.value)      # не больше одного раза: рестарт письмо не повторит
    text = letter['text']
    command = text.lstrip()
    if command.startswith(EXIT_COMMAND) and command[len(EXIT_COMMAND):].strip() == '':
        node.note('node_stopped')
        return False
    if command.startswith(SCRIPT_COMMAND):
        node.program = command[len(SCRIPT_COMMAND):].lstrip('\r\n ')
        node.note('node_script_replaced')
        node.show_program()
        return True
    addresses = node.addresses()
    arguments = node.call_arguments(letter, addresses)
    call = state.CTX.kernel_generate_tool_call_text_atomic(node.binding.tool, arguments)
    call_id = node.print(call)
    answer = await _wait(node, lambda: node.answer_to(call_id))
    output = node.output_of(answer)
    if output is None and any(key.name == REFUSED_KEY and key.owner == RECOGNIZER for key, _value in answer.meta):
        node.note('node_refused', text=_text(answer))
        return True
    if output is None:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'graphs.script_output_missing',
                                       {'node': node.me.id.value, 'tool': node.binding.tool})
        node.note('node_no_output')
        return True
    limit = state.SETTINGS.limits.max_script_output_chars
    if len(output) > limit:
        node.note('node_too_long', limit=limit)
        return True
    target, content = parse_output(output, letter['from'])
    if target is not None:
        target = canonical_target(target, list(addresses.values()) + [letter['from']])
    if target is None:
        node.note('node_empty_output')
        return True
    await _wait(node, lambda: True if node.allowed_to_send() else None)
    node.sent.append(state.CTX.kernel_create_stopwatch_atomic(MINUTE))
    send = state.CTX.kernel_generate_tool_call_text_atomic(SEND, (('target_activity_id', target),
                                                                  ('text', content)))
    node.print(send)
    return True


async def _run_node(binding, program, options=None):
    ctx = state.CTX
    me_activity = common.me()
    options = dict(options or {})
    if options.get('reply_with') and options['reply_with'] not in REPLY_WITH:
        return texts.refusal('node_bad_choice', name='reply_with', value=options['reply_with'],
                             known=', '.join(REPLY_WITH))
    if options.get('input') and options['input'] not in INPUTS:
        return texts.refusal('node_bad_choice', name='input', value=options['input'], known=', '.join(INPUTS))
    if not ctx.kernel_tool_exists_atomic(binding.tool):
        return texts.refusal('node_no_tool', tool=binding.tool)
    found = ctx.kernel_find_tool_atomic(binding.tool, False)
    if not any(item.name == binding.input_argument for item in found[0].arguments):
        return texts.refusal('node_no_inputs', tool=binding.tool, argument=binding.input_argument)
    try:
        await grant_self(me_activity, binding.tool)
    except common.RolesMissing:
        return texts.refusal('no_roles')
    node = _Node(me_activity, binding, program, options)
    node.replay()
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


SIMPLE = Binding('calculate', SCRIPT_KIND, 'expression', 'inputs')
PYTHON = Binding('run_python', SCRIPT_KIND, 'script', 'inputs')
PYTHON_FULL = Binding('run_python_full', SCRIPT_KIND, 'script', 'inputs')
SHELL_FULL = Binding('run_shell_command_full', COMMAND_KIND, 'command', 'stdin')
PROCESS = Binding('run_process', PROCESS_KIND, 'arguments', 'stdin')


async def script_node_python_simple(script, description=None):
    return await _run_node(SIMPLE, script)


async def script_node_python(script, description=None):
    return await _run_node(PYTHON, script)


async def script_node_python_full(script, description=None):
    return await _run_node(PYTHON_FULL, script)


async def command_node_shell_full(command, reply_with=None, description=None):
    return await _run_node(SHELL_FULL, command, {'reply_with': reply_with})


async def command_node_process(path, arguments=None, input=None, reply_with=None, description=None):
    return await _run_node(PROCESS, arguments or '', {'path': path, 'input': input or 'stdin',
                                                      'reply_with': reply_with})


SCRIPT = argument('script', 'текст программы на Python: письмо приходит переменными message (текст), sender (id '
                            'отправителя) и addresses (кому можно писать: имя узла графа или id → id, корень графа — '
                            'self); результат — первой строкой id адресата, дальше ответ, либо одна строка — ответ '
                            'отправителю', 'the Python program: the letter arrives as variables message (text), sender '
                                           '(sender id) and addresses (who may be written to: graph node name or id → '
                                           'id, the graph root is self); the result — the addressee id on the first '
                                           'line, then the answer, or one line — the answer to the sender')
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

REPLY_ARGUMENT = argument('reply_with', 'что пересылать: stdout (по умолчанию) или stderr',
                          'what to forward: stdout (default) or stderr', optional=True, default='stdout')
COMMAND = argument('command', 'строка команды настоящей системной оболочки: письмо приходит ей на вход (stdin); вывод '
                              '— первой строкой id адресата, дальше ответ, либо одна строка — ответ отправителю',
                   'a command line of the real system shell: the letter comes to its input (stdin); the output — the '
                   'addressee id on the first line, then the answer, or one line — the answer to the sender')
PATH = argument('path', 'путь к программе (сама программа, без оболочки)', 'path to the program (the program itself, '
                                                                          'no shell)')
ARGUMENTS = argument('arguments', 'постоянные аргументы программы, по одному на строку; строка целиком — один аргумент',
                     'constant program arguments, one per line; a whole line is one argument', optional=True)
INPUT = argument('input', 'stdin (по умолчанию) — письмо на вход программе; args — строки письма дописываются '
                          'аргументами после постоянных, по одному на строку',
                 'stdin (default) — the letter goes to the program input; args — the letter lines are appended as '
                 'arguments after the constant ones, one per line', optional=True, default='stdin')
NOT_FEED_RU = ' Вложения ленты (/mnt/attachments_in_feed_as_files) этому процессу не видны.'
NOT_FEED_EN = ' Message attachments (/mnt/attachments_in_feed_as_files) are not visible to this process.'
NODE_SHELL_FULL = dict(
    name='command_node_shell_full',
    description=_description('Узел графа с командой настоящей системной оболочки: полный доступ к машине; письмо — на '
                             'вход команде, ответ — её вывод. Не рекомендуется: нужна одна программа — '
                             'command_node_process (без оболочки; право на него ограничивает саму программу).'
                             + NOT_FEED_RU,
                             'A graph node with a command of the real system shell: full access to the machine; the '
                             'letter goes to the command input, the answer is its output. Not recommended: for one '
                             'program use command_node_process (no shell; a right on it can limit the program itself).'
                             + NOT_FEED_EN),
    arguments=(COMMAND, REPLY_ARGUMENT, DESCRIPTION_ARGUMENT), **COMMON)
NODE_PROCESS = dict(
    name='command_node_process',
    description=_description('Узел графа — программа на машине без оболочки: путь и постоянные аргументы задаются при '
                             'создании, письмо — на вход или дополнительными аргументами; ответ — вывод программы. '
                             'Аргументы из письма — чужой текст: опасные ключи программы ограничивай правом на письмо '
                             'этому узлу или узлом-фильтром перед ним.' + NOT_FEED_RU,
                             'A graph node — a program on the machine without a shell: the path and constant arguments '
                             'are set at creation, the letter goes to the input or as extra arguments; the answer is '
                             'the program output. Arguments from a letter are foreign text: limit dangerous program '
                             'options by the right to write to this node or by a filter node before it.' + NOT_FEED_EN),
    arguments=(PATH, ARGUMENTS, INPUT, REPLY_ARGUMENT, DESCRIPTION_ARGUMENT), **COMMON)

TOOLS = ((NODE_SIMPLE, script_node_python_simple), (NODE_PYTHON, script_node_python),
         (NODE_PYTHON_FULL, script_node_python_full), (NODE_SHELL_FULL, command_node_shell_full),
         (NODE_PROCESS, command_node_process))
