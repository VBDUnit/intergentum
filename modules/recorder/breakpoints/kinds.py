# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Виды точек останова (ТЗ `TZ_module_recorder` §6.3; список архитектора 29.10).

| вид | условие | повод | точность |
|---|---|---|---|
| `wrote` | агент / тул (любой или из списка) написал что угодно / текст / нечто под дерево утверждений | события ленты: новое сообщение (в конец или вставкой — так пишет ответ инференс) и, для текста и дерева, правка | что угодно и текст — синхронно; текст при потоке — когда кусок дописан; дерево — асинхронно, с опозданием |
| `agent_appeared` | появился агент | рождение агента и агентной комнаты | точно |
| `tool_appeared` | вызвался тул (любой или из списка имён; вызвал — любой или из списка агентов) | рождение тула и комнатного тула | точно |
| `agent_gone` | исчез агент (любой или из списка id) | после удаления активности | точно |
| `tool_gone` | исчез тул (любой или из списка имён) | перед удалением (имя ещё известно) | точно |
| `act_called` | вызван акт из списка (по умолчанию — чтение и запись файлов) | перед актом, вне замка | начатый акт доработает |
| `time_reached` | наступили дата и/или время | секундный опрос грубых часов | ± период опроса |

Агенты в списке — id активностей; тулы — имена тулов или id. Сами записи рекордера (его акты) точку «акт» не будят.
События вливания снимка (перемотка) точки не будят — см. `manager`."""
import datetime

from kernel.activities import (MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS, FEED_EDITED, FEED_INSERTED, added_messages,
                               feed_changes)
from kernel.entities.activity import AGENT, TOOL
from kernel.entities.identifiers import AgentActivityId, ToolActivityId
from kernel.events import FORM_ASYNC_TASK
from sync.collections_rw import ReadWriteDict

from modules.recorder import state
from modules.recorder.breakpoints.base import (SYNC, Breakpoint, BreakpointArgsError, choice, flag, joined,
                                               text_list)

MODULE = 'recorder'
AGENT_CREATED = 'after_kernel_create_agent_activity_atomic'
AGENT_ROOM_CREATED = 'after_kernel_create_agent_room_atomic'
TOOL_CREATED = 'after_kernel_create_tool_activity_atomic'
TOOL_ROOM_CREATED = 'after_kernel_create_tool_room_atomic'
DELETED = 'after_kernel_delete_activity_atomic'
DELETING = 'before_kernel_delete_activity_atomic'
ACT_BEFORE = 'act_run_before_non_atomic'
ASYNC_ACT_BEFORE = 'async_act_run_before_non_atomic'
#: След проверенного текста на сообщение — не больше стольких сообщений (дальше — забыть всё и начать заново).
SEEN_LIMIT = 4096


def _text_of(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))


def _tool_name(activity_id):
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    return getattr(activity, 'tool_name', None)


class Wrote(Breakpoint):
    KIND = 'wrote'
    TITLE = {'ru': 'Написал', 'en': 'Wrote'}
    PARAMS = (('who', {'ru': 'кто: agent | tool', 'en': 'who: agent | tool'}),
              ('list', {'ru': 'id агентов / имена или id тулов; пусто — любой',
                        'en': 'agent ids / tool names or ids; empty — any'}),
              ('what', {'ru': 'что: any | text | tree', 'en': 'what: any | text | tree'}),
              ('text', {'ru': 'текст', 'en': 'text'}),
              ('case', {'ru': 'учитывать регистр', 'en': 'case-sensitive'}),
              ('tree', {'ru': 'дерево утверждений (TOML) над текстом сообщения',
                        'en': 'assertion tree (TOML) over the message text'}))

    @classmethod
    def parse(cls, args):
        who = choice(args, 'who', ('agent', 'tool'), 'agent')
        what = choice(args, 'what', ('any', 'text', 'tree'), 'any')
        out = {'who': who, 'list': text_list(args, 'list'), 'what': what}
        if what == 'text':
            text = args.get('text')
            if not isinstance(text, str) or not text:
                raise BreakpointArgsError('text — непустой текст')
            out['text'] = text
            out['case'] = flag(args, 'case', False)
        if what == 'tree':
            source = args.get('tree')
            if not isinstance(source, str) or not source.strip():
                raise BreakpointArgsError('tree — текст дерева утверждений (TOML)')
            out['tree'] = source
        return out

    def __init__(self, args):
        super().__init__(args)
        self.tree = None
        if args['what'] == 'tree':
            try:
                self.tree = state.CTX.kernel_parse_assertion_tree_non_atomic(args['tree'], 'toml')
            except ValueError as error:
                raise BreakpointArgsError(f'дерево утверждений не разобралось: {error}') from None
            if self.tree.issues:
                raise BreakpointArgsError(f'дерево утверждений с ошибками: {"; ".join(map(str, self.tree.issues))}')
        self.needle = None
        if args['what'] == 'text':
            self.needle = args['text'] if args['case'] else args['text'].casefold()
        self.seen = ReadWriteDict('recorder.breakpoint.wrote.seen')
        self.checking = ReadWriteDict('recorder.breakpoint.wrote.checking')

    def describe(self):
        who = {'agent': ('Агент', 'Agent'), 'tool': ('Тул', 'Tool')}[self.args['who']]
        whom = self.args['list']
        ru, en = who
        if whom:
            ru, en = f'{ru} из [{joined(whom)}]', f'{en} of [{joined(whom)}]'
        what = self.args['what']
        if what == 'any':
            return {'ru': f'{ru} написал что угодно', 'en': f'{en} wrote anything'}
        if what == 'text':
            case = ('с учётом регистра', 'case-sensitive') if self.args['case'] else ('без учёта регистра',
                                                                                     'case-insensitive')
            return {'ru': f'{ru} написал «{self.args["text"]}» ({case[0]})',
                    'en': f'{en} wrote “{self.args["text"]}” ({case[1]})'}
        return {'ru': f'{ru} написал нечто под дерево утверждений', 'en': f'{en} wrote something matching a tree'}

    def events(self):
        # Новое сообщение приходит и добавлением в конец, и вставкой: инференс кладёт ответ сразу за последним
        # сообщением, которое видел запрос (`kernel_insert_message_after_atomic`), а вставки ядро объявляет событиями
        # изменения ленты. Поэтому подписка — на оба перечня при любом «что»; правки берёт только поиск текста.
        form = FORM_ASYNC_TASK if self.args['what'] == 'tree' else SYNC
        return tuple((name, form) for name in dict.fromkeys(MESSAGE_ADDED_EVENTS + MESSAGE_CHANGED_EVENTS))

    def _author_ok(self, author):
        wanted = AgentActivityId if self.args['who'] == 'agent' else ToolActivityId
        if not isinstance(author, wanted):
            return False
        whom = self.args['list']
        if not whom:
            return True
        if author.value in whom:
            return True
        return self.args['who'] == 'tool' and _tool_name(author) in whom

    def _messages(self, payload):
        """Сообщения повода: новые (добавленные в конец и вставленные) — всегда; правленые — только для поиска текста и
        дерева (дописанный кусок ответа)."""
        if payload.event in MESSAGE_ADDED_EVENTS:
            found = list(added_messages(payload))
            if found or payload.event not in MESSAGE_CHANGED_EVENTS:
                return found
        kinds = (FEED_INSERTED,) if self.args['what'] == 'any' else (FEED_INSERTED, FEED_EDITED)
        return [(activity_id, change.message) for activity_id, change in feed_changes(payload)
                if change.kind in kinds and change.message is not None]

    def check(self, payload):
        for _, message in self._messages(payload):
            if not self._author_ok(message.author):
                continue
            if self.args['what'] == 'any':
                return True
            if self._text_hit(message):
                return True
        return False

    def _text_hit(self, message):
        text = _text_of(message)
        if not self.args['case']:
            text = text.casefold()
        key = message.id.value
        _, seen = self.seen.try_get(key)
        start = max(0, (seen or 0) - len(self.needle) + 1)
        if self.seen.size() >= SEEN_LIMIT:
            self.seen.clear()
        self.seen.set(key, len(text))
        return self.needle in text[start:]

    async def check_async(self, payload):
        for _, message in self._messages(payload):
            if not self._author_ok(message.author):
                continue
            key = message.id.value
            if not self.checking.try_add(key, True):
                continue                                # уже проверяется; новое увидит следующая порция
            try:
                if await state.CTX.kernel_check_assertion_tree_async(self.tree, _text_of(message)) is True:
                    return True
            finally:
                self.checking.try_remove(key)
        return False


class AgentAppeared(Breakpoint):
    KIND = 'agent_appeared'
    TITLE = {'ru': 'Появился агент', 'en': 'Agent appeared'}

    def describe(self):
        return {'ru': 'Появился агент', 'en': 'An agent appeared'}

    def events(self):
        return ((AGENT_CREATED, SYNC), (AGENT_ROOM_CREATED, SYNC))

    def check(self, payload):
        return not payload.restored


class ToolAppeared(Breakpoint):
    KIND = 'tool_appeared'
    TITLE = {'ru': 'Вызвался тул', 'en': 'Tool called'}
    PARAMS = (('list', {'ru': 'имена тулов; пусто — любой', 'en': 'tool names; empty — any'}),
              ('by', {'ru': 'кто вызвал: id агентов; пусто — кто угодно', 'en': 'called by: agent ids; empty — anyone'}))

    @classmethod
    def parse(cls, args):
        return {'list': text_list(args, 'list'), 'by': text_list(args, 'by')}

    def describe(self):
        whom, by = self.args['list'], self.args.get('by')
        ru = f'Вызвался тул из [{joined(whom)}]' if whom else 'Вызвался любой тул'
        en = f'A tool of [{joined(whom)}] was called' if whom else 'Any tool was called'
        if by:
            ru, en = f'{ru}, вызвал [{joined(by)}]', f'{en} by [{joined(by)}]'
        return {'ru': ru, 'en': en}

    def events(self):
        return ((TOOL_CREATED, SYNC), (TOOL_ROOM_CREATED, SYNC))

    def check(self, payload):
        if payload.restored:
            return False
        whom, by = self.args['list'], self.args.get('by')
        if whom and getattr(payload.params, 'tool_name', None) not in whom:
            return False
        return not by or (payload.emitter_id is not None and payload.emitter_id.value in by)


class AgentGone(Breakpoint):
    KIND = 'agent_gone'
    TITLE = {'ru': 'Исчез агент', 'en': 'Agent gone'}
    PARAMS = (('list', {'ru': 'id агентов; пусто — любой', 'en': 'agent ids; empty — any'}),)

    @classmethod
    def parse(cls, args):
        return {'list': text_list(args, 'list')}

    def describe(self):
        whom = self.args['list']
        if not whom:
            return {'ru': 'Исчез любой агент', 'en': 'Any agent is gone'}
        return {'ru': f'Исчез агент из [{joined(whom)}]', 'en': f'An agent of [{joined(whom)}] is gone'}

    def events(self):
        return ((DELETED, SYNC),)

    def check(self, payload):
        if payload.kind != AGENT:
            return False
        whom = self.args['list']
        return not whom or payload.activity_id.value in whom


class ToolGone(Breakpoint):
    KIND = 'tool_gone'
    TITLE = {'ru': 'Исчез тул', 'en': 'Tool gone'}
    PARAMS = (('list', {'ru': 'имена или id тулов; пусто — любой', 'en': 'tool names or ids; empty — any'}),)

    @classmethod
    def parse(cls, args):
        return {'list': text_list(args, 'list')}

    def describe(self):
        whom = self.args['list']
        if not whom:
            return {'ru': 'Исчез любой тул', 'en': 'Any tool is gone'}
        return {'ru': f'Исчез тул из [{joined(whom)}]', 'en': f'A tool of [{joined(whom)}] is gone'}

    def events(self):
        return ((DELETING, SYNC),)                      # перед удалением: имя тула ещё можно спросить

    def check(self, payload):
        if payload.kind != TOOL:
            return False
        whom = self.args['list']
        return not whom or payload.activity_id.value in whom or _tool_name(payload.activity_id) in whom


class ActCalled(Breakpoint):
    KIND = 'act_called'
    TITLE = {'ru': 'Вызван акт', 'en': 'Act called'}
    PARAMS = (('list', {'ru': 'имена актов; пусто — чтение и запись файлов (настройка)',
                        'en': 'act names; empty — file reads and writes (setting)'}),)

    @classmethod
    def parse(cls, args):
        return {'list': text_list(args, 'list')}

    def __init__(self, args):
        super().__init__(args)
        self.names = frozenset(args['list'] or state.SETTINGS.breakpoints.default_acts)

    def describe(self):
        whom = self.args['list']
        if not whom:
            return {'ru': 'Вызван акт чтения или записи файла', 'en': 'A file read or write act was called'}
        return {'ru': f'Вызван акт из [{joined(whom)}]', 'en': f'An act of [{joined(whom)}] was called'}

    def events(self):
        return ((ACT_BEFORE, SYNC), (ASYNC_ACT_BEFORE, SYNC))

    def check(self, payload):
        return payload.act in self.names and payload.caller != MODULE


class TimeReached(Breakpoint):
    KIND = 'time_reached'
    TITLE = {'ru': 'Наступило время', 'en': 'Time reached'}
    PARAMS = (('date', {'ru': 'дата ГГГГ-ММ-ДД', 'en': 'date YYYY-MM-DD'}),
              ('time', {'ru': 'время ЧЧ:ММ или ЧЧ:ММ:СС', 'en': 'time HH:MM or HH:MM:SS'}))
    timer = True

    @classmethod
    def parse(cls, args):
        date, time = args.get('date'), args.get('time')
        if date is None and time is None:
            raise BreakpointArgsError('нужна дата, время или оба')
        out = {'date': None, 'time': None}
        if date is not None:
            try:
                out['date'] = datetime.date.fromisoformat(date).isoformat()
            except (TypeError, ValueError):
                raise BreakpointArgsError(f'date — ГГГГ-ММ-ДД, получено {date!r}') from None
        if time is not None:
            try:
                out['time'] = datetime.time.fromisoformat(time).isoformat()
            except (TypeError, ValueError):
                raise BreakpointArgsError(f'time — ЧЧ:ММ или ЧЧ:ММ:СС, получено {time!r}') from None
        return out

    def __init__(self, args):
        super().__init__(args)
        now = state.CTX.kernel_get_coarse_time_atomic().local.replace(tzinfo=None)
        time = datetime.time.fromisoformat(args['time']) if args['time'] else datetime.time(0, 0)
        if args['date']:
            self.target = datetime.datetime.combine(datetime.date.fromisoformat(args['date']), time)
        else:
            target = datetime.datetime.combine(now.date(), time)
            self.target = target if target > now else target + datetime.timedelta(days=1)

    def describe(self):
        moment = ' '.join(part for part in (self.args['date'], self.args['time']) if part)
        return {'ru': f'Наступило {moment}', 'en': f'Reached {moment}'}

    def check_time(self, now):
        return now.replace(tzinfo=None) >= self.target

    def on_hit(self):
        return False                                    # одноразовая: момент наступает один раз


KINDS = {kind.KIND: kind for kind in (Wrote, AgentAppeared, ToolAppeared, AgentGone, ToolGone, ActCalled, TimeReached)}


def kinds_value():
    """Виды для формы вкладки: имя, название, параметры."""
    return [{'kind': kind.KIND, 'title': dict(kind.TITLE),
             'params': [{'name': name, 'help': dict(help_text)} for name, help_text in kind.PARAMS]}
            for kind in KINDS.values()]


def make(args):
    if not isinstance(args, dict):
        raise BreakpointArgsError('параметры точки — словарь с полем kind')
    kind = KINDS.get(args.get('kind'))
    if kind is None:
        raise BreakpointArgsError(f'вид точки — одно из {sorted(KINDS)}, получено {args.get("kind")!r}')
    return kind.from_args(args)
