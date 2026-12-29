# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Представление тула для одного читателя. Снимок прав живёт одну сборку, запуск проверяется независимо."""
from kernel.entities.message import MessageSnapshot
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.modules.errors import ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError
from kernel.notifications import SEVERITY_WARNING
from kernel.render import TextRenderError
from kernel.rules.errors import RulesEngineError
from kernel.tools.help import MAX_OUTPUT
from modules.recognizer import state, texts
from modules.recognizer.launch import check
from modules.recognizer.launch.common import PRIVATE_CONSTRAINTS, TYPE_KEY, TYPE_TOOL
from modules.recognizer.rights import machine

CATALOG = 'describe_tool'
SETTINGS = 'roles_description_settings'
_MISSING = (ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError)
UNAVAILABLE = (TextRenderError, RulesEngineError) + _MISSING


def preferences(ctx):
    if ctx.kernel_module_exists_atomic('roles'):
        try:
            functions = ctx.kernel_get_module_public_functions_atomic('roles')
            if any(f.name == SETTINGS and f.function_class == FUNCTION_NON_ATOMIC for f in functions):
                return ctx.kernel_call_module_function_non_atomic('roles', SETTINGS)
        except _MISSING:
            pass
    return texts.language(), 'Secret arguments are replaced by placeholders in the feed. Keep the original values.'


def header(tool, node):
    lines = [f'Tool `{tool.name}` help']
    lines.extend('#' * depth + ' ' + title for depth, title in enumerate(node.path, 1))
    return '\n'.join(lines)


def _tree(ctx, rules):
    """Результат для резолвера с одним аргументом. Зависимость от других значений неизвестна."""
    if not rules or any(rule.uses or not rule.tree.preview_safe for rule in rules):
        return None
    if len(rules) == 1:
        return rules[0].tree
    inners = [ctx.kernel_serialize_assertion_tree_non_atomic(r.tree, 'structure') for r in rules]
    return ctx.kernel_parse_assertion_tree_non_atomic({'assert': 'bool.all', 'inners': inners}, 'structure')


def _possible(rules):
    # Если для поля нет ни одного ограничения, jobs откажет. Условия с uses
    # остаются условиями: не выводим недостижимость поля из проб отдельных значений.
    return bool(rules) and not any(r.tree.root.assertion.name == 'const.false' for r in rules)


def _level(mark):
    try:
        level = float(mark.get('lod', 1.0))
    except (TypeError, ValueError, OverflowError):
        return 1.0
    return level if 0 <= level <= 1 else 1.0


def _unique(values):
    return '\n'.join(dict.fromkeys(value for value in values if value))


class Reader:
    def __init__(self, ctx, activity_id, *, external=False, rights=None):
        self.ctx = ctx
        self.activity_id = activity_id
        self.aliases = state.SETTINGS.detector.allow_aliases
        self.rights = machine.snapshot(ctx, activity_id) if rights is None else rights
        self.external = external
        self.language, self.notice = ('en', '') if external else preferences(ctx)
        self.route = None
        if not external:
            found = ctx.kernel_find_tool_atomic(CATALOG)
            if found and found[0].visible and found[0].enabled:
                decision = self.decide(found[0])
                if decision.allowed:
                    self.route = check.refs_of(decision.rights)

    def decide(self, tool):
        return machine.decide(self.ctx, tool, self.rights, self.aliases)

    def permits(self, name, section=None):
        """Совместная проверка канонических аргументов. None — без действия узнать нельзя."""
        if self.route is None:
            return False
        args = (('name', name),)
        if section is not None:
            args += (('section', section),)
        link = check.CheckLink(CATALOG, args, self.route, check.defaults_of(self.ctx, CATALOG, args))
        checked, allowed, _ = check.check_sync(self.ctx, self.activity_id, (link,), cached_only=False,
                                                prospective=True, preview=True)
        return allowed if checked else None

    def outline(self, tool, node):
        if not self.route or not node.children:
            return ''
        lines = ['#' * len(child.path) + ' ' + child.path[-1] for child in node.children.values()
                 if self.permits(tool.name, child.address) is True]
        if not lines:
            return ''
        return 'Subtopics (use describe_tool with name and section)\n' + '\n'.join(lines)

    def target(self, name):
        found = self.ctx.kernel_find_tool_atomic(name, self.aliases)
        if not found or not found[0].visible:
            return None
        tool = found[0]
        decision = self.decide(tool)
        if not decision.allowed:
            return None
        effective = check.effective_rules(self.ctx, tool, decision.rights)
        if effective is None:
            return None
        return View(self, tool, *effective)


class View:
    """Узел, его поля и подсказки относятся к одной регистрации и одной цепочке прав."""

    def __init__(self, reader, tool, bodies, rules):
        self.reader = reader
        self.tool = tool
        self.rules = rules
        self.language = reader.language
        self.lod = _level(bodies[0].rendered) if bodies else 1.0
        self.ready = () if reader.external else tuple(
            b for b in bodies if not b.rendered or
            (b.rendered.get('revision') == tool.help.revision and b.rendered.get('language') == self.language
             and _level(b.rendered) == self.lod))
        self.constraints = None
        self.secret = {a.name for a in tool.arguments if a.secret}
        self.private = bool(dict(tool.meta).get(PRIVATE_CONSTRAINTS))

    def render(self, node=None, argument=None):
        if self.constraints is None:
            self.constraints = {name: None if name in self.secret or self.private else _tree(self.reader.ctx, rules)
                                for name, rules in self.rules.items()}
        return self.reader.ctx.kernel_render_tool_description_non_atomic(
            self.tool, self.language, node=node, argument=argument, constraints=self.constraints, lod=self.lod)

    def root(self):
        # Готовые значения уже прошли подстановку. Внешнему получателю не уходят тексты прав.
        text = _unique(b.description for b in self.ready) or self.render()
        if self.reader.notice and self.secret and self.reader.notice not in text:
            text += f'\n[{self.reader.notice}]'
        outline = self.reader.outline(self.tool, self.tool.help.root)
        return text + ('\n\n' + outline if outline else '')

    def fields(self):
        for arg in self.tool.arguments:
            rules = self.rules[arg.name]
            if ((arg.optional and arg.name.startswith('hidden_')) or
                    (self.reader.external and arg.secret) or not _possible(rules)):
                continue
            # В старой выдаче проза дерева могла содержать секрет либо имя закрытой главы.
            private = self.private or arg.secret or any(not self.secret.isdisjoint(r.uses) for r in rules)
            ready = [b.arguments[arg.name] for b in self.ready if arg.name in b.arguments
                     and not self.private and (not private or b.rendered)]
            text = _unique(rule.description for rule in ready if rule.tree is not None)
            if not text:
                text = self.render(argument=arg.name)
            if not private and not self.reader.external:
                for rule in rules:
                    prose = rule.tree.prose(self.language)
                    if prose and prose not in text:
                        text += '\n' + prose
            yield arg, text

    def declaration(self):
        if not self.tool.enabled:
            return None
        fields = {a.name: text for a, text in self.fields()}
        required = [a.name for a in self.tool.arguments if not a.optional]
        if any(name not in fields for name in required):
            return None
        return dict(name=self.tool.name, description=self.root(), arguments=fields, required=required)

    def section(self, name, path):
        chain, exact = self.tool.help.trace(path)
        node = chain[-1]
        if exact:
            # Фактический вызов уже проверен распознавателем. Другое написание должно
            # также пройти полную проверку пары в её каноническом виде.
            permitted = self.reader.permits(self.tool.name, node.address)
            if permitted is True or (permitted is None and (name, path) == (self.tool.name, node.address)):
                return _unique((header(self.tool, node), self.render(node), self.reader.outline(self.tool, node)))
        for parent in reversed(chain):
            if self.reader.permits(self.tool.name, parent.address or None) is True:
                return _unique(('Section unavailable.', header(self.tool, parent) if parent.path else self.tool.name,
                                self.reader.outline(self.tool, parent)))
        return 'Section unavailable.'


def outlines(messages):
    """Оценка только навигации по уже собранной пачке. Перед отправкой допуск проверяется заново."""
    ctx = state.CTX
    pending = []
    for message in reversed(messages):
        if message.meta.find_visible(TYPE_KEY) == (True, TYPE_TOOL):
            snapshot = MessageSnapshot(message.id, message.author, message.time, message.meta.pairs(),
                                       message.chunks_non_atomic(), None, False)
            pending.append((None, snapshot))
    rights = machine.from_messages(pending, None)
    reader = Reader(ctx, None, rights=rights)
    if not reader.route:
        return ()
    return tuple(text for tool in machine.accessible(ctx, rights, reader.aliases)
                 if tool.enabled and (text := reader.outline(tool, tool.help.root)))


def presentations(activity_id, names, *, external=False):
    """Общие данные для обоих режимов инференса и для внешней схемы."""
    ctx = state.CTX
    reader = Reader(ctx, activity_id, external=external)
    result = {}
    for name in dict.fromkeys(names):
        try:
            view = reader.target(name)
            item = view.declaration() if view else None
            if item and len(item['description']) > MAX_OUTPUT:
                raise TextRenderError('описание с навигацией превышает предел выдачи')
            if item:
                result[item['name']] = item
        except UNAVAILABLE:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'recognizer.description_unavailable',
                                     f'описание тула {name} недоступно')
    return result
